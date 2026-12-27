//! Private scratch pages above the slot 2 ROM. No host device mappings.
use super::board::Board;
use super::*;
const PAGE: usize = 4096;
const BASE: usize = FLASH + SIZE;
const END: usize = BASE + 6 * PAGE;
const _: () = assert!(END < if MEDIA { RAM } else { 1024 * M });

pub(super) fn apic(vm: &mut Machine) {
    // SAFETY: the aligned region above ROM belongs exclusively to this
    // stopped VM. This is a register page without interrupt delivery.
    let mem = unsafe { slice::from_raw_parts_mut((ALIAS + BASE) as *mut u8, PAGE) };
    mem.fill(0);
    dword(mem, 0x30, 0x50014);
    dword(mem, 0xf0, 0xff);
    for off in [0x320, 0x330, 0x340, 0x350, 0x360, 0x370] {
        dword(mem, off, 1 << 16);
    }
    // The unused low-GiB second directory is available as a PT because
    // the firmware slot has at most 256 MiB and its PDPT[1] is clear.
    qword(vm.ctl, 0x9fb8, (CONTROL_B + 0x8000) as u64 | 7);
    qword(vm.ctl, 0x8000, BASE as u64 | 7);
    vm.ctl[0x5c] = 1;
}

pub(super) fn absent_tpm(vm: &mut Machine) {
    // SAFETY: two fresh pages disjoint from APIC, ROM, RAM and ECAM.
    // Return open bus on the TIS probe. No TPM commands or state exist.
    let base = BASE + PAGE;
    let mem = unsafe { slice::from_raw_parts_mut((ALIAS + base) as *mut u8, 2 * PAGE) };
    mem[..PAGE].fill(0);
    mem[PAGE..].fill(0xff);
    qword(mem, 0xa00, (base + PAGE) as u64 | 5);
    qword(vm.ctl, 0x9fb0, base as u64 | 7);
    vm.ctl[0x5c] = 1;
}

pub(super) fn ecam(vm: &mut Machine, board: &Board) -> Result<(), ()> {
    // SAFETY: last three pages in BASE..END. The two device pages are
    // read-only to the guest and no page table is itself guest-visible.
    let base = BASE + 3 * PAGE;
    let mem = unsafe { slice::from_raw_parts_mut((ALIAS + base) as *mut u8, 3 * PAGE) };
    mem.fill(0);
    let (pt, devices) = mem.split_at_mut(PAGE);
    let (mch, lpc) = devices.split_at_mut(PAGE);
    board.config_pages(mch, lpc)?;
    qword(pt, 0, (base + PAGE) as u64 | 5);
    qword(pt, 0xf8 * 8, (base + PAGE * 2) as u64 | 5);
    qword(vm.ctl, 0x9800, base as u64 | 7);
    vm.ctl[0x5c] = 1;
    Ok(())
}
