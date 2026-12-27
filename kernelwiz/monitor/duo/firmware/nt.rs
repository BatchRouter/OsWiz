//! Opt-in checkpoint after the firmware notification has returned.
//! Configuration only. No interrupt delivery or Windows installer actions.
use super::*;
use kernelwiz::bootstage::{Stage, identify};

#[derive(Default)]
pub(super) struct Probe {
    controller: kernelwiz::ioapic::IoApic,
    bridge: bool,
    identified: bool,
    version: bool,
    id: bool,
}
impl Probe {
    pub(super) fn bridge(&mut self) {
        if !self.bridge {
            self.bridge = true;
            line!("KW_NT_PCI bridge=8086 config=private");
        }
    }
    pub(super) fn access(&mut self, vm: &mut Machine) -> Result<bool, ()> {
        use kernelwiz::mmio::Transfer;
        let ip = get(vm.ctl, RIP);
        let info = get(vm.ctl, INFO1);
        let gpa = get(vm.ctl, INFO2);
        let cr3 = get(vm.ctl, 0x550);
        if !self.bridge || !matches!(info, 0x1_0000_0004 | 0x1_0000_0006)
            || get(vm.ctl, 0x548) & 0x1000 != 0 // 4-level guest paging
            || get(vm.ctl, 0x4d0) & 0x400 == 0 // EFER.LMA
            || vm.ctl[0x4cb] & 3 != 0 || ip >> 47 != 0x1ffff
        {
            return Err(());
        }
        // Map architectural numbers to the context used by enter.S.
        // RAX and RSP are saved by VMRUN, not the assembly trampoline.
        let mut regs = [0u64; 16];
        const SLOTS: [usize; 16] = [0, 1, 2, 0, 0, 3, 13, 4, 5, 6, 7, 8, 9, 10, 11, 12];
        for i in 0..16 {
            regs[i] = match i {
                0 => get(vm.ctl, RAX),
                4 => get(vm.ctl, 0x5d8),
                _ => vm.regs[SLOTS[i]],
            };
        }
        // SAFETY: the single guest vCPU is stopped. Only read within
        // the RAM backing of this slot, never host or unbounded memory.
        let ram = unsafe { slice::from_raw_parts((ALIAS + RAM_B) as *const u8, B_BYTES) };
        let op = kernelwiz::bootstage::device_access(ram, cr3, ip, &regs, gpa, info & 2 != 0)
            .ok_or(())?;
        let offset = (gpa & 0xfff) as usize;
        let selector = self.controller.selector();
        if !self.identified {
            if offset != 0
                || op.transfer != Transfer::Store(1)
                || identify(ram, cr3, ip) != Some(Stage::Ntoskrnl)
            {
                return Err(());
            }
            self.identified = true;
            line!("KW_NT_EXEC image=ntoskrnl.exe cpl=0 device=ioapic");
        }
        let mut done = false;
        match op.transfer {
            Transfer::Store(value) => self.controller.write(offset, value).ok_or(())?,
            Transfer::Load(i) => {
                let value = self.controller.read(offset).ok_or(())?;
                match (offset, selector, value) {
                    (0x10, 1, 0x0017_0020) => self.version = true,
                    (0x10, 0, 0x0100_0000) if self.version => self.id = true,
                    (0x10, 0x10, 0x0001_0000) if self.id => {
                        if identify(ram, cr3, ip) != Some(Stage::Ntoskrnl) {
                            return Err(());
                        }
                        done = true;
                    }
                    _ => (),
                }
                match i {
                    0 => qword(vm.ctl, RAX, value as u64),
                    4 => qword(vm.ctl, 0x5d8, value as u64),
                    _ => vm.regs[SLOTS[i]] = value as u64,
                }
            }
        }
        qword(vm.ctl, RIP, op.next_ip);
        if done {
            line!("KW_NT_IOAPIC version=0x20 id=1 pins=24 stop=pin0-read");
        }
        Ok(done)
    }
}
