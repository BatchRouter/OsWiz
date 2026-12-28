#![no_std]
#![no_main]

use core::arch::{asm, global_asm};
use core::fmt::{self, Write};
use core::sync::atomic::{AtomicBool, AtomicU64, Ordering};
#[cfg(any(feature = "desktop", feature = "svm-media"))]
mod devices;
mod modules;
mod process;
#[cfg(feature = "desktop")]
mod session;
use kernelwiz::{Abi, Call, PAGE, elf_text, span};

const HUGE: usize = 2 * 1024 * 1024;
const PIE_SLOT: usize = kernelwiz::image::PIE_BASE as usize / HUGE;
const PIE_END: usize = PIE_SLOT + kernelwiz::image::EXTENDED_SIZE / HUGE;
const _: () = assert!(PIE_END <= 512 && kernelwiz::image::EXTENDED_SIZE.is_multiple_of(HUGE));
global_asm!(
    include_str!("entry.S"),
    pie_start = const PIE_SLOT,
    pie_end = const PIE_END,
    pt_bytes = const kernelwiz::image::PAGES * kernelwiz::image::PROCESSES * size_of::<u64>(),
    options(att_syntax)
);

const LINUX: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/linux"));
const DARWIN: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/darwin"));
const WIN64: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/winentry"));
const PROTECT: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/protect"));
static DARWIN_MODE: AtomicBool = AtomicBool::new(false);
static PID: AtomicU64 = AtomicU64::new(0);
static CALLS: AtomicU64 = AtomicU64::new(0);

unsafe extern "C" {
    static mut user_page: [u8; PAGE];
    static mut user_stack: [u8; PAGE];
    fn enter_user() -> u64;
}

struct Serial;
fn output(port: u16, byte: u8) {
    // SAFETY: this kernel owns COM1, the timer and both interrupt controllers.
    unsafe {
        asm!("out dx, al", in("dx") port,in("al") byte,options(nostack,nomem));
    }
}
fn input(port: u16) -> u8 {
    let v;
    // SAFETY: only called for the emulated COM1 UART.
    unsafe {
        asm!("in al, dx",in("dx") port,out("al") v,options(nostack,nomem));
    }
    v
}
fn put(byte: u8) {
    while input(0x3fd) & 32 == 0 {
        core::hint::spin_loop();
    }
    output(0x3f8, byte)
}
impl Write for Serial {
    fn write_str(&mut self, s: &str) -> fmt::Result {
        for b in s.bytes() {
            if b == b'\n' {
                put(b'\r');
            }
            put(b);
        }
        Ok(())
    }
}
macro_rules! line { ($($t:tt)*) => {let _ = writeln!(Serial,$($t)*);}; }

#[cfg(feature = "svm-lab")]
mod monitor;

fn finish(ok: bool) -> ! {
    let code: u32 = if ok { 0x10 } else { 0x11 };
    // SAFETY: the boot script attaches QEMU's test exit device here.
    unsafe {
        asm!("out dx, eax", in("dx") 0xf4u16,in("eax") code,options(nomem,nostack));
    }
    loop {
        unsafe {
            asm!("cli; hlt");
        }
    }
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo<'_>) -> ! {
    line!("KERNELWIZ_PANIC");
    finish(false)
}

// Complete syscall frame in entry.S. A scheduled thread resumes via sysretq.
#[derive(Clone, Copy, Default)]
#[repr(C)]
struct Frame {
    nr: u64,
    fd: u64,
    ptr: u64,
    len: u64,
    rip: u64,
    flags: u64,
    r8: u64,
    r9: u64,
    r10: u64,
    r12: u64,
    r13: u64,
    r14: u64,
    r15: u64,
    rbp: u64,
    rbx: u64,
    rsp: u64,
}

#[unsafe(no_mangle)]
extern "C" fn dispatch(f: &mut Frame) -> u64 {
    let abi = if DARWIN_MODE.load(Ordering::Relaxed) {
        Abi::Darwin
    } else {
        Abi::Linux
    };
    CALLS.fetch_add(1, Ordering::Relaxed);
    if process::active() {
        return process::service(f);
    }
    #[cfg(feature = "desktop")]
    if session::active() {
        return session::service(f);
    }
    if span(f.rip, 1).is_none() {
        return 0x300;
    }
    let (result, carry) = match abi.decode(f.nr) {
        Call::Pid => (PID.load(Ordering::Relaxed), false),
        Call::Exit => return 0x100 | (f.fd & 255),
        Call::Write if f.fd != 1 => abi.error(9, 9),
        Call::Write => {
            if let Some(range) = span(f.ptr, f.len) {
                // SAFETY: only the RX page is readable through this syscall. The
                // single running task is suspended until this call returns.
                let ptr = &raw const user_page;
                let bytes = unsafe { &*ptr };
                for &b in &bytes[range] {
                    if b == b'\n' {
                        put(b'\r');
                    }
                    put(b);
                }
                (f.len, false)
            } else {
                abi.error(14, 14)
            }
        }
        Call::Unknown => abi.error(38, 78),
    };
    f.nr = result;
    if abi == Abi::Darwin {
        f.flags = (f.flags & !1) | u64::from(carry);
    }
    0
}

fn task(abi: Abi, code: &[u8], expected: u64, expected_calls: u64) -> bool {
    assert!(!code.is_empty() && code.len() <= PAGE);
    DARWIN_MODE.store(abi == Abi::Darwin, Ordering::Relaxed);
    let id = PID.fetch_add(1, Ordering::Relaxed) + 1;
    let before = CALLS.load(Ordering::Relaxed);
    // SAFETY: there is no scheduler or second CPU. Overwrite both private
    // pages before entering the next built-in test. No external code is loaded.
    let result = unsafe {
        let page = &raw mut user_page;
        page.write_bytes(0, 1);
        (&raw mut user_stack).write_bytes(0, 1);
        core::ptr::copy_nonoverlapping(code.as_ptr(), page.cast(), code.len());
        enter_user()
    };
    let count = CALLS.load(Ordering::Relaxed) - before;
    let ok = result == expected && count == expected_calls;
    if !ok {
        line!("KERNELWIZ_FAIL pid={id} result={result:#x} calls={count}");
    } else if expected == 0x125 {
        line!("WIN64_ABI_OK pid={id} calls={count} result=37");
    } else if expected == 0x200 {
        line!("MEMORY_GUARD_OK pid={id} supervisor read denied");
    } else {
        line!("TASK_OK pid={id} calls={count} exit=0");
    }
    ok
}

fn linux() -> bool {
    task(
        Abi::Linux,
        elf_text(LINUX).expect("invalid ELF probe"),
        0x100,
        4,
    )
}
fn darwin() -> bool {
    task(Abi::Darwin, DARWIN, 0x100, 4)
}
fn guard() -> bool {
    task(Abi::Linux, PROTECT, 0x200, 0)
}
fn win64() -> bool {
    task(Abi::Linux, WIN64, 0x125, 1)
}
fn suite() -> bool {
    if linux() && win64() && darwin() && guard() && linux() {
        line!("KERNELWIZ_PASS");
        true
    } else {
        false
    }
}

#[unsafe(no_mangle)]
extern "C" fn kmain(boot_info: usize) -> ! {
    for (p, b) in [(1, 0), (3, 0x80), (0, 1), (1, 0), (3, 3), (2, 0xc7), (4, 3)] {
        output(0x3f8 + p, b);
    }
    // Remap the PIC, allow only IRQ0, and wake the serial console at 100 Hz.
    for (port, value) in [
        (0x20, 0x11),
        (0xa0, 0x11),
        (0x21, 32),
        (0xa1, 40),
        (0x21, 4),
        (0xa1, 2),
        (0x21, 1),
        (0xa1, 1),
        (0xa1, 0xff),
        (0x21, 0xfe),
        (0x43, 0x36),
        (0x40, 0x9c),
        (0x40, 0x2e),
    ] {
        output(port, value);
    }
    line!("OsWiz  /  KernelWiz 0.1.0  /  x86-64");
    #[cfg(feature = "desktop")]
    line!("Standalone kernel   |   lab desktop   |   one CPU");
    #[cfg(feature = "direct-media")]
    line!("KernelWiz handoff   |   Linux desktop   |   q35");
    #[cfg(not(any(feature = "desktop", feature = "direct-media")))]
    line!("Standalone kernel   |   serial lab   |   one CPU");
    #[cfg(feature = "svm-lab")]
    if boot_info != 0 {
        finish(monitor::run(boot_info));
    }
    if !suite() {
        finish(false);
    }
    match modules::executable(boot_info) {
        Ok(Some(module)) => finish(process::run_file(
            module.file,
            module.command,
            module.large_ram,
            module.session_ram,
        )),
        Err(()) => {
            line!("MODULE_REJECT invalid multiboot record");
            finish(false);
        }
        Ok(None) => {}
    }
    #[cfg(feature = "desktop")]
    session::launch();
    line!("Commands: status, linux, win64, darwin, guard, test, poweroff");
    let mut buffer = [0u8; 48];
    loop {
        let _ = write!(Serial, "oswiz> ");
        let mut len = 0;
        loop {
            while input(0x3fd) & 1 == 0 {
                // SAFETY: timer gate installed, all other IRQs masked. The
                // interrupt handler acknowledges the tick and preserves RAX.
                unsafe {
                    asm!("sti; hlt; cli", options(nomem));
                }
            }
            match input(0x3f8) {
                b'\n' | b'\r' => {
                    line!("");
                    break;
                }
                8 | 127 if len > 0 => {
                    len -= 1;
                    let _ = write!(Serial, "\x08 \x08");
                }
                b @ 32..=126 if len < buffer.len() => {
                    buffer[len] = b;
                    len += 1;
                    put(b);
                }
                _ => {}
            }
        }
        let ok = match &buffer[..len] {
            b"" => true,
            b"status" => {
                line!(
                    "KernelWiz  kernel=ring0  users=ring3  tasks={}  syscalls={}",
                    PID.load(Ordering::Relaxed),
                    CALLS.load(Ordering::Relaxed)
                );
                true
            }
            b"test" => suite(),
            b"linux" => linux(),
            b"win64" => win64(),
            b"darwin" => darwin(),
            b"guard" => guard(),
            b"poweroff" => {
                line!("OSWIZ_DONE");
                finish(true)
            }
            _ => {
                line!("Commands: status, linux, win64, darwin, guard, test, poweroff");
                true
            }
        };
        if !ok {
            finish(false);
        }
    }
}
