//! Small AF_UNIX stream subset for a private X11 server. Only a fixed guest
//! address is accepted. No file names or user pointers cross the device.
use super::{Frame, Image, R, Result64, W, backing, read, store};
use core::{arch::asm, ptr};

const BASE: u64 = 32;
const MAX: usize = 65536;
const ADDRESS: &[u8] = b"\x01\0\0/tmp/.X11-unix/X71";
const OPEN: u8 = 1;
const CONNECTED: u8 = 2;
const NONBLOCK: u8 = 4;
const CLOEXEC: u8 = 8;

#[repr(C)]
struct Transfer {
    header: [u32; 4],
    data: [u8; MAX],
}
static mut BUFFER: Transfer = Transfer {
    header: [0; 4],
    data: [0; MAX],
};

pub(super) fn device(op: u32, index: usize, len: usize, arg: u32) -> Result64 {
    let b = &raw mut BUFFER;
    // SAFETY: single CPU, user task suspended and interrupts disabled. The
    // supervisor buffer is identity mapped below 4 GiB. OUT is synchronous.
    let result = unsafe {
        (*b).header = [op, index as u32, len as u32, arg];
        asm!("out dx,eax",in("dx") 0x504u16,in("eax") b as usize as u32,options(nostack,preserves_flags));
        (*b).header[0] as i32
    };
    if result < 0 {
        return Err(-(result as i64));
    }
    if result as usize > len && op != 4 {
        return Err(5);
    }
    Ok(result as u64)
}

fn copy_from(img: &Image, address: u64, dest: &mut [u8]) -> Result<(), i64> {
    let range = img.range(address, dest.len() as u64, R).ok_or(14)?;
    // SAFETY: separate RAM and supervisor buffers. User mappings remain fixed during this call.
    unsafe {
        ptr::copy_nonoverlapping(backing(img).add(range.start), dest.as_mut_ptr(), dest.len());
    }
    Ok(())
}

fn clock(img: &Image, id: u64, addr: u64, micro: bool) -> Result64 {
    if device(6, id as usize, 16, 0)? != 16 {
        return Err(5);
    }
    // SAFETY: the single guest has exclusive access to the completed reply.
    let mut stamp = unsafe { (&raw const BUFFER.data).cast::<[u8; 16]>().read() };
    if micro {
        let ns = u64::from_le_bytes(stamp[8..].try_into().unwrap());
        stamp[8..].copy_from_slice(&(ns / 1000).to_le_bytes());
    }
    store(img, addr, &stamp)
}

fn peer(img: &Image, addr: u64, size: u64) -> Result64 {
    let mut raw = [0; 4];
    copy_from(img, size, &mut raw)?;
    let len = (u32::from_le_bytes(raw) as usize).min(ADDRESS.len());
    if len != 0 {
        store(img, addr, &ADDRESS[..len])?;
    }
    store(img, size, &(ADDRESS.len() as u32).to_le_bytes())
}

fn io(img: &Image, f: &Frame, index: usize) -> Result64 {
    let send = matches!(f.nr, 1 | 20 | 44 | 46);
    let msg = matches!(f.nr, 46 | 47);
    let (vector, count) = if msg {
        img.range(f.ptr, 56, if send { R } else { R | W })
            .ok_or(14)?;
        if send && (read(img, f.ptr + 40)? != 0 || read(img, f.ptr)? != 0) {
            return Err(95);
        }
        (read(img, f.ptr + 16)?, read(img, f.ptr + 24)?)
    } else if matches!(f.nr, 19 | 20) {
        (f.ptr, f.len)
    } else {
        (0, 1)
    };
    if count > 64 {
        return Err(22);
    }
    let single = !msg && !matches!(f.nr, 19 | 20);
    if !single && count != 0 {
        img.range(vector, count * 16, R).ok_or(14)?;
    }
    let mut spans = [(0u64, 0usize); 64];
    let mut total = 0;
    // SAFETY: this function is never re-entered and the transfer payload
    // is not borrowed while the host writes the response.
    let data = unsafe { (&raw mut BUFFER.data).cast::<u8>() };
    for (i, pair) in spans.iter_mut().take(count as usize).enumerate() {
        let at = vector.wrapping_add(i as u64 * 16);
        let (base, len) = if single {
            (f.ptr, f.len)
        } else {
            (read(img, at)?, read(img, at + 8)?)
        };
        let n = (len as usize).min(MAX - total);
        if n == 0 {
            continue;
        }
        img.range(base, n as u64, if send { R } else { W })
            .ok_or(14)?;
        *pair = (base, n);
        if send {
            // SAFETY: the length was limited to the remaining packet capacity.
            copy_from(img, base, unsafe {
                core::slice::from_raw_parts_mut(data.add(total), n)
            })?;
        }
        total += n;
        if total == MAX {
            break;
        }
    }
    if total == 0 {
        return Ok(0);
    }
    let flags = if msg {
        f.len
    } else if matches!(f.nr, 44 | 45) {
        f.r10
    } else {
        0
    };
    if flags & !0x40004042 != 0 {
        return Err(95);
    }
    let result = device(
        if send { 2 } else { 3 },
        img.slot * 8 + index,
        total,
        flags as u32,
    )?;
    if result > 0 {
        // A graphical session can outlive a batch job. Renew the CPU
        // watchdog only when the private display actually transferred data.
        unsafe extern "C" {
            static mut child_ticks: u64;
        }
        // SAFETY: child execution is suspended and IRQs are masked.
        unsafe {
            (&raw mut child_ticks).write_volatile(300);
        }
    }
    if !send {
        let mut offset = 0;
        for (addr, n) in spans {
            let n = n.min(result as usize - offset);
            if n > 0 {
                // SAFETY: the device returned at most total validated bytes.
                store(img, addr, unsafe {
                    core::slice::from_raw_parts(data.add(offset), n)
                })?;
                offset += n;
            }
        }
        if msg {
            if read(img, f.ptr)? != 0 {
                peer(img, read(img, f.ptr)?, f.ptr + 8)?;
            }
            store(img, f.ptr + 40, &[0; 12])?;
        } else if f.nr == 45 && f.r8 != 0 {
            peer(img, f.r8, f.r9)?;
        }
    }
    Ok(result)
}

fn stream(img: &mut Image, f: &Frame, i: usize) -> Result64 {
    let state = img.streams[i];
    if state == 0 {
        return Err(9);
    }
    match f.nr {
        42 => {
            if state & CONNECTED != 0 {
                return Err(106);
            }
            if !(20..=110).contains(&f.len) {
                return Err(22);
            }
            let mut addr = [0; 110];
            copy_from(img, f.ptr, &mut addr[..f.len as usize])?;
            if !(&addr[..f.len as usize] == ADDRESS
                || addr.starts_with(b"\x01\0/tmp/.X11-unix/X71\0"))
            {
                return Err(111);
            }
            device(1, img.slot * 8 + i, 0, 0)?;
            img.streams[i] |= CONNECTED;
            Ok(0)
        }
        3 => {
            img.events.watches[i] = None;
            img.streams[i] = 0;
            if state & CONNECTED != 0 {
                device(5, img.slot * 8 + i, 0, 0)?;
            }
            Ok(0)
        }
        72 => match f.ptr {
            1 => Ok(u64::from(state & CLOEXEC != 0)),
            2 => {
                img.streams[i] = (state & !CLOEXEC) | if f.len & 1 != 0 { CLOEXEC } else { 0 };
                Ok(0)
            }
            3 => Ok(2 | if state & NONBLOCK != 0 { 2048 } else { 0 }),
            4 => {
                img.streams[i] = (state & !NONBLOCK) | if f.len & 2048 != 0 { NONBLOCK } else { 0 };
                Ok(0)
            }
            _ => Err(22),
        },
        _ if state & CONNECTED == 0 => Err(107),
        52 => peer(img, f.ptr, f.len),
        0 | 1 | 19 | 20 | 44..=47 => io(img, f, i),
        _ => Err(38),
    }
}

fn poll(img: &Image, f: &Frame, once: bool) -> Result64 {
    if f.ptr == 0 || f.ptr > 64 {
        return Err(22);
    }
    img.range(f.fd, f.ptr * 8, R | W).ok_or(14)?;
    let timeout = if f.nr == 7 {
        f.len as i32
    } else if f.len == 0 {
        -1
    } else {
        img.range(f.len, 16, R).ok_or(14)?;
        let sec = read(img, f.len)?;
        let ns = read(img, f.len + 8)?;
        if sec > i64::MAX as u64 || ns >= 1_000_000_000 {
            return Err(22);
        }
        (sec.min(60) * 1000 + ns.div_ceil(1_000_000)) as i32
    };
    let until = if timeout < 0 {
        u64::MAX
    } else {
        now()?.saturating_add(timeout as u64 * 1_000_000)
    };
    loop {
        let mut ready = 0;
        let mut sock = None;
        for i in 0..f.ptr {
            let addr = f.fd + 8 * i;
            let item = read(img, addr)?;
            let fd = item as i32;
            let mask = (item >> 32) as u16;
            let revents = match fd {
                ..0 => 0,
                0 => 0x10,
                1 | 2 => mask & 4,
                32..=39 if img.streams[fd as usize - 32] & CONNECTED != 0 => {
                    let channel = fd as usize - 32;
                    sock = Some((channel, mask));
                    device(4, img.slot * 8 + channel, 0, u32::from(mask))? as u16
                }
                _ if img.files.has(fd as u64) => mask & 5,
                _ => 0x20,
            };
            if revents != 0 {
                ready += 1;
            }
            store(img, addr + 6, &revents.to_le_bytes())?;
        }
        if ready != 0 || timeout == 0 || once {
            return Ok(ready);
        }
        let t = now()?;
        if t >= until {
            return Ok(0);
        }
        let interval = if f.ptr == 1 { 250 } else { 10 };
        let wait = (until - t).div_ceil(1_000_000).min(interval) as u32;
        if let Some((channel, mask)) = sock {
            device(4, img.slot * 8 + channel, 0, u32::from(mask) | (wait << 16))?;
        } else {
            device(7, 0, 0, wait)?;
        }
    }
}

use kernelwiz::events::{EPOLL, FIRST, ONESHOT, Source};

pub(super) fn idle() -> Result64 {
    device(7, 0, 0, 3)
}
pub(super) fn now() -> Result64 {
    timestamp(1)
}
pub(super) fn timestamp(clock: usize) -> Result64 {
    if device(6, clock, 16, 0)? != 16 {
        return Err(5);
    }
    // SAFETY: this is the completed reply, only read while the vCPU is running.
    let stamp = unsafe { (&raw const BUFFER.data).cast::<[u8; 16]>().read() };
    Ok(
        u64::from_le_bytes(stamp[..8].try_into().unwrap()) * 1_000_000_000
            + u64::from_le_bytes(stamp[8..].try_into().unwrap()),
    )
}
pub(super) fn time_arg(img: &Image, addr: u64) -> Result64 {
    img.range(addr, 16, R).ok_or(14)?;
    let ns = read(img, addr + 8)?;
    if ns >= 1_000_000_000 {
        return Err(22);
    }
    read(img, addr)?
        .checked_mul(1_000_000_000)
        .and_then(|v| v.checked_add(ns))
        .ok_or(22)
}
fn source(img: &mut Image, f: &Frame) -> Result64 {
    let i = (f.fd - FIRST) as usize;
    let mut s = img.events.sources[i];
    if matches!(s, Source::Closed) {
        return Err(9);
    }
    let result = match f.nr {
        3 => {
            img.events.watches[8 + i] = None;
            s = Source::Closed;
            0
        }
        0 if f.len >= 8 => {
            let value = s.consume(now()?)?;
            store(img, f.ptr, &value.to_le_bytes())?;
            8
        }
        1 if f.len >= 8 => {
            s.signal(read(img, f.ptr)?)?;
            8
        }
        286 if f.ptr <= 1 => {
            let Source::Timer { deadline, period } = s else {
                return Err(22);
            };
            img.range(f.len, 32, R).ok_or(14)?;
            let interval = time_arg(img, f.len)?;
            let mut next = time_arg(img, f.len + 16)?;
            let t = now()?;
            if f.r10 != 0 {
                img.range(f.r10, 32, W).ok_or(14)?;
                for (offset, ns) in [(0, period), (16, deadline.saturating_sub(t))] {
                    store(img, f.r10 + offset, &(ns / 1_000_000_000).to_le_bytes())?;
                    store(img, f.r10 + offset + 8, &(ns % 1_000_000_000).to_le_bytes())?;
                }
            }
            if f.ptr == 0 && next != 0 {
                next = next.checked_add(t).ok_or(22)?;
            }
            s = Source::Timer {
                deadline: next,
                period: interval,
            };
            0
        }
        _ => return Err(22),
    };
    img.events.sources[i] = s;
    Ok(result)
}
fn control(img: &mut Image, f: &Frame) -> Result64 {
    if f.fd != EPOLL || !(BASE..EPOLL).contains(&f.len) {
        return Err(9);
    }
    let index = (f.len - BASE) as usize;
    if index < 8 && img.streams[index] == 0
        || index >= 8 && matches!(img.events.sources[index - 8], Source::Closed)
    {
        return Err(9);
    }
    let (mask, token) = if f.ptr == 2 {
        (0, 0)
    } else {
        img.range(f.r10, 12, R).ok_or(14)?;
        (read(img, f.r10)? as u32, read(img, f.r10 + 4)?)
    };
    img.events.control(f.ptr, index, mask, token)
}
fn wait(img: &mut Image, f: &Frame) -> Result64 {
    if !img.events.present || f.fd != EPOLL {
        return Err(9);
    }
    if f.len == 0 || f.len > 4096 || (f.nr == 281 && f.r8 != 0) {
        return Err(22);
    }
    img.range(f.ptr, f.len.min(16) * 12, W).ok_or(14)?;
    let timeout = f.r10 as i32;
    let until = if timeout < 0 {
        u64::MAX
    } else {
        now()?.saturating_add(timeout as u64 * 1_000_000)
    };
    loop {
        let mut count = 0;
        let t = now()?;
        let mut wake = until;
        let mut socket = None;
        for i in 0..16 {
            let Some(w) = img.events.watches[i] else {
                continue;
            };
            if !w.enabled {
                continue;
            }
            let events = if i < 8 {
                socket = Some((i, w.mask & 0x1f));
                device(4, img.slot * 8 + i, 0, w.mask & 0x1f)? as u32
            } else {
                let s = img.events.sources[i - 8];
                if let Source::Timer { deadline, .. } = s
                    && deadline != 0
                    && w.mask & 1 != 0
                {
                    wake = wake.min(deadline);
                }
                (u32::from(s.readable(t))
                    | if matches!(s,Source::Counter(n) if n<u64::MAX-1) {
                        4
                    } else {
                        0
                    })
                    & w.mask
            };
            if events == 0 {
                continue;
            }
            store(img, f.ptr + count * 12, &events.to_le_bytes())?;
            store(img, f.ptr + count * 12 + 4, &w.token.to_le_bytes())?;
            if w.mask & ONESHOT != 0 {
                img.events.watches[i].as_mut().unwrap().enabled = false;
            }
            count += 1;
            if count == f.len {
                break;
            }
        }
        if count != 0 || t >= until {
            return Ok(count);
        }
        let ms = (wake.saturating_sub(t)).div_ceil(1_000_000).min(10) as u32;
        if let Some((i, mask)) = socket {
            device(4, img.slot * 8 + i, 0, mask | (ms << 16))?;
        } else {
            device(7, 0, 0, ms)?;
        }
    }
}

pub(super) fn check(img: &mut Image, f: &Frame) -> Result64 {
    if matches!(f.nr, 232 | 281) {
        let mut probe = *f;
        probe.r10 = 0;
        wait(img, &probe)
    } else {
        poll(img, f, true)
    }
}

pub(super) fn service(img: &mut Image, f: &Frame) -> Option<Result64> {
    Some(match f.nr {
        291 if matches!(f.fd, 0 | 0x80000) && !img.events.present => {
            img.events.present = true;
            Ok(EPOLL)
        }
        290 if f.ptr & !0x80800 == 0 => img.events.open(Source::Counter(f.fd as u32 as u64)),
        283 if f.fd == 1 && f.ptr & !0x80800 == 0 => img.events.open(Source::Timer {
            deadline: 0,
            period: 0,
        }),
        233 => control(img, f),
        232 | 281 => wait(img, f),
        3 if f.fd == EPOLL && img.events.present => {
            img.events.present = false;
            img.events.watches.fill(None);
            Ok(0)
        }
        0 | 1 | 3 | 286 if (FIRST..EPOLL).contains(&f.fd) => source(img, f),
        41 if f.fd == 1 && f.ptr & !0x80800 == 1 && f.len == 0 => {
            let Some(i) = img.streams.iter().position(|v| *v == 0) else {
                return Some(Err(24));
            };
            img.streams[i] = OPEN
                | if f.ptr & 2048 != 0 { NONBLOCK } else { 0 }
                | if f.ptr & 0x80000 != 0 { CLOEXEC } else { 0 };
            Ok(BASE + i as u64)
        }
        41 => Err(97),
        0 | 1 | 3 | 19 | 20 | 42 | 44..=47 | 52 | 72 if (BASE..BASE + 8).contains(&f.fd) => {
            stream(img, f, (f.fd - BASE) as usize)
        }
        7 | 271 if f.ptr != 0 => poll(img, f, false),
        201 => (|| {
            let sec = timestamp(0)? / 1_000_000_000;
            if f.fd != 0 {
                store(img, f.fd, &sec.to_le_bytes())?;
            }
            Ok(sec)
        })(),
        228 if matches!(f.fd, 0 | 1 | 4..=7) => clock(img, f.fd, f.ptr, false),
        96 => clock(img, 0, f.fd, true),
        63 => {
            let mut data = [0u8; 390];
            for (i, v) in [
                b"KernelWiz".as_slice(),
                b"oswiz",
                b"0.1.0",
                b"OsWiz",
                b"x86_64",
                b"(none)",
            ]
            .iter()
            .enumerate()
            {
                data[i * 65..i * 65 + v.len()].copy_from_slice(v);
            }
            store(img, f.fd, &data)
        }
        _ => return None,
    })
}
