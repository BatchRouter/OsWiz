#![no_std]
#![no_main]

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    hold()
}

fn hold() -> ! {
    loop {
        unsafe {
            core::arch::asm!("hlt", options(nomem, nostack));
        }
    }
}

type Status = usize;
#[repr(C)]
struct Console {
    reset: usize,
    print: extern "efiapi" fn(*mut Console, *const u16) -> Status,
    test_query_mode: [usize; 3],
    attribute: extern "efiapi" fn(*mut Console, usize) -> Status,
    clear: extern "efiapi" fn(*mut Console) -> Status,
}

#[repr(C)]
struct Services {
    header_and_services: [usize; 32],
    watchdog: extern "efiapi" fn(usize, u64, usize, *const u16) -> Status,
}

#[repr(C)]
pub struct System {
    header_and_input: [usize; 8],
    output: *mut Console,
    stderr_runtime: [usize; 3],
    boot: *mut Services,
}

// SAFETY: Invoked only by x86_64 UEFI after installing the system table,
// the boot services table and the simple text output protocol.
#[no_mangle]
pub unsafe extern "efiapi" fn efi_main(_: usize, system: *const System) -> ! {
    ((*(*system).boot).watchdog)(0, 0, 0, core::ptr::null());
    let out = (*system).output;
    ((*out).attribute)(out, 0x1f);
    ((*out).clear)(out);
    static MESSAGE: &[u16] = &[
        13, 10, 13, 10, 32, 32, 32, 32, 79, 115, 87, 105, 122, 32, 69, 70, 73, 32, 116, 101, 115,
        116, 13, 10, 13, 10, 32, 32, 32, 32, 83, 121, 110, 116, 104, 101, 116, 105, 99, 32, 109,
        101, 100, 105, 97, 13, 10, 0,
    ];
    ((*out).print)(out, core::ptr::read_volatile(&MESSAGE).as_ptr());
    hold()
}
