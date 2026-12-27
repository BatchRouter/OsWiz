//! File services for the PE test executable. No Windows host handles or paths.
use super::{Frame, Image, R, W, backing};
use kernelwiz::paths::DosPath;

fn name(img: &Image, addr: u64) -> Option<DosPath> {
    let mut bytes = [0u8; 260];
    for i in 0..bytes.len() {
        let range = img.range(addr.checked_add(2 * i as u64)?, 2, R)?;
        // SAFETY: the suspended task has both bytes mapped and readable.
        let unit = unsafe { backing(img).add(range.start).cast::<u16>().read_unaligned() };
        if unit == 0 {
            return DosPath::parse(&bytes[..i]);
        }
        bytes[i] = u8::try_from(unit).ok()?;
    }
    None
}

pub fn call(img: &mut Image, f: &Frame) -> Option<u64> {
    match f.nr {
        0x7000 => {
            // GetFullPathNameW, no file-part pointer
            if f.r10 != 0 {
                return None;
            }
            let path = name(img, f.fd)?;
            let n = path.full().count() as u64;
            if u64::from(f.ptr as u32) <= n {
                return Some(n + 1);
            }
            let dest = img.range(f.len, 2 * (n + 1), W)?;
            for (i, c) in path.full().chain([0]).enumerate() {
                // SAFETY: checked the entire destination, including the terminator.
                unsafe {
                    backing(img)
                        .add(dest.start + 2 * i)
                        .cast::<u16>()
                        .write_unaligned(c);
                }
            }
            Some(n)
        }
        0x7001 => {
            // CreateFileW, GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING
            if f.ptr as u32 != 0x80000000
                || f.len as u32 != 1
                || f.r10 != 0
                || f.r8 as u32 != 3
                || f.r9 as u32 != 0x80
            {
                return None;
            }
            let file = img.files.windows(&name(img, f.fd)?)?;
            img.files.open(file, 0).ok()
        }
        0x7002 => {
            // ReadFile, synchronous
            if f.r8 != 0 {
                return None;
            }
            let count = img.range(f.r10, 4, W)?;
            let h = *img.files.get(f.fd).ok()?;
            let src = h.file.data.get(h.offset as usize..)?;
            let n = src.len().min(f.len as u32 as usize);
            let dst = backing(img);
            if n > 0 {
                let range = img.range(f.ptr, n as u64, W)?;
                // SAFETY: immutable boot archive and checked task pages are disjoint.
                unsafe {
                    core::ptr::copy_nonoverlapping(src.as_ptr(), dst.add(range.start), n);
                }
            }
            // SAFETY: count spans four writable bytes in suspended task memory.
            unsafe {
                dst.add(count.start).cast::<u32>().write_unaligned(n as u32);
            }
            img.files.get(f.fd).ok()?.offset += n as u64;
            Some(1)
        }
        0x7003 => img.files.close(f.fd).ok().map(|_| 1),
        _ => None,
    }
}
