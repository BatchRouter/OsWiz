//! Single-CPU process table for the diskless session profile. The running
//! image lives in execute's frame. All other live images have distinct
//! supervisor backing, user page tables and a saved descriptor table.
use super::super::{read, set_arena};
use super::{CLEAR_TID, Frame, Image, Ordering, Queue, R, Result64, State, W, backing, store};
use crate::{
    Serial,
    process::{entropy, prepare_tables, select_slot},
};
use core::fmt::Write;
use kernelwiz::{PAGE, image::PROCESSES};

mod ipc;
use ipc::Channels;

pub(super) struct Job {
    pid: u64,
    parent: u64,
    death_signal: u64,
    status: Option<u64>,
    pub(super) saved: Option<Image>,
}
impl Job {
    const fn new(pid: u64, parent: u64) -> Self {
        Self {
            pid,
            parent,
            death_signal: 0,
            status: None,
            saved: None,
        }
    }
}
pub(super) struct Table {
    pub(super) jobs: [Job; PROCESSES],
    pub(super) channels: Channels,
}
pub(super) static mut TABLE: Table = Table {
    jobs: [const { Job::new(0, 0) }; PROCESSES],
    channels: Channels::new(),
};

fn string(img: &Image, address: u64, dst: &mut [u8]) -> Result<usize, i64> {
    for (i, b) in dst.iter_mut().enumerate() {
        let offset = img
            .range(address.checked_add(i as u64).ok_or(14)?, 1, R)
            .ok_or(14)?
            .start;
        // SAFETY: sole vCPU. A byte is read only after validating its page.
        *b = unsafe { backing(img).add(offset).read() };
        if *b == 0 {
            return Ok(i);
        }
    }
    Err(36)
}

fn vector(img: &Image, ptr: u64, dst: &mut [u8], limit: usize) -> Result<usize, i64> {
    let mut used = 0;
    if ptr == 0 {
        return Ok(0);
    }
    for index in 0..=limit {
        let p = read(img, ptr.checked_add(index as u64 * 8).ok_or(14)?)?;
        if p == 0 {
            return Ok(used);
        }
        if index == limit {
            return Err(7);
        }
        used += string(img, p, &mut dst[used..])? + 1;
    }
    Err(7)
}

fn executable(img: &Image) -> Result<([u8; 128], usize), i64> {
    let name = img.files.first().ok_or(2)?.name;
    let base = b"/opt/wiz/bin/";
    let mut full = [0; 128];
    full[..base.len()].copy_from_slice(base);
    let len = base.len() + name.len();
    full[base.len()..len].copy_from_slice(name);
    Ok((full, len))
}

pub(super) fn readlink(img: &Image, f: &Frame) -> Result64 {
    let mut path = [0; 128];
    let len = string(img, f.fd, &mut path)?;
    if &path[..len] != b"/proc/self/exe" {
        return Err(2);
    }
    if f.len == 0 {
        return Err(22);
    }
    let (path, len) = executable(img)?;
    let len = len.min(f.len as usize);
    store(img, f.ptr, &path[..len])?;
    Ok(len as u64)
}

impl Table {
    pub(super) fn init(&mut self, pid: u64) {
        for j in &mut self.jobs {
            *j = Job::new(0, 0)
        }
        self.jobs[0].pid = pid;
        self.channels.reset();
    }
    pub(super) fn pid(&self, slot: usize) -> u64 {
        self.jobs[slot].pid
    }
    pub(super) fn parent(&self, slot: usize) -> u64 {
        self.jobs[slot].parent
    }
    pub(super) fn death(&mut self, slot: usize, signal: u64) -> Result64 {
        if !matches!(signal, 0 | 9 | 15) {
            return Err(22);
        }
        self.jobs[slot].death_signal = signal;
        Ok(0)
    }
    pub(super) fn activate(&mut self, img: &mut Image, slot: usize) {
        if slot == img.slot {
            return;
        }
        let old = img.slot;
        let next = self.jobs[slot].saved.take().expect("runnable process");
        if self.jobs[old].status.is_none() && self.jobs[old].pid != 0 {
            self.jobs[old].saved = Some(core::mem::replace(img, next));
        } else {
            *img = next;
        }
        select_slot(slot);
    }
    pub(super) fn check_wait(&mut self, img: &Image, slot: usize, f: &Frame) -> Result64 {
        if f.len & !1 != 0 || f.r10 != 0 {
            return Err(22);
        }
        let parent = self.pid(slot);
        let mut found = false;
        for j in 0..PROCESSES {
            let job = &self.jobs[j];
            if job.pid == 0 || job.parent != parent || !(f.fd as i32 == -1 || job.pid == f.fd) {
                continue;
            }
            found = true;
            if let Some(status) = job.status {
                if f.ptr != 0 {
                    let target = if img.slot == slot {
                        img
                    } else {
                        self.jobs[slot].saved.as_ref().ok_or(5)?
                    };
                    store(target, f.ptr, &(status as u32).to_le_bytes())?;
                }
                let pid = job.pid;
                self.jobs[j] = Job::new(0, 0);
                return Ok(pid);
            }
        }
        if !found {
            Err(10)
        } else if f.len == 1 {
            Ok(0)
        } else {
            Err(11)
        }
    }
}

impl Queue {
    pub(super) fn fork(&mut self, table: &mut Table, img: &Image, f: &Frame) -> Result64 {
        // glibc fork on x86-64. The new child initially has only the caller.
        if f.nr == 56 && (f.fd != 0x1200011 || f.ptr != 0) {
            return Err(22);
        }
        if f.nr == 56 {
            img.range(f.r10, 4, W).ok_or(14)?;
        }
        let slot = table.jobs.iter().position(|j| j.pid == 0).ok_or(11)?;
        let index = self
            .threads
            .iter()
            .position(|t| matches!(t.state, State::Free))
            .ok_or(11)?;
        let pid = self.next;
        if pid > i32::MAX as u64 {
            return Err(11);
        }
        let mut child = img.clone();
        child.slot = slot;
        // The private display connections cannot cross a process boundary.
        // Only a freshly opened socket in a child can use that slot's channels.
        child.streams.fill(0);
        child.events = Default::default();
        let dst = backing(&child);
        let src = backing(img);
        for (page, &prot) in img.pages.iter().enumerate() {
            if prot != 0 {
                // SAFETY: slot was free. The two fixed-size process pools are
                // disjoint and the session loader validated both RAM ranges.
                unsafe {
                    core::ptr::copy_nonoverlapping(src.add(page * PAGE), dst.add(page * PAGE), PAGE)
                }
            }
        }
        if f.nr == 56 {
            store(&child, f.r10, &(pid as u32).to_le_bytes())?;
        }
        prepare_tables(&child);
        let parent = table.pid(img.slot);
        table.jobs[slot] = Job::new(pid, parent);
        table.jobs[slot].saved = Some(child);
        table.channels.inherit(img.slot, slot);
        let t = &mut self.threads[index];
        t.save(f);
        t.tid = pid;
        t.slot = slot;
        t.frame.nr = 0;
        t.clear = if f.nr == 56 { f.r10 } else { 0 };
        t.state = State::Ready;
        self.next += 1;
        let _ = writeln!(Serial, "FORK parent={parent} pid={pid} slot={slot}");
        Ok(pid)
    }

    pub(super) fn exec(&mut self, table: &mut Table, img: &mut Image, f: &mut Frame) -> Result64 {
        // Only the verified boot executable may be re-executed. Resolve all
        // user pointers before replacing the process's existing mappings.
        let mut name = [0; 128];
        let n = string(img, f.fd, &mut name)?;
        let (expected, len) = executable(img)?;
        if name[..n] != expected[..len] {
            return Err(2);
        }
        let slot = img.slot;
        if slot == 0
            || self
                .threads
                .iter()
                .filter(|t| t.slot == slot && !matches!(t.state, State::Free))
                .count()
                != 1
        {
            return Err(16);
        }
        let mut args = [0; 1024];
        let mut env = [0; 4096];
        let a = vector(img, f.ptr, &mut args, 16)?;
        let e = vector(img, f.len, &mut env, 60)?;
        if a == 0 || args[0] == 0 {
            return Err(22);
        }
        let file = img.files.first().ok_or(2)?.data;
        let ld = img.files.lookup(b"ld-linux-x86-64.so.2").ok_or(2)?.data;
        let mut random = [0; 16];
        if !entropy(&mut random) {
            return Err(5);
        }
        // SAFETY: this is the current process's exclusive supervisor alias.
        // The same ELF and interpreter already passed validation at boot.
        let ram = unsafe { core::slice::from_raw_parts_mut(backing(img), img.capacity()) };
        let mut next = Image::load_pie(file, ld, ram).expect("validated session program");
        next.display = true;
        next.session = true;
        next.slot = slot;
        next.files = img.files.clone();
        next.files.close_exec();
        let end = ram.len();
        ram[end - 16..].copy_from_slice(&random);
        next.initial_stack(file, ram, &[], Some((&args[..a], &env[..e])))
            .expect("bounded session stack");
        table.channels.close_exec(slot);
        *img = next;
        set_arena(img);
        prepare_tables(img);
        select_slot(slot);
        CLEAR_TID.store(0, Ordering::Relaxed);
        // SAFETY: no other thread of this process exists. The new ELF
        // interpreter will establish its own thread pointer.
        unsafe {
            core::arch::asm!("wrmsr",in("ecx")0xc0000100u32,in("eax")0u32,in("edx")0u32,options(nostack));
        }
        *f = Frame {
            rip: img.entry,
            rsp: img.base + img.stack_pointer() as u64,
            flags: 0x202,
            ..Default::default()
        };
        let _ = writeln!(
            Serial,
            "EXEC pid={} slot={slot} argc={} ring=3",
            table.pid(slot),
            args[..a].iter().filter(|b| **b == 0).count()
        );
        Ok(0)
    }

    pub(super) fn finish_job(&mut self, table: &mut Table, slot: usize, status: u64) {
        let pid = table.pid(slot);
        for t in &mut self.threads {
            if t.slot == slot {
                t.state = State::Free;
            }
        }
        table.channels.close_all(slot);
        table.jobs[slot].status = Some(status);
        table.jobs[slot].saved = None;
        let _ = writeln!(Serial, "EXIT pid={pid} wait_status={status}");
        for child in 1..PROCESSES {
            if table.parent(child) == pid {
                let signal = table.jobs[child].death_signal;
                if signal != 0 && table.jobs[child].status.is_none() {
                    self.finish_job(table, child, signal);
                }
                if table.jobs[child].status.is_some() {
                    table.jobs[child] = Job::new(0, 0);
                } else {
                    table.jobs[child].parent = table.pid(0);
                }
            }
        }
    }
}
