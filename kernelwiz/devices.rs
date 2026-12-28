//! Device access for KernelWiz's single-CPU QEMU PC guest.
//! The console polls the i8042. Only the PIT raises unmasked interrupts.
use core::arch::asm;
use core::sync::atomic::{AtomicBool, AtomicU8, AtomicU32, Ordering};

mod tablet;

const WIDTH: usize = 1152;
const HEIGHT: usize = 720;
const VIDEO: usize = 0x4000_0000;
const STATUS: u16 = 0x64;
const DATA: u16 = 0x60;

static VIDEO_READY: AtomicBool = AtomicBool::new(false);
static MODIFIERS: AtomicU8 = AtomicU8::new(0);
static MOUSE_PACKET: AtomicU32 = AtomicU32::new(0);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Event {
    Key(u8),
    Mouse {
        dx: i32,
        dy: i32,
        left: bool,
        right: bool,
    },
    Absolute {
        x: i32,
        y: i32,
        left: bool,
        right: bool,
    },
}

unsafe extern "C" {
    fn map_video(bar: u32);
}

fn out8(port: u16, value: u8) {
    // SAFETY: the single guest CPU owns these PC peripheral ports.
    unsafe {
        asm!("out dx, al", in("dx") port, in("al") value, options(nomem, nostack));
    }
}
fn in8(port: u16) -> u8 {
    let value;
    // SAFETY: only called for the i8042 and CMOS data/status ports.
    unsafe {
        asm!("in al, dx", in("dx") port, out("al") value, options(nomem, nostack));
    }
    value
}

// QEMU standard VGA PCI ID 1234:1111 on bus zero. Its first BAR is
// the linear framebuffer. SeaBIOS has assigned the resource before boot.
pub(crate) fn pci(slot: u32, offset: u32) -> u32 {
    let address = 0x8000_0000 | (slot << 11) | offset;
    let value;
    // SAFETY: PCI configuration mechanism #1, read-only on bus 0 function 0.
    unsafe {
        asm!("out dx, eax", in("dx") 0xcf8u16, in("eax") address, options(nomem, nostack));
        asm!("in eax, dx", in("dx") 0xcfcu16, out("eax") value, options(nomem, nostack));
    }
    value
}

fn dispi(index: u16, data: Option<u16>) -> u16 {
    let value;
    // SAFETY: the QEMU standard VGA device owns the 16-bit VBE ports.
    unsafe {
        asm!("out dx, ax", in("dx") 0x1ceu16, in("ax") index, options(nomem, nostack));
        if let Some(word) = data {
            asm!("out dx, ax", in("dx") 0x1cfu16, in("ax") word, options(nomem, nostack));
        }
        asm!("in ax, dx", in("dx") 0x1cfu16, out("ax") value, options(nomem, nostack));
    }
    value
}

fn enable_video() -> bool {
    let Some(slot) = (0..32).find(|&slot| pci(slot, 0) == 0x1111_1234) else {
        return false;
    };
    let addr = pci(slot, 0x10) & !0xf;
    if pci(slot, 4) & 2 == 0
        || !(0x8000_0000..=0xffc0_0000).contains(&addr)
        || addr & 0x1f_ffff != 0
        || !(0xb0c0..=0xb0c5).contains(&dispi(0, None))
    {
        return false;
    }
    // Disable VBE before changing geometry. Use a single 32-bit BGRX surface.
    for (index, value) in [
        (4, 0),
        (1, WIDTH as u16),
        (2, HEIGHT as u16),
        (3, 32),
        (6, WIDTH as u16),
        (8, 0),
        (9, 0),
        (4, 0x41),
    ] {
        dispi(index, Some(value));
    }
    if dispi(1, None) != WIDTH as u16
        || dispi(2, None) != HEIGHT as u16
        || dispi(3, None) != 32
        || dispi(6, None) != WIDTH as u16
        || dispi(4, None) & 1 == 0
    {
        return false;
    }
    // SAFETY: BAR0 is aligned to 2 MiB. The reserved 4 MiB virtual aperture
    // covers the full 1152 * 720 * 4-byte mode and is supervisor-only.
    unsafe {
        map_video(addr);
    }
    VIDEO_READY.store(true, Ordering::Release);
    true
}

/// Present a clipped rectangle from a full-width guest-owned back buffer.
pub fn present(pixels: &[u32], x: usize, y: usize, w: usize, h: usize) {
    if !VIDEO_READY.load(Ordering::Acquire)
        || pixels.len() < WIDTH * HEIGHT
        || x >= WIDTH
        || y >= HEIGHT
        || w == 0
        || h == 0
    {
        return;
    }
    let width = w.min(WIDTH - x);
    let height = h.min(HEIGHT - y);
    for row in y..y + height {
        let start = row * WIDTH + x;
        // SAFETY: the clipped source range fits in the shadow. COM1 and the
        // timer never change the mapping. The MMIO destination is disjoint,
        // 32-bit aligned and entirely inside our supervisor aperture. DF is clear.
        unsafe {
            asm!(
                "rep movsd",
                inout("rsi") pixels.as_ptr().add(start) => _,
                inout("rdi") (VIDEO + start * 4) => _,
                inout("rcx") width => _,
                options(nostack, preserves_flags),
            );
        }
    }
}

#[cfg(feature = "svm-media")]
pub fn cursor(area: kernelwiz::cursor::Area, pixels: &[u32], background: &[u32]) {
    if !VIDEO_READY.load(Ordering::Acquire) {
        return;
    }
    area.paint(pixels, background, |index, color| {
        if index < WIDTH * HEIGHT {
            // SAFETY: this is one aligned pixel inside the validated MMIO
            // aperture used by present(). The backing image stays unchanged.
            unsafe { core::ptr::write_volatile((VIDEO as *mut u32).add(index), color) };
        }
    });
}

fn controller_write(port: u16, byte: u8) -> bool {
    for _ in 0..10_000 {
        if in8(STATUS) & 2 == 0 {
            out8(port, byte);
            return true;
        }
    }
    false
}

fn controller_read(mouse: bool) -> Option<u8> {
    for _ in 0..10_000 {
        let status = in8(STATUS);
        if status & 1 != 0 {
            let byte = in8(DATA);
            if (status & 0x20 != 0) == mouse {
                return Some(byte);
            }
        }
    }
    None
}

fn enable_input() -> bool {
    // Stop both ports while draining any BIOS keystrokes or command replies.
    if !controller_write(STATUS, 0xad) || !controller_write(STATUS, 0xa7) {
        return false;
    }
    for _ in 0..64 {
        if in8(STATUS) & 1 == 0 {
            break;
        }
        in8(DATA);
    }
    if !controller_write(STATUS, 0x20) {
        return false;
    }
    let Some(config) = controller_read(false) else {
        return false;
    };
    // Set-1 translation, both ports enabled, both device IRQs disabled.
    if !controller_write(STATUS, 0x60)
        || !controller_write(DATA, (config & !0x33) | 0x40)
        || !controller_write(STATUS, 0xae)
        || !controller_write(STATUS, 0xa8)
    {
        return false;
    }
    MODIFIERS.store(0, Ordering::Relaxed);
    MOUSE_PACKET.store(0, Ordering::Relaxed);
    // Let QEMU use absolute coordinates when its modern VirtIO tablet is present.
    // Keep the keyboard on the i8042 in either mode.
    if tablet::init() {
        return true;
    }
    // Defaults restore the standard three-byte packet format. Enable streaming.
    for cmd in [0xf6, 0xf4] {
        if !controller_write(STATUS, 0xd4)
            || !controller_write(DATA, cmd)
            || controller_read(true) != Some(0xfa)
        {
            return false;
        }
    }
    true
}

pub fn init() -> bool {
    enable_video() && enable_input()
}

pub fn absolute_pointer() -> bool {
    tablet::active()
}

fn keyboard(byte: u8) -> Option<Event> {
    const LEFT_SHIFT: u8 = 1;
    const RIGHT_SHIFT: u8 = 2;
    const ALT: u8 = 4;
    const EXTENDED: u8 = 8;
    const CAPS: u8 = 16;
    let mut flags = MODIFIERS.load(Ordering::Relaxed);
    if byte == 0xe0 {
        MODIFIERS.store(flags | EXTENDED, Ordering::Relaxed);
        return None;
    }
    let extended = flags & EXTENDED != 0;
    flags &= !EXTENDED;
    let code = byte & 0x7f;
    let release = byte & 0x80 != 0;
    let mask = match (extended, code) {
        (false, 0x2a) => LEFT_SHIFT,
        (false, 0x36) => RIGHT_SHIFT,
        (_, 0x38) => ALT,
        _ => 0,
    };
    if release {
        flags &= !mask;
    } else {
        flags |= mask;
        if code == 0x3a {
            flags ^= CAPS;
        }
    }
    MODIFIERS.store(flags, Ordering::Relaxed);
    if release || mask != 0 {
        return None;
    }
    let shifted = flags & (LEFT_SHIFT | RIGHT_SHIFT) != 0;
    let alt = flags & ALT != 0;
    let key = match code {
        0x01 => 27,
        0x0e => 8,
        0x0f if alt => 0x85,
        0x0f => 9,
        0x1c => 13,
        0x35 if extended => b'/',
        0x39 => b' ',
        0x3e if alt => 0x8a,
        0x3b..=0x3e => 0x86 + (code - 0x3b),
        // Keep 0x8a reserved for Alt+F4. Set 1 puts F11 and F12
        // after the numeric keypad. See the Linux display link table.
        0x3f..=0x44 if !extended => 0x8b + (code - 0x3f),
        0x57..=0x58 if !extended => 0x91 + (code - 0x57),
        0x53 if extended => 127,
        0x4b => 0x80,
        0x4d => 0x81,
        0x48 => 0x82,
        0x50 => 0x83,
        0x5b | 0x5c if extended => 0x84,
        _ if !extended => {
            const NORMAL: &[u8] = b"1234567890-=\0\0qwertyuiop[]\0\0asdfghjkl;'\x60\0\\zxcvbnm,./";
            const SHIFTED: &[u8] = b"!@#$%^&*()_+\0\0QWERTYUIOP{}\0\0ASDFGHJKL:\"\x7e\0|ZXCVBNM<>?";
            let index = code.checked_sub(2)? as usize;
            let normal = *NORMAL.get(index)?;
            if normal == 0 {
                return None;
            }
            if shifted ^ (flags & CAPS != 0 && normal.is_ascii_lowercase()) {
                SHIFTED[index]
            } else {
                normal
            }
        }
        _ => return None,
    };
    Some(Event::Key(key))
}

fn mouse(byte: u8) -> Option<Event> {
    // The top byte records the packet length. The remaining bytes retain
    // flags and X between polls, including when keyboard input intervenes.
    let packet = MOUSE_PACKET.load(Ordering::Relaxed);
    let flags = packet as u8;
    match packet >> 24 {
        0 if byte & 8 == 0 => None,
        0 => {
            MOUSE_PACKET.store((1 << 24) | byte as u32, Ordering::Relaxed);
            None
        }
        1 => {
            MOUSE_PACKET.store(
                (2 << 24) | (u32::from(byte) << 8) | u32::from(flags),
                Ordering::Relaxed,
            );
            None
        }
        _ => {
            MOUSE_PACKET.store(0, Ordering::Relaxed);
            let delta = |v: u8, sign| i32::from(v) - if flags & sign != 0 { 256 } else { 0 };
            Some(Event::Mouse {
                dx: if flags & 0x40 == 0 {
                    delta((packet >> 8) as u8, 0x10)
                } else {
                    0
                },
                dy: if flags & 0x80 == 0 {
                    -delta(byte, 0x20)
                } else {
                    0
                },
                left: flags & 1 != 0,
                right: flags & 2 != 0,
            })
        }
    }
}

pub fn poll() -> Option<Event> {
    for _ in 0..64 {
        let status = in8(STATUS);
        if status & 1 == 0 {
            break;
        }
        let data = in8(DATA);
        let event = if status & 0x20 == 0 {
            keyboard(data)
        } else if !absolute_pointer() {
            mouse(data)
        } else {
            None
        };
        if event.is_some() {
            return event;
        }
    }
    tablet::poll()
}

fn cmos(index: u8) -> u8 {
    out8(0x70, index);
    in8(0x71)
}

fn snapshot() -> [u8; 7] {
    let mut current = [0; 7];
    for _ in 0..4 {
        if cmos(0x0a) & 0x80 != 0 {
            continue;
        }
        current = [
            cmos(0),
            cmos(2),
            cmos(4),
            cmos(7),
            cmos(8),
            cmos(9),
            cmos(0x0b),
        ];
        if current[0] == cmos(0) && cmos(0x0a) & 0x80 == 0 {
            break;
        }
    }
    let control = current[6];
    let pm = current[2] & 0x80 != 0;
    current[2] &= 0x7f;
    if control & 4 == 0 {
        for value in &mut current[..6] {
            *value = (*value >> 4) * 10 + (*value & 15);
        }
    }
    if control & 2 == 0 {
        current[2] = current[2] % 12 + if pm { 12 } else { 0 };
    }
    current
}

/// Guest time follows QEMU's RTC base (UTC by default).
pub fn clock() -> (u8, u8, u8) {
    let [s, m, h, ..] = snapshot();
    (h, m, s)
}

/// Guest year, month and day. This lab uses the PC's 2000–2099 RTC window.
pub fn date() -> (u16, u8, u8) {
    let [_, _, _, d, m, y, _] = snapshot();
    (2000 + u16::from(y), m, d)
}
