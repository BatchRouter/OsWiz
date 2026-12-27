//! One built-in, synchronous lab session on the single guest CPU.
use super::{CALLS, Frame, PID, Serial, devices, finish};
use core::arch::asm;
use core::fmt::Write;
use core::sync::atomic::{AtomicBool, Ordering};

const IMAGE: &[u8] = include_bytes!(env!("OSWIZ_DESKTOP"));
const BASE: usize = 0x0400_0000;
const SHADOW: usize = 0x0500_0000;
const END: usize = 0x0580_0000;
const WIDTH: usize = 1152;
const HEIGHT: usize = 720;
const _: () = assert!(!IMAGE.is_empty() && IMAGE.len() <= SHADOW - BASE);

static SHELL_PID: core::sync::atomic::AtomicU64 = core::sync::atomic::AtomicU64::new(0);
static ACTIVE: AtomicBool = AtomicBool::new(false);
static READY: AtomicBool = AtomicBool::new(false);

unsafe extern "C" {
    static ticks: u64;
    fn activate_shell();
    fn seal_shell();
    fn enter_shell() -> u64;
}

pub fn launch() {
    if !devices::init() {
        let _ = writeln!(Serial, "SHELLWIZ_DEVICE_FAIL");
        finish(false);
    }
    // SAFETY: activate_shell maps 24 MiB of dedicated RAM. The statically
    // linked trusted image fits beneath the shadow and is disjoint from it.
    unsafe {
        activate_shell();
        let dst = BASE as *mut u8;
        dst.write_bytes(0, END - BASE);
        core::ptr::copy_nonoverlapping(IMAGE.as_ptr(), dst, IMAGE.len());
        seal_shell();
    }
    let id = PID.fetch_add(1, Ordering::Relaxed) + 1;
    SHELL_PID.store(id, Ordering::Relaxed);
    READY.store(false, Ordering::Relaxed);
    ACTIVE.store(true, Ordering::Relaxed);
    // SAFETY: the initialized image and empty stack are mapped for ring 3.
    // This call returns synchronously and drops the task's mappings.
    let result = unsafe { enter_shell() };
    ACTIVE.store(false, Ordering::Relaxed);
    let ready = READY.load(Ordering::Relaxed);
    let _ = writeln!(
        Serial,
        "SHELLWIZ_EXIT pid={id} result={result:#x} ready={ready}"
    );
    finish(result == 0x100 && ready);
}

pub fn active() -> bool {
    ACTIVE.load(Ordering::Relaxed)
}

fn input(wait: bool) -> u64 {
    let mut event = devices::poll();
    if wait && event.is_none() {
        // SAFETY: the PIT wakes us at 100 Hz and all other IRQs are masked.
        unsafe {
            asm!("sti; hlt; cli", options(nomem));
        }
        event = devices::poll();
    }
    match event {
        None => 0,
        Some(devices::Event::Key(key)) => 0x100 | u64::from(key),
        Some(devices::Event::Absolute { x, y, left, right }) => {
            0x600
                | u64::from(left)
                | (u64::from(right) << 1)
                | ((x as u64) << 16)
                | ((y as u64) << 32)
        }
        Some(devices::Event::Mouse {
            dx,
            dy,
            left,
            right,
        }) => {
            0x200
                | u64::from(left)
                | (u64::from(right) << 1)
                | (u64::from(dx as u16) << 16)
                | (u64::from(dy as u16) << 32)
        }
    }
}

fn present(origin: u64, size: u64) -> u64 {
    let x = origin as u16 as usize;
    let y = (origin >> 16) as usize;
    let w = size as u16 as usize;
    let h = (size >> 16) as usize;
    if w == 0 || h == 0 || x + w > WIDTH || y + h > HEIGHT {
        return u64::MAX;
    }
    // SAFETY: the entire fixed shadow fits in the mapped framebuffer region.
    // Its only writer is the user task suspended during this syscall.
    let pixels = unsafe { core::slice::from_raw_parts(SHADOW as *const u32, WIDTH * HEIGHT) };
    devices::present(pixels, x, y, w, h);
    if !READY.swap(true, Ordering::Relaxed) {
        let _ = writeln!(Serial, "SHELLWIZ_READY ring=3");
    }
    0
}

fn time() -> u64 {
    let (year, month, day) = devices::date();
    let (hour, minute, second) = devices::clock();
    (u64::from(year) << 40)
        | (u64::from(month) << 32)
        | (u64::from(day) << 24)
        | (u64::from(hour) << 16)
        | (u64::from(minute) << 8)
        | u64::from(second)
}

pub(super) fn service(f: &mut Frame) -> u64 {
    if !(BASE..BASE + 0x20_0000).contains(&(f.rip as usize)) {
        return 0x300;
    }
    f.nr = match f.nr {
        1 => input(f.fd != 0),
        2 => present(f.fd, f.ptr),
        3 => time(),
        4 => CALLS.load(Ordering::Relaxed),
        // SAFETY: the single CPU updates this aligned PIT counter in entry.S.
        5 => unsafe { core::ptr::read_volatile(&raw const ticks) },
        6 => u64::from(devices::absolute_pointer()),
        7 => super::process::file_size(f.fd),
        8 => super::process::launch(f.fd),
        9 => u64::from(super::process::self_test()),
        39 => SHELL_PID.load(Ordering::Relaxed),
        60 => return 0x100 | (f.fd & 255),
        _ => u64::MAX,
    };
    0
}
