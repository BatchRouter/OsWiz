//! Cooperative x86-64 Linux pthreads for one display process. All threads
//! share one address space and file table. Only switch at syscall boundaries.
use super::{CLEAR_TID, Frame, Image, MASK, Ordering, PID, R, Result64, W, backing, store, x11};
use core::arch::asm;

mod session;
use session::Table;
const COUNT: usize = 128;
const _: () = assert!(size_of::<Frame>() == 16 * 8);

#[derive(Clone, Copy, Default)]
enum State {
    #[default]
    Free,
    Ready,
    Sleep(u64),
    Futex(u64, u32, u64),
    Poll(u64),
    Channel,
    Child,
}

#[repr(align(16))]
#[derive(Clone, Copy)]
struct Fx([u8; 512]);

#[derive(Clone, Copy)]
struct Thread {
    frame: Frame,
    state: State,
    tid: u64,
    slot: usize,
    tls: u64,
    clear: u64,
    mask: u64,
    fx: Fx,
}
impl Thread {
    fn save(&mut self, frame: &Frame) {
        self.frame = *frame;
        self.mask = MASK.load(Ordering::Relaxed);
        self.clear = CLEAR_TID.load(Ordering::Relaxed);
        let low: u32;
        // SAFETY: single CPU, interrupts masked, 16-byte aligned private
        // area. The freestanding kernel target does not use floating point.
        unsafe {
            asm!("fxsave64 [{}]",in(reg) self.fx.0.as_mut_ptr(),options(nostack));
            asm!("rdmsr",in("ecx") 0xc0000100u32,out("eax") low,out("edx") _,options(nostack));
        }
        self.tls = u64::from(low);
    }
    fn restore(&self, frame: &mut Frame) {
        *frame = self.frame;
        MASK.store(self.mask, Ordering::Relaxed);
        CLEAR_TID.store(self.clear, Ordering::Relaxed);
        // SAFETY: saved by the CPU, not supplied by user memory. A new
        // thread inherits the parent's FP state and a validated TLS base.
        unsafe {
            asm!("wrmsr",in("ecx") 0xc0000100u32,in("eax") self.tls as u32,in("edx") 0u32,options(nostack));
            asm!("fxrstor64 [{}]",in(reg) self.fx.0.as_ptr(),options(nostack));
        }
    }
}

struct Queue {
    threads: [Thread; COUNT],
    current: usize,
    next: u64,
    slice: u8,
}

static mut QUEUE: core::mem::MaybeUninit<Queue> = core::mem::MaybeUninit::uninit();

pub(super) fn reset() {
    let pid = PID.load(Ordering::Relaxed);
    let initial = Thread {
        tid: pid,
        slot: 0,
        frame: Frame::default(),
        state: State::Free,
        mask: 0,
        clear: 0,
        tls: 0,
        fx: Fx([0; 512]),
    };
    let mut q = Queue {
        threads: [initial; COUNT],
        current: 0,
        next: pid + 1,
        slice: 0,
    };
    q.threads[0].state = State::Ready;
    // SAFETY: no active user process yet. The kernel runs a single vCPU.
    unsafe {
        let table = &raw mut session::TABLE;
        (*table).init(pid);
        (&raw mut QUEUE).write(core::mem::MaybeUninit::new(q));
    }
}

fn value(result: Result64) -> u64 {
    result.unwrap_or_else(|e| (-e) as u64)
}

impl Queue {
    fn spawn(&mut self, img: &Image, f: &Frame) -> Result64 {
        // glibc's clone(2) fallback after ENOSYS for clone3. No fork,
        // new namespaces, process handles or shared parent stack.
        if f.fd != 0x3d0f00 {
            return Err(22);
        }
        let index = self
            .threads
            .iter()
            .position(|t| matches!(t.state, State::Free))
            .ok_or(11)?;
        let tid = self.next;
        if tid > i32::MAX as u64 {
            return Err(11);
        }
        img.range(f.ptr.checked_sub(16).ok_or(14)?, 32, R | W)
            .ok_or(14)?;
        img.range(f.r8, 8, R).ok_or(14)?;
        img.range(f.r10, 4, W).ok_or(14)?;
        store(img, f.len, &(tid as u32).to_le_bytes())?;
        let t = &mut self.threads[index];
        t.save(f);
        t.tid = tid;
        t.slot = img.slot;
        t.frame.rsp = f.ptr;
        t.frame.nr = 0;
        t.tls = f.r8;
        t.clear = f.r10;
        t.state = State::Ready;
        self.next += 1;
        Ok(tid)
    }
    fn wake(&mut self, slot: usize, addr: u64, count: u32, bits: u32) -> u64 {
        let mut n = 0;
        for t in &mut self.threads {
            if n == count {
                break;
            }
            if let State::Futex(key, mask, _) = t.state
                && t.slot == slot
                && key == addr
                && mask & bits != 0
            {
                t.state = State::Ready;
                t.frame.nr = 0;
                n += 1;
            }
        }
        u64::from(n)
    }
    fn futex(&mut self, img: &Image, f: &Frame) -> Result64 {
        if !f.fd.is_multiple_of(4) {
            return Err(22);
        }
        let offset = img.range(f.fd, 4, R).ok_or(14)?.start;
        let op = f.ptr & !0x180;
        let bits = if matches!(op, 9 | 10) {
            f.r9 as u32
        } else {
            u32::MAX
        };
        if bits == 0 {
            return Err(22);
        }
        if matches!(op, 1 | 10) {
            return Ok(self.wake(img.slot, f.fd, f.len as u32, bits));
        }
        if !matches!(op, 0 | 9) {
            return Err(38);
        }
        // SAFETY: all writers are stopped on this CPU and the word is aligned.
        let word = unsafe { backing(img).add(offset).cast::<u32>().read() };
        if word != f.len as u32 {
            return Err(11);
        }
        let deadline = if f.r10 == 0 {
            u64::MAX
        } else {
            let time = x11::time_arg(img, f.r10)?;
            if op == 0 {
                x11::now()?.saturating_add(time)
            } else if f.ptr & 256 != 0 {
                x11::now()?.saturating_add(time.saturating_sub(x11::timestamp(0)?))
            } else {
                time
            }
        };
        self.threads[self.current].state = State::Futex(f.fd, bits, deadline);
        Ok(0)
    }
    fn poll(&mut self, img: &mut Image, f: &Frame) -> Result64 {
        let result = x11::check(img, f)?;
        if result != 0 {
            return Ok(result);
        }
        let duration = if f.nr == 271 {
            if f.len == 0 {
                u64::MAX
            } else {
                x11::time_arg(img, f.len)?
            }
        } else {
            let ms = if f.nr == 7 { f.len } else { f.r10 } as i32;
            if ms < 0 {
                u64::MAX
            } else {
                ms as u64 * 1_000_000
            }
        };
        if duration > 0 {
            self.threads[self.current].state = State::Poll(x11::now()?.saturating_add(duration));
        }
        Ok(0)
    }
    fn sleep(&mut self, img: &Image, f: &Frame) -> Result64 {
        let time = x11::time_arg(img, if f.nr == 35 { f.fd } else { f.len })?;
        let now = x11::now()?;
        let when = if f.nr == 35 || f.ptr == 0 {
            now.saturating_add(time)
        } else if f.ptr == 1 && f.fd == 1 {
            time
        } else if f.ptr == 1 && f.fd == 0 {
            now.saturating_add(time.saturating_sub(x11::timestamp(0)?))
        } else {
            return Err(22);
        };
        self.threads[self.current].state = State::Sleep(when);
        Ok(0)
    }
    fn schedule(&mut self, table: &mut Table, img: &mut Image, f: &mut Frame) -> Result64 {
        let start = self.current;
        self.threads[start].save(f);
        self.slice = 0;
        loop {
            let now = x11::now()?;
            for k in 1..=COUNT {
                let i = (start + k) % COUNT;
                let t = &mut self.threads[i];
                let slot = t.slot;
                let result = match t.state {
                    State::Ready => t.frame.nr,
                    State::Sleep(d) if now >= d => 0,
                    State::Futex(_, _, d) if now >= d => (-110_i64) as u64,
                    State::Poll(_) | State::Channel | State::Child => {
                        let outcome = match t.state {
                            State::Child => table.check_wait(img, slot, &t.frame),
                            _ => {
                                let task = if img.slot == slot {
                                    &mut *img
                                } else {
                                    table.jobs[slot].saved.as_mut().ok_or(5)?
                                };
                                if let State::Poll(d) = t.state {
                                    match x11::check(task, &t.frame) {
                                        Ok(0) if now < d => continue,
                                        ready => ready,
                                    }
                                } else {
                                    table.channels.call(task, &t.frame).unwrap_or(Err(9))
                                }
                            }
                        };
                        if outcome == Err(11) {
                            continue;
                        }
                        value(outcome)
                    }
                    _ => continue,
                };
                table.activate(img, slot);
                t.frame.nr = result;
                t.state = State::Ready;
                self.current = i;
                t.restore(f);
                return Ok(0);
            }
            x11::idle()?;
        }
    }
}

pub(in crate::process) fn dispatch(img: &mut Image, f: &mut Frame) -> u64 {
    // SAFETY: reset initialized these distinct objects before entry. Syscalls
    // run with interrupts masked and never re-enter this dispatcher.
    let area = &raw mut QUEUE;
    let q = unsafe { (&mut *area).assume_init_mut() };
    let storage = &raw mut session::TABLE;
    let table = unsafe { &mut *storage };
    let tid = q.threads[q.current].tid;
    let nr = f.nr;
    let slot = img.slot;
    if img.session
        && let Some(result) = table.channels.call(img, f)
    {
        if result == Err(11) && matches!(nr, 0 | 1 | 43 | 44 | 45 | 288) {
            q.threads[q.current].state = State::Channel;
            return q.schedule(table, img, f).unwrap_or(0x404);
        }
        f.nr = value(result);
        return q.schedule(table, img, f).unwrap_or(0x404);
    }
    let rc = match nr {
        56 if f.fd == 0x3d0f00 => q.spawn(img, f),
        56 | 57 if img.session => q.fork(table, img, f),
        59 if img.session => q.exec(table, img, f),
        61 if img.session => {
            let rc = table.check_wait(img, slot, f);
            if rc == Err(11) {
                q.threads[q.current].state = State::Child;
                return q.schedule(table, img, f).unwrap_or(0x404);
            }
            rc
        }
        89 if img.session => session::readlink(img, f),
        39 if img.session => Ok(table.pid(slot)),
        110 if img.session => Ok(table.parent(slot)),
        157 if img.session && f.fd == 1 => table.death(slot, f.ptr),
        60 | 231 => {
            let clear = CLEAR_TID.swap(0, Ordering::Relaxed);
            if clear != 0 && store(img, clear, &0u32.to_le_bytes()).is_ok() {
                q.wake(slot, clear, 1, u32::MAX);
            }
            q.threads[q.current].state = State::Free;
            if nr == 231
                || q.threads
                    .iter()
                    .all(|t| t.slot != slot || matches!(t.state, State::Free))
            {
                if slot == 0 {
                    return 0x100 | (f.fd & 255);
                }
                q.finish_job(table, slot, (f.fd & 255) << 8);
            }
            Ok(0)
        }
        186 => Ok(tid),
        204 if f.fd == tid && f.ptr >= 8 => store(img, f.len, &1u64.to_le_bytes()).map(|_| 8),
        218 if f.fd == 0 || img.range(f.fd, 4, W).is_some() => {
            CLEAR_TID.store(f.fd, Ordering::Relaxed);
            Ok(tid)
        }
        24 => Ok(0),
        35 | 230 => q.sleep(img, f),
        202 => q.futex(img, f),
        7 | 232 | 271 | 281 if q.next > PID.load(Ordering::Relaxed) + 1 => {
            let result = q.poll(img, f);
            if matches!(q.threads[q.current].state, State::Poll(_)) {
                return q.schedule(table, img, f).unwrap_or(0x404);
            }
            result
        }
        _ => {
            let status = super::super::syscall(img, f);
            if status != 0 {
                return status;
            }
            Ok(f.nr)
        }
    };
    f.nr = value(rc);
    q.slice += 1;
    if !matches!(q.threads[q.current].state, State::Ready)
        || matches!(nr, 24 | 56 | 57 | 59)
        || q.slice >= 32
    {
        return q.schedule(table, img, f).unwrap_or(0x404);
    }
    0
}
