//! QEMU transitional virtio console. Only port zero, no multiport or interrupts.
//! Each console has separate queues and carries one private display stream.
use super::*;
use core::{
    ptr,
    sync::atomic::{Ordering, fence},
};

const N: usize = 128;
const PAGE: usize = 4096;
// The display shadow ends at or below 404 MiB. Keep every queue below
// the second firmware guest at 416 MiB, even when it is not in use.
const SURFACES_RX: usize = 404 * M;
const WINDOWS_RX: usize = 408 * M;
const MAC_RX: usize = 412 * M;
const MAC_SLOT: u32 = 11;
const WINDOWS_APPS: u32 = 12;
const MAC_APPS: u32 = 13;
const SURFACES_SLOT: u32 = 14;
const _: () = assert!(
    (N + 2) * PAGE < 2 * M
        && SURFACES_RX + 4 * M <= WINDOWS_RX
        && WINDOWS_RX + 4 * M <= MAC_RX
        && MAC_RX + 4 * M <= 416 * M
        && 416 * M <= RAM
);
pub(super) enum Channel {
    Windows,
    Mac,
    Surfaces,
}
const BUF: usize = PAGE - 4;
const AVAIL: usize = 16 * N;
const USED: usize = PAGE;
pub(super) struct Console {
    pub(super) profile: u32,
    base: u16,
    rx: usize,
    tx: usize,
    receive: u16,
    sent: u16,
}

fn read16(p: usize) -> u16 {
    // SAFETY: all callers pass aligned offsets in the two reserved queue pages.
    unsafe { ptr::read_volatile(p as *const u16) }
}
fn write16(p: usize, v: u16) {
    // SAFETY: all callers pass aligned offsets in the two reserved queue pages.
    unsafe { ptr::write_volatile(p as *mut u16, v) }
}
fn notify(base: u16, q: u16) {
    fence(Ordering::SeqCst);
    // SAFETY: the legacy QUEUE_NOTIFY register belongs to this console.
    unsafe {
        asm!("out dx, ax",in("dx") base+16,in("ax") q, options(nostack));
    }
}

fn offer(q: usize, id: usize, len: usize, head: u16) {
    let d = q + id * 16;
    // SAFETY: the caller holds this descriptor, id < 128, and each
    // descriptor owns one page entirely inside its dedicated DMA region.
    unsafe {
        ptr::write_volatile(d as *mut u64, (q + (2 + id) * PAGE) as u64);
        ptr::write_volatile((d + 8) as *mut u32, len as u32);
    }
    write16(
        d + 12,
        if matches!(q, WINDOWS_RX | MAC_RX | SURFACES_RX) {
            2
        } else {
            0
        },
    );
    write16(q + AVAIL + 4 + 2 * (head as usize % N), id as u16);
    fence(Ordering::Release);
    write16(q + AVAIL + 2, head.wrapping_add(1));
}

impl Console {
    pub(super) fn find(channel: Channel) -> Option<Self> {
        use crate::devices::pci;
        // Slot 14 carries separate Windows app frames alongside SetupWiz.
        // Preserve the auto-assigned Windows console on legacy launchers.
        let slot = (0..32).find(|&s| {
            let selected = match channel {
                Channel::Windows => !matches!(s, MAC_SLOT | MAC_APPS | SURFACES_SLOT),
                Channel::Mac => matches!(s, MAC_SLOT | MAC_APPS),
                Channel::Surfaces => s == SURFACES_SLOT,
            };
            selected && pci(s, 0) == 0x1003_1af4
        })?;
        let rx = match channel {
            Channel::Windows => WINDOWS_RX,
            Channel::Mac => MAC_RX,
            Channel::Surfaces => SURFACES_RX,
        };
        let tx = rx + 2 * M;
        let bar = pci(slot, 0x10);
        if bar & 1 == 0 || !(0x1001..0xffe0).contains(&bar) {
            return None;
        }
        let base = (bar & !3) as u16;
        let cmd = pci(slot, 4) as u16 | 0x405;
        // SAFETY: this is QEMU's legacy virtio console PCI function. Enable
        // port I/O and bus mastering, disable INTx, reset and decline all features.
        unsafe {
            asm!("out dx,eax",in("dx") 0xcf8u16,in("eax") 0x80000004u32|(slot<<11));
            asm!("out dx,ax",in("dx") 0xcfcu16,in("ax") cmd);
            for status in [0u8, 1, 3] {
                crate::output(base + 18, status);
            }
            asm!("out dx,eax",in("dx") base+4,in("eax") 0u32);
            for (index, q) in [(0u16, rx), (1, tx)] {
                asm!("out dx,ax",in("dx") base+14,in("ax") index);
                let count: u16;
                asm!("in ax,dx",in("dx") base+12,out("ax") count);
                if count as usize != N {
                    return None;
                }
                ptr::write_bytes(q as *mut u8, 0, (N + 2) * PAGE);
                write16(q + AVAIL, 1);
                asm!("out dx,eax",in("dx") base+8,in("eax") (q/PAGE) as u32);
            }
        }
        for i in 0..N {
            offer(rx, i, BUF, i as u16);
        }
        crate::output(base + 18, 7);
        if crate::input(base + 18) & 7 != 7 {
            return None;
        }
        notify(base, 0);
        line!("KW_CONSOLE_READY port=0 slot={slot} rx={rx:#x}");
        Some(Self {
            profile: if matches!(slot, WINDOWS_APPS | MAC_APPS | SURFACES_SLOT) {
                2
            } else {
                1
            },
            base,
            rx,
            tx,
            receive: 0,
            sent: 0,
        })
    }

    pub(super) fn transfer(
        &mut self,
        ram: &mut [u8],
        cr3: u64,
        va: usize,
        send: bool,
    ) -> Option<()> {
        if !(PAGE..1 << 31).contains(&va) || !va.is_multiple_of(PAGE) {
            return None;
        }
        let p = super::bridge::translate(ram, cr3, va, true)?;
        let page = ram.get_mut(p..p + PAGE)?;
        let len = u32::from_le_bytes(page[..4].try_into().ok()?) as usize;
        dword(page, 0, 0);
        if send {
            if !(1..=BUF).contains(&len) {
                return None;
            }
            // One outstanding TX at most. Do not overwrite in-flight bytes.
            if read16(self.tx + USED + 2) != self.sent {
                return Some(());
            }
            fence(Ordering::Acquire);
            // SAFETY: descriptor zero has returned, len is bounded to one page.
            unsafe {
                ptr::copy_nonoverlapping(page[4..].as_ptr(), (self.tx + 2 * PAGE) as *mut u8, len);
            }
            offer(self.tx, 0, len, self.sent);
            self.sent = self.sent.wrapping_add(1);
            notify(self.base, 1);
            dword(page, 0, len as u32);
        } else if read16(self.rx + USED + 2) != self.receive {
            fence(Ordering::Acquire);
            let d = self.rx + USED + 4 + 8 * (self.receive as usize % N);
            // SAFETY: the completion index selects a reserved, aligned used entry.
            let (id, n) = unsafe {
                (
                    ptr::read_volatile(d as *const u32) as usize,
                    ptr::read_volatile((d + 4) as *const u32) as usize,
                )
            };
            if id >= N || n > BUF {
                return None;
            }
            // SAFETY: this RX descriptor belongs to us until reoffered below.
            unsafe {
                ptr::copy_nonoverlapping(
                    (self.rx + (2 + id) * PAGE) as *const u8,
                    page[4..].as_mut_ptr(),
                    n,
                );
            }
            dword(page, 0, n as u32);
            offer(self.rx, id, BUF, self.receive.wrapping_add(N as u16));
            self.receive = self.receive.wrapping_add(1);
            notify(self.base, 0);
        }
        Some(())
    }
}
