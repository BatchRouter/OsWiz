//! QEMU Multiboot v1, one optional external x86-64 executable.
//! Boot records are read before any modules can execute.
use core::{ptr, slice};
use kernelwiz::image::SIZE;

unsafe extern "C" {
    static memory_end: u8;
}

const MAP_END: usize = 32 * 1024 * 1024;

fn words<const N: usize>(address: usize) -> Result<[u32; N], ()> {
    let end = address.checked_add(4 * N).ok_or(())?;
    // The low 4 MiB and the range from 6 MiB to 32 MiB are supervisor
    // identity mappings. Never walk through the user-code alias at 4 MiB.
    if address < 4096 || end > MAP_END || (address < 0x600000 && end > 0x400000) {
        return Err(());
    }
    // SAFETY: the bootloader supplies physical RAM in the two ranges above.
    // Copy the words instead of retaining a reference to bootloader state.
    Ok(unsafe { ptr::read_unaligned(address as *const [u32; N]) })
}

pub fn executable(info: usize) -> Result<Option<&'static [u8]>, ()> {
    let [flags, _, _, _, _, count, table] = words(info)?;
    if flags & 8 == 0 || count == 0 {
        return Ok(None);
    }
    if count != 1 {
        return Err(());
    }
    let [start, end, _, _] = words(table as usize)?;
    let (start, end) = (start as usize, end as usize);
    let len = end.checked_sub(start).ok_or(())?;
    if start < (&raw const memory_end) as usize || end > MAP_END || !(4..=SIZE).contains(&len) {
        return Err(());
    }
    // SAFETY: a single unmodified module above kernel code, stacks, tables
    // and BSS, fully mapped with supervisor access and no writable alias
    // available to the program. There is no allocator reusing this RAM.
    Ok(Some(unsafe {
        slice::from_raw_parts(start as *const u8, len)
    }))
}
