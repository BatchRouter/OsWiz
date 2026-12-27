//! Expose this board's *own* pre-boot allocation on the outer QEMU display.
//! Parent firmware configuration is never made accessible to either guest.
use super::*;

const START: usize = FLASH + SIZE + 32 * 4096;
const _: () = assert!(START + 4096 <= FLASH + 5 * M && START < u32::MAX as usize);

pub(super) fn attach(base: usize) -> Result<(), ()> {
    if !base.is_multiple_of(4096) || !(M..=B_BYTES - 3 * M).contains(&base) {
        return Err(());
    }
    let selector = optical::ramfb().ok_or(())?;
    // SAFETY: this reserved page follows the device pages and precedes
    // optical scratch. It is not mapped in either nested address space.
    // The device reads 28 configuration bytes and clears the control word.
    let slot = (ALIAS + START) as *mut u32;
    {
        let request = unsafe { slice::from_raw_parts_mut(slot.cast::<u8>(), 44) };
        let write_select = (u32::from(selector) << 16) | 0x18;
        put(request, 0, write_select.to_be_bytes());
        put(request, 4, 28u32.to_be_bytes());
        put(request, 8, ((START + 16) as u64).to_be_bytes());
        put(request, 16, ((RAM_B + base) as u64).to_be_bytes());
        put(request, 24, u32::from_le_bytes(*b"XR24").to_be_bytes());
        put(request, 28, [0; 4]);
        put(request, 32, 1024u32.to_be_bytes());
        put(request, 36, 768u32.to_be_bytes());
        put(request, 40, 4096u32.to_be_bytes());
    }
    // SAFETY: only in the pinned outer QEMU machine after detecting its
    // DMA interface. The low half triggers a single fw_cfg write. The
    // guest can choose neither the target file nor the descriptor address.
    unsafe {
        asm!("out dx, eax", in("dx") 0x514u16, in("eax") 0u32, options(nostack));
        asm!("out dx, eax", in("dx") 0x518u16, in("eax") (START as u32).to_be(), options(nostack));
        for _ in 0..100_000 {
            match u32::from_be(slot.read_volatile()) {
                0 => {
                    line!("KW_EFI_VIDEO ramfb=1024x768 format=XR24");
                    return Ok(());
                }
                1 => return Err(()),
                _ => core::hint::spin_loop(),
            }
        }
    }
    Err(())
}
