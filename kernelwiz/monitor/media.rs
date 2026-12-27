//! Larger Multiboot payloads for the trusted, disposable ISO profile.
use super::*;
use core::ptr;

unsafe extern "C" {
    static memory_end: u8;
}

const DEST: usize = 32 * M;
const MAX: usize = 320 * M;
const ALIAS: usize = 2048 * M;

fn record<const N: usize>(p: usize) -> Option<[u32; N]> {
    // GRUB can put records below 1 MiB or next to its module. Avoid the
    // VGA hole and never interpret KernelWiz text or BSS as boot records.
    let end = p.checked_add(4 * N)?;
    if p < 4096
        || end > RAM + LIMIT
        || (p < M && end > 0x9f000)
        || (p < (&raw const memory_end) as usize && end > 8 * M)
    {
        return None;
    }
    // SAFETY: QEMU lab firmware and bootloader supply this RAM. The supervisor
    // alias bypasses the 4 MiB ring-3 window in the low mapping.
    Some(unsafe { ptr::read_unaligned((ALIAS + p) as *const [u32; N]) })
}

pub(super) fn payload(info: usize) -> Option<&'static [u8]> {
    let [flags, _, upper, _, _, count, table] = record(info)?;
    if flags & 9 != 9 || count != 1 || (upper as usize + 1024) * 1024 < RAM + LIMIT {
        return None;
    }
    let [start, end, _, _] = record(table as usize)?;
    let (a, b) = (start as usize, end as usize);
    let len = b.checked_sub(a)?;
    if !(8..=MAX).contains(&len)
        || a < M
        || b > RAM + LIMIT
        || (a < (&raw const memory_end) as usize && b > 8 * M)
    {
        return None;
    }
    line!("KW_MEDIA bytes={len} start={a:#x}");
    // SAFETY: MB records have been consumed. The module may overlap the
    // destination. Both pointers use the same linear alias for memmove.
    // 32..352 MiB is reserved, outside the kernel, control pages and L2.
    let dest = (ALIAS + DEST) as *mut u8;
    unsafe {
        ptr::copy((ALIAS + a) as *const u8, dest, len);
        Some(slice::from_raw_parts(dest, len))
    }
}
