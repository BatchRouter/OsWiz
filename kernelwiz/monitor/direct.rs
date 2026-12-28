//! Opt-in q35 boot with no second level of virtualization. KernelWiz
//! transfers ownership of the machine to the trusted Linux desktop.
use super::*;
use kernelwiz::direct::{COMMAND, ENTRY, IMAGE, INITRD, PARAMS};

global_asm!(include_str!("direct.S"), options(att_syntax));
unsafe extern "C" {
    fn handoff(entry: usize, params: usize) -> !;
}

pub(super) fn start(info: usize) -> Option<()> {
    let mut boot = media::boot_map(info)?;
    let module = media::payload(info)?;
    let (body, archive) = boot.load(module)?;
    // SAFETY: verified contiguous QEMU RAM through 1 GiB. The module
    // occupies 32..352 MiB and the boot page, command, kernel and archive
    // have disjoint ranges above it. Write via the supervisor NX alias.
    for (address, data) in [
        (PARAMS, boot.page.as_slice()),
        (PARAMS + 4096, COMMAND),
        (IMAGE, body),
        (INITRD, archive),
    ] {
        unsafe {
            core::ptr::copy_nonoverlapping(
                data.as_ptr(),
                (2048 * M + address) as *mut u8,
                data.len(),
            );
        }
    }
    line!(
        "KW_HANDOFF_LINUX entry={ENTRY:#x} initrd={} e820={}",
        archive.len(),
        boot.page[0x1e8]
    );
    // SAFETY: the assembly supplies the x86-64 Linux entry contract and
    // the validated relocatable kernel is loaded at its aligned address.
    unsafe { handoff(ENTRY, PARAMS) }
}
