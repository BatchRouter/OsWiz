//! Single-process QEMU i440FX secondary ATAPI READ(12) acceleration.
//! All command and physical descriptor bytes originate in KernelWiz.
//! The child VM only specifies a checked DVD offset and request length.
use super::*;
use crate::Serial;
use core::fmt::Write;

fn port_in(port: u16) -> u32 {
    let v: u32;
    // SAFETY: gated QEMU test with the synthetic PIIX3 IDE controller.
    unsafe {
        asm!("in eax, dx",in("dx") port,out("eax") v,options(nostack));
    }
    v
}

fn port_out(port: u16, v: u32) {
    // SAFETY: callers select the virtual IDE function or its bus-master port.
    unsafe {
        asm!("out dx, eax",in("dx") port,in("eax") v,options(nostack));
    }
}

fn cfg(reg: u32) -> u32 {
    port_out(0xcf8, 0x80000900 | reg);
    port_in(0xcfc)
}

const BASE: u16 = 0xc008;
pub(in crate::monitor) struct Master(u16);

fn command(flags: u16) -> u32 {
    let old = port_in(0xcf8);
    port_out(0xcf8, 0x80000904);
    // SAFETY: command word only on the checked virtual PIIX3 IDE function.
    unsafe {
        asm!("out dx, ax",in("dx")0xcfcu16,in("ax")flags,options(nostack));
    }
    let result = port_in(0xcfc);
    port_out(0xcf8, old);
    result
}

impl Drop for Master {
    fn drop(&mut self) {
        command(self.0);
    }
}

pub(in crate::monitor) fn detect() -> Option<Master> {
    let old = port_in(0xcf8);
    let id = cfg(0);
    let flags = cfg(4);
    let bar = cfg(0x20);
    port_out(0xcf8, old);
    if id != 0x70108086
        || flags & 1 != 1
        || bar != 0xc001
        || input(BASE) & 1 != 0
        || input(BASE + 2) & 1 != 0
    {
        return None;
    }
    let saved = Master(flags as u16);
    if command(saved.0 | 4) & 5 != 5 {
        return None;
    }
    line!("KW_NT_DMA channel=secondary mode=read-only");
    Some(saved)
}

pub(in crate::monitor) fn blocks(lba: u32, dst: &mut [u8], table: usize, work: usize) -> bool {
    use kernelwiz::prd;
    let master = BASE;
    let mut entries = [0; prd::COUNT];
    let Some(count) = prd::build(&mut entries, work, dst.len(), lba) else {
        return false;
    };
    if table > u32::MAX as usize
        || !table.is_multiple_of(4096)
        || dst.as_mut_ptr() as usize != work + (2048 << 20)
        || input(master) & 1 != 0
        || input(master + 2) & 1 != 0
        || !matches!(settled(),Some(s) if s&(DRQ|FAULT|ERR)==0)
        || input(SELECT) & 16 == 0
    {
        return false;
    }
    for (i, entry) in entries.into_iter().enumerate() {
        // SAFETY: the reserved L1 descriptor page is aligned and disjoint
        // from the buffer. Neither address comes from the child device.
        unsafe {
            ((table + (2048 << 20)) as *mut u64)
                .add(i)
                .write_volatile(entry);
        }
    }
    output(master, 8); // device to memory
    port_out(master + 4, table as u32);
    let stat = input(master + 2);
    output(master + 2, (stat & 0x60) | 6);
    output(FEATURE_ERROR, 1);
    output(COUNT_LOW, 0);
    output(COUNT_HIGH, 0xf8);
    output(COMMAND_STATUS, 0xa0);
    if !phase(1, DRQ) {
        return false;
    }
    let mut read = [0u8; 12];
    read[0] = 0xa8;
    read[2..6].copy_from_slice(&lba.to_be_bytes());
    read[6..10].copy_from_slice(&count.to_be_bytes());
    for pair in read.as_chunks::<2>().0 {
        // SAFETY: fixed read-only command on the secondary virtual DVD.
        unsafe {
            asm!("out dx, ax",in("dx") DATA,in("ax")u16::from_le_bytes(*pair),options(nostack));
        }
    }
    core::sync::atomic::compiler_fence(core::sync::atomic::Ordering::Release);
    output(master, 9);
    let mut status = 0;
    for _ in 0..50_000_000 {
        status = input(master + 2);
        if status & 6 != 0 {
            break;
        }
    }
    output(master, 8);
    core::sync::atomic::compiler_fence(core::sync::atomic::Ordering::Acquire);
    output(master + 2, (stat & 0x60) | 6);
    if status & 7 != 4 || !phase(3, 0) {
        line!(
            "KW_NT_DMA_FAIL lba={lba} status={status:#x} ata={:#x} reason={:#x}",
            input(ALT_STATUS),
            input(REASON)
        );
        return false;
    }
    true
}
