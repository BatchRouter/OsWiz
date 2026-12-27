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
const CAP: usize = 4096;
#[cfg(feature = "desktop")]
const OUT: *mut u8 = 0x0540_0000 as *mut u8;
static CURRENT: AtomicPtr<Image> = AtomicPtr::new(ptr::null_mut());
static USED: AtomicUsize = AtomicUsize::new(0);
static mut BUFFER: [u8; CAP] = [0; CAP];
unsafe extern "C" {
    static mut child_pt: [u64; kernelwiz::image::PAGES * kernelwiz::image::PROCESSES];
    static mut pd: [u64; 512];
    static mut child_ram: [u8; SIZE];
    fn enter_child(entry: u64, sp: u64, high: u64) -> u64;
}
// The large guest has a disjoint supervisor alias for the PIE backing store.
const PIE_RAM: *mut u8 = super::modules::MAP_END as *mut u8;
fn physical(img: &Image) -> usize {
    if img.pie() {
        super::modules::MAP_END + img.slot * kernelwiz::image::EXTENDED_SIZE
    } else {
        (&raw mut child_ram) as usize
    }
}

fn backing(img: &Image) -> *mut u8 {
    if img.slot != 0 {
        (0x8000_0000usize + physical(img)) as *mut u8
    } else if img.pie() {
        PIE_RAM
    } else {
        (&raw mut child_ram).cast()
    }
}

fn entropy(buf: &mut [u8]) -> bool {
    use core::arch::x86_64::{__cpuid, _rdrand64_step};
    if __cpuid(1).ecx & (1 << 30) == 0 {
        return false;
    }
    for chunk in buf.chunks_mut(8) {
        let mut word = 0;
        // SAFETY: CPUID above confirms the CPU supports RDRAND.
        if !(0..10).any(|_| unsafe { _rdrand64_step(&mut word) == 1 }) {
            return false;
        }
        chunk.copy_from_slice(&word.to_le_bytes()[..chunk.len()]);
    }
    true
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
pub fn run_file(module: &'static [u8], command: &[u8], large_ram: bool, session_ram: bool) -> bool {
    let session = command == b"session.tar" || command.starts_with(b"session.tar ");
    if session && !session_ram {
        let _ = writeln!(Serial, "MODULE_REJECT insufficient RAM for session");
        return false;
    }
    let display = command == b"x11.tar" || command.starts_with(b"x11.tar ");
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
    let pie = file.starts_with(b"\x7fELF") && file.get(16..18) == Some(&[3, 0]);
    if pie && !large_ram {
        let _ = writeln!(Serial, "MODULE_REJECT insufficient RAM for PIE");
        return false;
    }
    // SAFETY: the boot module ends at or below 96 MiB. modules::executable
    // accepts extended archives only with at least 512 MiB of guest RAM.
    // No other task can be running during the load.
    let ram = unsafe {
        if pie {
            let capacity = if session || module.len() > kernelwiz::bootfs::STANDARD_ARCHIVE {
                kernelwiz::image::EXTENDED_SIZE
            } else {
                kernelwiz::image::PIE_SIZE
            };
            core::slice::from_raw_parts_mut(PIE_RAM, capacity)
        } else {
            core::slice::from_raw_parts_mut((&raw mut child_ram).cast(), SIZE)
        }
    };
    let loaded = if pie {
        files
            .lookup(b"ld-linux-x86-64.so.2")
            .and_then(|ld| Image::load_pie(file, ld.data, ram))
    } else {
        Image::load(file, ram, BRIDGE)
    };
    let Some(mut image) = loaded else {
        let _ = writeln!(Serial, "MODULE_REJECT unsupported executable");
        return false;
    };
    image.files = files;
    if image.kind == Kind::Linux {
        image.session = pie && session;
        image.display = pie && (display || session);
        if pie && !entropy(&mut ram[image.capacity() - 16..]) {
            let _ = writeln!(Serial, "MODULE_REJECT CPU entropy unavailable");
            return false;
        }
        if image.linux_stack(file, ram, command).is_none() {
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

fn prepare_tables(image: &Image) {
    let address = physical(image) as u64;
    // SAFETY: single CPU, interrupts masked. This mapping is inactive until
    // enter_child reloads CR3. Unmapped holes include the stack guard.
    unsafe {
        // Every PIE entry is installed in enter_child. Clear unused entries as well.
        let count = if image.pie() {
            image.pages.len()
        } else {
            SIZE / PAGE
        };
        for (i, &prot) in image.pages[..count].iter().enumerate() {
            let mut value = 0;
            if prot & R != 0 {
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
                .add(image.slot * kernelwiz::image::PAGES + i)
                .write_volatile(value);
        }
    }
}

// Remap the active PIE window and discard stale TLB entries on this CPU.
fn select_slot(slot: usize) {
    const FIRST: usize = kernelwiz::image::PIE_BASE as usize / (2 << 20);
    const TABLES: usize = kernelwiz::image::PAGES / 512;
    assert!(slot < kernelwiz::image::PROCESSES);
    // SAFETY: only called on the one CPU in kernel mode with IRQs masked.
    unsafe {
        let start = (&raw mut child_pt)
            .cast::<u64>()
            .add(slot * kernelwiz::image::PAGES);
        for i in 0..TABLES {
            (&raw mut pd)
                .cast::<u64>()
                .add(FIRST + i)
                .write_volatile(start.add(i * 512) as u64 | 7);
        }
        core::arch::asm!("mov {tmp}, cr3", "mov cr3, {tmp}",tmp=out(reg) _,options(nostack,preserves_flags));
    }
}

fn execute(image: &mut Image) -> u64 {
    prepare_tables(image);
    let stack = image.base
        + match image.kind {
            Kind::Linux => image.stack_pointer(),
            Kind::Windows => SIZE - 40,
            Kind::Mac => SIZE - 48,
        } as u64;
    let id = PID.fetch_add(1, Ordering::Relaxed) + 1;
    USED.store(0, Ordering::Relaxed);
    linux::reset(image);
    let kind = image.kind;
    let entry = image.entry;
    CURRENT.store(image, Ordering::Release);
    // SAFETY: the saved image remains on the suspended kernel stack. Calls
    // inspect it only while ring 3 is stopped. No caller-supplied entry point.
    let result = unsafe {
        enter_child(
            entry,
            stack,
            if image.pie() {
                2
            } else {
                u64::from(kind == Kind::Mac)
            },
        )
    };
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
mod windows;
pub fn service(f: &mut Frame) -> u64 {
    // SAFETY: dispatch observed CURRENT on the only CPU. execute clears it
    // before the Image can be dropped. User code is suspended for this call.
    let img = unsafe { &mut *CURRENT.load(Ordering::Acquire) };
    if img.range(f.rip, 1, X).is_none() {
        return 0x403;
    }
    if img.display {
        return linux::threads::dispatch(img, f);
    }
    syscall(img, f)
}

fn syscall(img: &mut Image, f: &mut Frame) -> u64 {
    if img.kind == Kind::Windows && (0x7000..=0x7003).contains(&f.nr) {
        f.nr = windows::call(img, f).unwrap_or(if f.nr == 0x7001 { u64::MAX } else { 0 });
        return 0;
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
                            backing(img).add(range.start),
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
    let mut img = Image::probe();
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
