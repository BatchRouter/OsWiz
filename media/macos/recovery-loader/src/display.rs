//! Console mode and linear framebuffer adapters over OVMF graphics output.
use super::*;
use core::sync::atomic::{AtomicU32, Ordering};
const CONSOLE: Guid = guid!("f42f7782-012e-4c12-9956-49f94304f721");
#[repr(C)]
struct Controller {
    get: unsafe extern "efiapi" fn(*mut Self, *mut u32, *mut Boolean, *mut Boolean) -> Status,
    set: unsafe extern "efiapi" fn(*mut Self, u32) -> Status,
    lock: unsafe extern "efiapi" fn(*mut Self, *const u16) -> Status,
    mode: AtomicU32,
}
unsafe extern "efiapi" fn read_mode(
    c: *mut Controller,
    out: *mut u32,
    graphics: *mut Boolean,
    locked: *mut Boolean,
) -> Status {
    if c.is_null() || out.is_null() {
        return Status::INVALID_PARAMETER;
    }
    *out = CONTROLS.mode.load(Ordering::Relaxed);
    if !graphics.is_null() {
        *graphics = Boolean::TRUE
    }
    if !locked.is_null() {
        *locked = Boolean::FALSE
    }
    Status::SUCCESS
}
unsafe extern "efiapi" fn write_mode(c: *mut Controller, m: u32) -> Status {
    if c.is_null() {
        return Status::INVALID_PARAMETER;
    }
    if m > 1 {
        return Status::UNSUPPORTED;
    }
    CONTROLS.mode.store(m, Ordering::Relaxed);
    Status::SUCCESS
}
unsafe extern "efiapi" fn lock(_: *mut Controller, _: *const u16) -> Status {
    Status::UNSUPPORTED
}
static CONTROLS: Controller = Controller {
    get: read_mode,
    set: write_mode,
    lock,
    mode: AtomicU32::new(0),
};
#[repr(C)]
struct Fb {
    info: unsafe extern "efiapi" fn(
        *mut Fb,
        *mut u64,
        *mut u32,
        *mut u32,
        *mut u32,
        *mut u32,
        *mut u32,
    ) -> Status,
    gop: *mut Gop,
}
const FRAME: Guid = guid!("e316e100-0751-4c49-9056-486c7e472903");
unsafe extern "efiapi" fn fb_info(
    this: *mut Fb,
    base: *mut u64,
    size: *mut u32,
    stride: *mut u32,
    w: *mut u32,
    h: *mut u32,
    depth: *mut u32,
) -> Status {
    if this.is_null()
        || base.is_null()
        || [size, stride, w, h, depth].iter().any(|out| out.is_null())
    {
        return Status::INVALID_PARAMETER;
    }
    let g = (*this).gop;
    if g.is_null() || (*g).mode.is_null() {
        return Status::NOT_READY;
    }
    let m = &*(*g).mode;
    if m.info.is_null() || m.frame_buffer_base == 0 || m.frame_buffer_size > u32::MAX as usize {
        return Status::UNSUPPORTED;
    }
    let i = &*m.info;
    if i.pixel_format.0 > 1 || i.pixels_per_scan_line > u32::MAX / 4 {
        return Status::UNSUPPORTED;
    }
    let row_bytes = i.pixels_per_scan_line * 4;
    if i.horizontal_resolution == 0
        || i.vertical_resolution == 0
        || i.pixels_per_scan_line < i.horizontal_resolution
        || u64::from(row_bytes) * u64::from(i.vertical_resolution) > m.frame_buffer_size as u64
        || m.frame_buffer_base
            .checked_add(m.frame_buffer_size as u64)
            .is_none()
    {
        return Status::UNSUPPORTED;
    }
    *base = m.frame_buffer_base;
    *size = m.frame_buffer_size as u32;
    *stride = row_bytes;
    *w = i.horizontal_resolution;
    *h = i.vertical_resolution;
    *depth = 32;
    Status::SUCCESS
}
static mut FB: Fb = Fb {
    info: fb_info,
    gop: null_mut(),
};

// The firmware owns the GOP. This single-boot application keeps its protocol
// tables resident and never replaces an existing display on stdout.
pub(super) unsafe fn install(ctx: &Boot) -> Result<()> {
    let bs = &*ctx.bs;
    let mut stdout = (*ctx.sys).stdout_handle;
    if stdout.is_null() {
        return Err(Status::NOT_READY);
    }
    if ctx.get(stdout, &Gop::GUID).is_err() {
        ctx.say("OSWIZ_EFI Adding display GOP to stdout");
        let gop = ctx.list(&Gop::GUID)?.next().ok_or(Status::NOT_FOUND)?;
        let proto = ctx.get(gop, &Gop::GUID)?;
        ok((bs.install_protocol_interface)(
            &mut stdout,
            &Gop::GUID,
            InterfaceType::NATIVE_INTERFACE,
            proto,
        ))?;
    } else {
        ctx.say("OSWIZ_EFI Console already has GOP")
    }
    if ctx.get(stdout, &CONSOLE).is_err() {
        ok((bs.install_protocol_interface)(
            &mut stdout,
            &CONSOLE,
            InterfaceType::NATIVE_INTERFACE,
            (&CONTROLS as *const Controller).cast(),
        ))?;
        ctx.say("OSWIZ_EFI Console control installed");
    }
    for c in ctx.list(&Gop::GUID)? {
        let gop = ctx.get(c, &Gop::GUID)? as *mut Gop;
        if !(*gop).mode.is_null() && (*(*gop).mode).frame_buffer_base != 0 {
            FB.gop = gop;
            ok((bs.install_protocol_interface)(
                &mut stdout,
                &FRAME,
                InterfaceType::NATIVE_INTERFACE,
                (&raw const FB).cast(),
            ))?;
            ctx.say("OSWIZ_EFI Framebuffer ready");
            return Ok(());
        }
    }

    Err(Status::NOT_FOUND)
}
