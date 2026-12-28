//! A single Data Hub record for the fixture's front-side bus clock.
//! Sample the virtual TSC for 50 ms. The factor of four is specific to
//! this Penryn fixture and is not a general CPU frequency detector.
use super::*;
const HUB: Guid = guid!("ae80d021-618e-11d4-bcd7-0080c73c8881");
const CPU: Guid = guid!("26fdeb7e-b8af-4ccf-aa97-02633ce48ca7");
const PLATFORM: Guid = guid!("64517cc8-6561-4051-b03c-5964b60f4c7a");
#[repr(C)]
struct Hub {
    log: unsafe extern "efiapi" fn(Ptr, *const Guid, *const Guid, u64, Ptr, u32) -> Status,
    get: unsafe extern "efiapi" fn(Ptr, *mut u64, *mut Ptr, *mut Ptr) -> Status,
    reg: unsafe extern "efiapi" fn(Ptr, Ptr, usize, u64, *const Guid) -> Status,
    unregister: unsafe extern "efiapi" fn(Ptr, Ptr) -> Status,
}
#[repr(C)]
struct Record {
    version: u16,
    hdr: u16,
    len: u32,
    ty: Guid,
    owner: Guid,
    class: u64,
    time: [u8; 16],
    count: u64,
    sub: [u8; 16],
    key_size: u32,
    val_size: u32,
    key: [u16; 13],
    value: [u8; 8],
}
// Record length excludes the trailing alignment padding in Record.
const _: () = assert!(core::mem::offset_of!(Record, value) + 8 == 130);
static mut DATA: Record = Record {
    version: 256,
    hdr: 72,
    len: 130,
    ty: CPU,
    owner: PLATFORM,
    class: 4,
    time: [0; 16],
    count: 1,
    sub: [0; 16],
    key_size: 26,
    val_size: 8,
    key: [0; 13],
    value: [0; 8],
};
static TABLE: Hub = Hub {
    log,
    get,
    reg,
    unregister,
};
unsafe extern "efiapi" fn log(
    _: Ptr,
    _: *const Guid,
    _: *const Guid,
    _: u64,
    _: Ptr,
    _: u32,
) -> Status {
    Status::UNSUPPORTED
}
unsafe extern "efiapi" fn reg(_: Ptr, _: Ptr, _: usize, _: u64, _: *const Guid) -> Status {
    Status::UNSUPPORTED
}
unsafe extern "efiapi" fn unregister(_: Ptr, _: Ptr) -> Status {
    Status::NOT_FOUND
}
unsafe extern "efiapi" fn get(_: Ptr, count: *mut u64, filter: *mut Ptr, out: *mut Ptr) -> Status {
    if count.is_null() || out.is_null() {
        return Status::INVALID_PARAMETER;
    }
    if !filter.is_null() || *count > 1 {
        return Status::NOT_FOUND;
    }
    *out = (&raw mut DATA).cast();
    *count = 0;
    Status::SUCCESS
}
pub unsafe fn install(ctx: &Boot) -> Result<()> {
    let bs = &*ctx.bs;
    let mut h = null_mut();
    let tick = core::arch::x86_64::_rdtsc();
    ok((bs.stall)(50_000))?;
    let hz = core::arch::x86_64::_rdtsc()
        .checked_sub(tick)
        .and_then(|delta| delta.checked_mul(20))
        .filter(|hz| *hz >= 4)
        .ok_or(Status::DEVICE_ERROR)?;
    DATA.value = (hz / 4).to_le_bytes();
    for (i, c) in "FSBFrequency".encode_utf16().enumerate() {
        DATA.key[i] = c
    }
    ok((bs.install_protocol_interface)(
        &mut h,
        &HUB,
        InterfaceType::NATIVE_INTERFACE,
        (&TABLE as *const Hub).cast(),
    ))?;
    ctx.say("OSWIZ_EFI Bus frequency published");
    Ok(())
}
