//! Unmodified OVMF reset vector and protected-mode transition.
//! Observe the first DRAM write, retry it and exercise early PC discovery.
use super::*;
#[cfg(feature = "svm-reader")]
mod blk;
mod board;
mod config;
mod io_pages;
#[cfg(feature = "svm-nt")]
mod nt;
mod platform;
#[cfg(feature = "svm-reader")]
mod reader;
#[cfg(feature = "svm-reader")]
mod video;
#[cfg(feature = "svm-reader")]
const BOARD: bool = MANAGER && cfg!(feature = "svm-board");
const WHOLE_WIM: bool = MANAGER && cfg!(feature = "svm-wim");
const READER: bool = cfg!(feature = "svm-reader");

pub(in crate::monitor) const SIZE: usize = 4 * M;
const FLASH: usize = RAM_B + B_BYTES;
pub(in crate::monitor) const FIRST_WRITE: u64 = 0x80b000;
const _: () = assert!(FLASH + SIZE < SLOT_END);

pub(in crate::monitor) fn exercise(mut vm: Machine, flash: &[u8]) -> Result<(), ()> {
    // SAFETY: this dedicated, aligned area is above both backing ranges.
    // Code stays read-only. The reader lab has a volatile variable bank.
    let rom = unsafe { slice::from_raw_parts_mut((ALIAS + FLASH) as *mut u8, SIZE) };
    rom.copy_from_slice(flash);
    vm.reset(0xfff0, false);
    vm.init_fx();
    let c = &mut vm.ctl;
    // Private slot 2 can be smaller or larger than ordinary Linux.
    // In the manager profile fill the rest of the first page directory.
    // The second GiB remains absent, leaving its page free for APIC.
    #[cfg(all(feature = "svm-manager", not(feature = "svm-media")))]
    {
        for i in LIMIT / (2 * M)..B_BYTES / (2 * M) {
            qword(c, 0x7000 + i * 8, (RAM_B + i * 2 * M) as u64 | 0x87);
        }
    }
    c[0x7000 + B_BYTES / (2 * M) * 8..0x9000].fill(0);
    qword(c, 0x6008, 0);
    // V_INTR_MASKING keeps the foreground Linux timer on the outer PIC
    // while L1 (IF=0) runs this firmware, even when DXE enables IF.
    dword(c, 0x60, 1 << 24);
    qword(c, 0x6000, 0);
    qword(c, 0x6018, (CONTROL_B + 0x9000) as u64 | 7);
    qword(c, 0x9ff0, FLASH as u64 | 0x85);
    #[cfg(feature = "svm-reader")]
    io_pages::variable_store(c);
    qword(c, 0x9ff8, (FLASH + 2 * M) as u64 | 0x85);
    c[0x400..0x500].fill(0);
    for off in [0x400, 0x410, 0x420, 0x430, 0x440, 0x450] {
        dword(c, off, if off == 0x410 { 0x009bf000 } else { 0x00930000 });
        dword(c, off + 4, 0xffff);
    }
    qword(c, 0x418, 0xffff0000);
    dword(c, 0x464, 0xffff);
    dword(c, 0x484, 0xffff);
    qword(c, 0x4d0, 0x1000);
    qword(c, 0x548, 0);
    qword(c, 0x550, 0);
    qword(c, 0x558, 0x60000010);
    qword(c, 0x5d8, 0);
    line!("KW_OVMF_RESET slot=2 cs=f000 rip=fff0 bytes={SIZE}");
    let reason = vm.switch();
    let c = &vm.ctl;
    let cs = u16::from_le_bytes(c[0x410..0x412].try_into().unwrap());
    let cr0 = get(c, 0x558);
    let cr4 = get(c, 0x548);

    if reason != 0x400
        || get(c, INFO2) != FIRST_WRITE
        || get(c, INFO1) & 2 == 0
        || cs != 0x10
        || get(c, RIP) != 0xffffff1f
        || cr0 & 1 == 0
        || cr4 != 0x640
    {
        vm.detail();
        return Err(());
    }
    line!("KW_OVMF_PROTECTED first_write={FIRST_WRITE:#x}");
    qword(vm.ctl, 0x6000, (CONTROL_B + 0x7000) as u64 | 7);
    vm.ctl[0x5c] = 1;
    if vm.switch() != 0x7b
        || get(vm.ctl, 0x558) & 0x80000001 != 0x80000001
        || get(vm.ctl, 0x550) != 0x800000
        || get(vm.ctl, 0x4d0) & 0x400 == 0
        || get(vm.ctl, INFO1) >> 16 != 0xcf8
    {
        vm.detail();
        return Err(());
    }
    line!("KW_OVMF_LONG cr3=0x800000");
    if !READER && platform::enumerate(&mut vm).is_err() {
        vm.detail();
        return Err(());
    }
    let disc = optical::enabled();
    if READER && !disc {
        return Err(());
    }
    if disc {
        const WORK: usize = FLASH + 5 * M;
        const _: () = assert!(WORK + 4 * M <= SLOT_END);
        // SAFETY: L1 owns this reserved region above the ROM and MMIO
        // scratch pages. Neither guest has a mapping of this memory.
        let buf = unsafe { slice::from_raw_parts_mut((ALIAS + WORK) as *mut u8, 4 * M) };
        let read = |lba, dst: &mut [u8; 2048]| {
            let ok = optical::sector(lba, dst);
            if !ok {
                line!("KW_OPTICAL_IO_ERROR lba={lba}");
            }
            ok
        };
        let Some(loader) = kernelwiz::eltorito::inspect(read, buf) else {
            line!("KW_OPTICAL_REJECT");
            return Err(());
        };
        line!(
            "KW_OPTICAL_OK catalog={} lba={} bytes={} crc32={:08x}",
            loader.catalog,
            loader.lba,
            loader.bytes,
            loader.crc32
        );
    }
    if READER && platform::enumerate(&mut vm).is_err() {
        vm.detail();
        return Err(());
    }
    Ok(())
}
