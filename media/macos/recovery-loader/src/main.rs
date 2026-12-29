//! One-shot smoke loader for the private 2 GiB QEMU Penryn TCG fixture.
//! The launcher fixes the machine, RAM and media. CPUID is a guard against
//! accidental execution elsewhere, not a way to authenticate the VM or disc.
//! Trust OVMF's handle database, device path allocations and callback ABI.
//! No filesystem writes or image patching. The two paths are fixed below.
#![no_std]
#![no_main]
use core::{
    ffi::c_void,
    mem::{size_of, size_of_val},
    ptr::{null, null_mut},
    slice,
};
use uefi_raw::protocol::{
    block::BlockIoProtocol as Block, console::GraphicsOutputProtocol as Gop,
    device_path::DevicePathProtocol as Path, file_system::SimpleFileSystemProtocol as Fs,
    loaded_image::LoadedImageProtocol as Loaded,
};
use uefi_raw::table::{
    boot::{BootServices, InterfaceType},
    system::SystemTable,
};
use uefi_raw::{guid, Boolean, Guid, Handle, Status};
type Result<T> = core::result::Result<T, Status>;
type Ptr = *mut c_void;
mod clock;
mod display;

const VOLUME_BYTES: u64 = 2_009_862_144;
#[cfg(not(any(feature = "serial-diagnostics", feature = "recovery-console")))]
const ARGUMENTS: &[u8] = b"boot.efi -v debug=0x100\0";
// Opt in only on the private Sierra fixture. Keep the graphical console verbose.
#[cfg(all(feature = "serial-diagnostics", not(feature = "recovery-console")))]
const ARGUMENTS: &[u8] = b"boot.efi -v debug=0x108 serial=1\0";
// Sierra's single-user prompt is on the emulated display only when the
// console has not been redirected to the serial diagnostics ring.
#[cfg(feature = "recovery-console")]
const ARGUMENTS: &[u8] = b"boot.efi -v -s debug=0x100\0";
#[cfg(all(feature = "serial-diagnostics", feature = "recovery-console"))]
compile_error!("choose either the display console or serial diagnostics");
// LoadImage does not take ownership of load options. Retain them even
// if StartImage fails before unloading the child.
static OPTIONS: [u16; ARGUMENTS.len()] = {
    let mut value = [0; ARGUMENTS.len()];
    let mut i = 0;
    while i < value.len() {
        value[i] = ARGUMENTS[i] as u16;
        i += 1
    }
    value
};

unsafe extern "efiapi" fn on_exit(_: Ptr, _: Ptr) {
    for b in b"OSWIZ_EFI EXIT_BOOT_SERVICES\r\n" {
        core::arch::asm!("out dx, al", in("dx") 0x3f8u16, in("al") *b, options(nomem, nostack, preserves_flags));
    }
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    loop {
        core::hint::spin_loop()
    }
}
struct Boot {
    sys: *mut SystemTable,
    bs: *const BootServices,
    image: Handle,
}
fn ok(s: Status) -> Result<()> {
    if s.is_error() {
        Err(s)
    } else {
        Ok(())
    }
}
impl Boot {
    fn say(&self, s: &str) {
        let mut msg = [0u16; 126];
        for (out, ch) in msg.iter_mut().take(123).zip(s.encode_utf16()) {
            *out = ch
        }
        let len = s.encode_utf16().count().min(123);
        msg[len] = 13;
        msg[len + 1] = 10;
        unsafe {
            let c = (*self.sys).stdout;
            if c.is_null() {
                return;
            }
            let _ = ((*c).output_string)(c, msg.as_ptr());
        }
    }
    unsafe fn get(&self, h: Handle, g: &Guid) -> Result<Ptr> {
        if h.is_null() {
            return Err(Status::INVALID_PARAMETER);
        }
        let mut p = null_mut();
        ok(((*self.bs).handle_protocol)(h, g, &mut p))?;
        if p.is_null() {
            Err(Status::NOT_FOUND)
        } else {
            Ok(p)
        }
    }
    unsafe fn list(&self, g: &Guid) -> Result<impl Iterator<Item = Handle>> {
        let mut list = [null_mut(); 64];
        let mut len = size_of_val(&list);
        ok(((*self.bs).locate_handle)(
            2, // ByProtocol
            g,
            null(),
            &mut len,
            list.as_mut_ptr(),
        ))?;
        if len > size_of_val(&list) || !len.is_multiple_of(size_of::<Handle>()) {
            return Err(Status::BAD_BUFFER_SIZE);
        }
        let count = len / size_of::<Handle>();
        if list[..count].iter().any(|h| h.is_null()) {
            return Err(Status::INVALID_PARAMETER);
        }
        Ok(list.into_iter().take(count))
    }
    unsafe fn run(&self, device: Handle, file: &str, opts: Option<&'static [u16]>) -> Result<()> {
        let path = self.get(device, &Path::GUID)? as *const u8;
        let mut data = [0u8; 1024];
        let mut at = 0;
        loop {
            if at + 4 > data.len() {
                return Err(Status::BAD_BUFFER_SIZE);
            }
            let h = slice::from_raw_parts(path.add(at), 4);
            // Only a single complete device path is supported.
            if h[0] == 0x7f {
                if h != [0x7f, 0xff, 4, 0] {
                    return Err(Status::UNSUPPORTED);
                }
                break;
            }
            let n = u16::from_le_bytes([h[2], h[3]]) as usize;
            if n < 4 || at + n > data.len() {
                return Err(Status::BAD_BUFFER_SIZE);
            }
            data[at..at + n].copy_from_slice(slice::from_raw_parts(path.add(at), n));
            at += n;
        }
        // The fixed file names are ASCII. Reserve the entire UTF-16 node,
        // its terminator and the end node before writing any part of it.
        if file.len() > data.len() || !file.is_ascii() || file.as_bytes().contains(&0) {
            return Err(Status::INVALID_PARAMETER);
        }
        let n = 4 + 2 * (file.len() + 1);
        if at + n + 4 > data.len() {
            return Err(Status::BAD_BUFFER_SIZE);
        }
        let [lo, hi] = (n as u16).to_le_bytes();
        data[at..at + 4].copy_from_slice(&[4, 4, lo, hi]);
        for (i, b) in file.bytes().enumerate() {
            data[at + 4 + 2 * i] = b;
        }
        at += n;
        data[at..at + 4].copy_from_slice(&[0x7f, 0xff, 4, 0]);
        let mut child = null_mut();
        ok(((*self.bs).load_image)(
            Boolean::FALSE,
            self.image,
            data.as_ptr().cast(),
            null(),
            0,
            &mut child,
        ))?;
        if child.is_null() {
            return Err(Status::LOAD_ERROR);
        }
        if let Some(args) = opts {
            let proto = match self.get(child, &Loaded::GUID) {
                Ok(p) => p.cast::<Loaded>(),
                Err(status) => {
                    let _ = ((*self.bs).unload_image)(child);
                    return Err(status);
                }
            };
            (*proto).load_options = args.as_ptr().cast();
            (*proto).load_options_size =
                u32::try_from(size_of_val(args)).map_err(|_| Status::BAD_BUFFER_SIZE)?;
            self.say("OSWIZ_EFI Starting original boot.efi");
        }
        ok(((*self.bs).start_image)(child, null_mut(), null_mut()))
    }
    unsafe fn target(&self) -> Result<Handle> {
        let mut target: Handle = null_mut();
        for h in self.list(&Block::GUID)? {
            let blk = self.get(h, &Block::GUID)? as *mut Block;
            let m = (*blk).media;
            if !m.is_null()
                && (*m).media_present == Boolean::TRUE
                && [512, 2048].contains(&(*m).block_size)
                && (*m)
                    .last_block
                    .checked_add(1)
                    .and_then(|n| n.checked_mul(u64::from((*m).block_size)))
                    == Some(VOLUME_BYTES)
            {
                if (*m).read_only != Boolean::TRUE {
                    self.say("volume writable");
                    return Err(Status::WRITE_PROTECTED);
                }
                if !target.is_null() {
                    return Err(Status::INVALID_PARAMETER);
                }
                target = h;
            }
        }
        if target.is_null() {
            self.say("No recovery disc");
            return Err(Status::NOT_FOUND);
        }
        Ok(target)
    }

    unsafe fn boot(&self) -> Result<()> {
        let bs = &*self.bs;
        ok((bs.set_watchdog_timer)(0, 0, 0, null()))?;
        self.say("OsWiz / Intel recovery disc");
        let dev = (*(self.get(self.image, &Loaded::GUID)? as *mut Loaded)).device_handle;
        self.run(dev, "\\HFS.EFI", None)?;
        self.say("OSWIZ_EFI HFS loaded");
        clock::install(self)?;
        let target = self.target()?;
        // An already-connected controller can reject reconnection. Require
        // SimpleFileSystem on this exact handle in either case.
        let _ = (bs.connect_controller)(target, null(), null(), Boolean::TRUE);
        self.get(target, &Fs::GUID)?;
        self.say("OSWIZ_EFI Recovery volume readable");
        display::install(self)?;
        let mut evt = null_mut();
        use uefi_raw::table::boot::{EventType, Tpl};
        ok((bs.create_event)(
            EventType::SIGNAL_EXIT_BOOT_SERVICES,
            Tpl::NOTIFY,
            Some(on_exit),
            null_mut(),
            &mut evt,
        ))?;
        let result = self.run(
            target,
            "\\System\\Library\\CoreServices\\boot.efi",
            Some(&OPTIONS),
        );
        let _ = (bs.close_event)(evt);
        result
    }
}
fn is_tcg() -> bool {
    use core::arch::x86_64::__cpuid;
    if __cpuid(1).ecx & (1 << 31) == 0 {
        return false;
    }
    let vendor = __cpuid(0x40000000);
    vendor.ebx.to_le_bytes() == *b"TCGT"
        && vendor.ecx.to_le_bytes() == *b"CGTC"
        && vendor.edx.to_le_bytes() == *b"GTCG"
}

/// # Safety
/// Called once by OVMF with a live image handle, system table and boot services.
#[no_mangle]
pub unsafe extern "efiapi" fn efi_main(image: Handle, sys: *mut SystemTable) -> Status {
    if !is_tcg() {
        return Status::UNSUPPORTED;
    }
    if image.is_null() || sys.is_null() || (*sys).boot_services.is_null() {
        return Status::INVALID_PARAMETER;
    }
    let boot = Boot {
        image,
        sys,
        bs: (*sys).boot_services,
    };
    match boot.boot() {
        Ok(()) => boot.say("Returned OK"),
        Err(s) => {
            let mut h = *b"Status: 0000000000000000";
            for i in 0..16 {
                h[23 - i] = b"0123456789ABCDEF"[(s.0 >> (i * 4)) & 15]
            }
            boot.say(core::str::from_utf8(&h).unwrap_or("EFI error"))
        }
    }
    // Firmware can still call our protocol tables or event callback.
    // Returning unloads this image. Keep it resident until VM shutdown.
    loop {
        let _ = ((*boot.bs).stall)(1_000_000);
    }
}
