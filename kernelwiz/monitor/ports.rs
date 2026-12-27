//! Monitor-owned device access for the isolated, single-vCPU TCG test.
use core::arch::asm;

pub(super) fn port_in(port: u16) -> u32 {
    let v: u32;
    // SAFETY: gated QEMU test with synthetic southbridge I/O.
    unsafe {
        asm!("in eax, dx",in("dx") port,out("eax") v,options(nostack));
    }
    v
}

pub(super) fn port_out(port: u16, v: u32) {
    // SAFETY: the monitor chooses all PCI and bus-master ports.
    unsafe {
        asm!("out dx, eax",in("dx") port,in("eax") v,options(nostack));
    }
}

pub(super) fn pm_base() -> Option<u16> {
    let old = port_in(0xcf8);
    let read = |reg| {
        port_out(0xcf8, 0x80000b00 | reg);
        port_in(0xcfc)
    };
    let id = read(0u32);
    let base = read(0x40);
    let flags = read(0x80);
    port_out(0xcf8, old);
    if id != 0x71138086 || base & 0xffc1 != 0x601 || flags & 1 == 0 {
        return None;
    }
    Some(0x608)
}
