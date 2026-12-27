//! QEMU Multiboot v1, one optional external x86-64 executable.
//! Boot records are read before any modules can execute.
use core::{ptr, slice};
use kernelwiz::image::SIZE;

unsafe extern "C" {
    static memory_end: u8;
}

pub const MAP_END: usize = 96 * 1024 * 1024;
const _: () =
    assert!(MAP_END + kernelwiz::image::EXTENDED_SIZE == kernelwiz::image::PIE_BASE as usize);

fn words<const N: usize>(address: usize) -> Result<[u32; N], ()> {
    let end = address.checked_add(4 * N).ok_or(())?;
    // The low 4 MiB and the range from 6 MiB to 32 MiB are supervisor
    // identity mappings. Never walk through the user-code alias at 4 MiB.
    if address < 4096 || end > 32 * 1024 * 1024 || (address < 0x600000 && end > 0x400000) {
        return Err(());
    }
    // SAFETY: the bootloader supplies physical RAM in the two ranges above.
    // Copy the words instead of retaining a reference to bootloader state.
    Ok(unsafe { ptr::read_unaligned(address as *const [u32; N]) })
}

pub struct Module {
    pub large_ram: bool,
    pub session_ram: bool,
    pub file: &'static [u8],
    pub command: &'static [u8],
}

pub fn executable(info: usize) -> Result<Option<Module>, ()> {
    let [flags, _, upper, _, _, count, table] = words(info)?;
    if flags & 8 == 0 || count == 0 {
        return Ok(None);
    }
    if count != 1 {
        return Err(());
    }
    let [start, end, args, _] = words(table as usize)?;
    let (start, end) = (start as usize, end as usize);
    let len = end.checked_sub(start).ok_or(())?;
    // The dynamic pool occupies physical 96..160 MiB or 96..512 MiB. Smaller guests
    // retain the original 2 MiB module limit and 32 MiB boot memory.
    let available = if flags & 1 == 0 {
        0
    } else {
        (upper as usize + 1024) * 1024
    };
    let large_ram = available >= MAP_END + kernelwiz::image::PIE_SIZE;
    let extended = available >= MAP_END + kernelwiz::image::EXTENDED_SIZE;
    let limit = if extended {
        kernelwiz::bootfs::MAX_ARCHIVE
    } else if large_ram {
        kernelwiz::bootfs::STANDARD_ARCHIVE
    } else {
        SIZE
    };
    let mapped = if extended {
        MAP_END
    } else if large_ram {
        64 * 1024 * 1024
    } else {
        32 * 1024 * 1024
    };
    if start < (&raw const memory_end) as usize || end > mapped || !(4..=limit).contains(&len) {
        return Err(());
    }
    let args = args as usize;
    // QEMU stores module arguments between the kernel and its first module.
    let arg_bytes = start.checked_sub(args).ok_or(())?.min(256);
    if args < (&raw const memory_end) as usize || arg_bytes == 0 {
        return Err(());
    }
    // SAFETY: a single unmodified module above kernel code, stacks, tables
    // and BSS, fully mapped with supervisor access and no writable alias
    // available to the program. There is no allocator reusing this RAM.
    let (file, raw) = unsafe {
        (
            slice::from_raw_parts(start as *const u8, len),
            slice::from_raw_parts(args as *const u8, arg_bytes),
        )
    };
    let command = &raw[..raw.iter().position(|&b| b == 0).ok_or(())?];
    Ok(Some(Module {
        file,
        command,
        large_ram,
        session_ram: available
            >= MAP_END + kernelwiz::image::PROCESSES * kernelwiz::image::EXTENDED_SIZE,
    }))
}
