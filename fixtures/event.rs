#![no_std]
#![no_main]
// Windows x64 probe with no CRT or SDK dependencies.
use core::ffi::c_void;
type Handle = *mut c_void;
#[link(name = "kernel32", kind = "raw-dylib")]
unsafe extern "system" {
    fn CreateEventW(attr: Handle, manual: i32, initial: i32, name: *const u16) -> Handle;
    fn WaitForSingleObject(handle: Handle, millis: u32) -> u32;
    fn SetEvent(handle: Handle) -> i32;
    fn CloseHandle(handle: Handle) -> i32;
    fn GetStdHandle(which: u32) -> Handle;
    fn WriteFile(
        handle: Handle,
        buf: *const u8,
        len: u32,
        written: *mut u32,
        overlapped: Handle,
    ) -> i32;
    fn ExitProcess(code: u32) -> !;
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo<'_>) -> ! {
    unsafe { ExitProcess(90) }
}

#[unsafe(no_mangle)]
pub extern "system" fn start() -> ! {
    // All handles belong to this process. No pointers survive the synchronous calls.
    unsafe {
        let null = core::ptr::null_mut();
        let event = CreateEventW(null, 0, 0, core::ptr::null());
        if event.is_null()
            || WaitForSingleObject(event, 0) != 258
            || SetEvent(event) == 0
            || WaitForSingleObject(event, 0) != 0
            || WaitForSingleObject(event, 0) != 258
            || CloseHandle(event) == 0
        {
            ExitProcess(91)
        }
        let line = b"OSWIZ_PE_EVENT_OK\r\n";
        let mut written = 0;
        if WriteFile(
            GetStdHandle(-11i32 as u32),
            line.as_ptr(),
            line.len() as u32,
            &mut written,
            null,
        ) == 0
            || written != line.len() as u32
        {
            ExitProcess(92)
        }
        ExitProcess(37)
    }
}
