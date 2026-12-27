//! Private scratch pages above the slot 2 ROM. No host device mappings.
use super::board::Board;
use super::*;
const PAGE: usize = 4096;
const BASE: usize = FLASH + SIZE;
const END: usize = BASE + 17 * PAGE;
const _: () = assert!(END <= FLASH + 5 * M && END < if MEDIA { RAM } else { 1024 * M });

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
    // SAFETY: three dedicated pages in BASE..END. Only the two private device shadows
    // can become writable. The page table is never guest-visible.
    let base = BASE + 3 * PAGE;
    let mem = unsafe { slice::from_raw_parts_mut((ALIAS + base) as *mut u8, 3 * PAGE) };
    mem.fill(0);
    let (pt, devices) = mem.split_at_mut(PAGE);
    let (mch, lpc) = devices.split_at_mut(PAGE);
    board.config_pages(mch, lpc)?;
    #[cfg(feature = "svm-reader")]
    {
        // Fill holes with an absent-device page. Only the two private
        // chipset shadows accept native writes, never their page table.
        // SAFETY: pages 8..11 do not overlap pages 3..6 above.
        let dev = unsafe { slice::from_raw_parts_mut((ALIAS + EMPTY) as *mut u8, 3 * PAGE) };
        dev[..PAGE].fill(0xff);
        for i in 0..512 {
            qword(pt, i * 8, EMPTY as u64 | 5);
        }
        dword(mch, 8, 0x06000000);
        dword(lpc, 8, 0x06010002);
        lpc[14] = 0x80;
        for i in 1..=2 {
            let cfg = &mut dev[i * PAGE..(i + 1) * PAGE];
            cfg.fill(0);
            dword(cfg, 0, 0x10011af4); // legacy virtio-blk
            dword(cfg, 8, 0x01000000);
            dword(cfg, 0x10, 1);
            dword(cfg, 0x2c, 0x00021af4);
            qword(pt, i * 8 * 8, (EMPTY + i * PAGE) as u64 | 5);
        }
    }
    let perms = if READER { 7 } else { 5 };
    qword(pt, 0, (base + PAGE) as u64 | perms);
    qword(pt, 0xf8 * 8, (base + PAGE * 2) as u64 | perms);
    qword(vm.ctl, 0x9800, base as u64 | 7);
    vm.ctl[0x5c] = 1;
    Ok(())
}

#[cfg(feature = "svm-reader")]
const EMPTY: usize = BASE + 8 * PAGE;

/// Split the first ROM leaf. Allow writes only to the 528 KiB disposable
/// variable bank. This variant uses plain OVMF without SMM or persistent state.
#[cfg(feature = "svm-reader")]
pub(super) fn variable_store(c: &mut [u8]) {
    let pt = END - PAGE;
    // SAFETY: last reserved page, never mapped into either guest.
    let mem = unsafe { slice::from_raw_parts_mut((ALIAS + pt) as *mut u8, PAGE) };
    for i in 0..512 {
        qword(
            mem,
            i * 8,
            (FLASH + i * PAGE) as u64 | if i < 132 { 7 } else { 5 },
        );
    }
    qword(c, 0x9ff0, pt as u64 | 7);
}

/// Resolve a 64-byte I/O BAR from the stopped guest's two PCI shadows.
/// Refuse collisions, inactive decodes and DMA without bus mastering.
#[cfg(feature = "svm-reader")]
pub(super) fn drive(port: u64, dma: bool) -> Result<usize, ()> {
    let mut matched = None;
    for i in 0..2 {
        // SAFETY: initialized shadows in pages 9 and 10. vCPU is stopped.
        let cfg =
            unsafe { slice::from_raw_parts((ALIAS + EMPTY + (i + 1) * PAGE) as *const u8, PAGE) };
        let bar = u32::from_le_bytes(cfg[16..20].try_into().unwrap());
        if cfg[4] & 1 != 0 && (bar & !1) as u64 == port & !63 {
            if (dma && cfg[4] & 4 == 0) || matched.is_some() {
                return Err(());
            }
            matched = Some(i);
        }
    }
    matched.ok_or(())
}

/// Pinned firmware uses MOV [rsi],{bl,bx,ebx,eax} on identity mappings.
/// No direct host PCI access and no general-purpose instruction decoder.
#[cfg(feature = "svm-reader")]
pub(super) fn write(vm: &mut Machine) -> Result<(), ()> {
    let dst = get(vm.ctl, INFO2) as usize;
    let rip = get(vm.ctl, RIP) as usize;
    let slot = (dst >> 15) & 31;
    if !(1..=2).contains(&slot)
        || (dst & 0x7fff) >= 256
        || dst != vm.regs[13] as usize
        || rip >= B_BYTES - 4
    {
        return Err(());
    }
    // SAFETY: four bytes inside the stopped firmware RAM, checked above.
    let ins = unsafe { slice::from_raw_parts((ALIAS + RAM_B + rip) as *const u8, 4) };
    let (width, n) = match ins {
        [0x66, 0x89, 0x1e, ..] => (2, 3),
        [0x89, 0x1e | 0x06, ..] => (4, 2),
        [0x88, 0x1e, ..] => (1, 2),
        _ => return Err(()),
    };
    let off = dst & 0xff;
    let val = (if ins[1] == 6 {
        get(vm.ctl, RAX)
    } else {
        vm.regs[0]
    }) as u32
        & (u32::MAX >> (32 - width * 8));
    let base = EMPTY + slot * PAGE;
    // SAFETY: slot 1 or 2 only. No other shadow borrow spans this call.
    let cfg = unsafe { slice::from_raw_parts_mut((ALIAS + base) as *mut u8, PAGE) };
    match (off, width) {
        (0x10, 4) => dword(cfg, 0x10, (val & 0xffffffc0) | 1),
        (0x14..=0x24 | 0x30, 4) => (),
        (0x04, 2) => put(cfg, 4, (val as u16 & 0x407).to_le_bytes()),
        (0x06, 2) => (),
        (0x0c | 0x0d | 0x3c, 1) => cfg[off] = val as u8,
        _ => return Err(()),
    }
    qword(vm.ctl, RIP, rip as u64 + n);
    Ok(())
}
