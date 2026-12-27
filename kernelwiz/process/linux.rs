//! Additional Linux x86-64 calls for one synchronous, unprivileged static process.
use super::{BUFFER, CAP, Frame, Image, Ordering, PID, R, USED, W, child_ram};
use core::{arch::asm, ptr, sync::atomic::AtomicU64};

type Result64 = Result<u64, i64>;
mod files;
static MASK: AtomicU64 = AtomicU64::new(0);
static CLEAR_TID: AtomicU64 = AtomicU64::new(0);
static PIPE_ACTION: [AtomicU64; 4] = [const { AtomicU64::new(0) }; 4];

use kernelwiz::{BASE, PAGE, image::LINUX_LIMIT};
static ARENA: AtomicU64 = AtomicU64::new(0);

pub fn reset(img: &Image) {
    // Keep an unmapped guard after the ELF image. Only the unused pages
    // above it and below the stack guard are candidates for anonymous maps.
    let first = img.pages[..LINUX_LIMIT / PAGE]
        .iter()
        .rposition(|p| *p != 0)
        .map_or(0, |p| p + 2);
    ARENA.store(first as u64, Ordering::Relaxed);
    MASK.store(0, Ordering::Relaxed);
    CLEAR_TID.store(0, Ordering::Relaxed);
    for word in &PIPE_ACTION {
        word.store(0, Ordering::Relaxed);
    }
}

fn read(img: &Image, address: u64) -> Result64 {
    let range = img.range(address, 8, R).ok_or(14)?;
    // SAFETY: the sole task is suspended. The validated bytes need not be aligned.
    Ok(unsafe {
        (&raw const child_ram)
            .cast::<u8>()
            .add(range.start)
            .cast::<u64>()
            .read_unaligned()
    })
}

fn store(img: &Image, address: u64, data: &[u8]) -> Result64 {
    let range = img.range(address, data.len() as u64, W).ok_or(14)?;
    // SAFETY: the writable range belongs to this task and data is kernel local.
    unsafe {
        ptr::copy_nonoverlapping(
            data.as_ptr(),
            (&raw mut child_ram).cast::<u8>().add(range.start),
            data.len(),
        );
    }
    Ok(0)
}

pub fn clear_tid(img: &Image) {
    let address = CLEAR_TID.swap(0, Ordering::Relaxed);
    if address != 0 {
        let _ = store(img, address, &0u32.to_le_bytes());
    }
}

fn writev(img: &Image, f: &Frame) -> Result64 {
    if !matches!(f.fd, 1 | 2) {
        return Err(9);
    }
    if f.len > 1024 {
        return Err(22);
    }
    if f.len == 0 {
        return Ok(0);
    }
    img.range(f.ptr, f.len * 16, R).ok_or(14)?;
    let start = USED.load(Ordering::Relaxed);
    let mut end = start;
    for i in 0..f.len {
        let entry = f.ptr + 16 * i;
        let base = read(img, entry)?;
        let len = read(img, entry + 8)?;
        if len == 0 {
            continue;
        }
        let range = img.range(base, len, R).ok_or(14)?;
        let count = range.len().min(CAP - end);
        if count == 0 {
            return Err(28);
        }
        // SAFETY: all iovec bytes were validated. The kernel buffer cannot
        // overlap user memory. Commit USED only after all copies succeed.
        unsafe {
            ptr::copy_nonoverlapping(
                (&raw const child_ram).cast::<u8>().add(range.start),
                (&raw mut BUFFER).cast::<u8>().add(end),
                count,
            );
        }
        end += count;
        if end == CAP {
            break;
        }
    }
    USED.store(end, Ordering::Relaxed);
    Ok((end - start) as u64)
}

// The initial descriptors are an exhausted input pipe and two captured
// output streams. Only nonblocking polling is supported without a scheduler.
fn poll(img: &Image, f: &Frame) -> Result64 {
    if f.ptr > 64 {
        return Err(22);
    }
    if f.ptr != 0 {
        img.range(f.fd, f.ptr * 8, R | W).ok_or(14)?;
    }
    let mut count = 0;
    for i in 0..f.ptr {
        let p = f.fd + i * 8;
        let item = read(img, p)?;
        let events = (item >> 32) as u16;
        let result = match item as i32 {
            ..0 => 0,
            0 => 0x10,
            1 | 2 => events & 4,
            fd if img.files.has(fd as u64) => events & 5,
            _ => 0x20,
        };
        store(img, p + 6, &result.to_le_bytes())?;
        count += u64::from(result != 0);
    }
    if count == 0 && f.len as i32 != 0 {
        return Err(38);
    }
    Ok(count)
}

fn signal_action(img: &Image, f: &Frame) -> Result64 {
    if f.r10 != 8 || !matches!(f.fd, 1..=64) {
        return Err(22);
    }
    let mut new = [0; 4];
    if f.ptr != 0 {
        if matches!(f.fd, 9 | 19) {
            return Err(22);
        }
        img.range(f.ptr, 32, R).ok_or(14)?;
        for (i, word) in new.iter_mut().enumerate() {
            *word = read(img, f.ptr + 8 * i as u64)?;
        }
        // Only SIG_DFL and SIG_IGN on SIGPIPE. Faults still terminate the task.
        if f.fd != 13 || new[0] > 1 {
            return Err(38);
        }
    }
    if f.len != 0 {
        let mut old = [0u8; 32];
        if f.fd == 13 {
            for (slot, word) in old.as_chunks_mut::<8>().0.iter_mut().zip(&PIPE_ACTION) {
                slot.copy_from_slice(&word.load(Ordering::Relaxed).to_le_bytes());
            }
        }
        store(img, f.len, &old)?;
    }
    if f.ptr != 0 {
        for (word, value) in PIPE_ACTION.iter().zip(new) {
            word.store(value, Ordering::Relaxed);
        }
    }
    Ok(0)
}

fn signal_mask(img: &Image, f: &Frame) -> Result64 {
    if f.r10 != 8 {
        return Err(22);
    }
    let old = MASK.load(Ordering::Relaxed);
    let new = if f.ptr == 0 {
        old
    } else {
        let requested = read(img, f.ptr)?;
        match f.fd {
            0 => old | requested,
            1 => old & !requested,
            2 => requested,
            _ => return Err(22),
        }
    };
    if f.len != 0 {
        store(img, f.len, &old.to_le_bytes())?;
    }
    // SIGKILL and SIGSTOP cannot be blocked. No external signal delivery yet.
    MASK.store(new & !((1 << 8) | (1 << 18)), Ordering::Relaxed);
    Ok(0)
}

fn memory(img: &mut Image, f: &Frame) -> Result64 {
    let first = ARENA.load(Ordering::Relaxed) as usize;
    let limit = LINUX_LIMIT / PAGE;
    if first == 0 || first >= limit {
        return Err(12);
    }
    // This subset has a fixed program break. libc may use mmap instead.
    if f.nr == 12 {
        return Ok(BASE + ((first - 1) * PAGE) as u64);
    }
    let n = f.ptr.div_ceil(PAGE as u64) as usize;
    if n == 0 {
        return Err(22);
    }
    if n > limit - first {
        return Err(12);
    }
    const RESERVED: u8 = 8; // PROT_NONE occupies the range but lacks a present PTE.
    let mapping = f.nr == 9;
    let permissions = match (f.nr, f.len) {
        (11, _) => 0,
        (_, 0) => RESERVED,
        (_, 1) => R,
        (_, 3) => R | W,
        _ => return Err(22),
    };
    let begin = if mapping {
        // Only anonymous private read/write allocations. No fixed maps,
        // executable permission, file descriptors, shared pages or offsets.
        // MAP_STACK is a Linux hint. The allocation remains private and NX.
        if f.fd != 0 || !matches!(f.r10, 0x22 | 0x20022) || f.r9 != 0 {
            return Err(22);
        }
        let free = img.pages[first..limit]
            .windows(n)
            .position(|run| run.iter().all(|&p| p == 0))
            .ok_or(12)?;
        first + free
    } else {
        let offset = f.fd.checked_sub(BASE).ok_or(22)? as usize;
        let begin = offset / PAGE;
        if !offset.is_multiple_of(PAGE) || begin < first || begin > limit - n {
            return Err(22);
        }
        if f.nr == 10 && img.pages[begin..begin + n].contains(&0) {
            return Err(12);
        }
        begin
    };
    for (i, page) in img.pages.iter_mut().enumerate().skip(begin).take(n) {
        let offset = i * PAGE;
        let va = BASE + offset as u64;
        // SAFETY: single CPU with the child suspended. Only private arena
        // pages are eligible. Invalidate each old translation before return.
        unsafe {
            let frame = (&raw mut child_ram).cast::<u8>().add(offset);
            if mapping {
                frame.write_bytes(0, PAGE);
            }
            let pte = if permissions & R != 0 {
                frame as u64 | (1 << 63) | 5 | u64::from(permissions & W)
            } else {
                0
            };
            (&raw mut super::child_pt)
                .cast::<u64>()
                .add(i)
                .write_volatile(pte);
            asm!("invlpg [{}]",in(reg) va,options(nostack,preserves_flags));
        }
        *page = permissions;
    }
    Ok(if mapping {
        BASE + (begin * PAGE) as u64
    } else {
        0
    })
}

pub fn extra(img: &mut Image, f: &Frame) -> Option<Result64> {
    Some(match f.nr {
        0 | 2..=6 | 8 | 17 | 72 | 257 | 262 => files::service(img, f),
        7 => poll(img, f),
        13 => signal_action(img, f),
        9..=12 => memory(img, f),
        14 => signal_mask(img, f),
        16 if matches!(f.fd, 1 | 2) => Err(25), // the output capture is a pipe
        20 => writev(img, f),
        102 | 104 | 107 | 108 => Ok(1000),
        105 | 106 if f.fd == 1000 => Ok(0),
        105 | 106 => Err(1),
        158 if f.fd == 0x1002 && img.range(f.ptr, 1, R).is_some() => {
            // SAFETY: only ARCH_SET_FS, pointing inside the mapped child.
            // enter_child restores the previous FS base on every return path.
            unsafe {
                asm!("wrmsr",in("ecx") 0xc0000100u32,in("eax") f.ptr as u32,in("edx") 0u32,options(nostack));
            }
            Ok(0)
        }
        158 => Err(22),
        218 if f.fd == 0 || img.range(f.fd, 4, W).is_some() => {
            CLEAR_TID.store(f.fd, Ordering::Relaxed);
            Ok(PID.load(Ordering::Relaxed))
        }
        218 => Err(14),
        _ => return None,
    })
}
