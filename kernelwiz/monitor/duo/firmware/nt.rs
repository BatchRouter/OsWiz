//! Opt-in checkpoint after the firmware notification has returned.
//! The HPET variant also delivers one routed timer edge in slot 2.
use super::*;
use crate::monitor::ports;
use kernelwiz::bootstage::{Stage, identify};

#[derive(Default)]
pub(super) struct Probe {
    #[cfg(feature = "svm-hpet")]
    hpet: kernelwiz::hpet::Hpet,
    #[cfg(feature = "svm-hpet")]
    stage: Clock,
    controller: kernelwiz::ioapic::IoApic,
    bridge: bool,
    pub(super) armed: bool,
    port: u16,
    timer: kernelwiz::timer::Timer,
    measured: bool,
    previous: Option<u32>,
    sampled: bool,
    armed_periodic: bool,
    identified: bool,
    version: bool,
    id: bool,
}
#[cfg(feature = "svm-hpet")]
#[derive(Default, PartialEq, Eq)]
enum Clock {
    #[default]
    Discover,
    Calibrated,
    Armed,
    Sent,
    Rearmed,
}

impl Probe {
    pub(super) fn arm(&mut self) -> Result<(), ()> {
        self.port = ports::pm_base().ok_or(())?;
        self.timer = kernelwiz::timer::Timer::new(ports::port_in(self.port));
        self.armed = true;
        Ok(())
    }

    pub(super) fn pm(&mut self, base: u32) -> u32 {
        self.timer.advance(ports::port_in(self.port));
        self.sampled = true;
        self.timer.pm(base)
    }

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
        #[cfg(feature = "svm-hpet")]
        if (0xfed00000..0xfed00400).contains(&gpa) {
            if !self.armed {
                return Err(());
            }
            self.timer.advance(ports::port_in(self.port));
            let now = self.timer.hpet_ticks();
            match op.transfer {
                Transfer::Store(value) => {
                    self.hpet.write(offset, value, now).ok_or(())?;
                    if offset == 0x108 {
                        if self.controller.legacy_clock().is_none() {
                            return Err(());
                        }
                        self.stage = match self.stage {
                            Clock::Calibrated => {
                                line!("KW_NT_HPET timer=0 legacy=1 width=32 gsi=2 vector=0xd1");
                                Clock::Armed
                            }
                            Clock::Armed => Clock::Armed,
                            Clock::Sent | Clock::Rearmed => Clock::Rearmed,
                            Clock::Discover => return Err(()),
                        };
                    }
                }
                Transfer::Load(i) => {
                    let value = u64::from(self.hpet.read(offset, now).ok_or(())?);
                    match i {
                        0 => qword(vm.ctl, RAX, value),
                        4 => qword(vm.ctl, 0x5d8, value),
                        _ => vm.regs[SLOTS[i]] = value,
                    }
                    // This checkpoint only delivers a pending edge at a guest
                    // counter read, after emulation. Never overwrite another
                    // event or inject through an interrupt shadow, IF or TPR.
                    if offset == 0xf0 && self.stage == Clock::Armed && self.hpet.pending(now) {
                        let vector = self.controller.legacy_clock().ok_or(())?;
                        if get(vm.ctl, 0x570) & 512 != 0
                            && get(vm.ctl, 0x68) & 1 == 0
                            && get(vm.ctl, 0xa8) & (1 << 31) == 0
                            && (get(vm.ctl, 0x60) & 15) < u64::from(vector >> 4)
                        {
                            self.hpet.delivered();
                            qword(vm.ctl, 0xa8, 0x80000000 | u64::from(vector));
                            self.stage = Clock::Sent;
                            line!("KW_NT_EDGE timer=0 vector=0xd1 pending=1");
                        }
                    }
                }
            }
            qword(vm.ctl, RIP, op.next_ip);
            return Ok(false);
        }
        if (0xfee00000..0xfee01000).contains(&gpa) {
            self.timer.advance(ports::port_in(self.port));
            let mut done = false;
            match op.transfer {
                Transfer::Store(value) => {
                    #[cfg(feature = "svm-hpet")]
                    if offset == 0xb0 {
                        if value != 0
                            || self.stage != Clock::Rearmed
                            || get(vm.ctl, 0xa8) & (1 << 31) != 0
                            || identify(ram, cr3, ip) != Some(Stage::Ntoskrnl)
                        {
                            return Err(());
                        }
                        qword(vm.ctl, RIP, op.next_ip);
                        line!("KW_NT_EOI image=ntoskrnl.exe rearmed=1 stop=first-ack");
                        return Ok(true);
                    }
                    self.timer.write(offset, value).ok_or(())?;
                    if matches!(offset, 0x380 | 0x320 | 0x3e0) && !(offset == 0x380 && value == 0) {
                        self.armed_periodic = self.timer.read(0x380) == Some(u32::MAX)
                            && self.timer.read(0x3e0) == Some(11)
                            && self.timer.read(0x320) == Some(0x300ff);
                        self.previous = None;
                        self.sampled = false;
                    }
                    if offset == 0x380 && value == 0 && self.measured && self.armed_periodic {
                        if identify(ram, cr3, ip) != Some(Stage::Ntoskrnl) {
                            return Err(());
                        }
                        done = true;
                    }
                }
                Transfer::Load(i) => {
                    let value = self.timer.read(offset).ok_or(())?;
                    if offset == 0x390 && self.armed_periodic {
                        if self.previous.is_some_and(|last| last > value) && self.sampled {
                            self.measured = true;
                        }
                        self.previous = Some(value);
                        self.sampled = false;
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
                #[cfg(feature = "svm-hpet")]
                {
                    if self.stage != Clock::Discover {
                        return Err(());
                    }
                    self.stage = Clock::Calibrated;
                    line!("KW_NT_CLOCK pm=24bit lapic=decreasing masked=1 continue=hpet");
                    return Ok(false);
                }
                #[cfg(not(feature = "svm-hpet"))]
                line!("KW_NT_CLOCK pm=24bit lapic=decreasing masked=1 stop=timer-disabled");
            }
            return Ok(done);
        }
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
                    (0x10, 0x10, 0x0001_0000) if self.id && !self.armed => {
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
            line!("KW_NT_IOAPIC version=0x20 id=1 pins=24 pin0=masked");
        }
        Ok(done)
    }
}
