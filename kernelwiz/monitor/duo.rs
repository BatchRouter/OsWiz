//! Independent guest CPU state for both two-slot lab profiles.
use super::*;

pub(super) mod firmware;
global_asm!(include_str!("context.S"), options(att_syntax));
unsafe extern "C" {
    fn svm_context(physical: usize, regs: *mut u64, alias: *mut u8);
}

pub(super) const CONTROL_B: usize = CONTROL + M;
pub(super) const RAM_B: usize = if MEDIA { 416 * M } else { 512 * M };
// The serial loader requires session_ram (at least 1760 MiB). A
// 1 GiB firmware slot plus its ROM and scratch ends below 1600 MiB.
// The desktop's Linux backing starts at 512 MiB and retains its own limit.
const MANAGER: bool = cfg!(feature = "svm-manager") && !MEDIA;
const SLOT_END: usize = if MEDIA {
    RAM
} else if MANAGER {
    1600 * M
} else {
    1024 * M
};
const B_BYTES: usize = if MANAGER {
    1024 * M
} else if MEDIA {
    64 * M
} else {
    LIMIT
};
pub(super) const ALIAS: usize = 2048 * M;
const _: () = assert!(CONTROL + CTL_BYTES <= CONTROL_B && CONTROL_B + CTL_BYTES < RAM);
const _: () = assert!(if MEDIA {
    CONTROL_B + CTL_BYTES <= 400 * M && RAM_B >= 416 * M && RAM_B + B_BYTES + 5 * M <= RAM
} else {
    RAM + LIMIT < RAM_B && RAM_B + B_BYTES + 5 * M <= SLOT_END
});

impl Machine {
    pub(super) fn init_fx(&mut self) {
        // Initial x87 control word and MXCSR. XSAVE is disabled in this lab.
        put(self.ctl, 0xb000, 0x037fu16.to_le_bytes());
        dword(self.ctl, 0xb018, 0x1f80);
    }
    pub(super) fn switch(&mut self) -> u64 {
        // SAFETY: private, aligned VMCB, extended state and physical pages
        // are permanently reserved for this CPU. Both pointers are valid
        // until VMEXIT, and no other vCPU or Rust code runs in the meantime.
        unsafe { svm_context(self.control, self.regs.as_mut_ptr(), self.ctl.as_mut_ptr()) };
        self.ctl[0x5c] = 0;
        get(self.ctl, EXIT)
    }
}

pub(super) fn supported() -> bool {
    __cpuid(1).ecx & (1 << 26) == 0 && __cpuid(0x8000000a).ebx > 2
}

pub(super) fn secondary() -> Machine {
    // SAFETY: both boot profiles checked contiguous memory at startup.
    // The control block is above slot 1 control and below the video shadow
    // or the first RAM backing. Created only once per boot.
    let ctl = unsafe { slice::from_raw_parts_mut((ALIAS + CONTROL_B) as *mut u8, CTL_BYTES) };
    Machine {
        ctl,
        regs: [0; 14],
        control: CONTROL_B,
        backing: RAM_B,
        asid: 2,
    }
}
