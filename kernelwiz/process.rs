//! Synchronous child processes. Each launch replaces the user mappings,
//! suspends the desktop, then restores its continuation on exit or fault.
use super::{Abi, Call, Frame, PID, Serial};
use core::{
    fmt::Write,
    ptr,
    sync::atomic::{AtomicPtr, AtomicUsize, Ordering},
};
use kernelwiz::{
    PAGE,
    image::{Image, Kind, R, SIZE, W, X},
};
#[cfg(feature = "desktop")]
static APPS: [&[u8]; 3] = [
    include_bytes!(concat!(env!("OSWIZ_APPS"), "/linux.elf")),
    include_bytes!(concat!(env!("OSWIZ_APPS"), "/windows.exe")),
    include_bytes!(concat!(env!("OSWIZ_APPS"), "/macos.macho")),
];
const BRIDGE: &[u8] = include_bytes!(concat!(env!("OUT_DIR"), "/bridge"));
const CAP: usize = 2048;
#[cfg(feature = "desktop")]
const OUT: *mut u8 = 0x0540_0000 as *mut u8;
static CURRENT: AtomicPtr<Image> = AtomicPtr::new(ptr::null_mut());
static USED: AtomicUsize = AtomicUsize::new(0);
static mut BUFFER: [u8; CAP] = [0; CAP];
unsafe extern "C" {
    static mut child_pt: [u64; 512];
    static mut child_ram: [u8; SIZE];
    fn enter_child(entry: u64, sp: u64, high: u64) -> u64;
}
pub fn active() -> bool {
    !CURRENT.load(Ordering::Relaxed).is_null()
}
#[cfg(feature = "desktop")]
pub fn file_size(index: u64) -> u64 {
    APPS.get(index as usize).map_or(0, |file| file.len() as u64)
}
/// Run a raw executable or the first file of a read-only boot archive.
/// The kernel owns all status records. Never pass terminal control sequences
/// or allow output from a previous task to escape through this channel.
pub fn run_file(module: &'static [u8], command: &[u8]) -> bool {
    let mut argv = [0u8; 255];
    let mut files = kernelwiz::bootfs::Files::default();
    let (file, command) = if module.get(257..263) == Some(b"ustar\0")
        && !module.starts_with(b"\x7fELF")
        && !module.starts_with(b"MZ")
        && !module.starts_with(b"\xcf\xfa\xed\xfe")
    {
        let Some(archive) = kernelwiz::bootfs::Files::parse(module) else {
            let _ = writeln!(Serial, "MODULE_REJECT invalid boot archive");
            return false;
        };
        let Some(program) = archive.first() else {
            return false;
        };
        let args = command
            .iter()
            .position(|&b| b == b' ')
            .map_or(&[][..], |at| &command[at..]);
        let n = program.name.len() + args.len();
        if n > argv.len() {
            let _ = writeln!(Serial, "MODULE_REJECT invalid process stack");
            return false;
        }
        argv[..program.name.len()].copy_from_slice(program.name);
        argv[program.name.len()..n].copy_from_slice(args);
        files = archive;
        (program.data, &argv[..n])
    } else {
        (module, command)
    };
    // SAFETY: the boot module lies beyond memory_end. No other user task
    // runs while we populate the supervisor-only identity mapping.
    let ram = &raw mut child_ram;
    let Some(mut image) = Image::load(file, unsafe { &mut *ram }, BRIDGE) else {
        let _ = writeln!(Serial, "MODULE_REJECT unsupported executable");
        return false;
    };
    if image.kind == Kind::Linux {
        image.files = files;
        // SAFETY: this task has not started yet and the loader borrow ended.
        if image
            .linux_stack(file, unsafe { &mut *ram }, command)
            .is_none()
        {
            let _ = writeln!(Serial, "MODULE_REJECT invalid process stack");
            return false;
        }
    }
    let _ = writeln!(
        Serial,
        "MODULE_START {:?} size={} ring=3",
        image.kind,
        module.len()
    );
    let result = execute(&mut image);
    let used = USED.load(Ordering::Relaxed);
    // SAFETY: execute has returned, so the sole writer has stopped. Its
    // length was bounded by CAP even in the partial-write case.
    let data = unsafe { core::slice::from_raw_parts((&raw const BUFFER).cast::<u8>(), used) };
    let _ = writeln!(Serial, "MODULE_OUTPUT {used}");
    for &byte in data {
        super::put(match byte {
            b'\n' | b'\t' | 32..=126 => byte,
            _ => b'?',
        });
    }
    let _ = writeln!(Serial, "\nMODULE_DONE {result:#x}");
    result == 0x100
}

fn execute(image: &mut Image) -> u64 {
    let address = (&raw const child_ram) as u64;
    let stack = image.base
        + match image.kind {
            Kind::Linux => kernelwiz::image::LINUX_SP,
            Kind::Windows => SIZE - 40,
            Kind::Mac => SIZE - 48,
        } as u64;
    // SAFETY: single CPU, interrupts masked. This mapping is inactive until
    // enter_child reloads CR3. Unmapped holes include the stack guard.
    unsafe {
        for (i, &prot) in image.pages.iter().enumerate() {
            let mut value = 0;
            if prot != 0 {
                value = (address + i as u64 * PAGE as u64) | 5;
                if prot & W != 0 {
                    value |= 2;
                }
                if prot & X == 0 {
                    value |= 1 << 63;
                }
            }
            (&raw mut child_pt)
                .cast::<u64>()
                .add(i)
                .write_volatile(value);
        }
    }
    let id = PID.fetch_add(1, Ordering::Relaxed) + 1;
    USED.store(0, Ordering::Relaxed);
    linux::reset(image);
    let kind = image.kind;
    let entry = image.entry;
    CURRENT.store(image, Ordering::Release);
    // SAFETY: the saved image remains on the suspended kernel stack. Calls
    // inspect it only while ring 3 is stopped. No caller-supplied entry point.
    let result = unsafe { enter_child(entry, stack, u64::from(kind == Kind::Mac)) };
    CURRENT.store(ptr::null_mut(), Ordering::Release);
    linux::clear_tid(image);
    let used = USED.load(Ordering::Relaxed);
    let _ = writeln!(
        Serial,
        "APP_EXIT kind={kind:?} pid={id} result={result:#x} bytes={used}"
    );
    result
}
#[cfg(feature = "desktop")]
pub fn launch(index: u64) -> u64 {
    let Some(file) = APPS.get(index as usize) else {
        return u64::MAX;
    };
    // SAFETY: the child's supervisor identity mapping cannot overlap the
    // suspended shell. Each loader call zeroes all memory before populating it.
    let ram = &raw mut child_ram;
    let Some(mut image) = Image::load(file, unsafe { &mut *ram }, BRIDGE) else {
        let _ = writeln!(Serial, "APP_REJECT index={index}");
        return u64::MAX;
    };
    let result = execute(&mut image);
    let len = USED.load(Ordering::Relaxed);
    // SAFETY: enter_child restored the shell mapping. OUT is a dedicated,
    // writable response buffer disjoint from the shadow, stack and image.
    unsafe {
        ptr::copy_nonoverlapping((&raw const BUFFER).cast::<u8>(), OUT, len);
    }
    result << 32 | len as u64
}
mod linux;
pub fn service(f: &mut Frame) -> u64 {
    // SAFETY: dispatch observed CURRENT on the only CPU. execute clears it
    // before the Image can be dropped. User code is suspended for this call.
    let img = unsafe { &mut *CURRENT.load(Ordering::Acquire) };
    if img.range(f.rip, 1, X).is_none() {
        return 0x403;
    }
    if img.kind == Kind::Linux {
        if f.nr == 231 {
            return 0x100 | (f.fd & 255);
        }
        if let Some(result) = linux::extra(img, f) {
            f.nr = result.unwrap_or_else(|errno| (-errno) as u64);
            return 0;
        }
    }
    let abi = if img.kind == Kind::Mac {
        Abi::Darwin
    } else {
        Abi::Linux
    };
    let (value, carry) = match abi.decode(f.nr) {
        Call::Exit => return 0x100 | (f.fd & 255),
        Call::Pid => (PID.load(Ordering::Relaxed), false),
        Call::Write if f.fd != 1 && f.fd != 2 => abi.error(9, 9),
        Call::Write if f.len == 0 => (0, false),
        Call::Write => {
            if let Some(range) = img.range(f.ptr, f.len, R) {
                let used = USED.load(Ordering::Relaxed);
                let n = range.len().min(CAP - used);
                if n == 0 {
                    abi.error(28, 28)
                } else {
                    // SAFETY: range checks every page. Source and kernel buffer are
                    // disjoint and n fits the unused tail. There is only one writer.
                    unsafe {
                        ptr::copy_nonoverlapping(
                            (&raw const child_ram).cast::<u8>().add(range.start),
                            (&raw mut BUFFER).cast::<u8>().add(used),
                            n,
                        );
                    }
                    USED.store(used + n, Ordering::Relaxed);
                    (n as u64, false)
                }
            } else {
                abi.error(14, 14)
            }
        }
        Call::Unknown => abi.error(38, 78),
    };
    f.nr = value;
    if img.kind == Kind::Mac {
        f.flags = (f.flags & !1) | u64::from(carry);
    }
    0
}

/// Exercise the actual user-task return path. Neither an ordinary page
/// fault, a CPU exception nor an unresponsive task may end the desktop.
#[cfg(feature = "desktop")]
pub fn self_test() -> bool {
    let mut img = Image {
        files: Default::default(),
        kind: Kind::Linux,
        base: kernelwiz::BASE,
        entry: kernelwiz::BASE,
        pages: [0; 512],
    };
    img.pages[0] = R | X;
    img.pages[511] = R | W;
    let tests: [(&str, &[u8], u64); 3] = [
        (
            "shell-memory",
            include_bytes!(concat!(env!("OUT_DIR"), "/isolation")),
            0x400,
        ),
        (
            "invalid-opcode",
            include_bytes!(concat!(env!("OUT_DIR"), "/exception")),
            0x401,
        ),
        (
            "watchdog",
            include_bytes!(concat!(env!("OUT_DIR"), "/spin")),
            0x402,
        ),
    ];
    for (label, code, expected) in tests {
        // SAFETY: these internal probes fit the one user RX page. Neither the
        // previous task nor the shell is running while its RAM is initialized.
        assert!(code.len() <= PAGE);
        unsafe {
            let ram = (&raw mut child_ram).cast::<u8>();
            ram.write_bytes(0, SIZE);
            ptr::copy_nonoverlapping(code.as_ptr(), ram, code.len());
        }
        if execute(&mut img) != expected {
            return false;
        }
        let _ = writeln!(Serial, "CHILD_RECOVERY_OK {label}");
    }
    true
}
