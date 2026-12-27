//! Two trusted guests cooperatively yield at a userspace OUT. Only one
//! runs at a time. The PIC, PIT, RTC and UART belong to the foreground
//! Linux instance. There is deliberately no asynchronous preemption here.
use super::*;

use super::duo::{ALIAS, CONTROL_B, RAM_B, firmware};
const ID: usize = 0x5780;
const SEND: usize = ID + 4;
const RECV: usize = ID + 8;
const FINISH: usize = ID + 12;
const STOP: u32 = 0x5aa5ffff;
const UEFI: u32 = 0x55454649;

impl Machine {
    fn start_linux(&mut self, ram: &mut [u8], src: &[u8]) -> bool {
        Machine::tables(ram);
        if !linux::prepare(src, ram, self.asid as u8) {
            return false;
        }
        self.reset(linux::IMAGE + 512, true);
        self.init_fx();
        self.regs[13] = linux::PARAMS as u64;
        true
    }
}

struct Guest {
    vm: Machine,
    uart: linux::Uart,
    inbox: Option<u32>,
    identified: bool,
    completed: bool,
}

impl Guest {
    fn new(vm: Machine) -> Self {
        Self {
            vm,
            uart: linux::Uart::new(false),
            inbox: None,
            identified: false,
            completed: false,
        }
    }
    fn run(&mut self) -> Result<Option<u32>, ()> {
        for _ in 0..200000u32 {
            if self.vm.switch() != 0x7b {
                self.vm.detail();
                return Err(());
            }
            let c = &mut self.vm.ctl;
            let info = get(c, INFO1);
            let port = (info >> 16) as usize;
            let next = get(c, INFO2);
            if !(ID..FINISH + 4).contains(&port) {
                if self.uart.io(c)? {
                    self.completed = true;
                }
                qword(c, RIP, next);
                continue;
            }
            if info & 0x7c != 0x40 || c[0x4cb] != 3 || next != get(c, RIP) + 1 {
                line!(
                    "KW_PAIR_BAD_IO port={port:#x} info={info:#x} cpl={}",
                    c[0x4cb]
                );
                return Err(());
            }
            qword(c, RIP, next);
            match (port, info & 1) {
                (FINISH, 0)
                    if self.identified
                        && self.inbox.is_none()
                        && self.completed
                        && get(c, RAX) as u32 == 0x444f4e00 | self.vm.asid =>
                {
                    return Ok(None);
                }
                (ID, 1) if !self.identified => {
                    self.identified = true;
                    qword(c, RAX, 0x4b570000 | self.vm.asid as u64);
                }
                (SEND, 0) if self.identified && self.inbox.is_none() => {
                    return Ok(Some(get(c, RAX) as u32));
                }
                (RECV, 1) if self.identified => {
                    let word = self.inbox.take().ok_or(())?;
                    qword(c, RAX, word as u64);
                }
                _ => return Err(()),
            }
        }
        Err(())
    }
}

fn relay(mut first: Guest, mut second: Guest) -> Result<(), ()> {
    for round in 1..=8u32 {
        let request = first.run()?.ok_or(())?;
        if request != 0x5aa50000 | round {
            return Err(());
        }
        second.inbox = Some(request);
        let response = second.run()?.ok_or(())?;
        if response != 0xcafe0000 | (round * round) {
            return Err(());
        }
        first.inbox = Some(response);
        line!("KW_PAIR_RPC round={round} request={request:#x} reply={response:#x}");
    }
    if first.run()? != Some(STOP) {
        return Err(());
    }
    second.inbox = Some(STOP);
    if second.run()?.is_some() || !second.completed || second.inbox.is_some() {
        return Err(());
    }
    line!("KW_PAIR_EXIT slot=2");
    if first.run()?.is_some() || !first.completed || first.inbox.is_some() {
        return Err(());
    }
    line!("KW_PAIR_EXIT slot=1");
    line!("KW_PAIR_OK guests=2 rounds=8");
    Ok(())
}

pub(super) fn boot(mut vm: Machine, ram: &mut [u8], file: &[u8]) -> bool {
    if !duo::supported() {
        line!("KW_PAIR_REJECT require=xsave-off,two-asids");
        return false;
    }
    let mut peer = duo::secondary();
    let (src, flash) = if file[7] == 6 {
        if file.len() < 16 + firmware::SIZE {
            line!("KW_PAIR_REJECT firmware length");
            return false;
        }
        file.split_at(file.len() - firmware::SIZE)
    } else {
        (file, &[][..])
    };
    if !vm.start_linux(ram, src) {
        line!("KW_PAIR_REJECT primary");
        return false;
    }
    line!(
        "KW_PAIR_START ctl={CONTROL:#x}/{CONTROL_B:#x} ram={RAM:#x}/{RAM_B:#x} mib={} asids=1/2",
        LIMIT / M
    );
    let primary = Guest::new(vm);
    let result = if flash.is_empty() {
        // SAFETY: bounded RAM_B..RAM_B+LIMIT as checked above. This region
        // is private to the second guest for the entire run.
        let other = unsafe { slice::from_raw_parts_mut((ALIAS + RAM_B) as *mut u8, LIMIT) };
        if !peer.start_linux(other, src) {
            return false;
        }
        relay(primary, Guest::new(peer))
    } else {
        firmware_handoff(primary, peer, flash)
    };
    if result.is_err() {
        line!("KW_PAIR_FAILED");
    }
    result.is_ok()
}

fn firmware_handoff(mut linux: Guest, vm: Machine, flash: &[u8]) -> Result<(), ()> {
    if linux.run()? != Some(UEFI) {
        return Err(());
    }
    // Stop guest one's TSC while it is descheduled. The graphical loader
    // can occupy the only CPU for minutes. Charging that time to Linux
    // makes its watchdog report a lockup immediately on resumption.
    #[cfg(feature = "svm-board")]
    // SAFETY: single-CPU TCG fixture with RDTSC in the monitor.
    let paused = unsafe { core::arch::x86_64::_rdtsc() };
    firmware::exercise(vm, flash)?;
    #[cfg(feature = "svm-board")]
    {
        // SAFETY: same outer CPU and clock domain as the pause sample.
        let elapsed = unsafe { core::arch::x86_64::_rdtsc() }.wrapping_sub(paused);
        let offset = get(linux.vm.ctl, 0x50).wrapping_sub(elapsed);
        qword(linux.vm.ctl, 0x50, offset);
        line!("KW_EFI_TSC resumed=1");
    }
    linux.inbox = Some(firmware::FIRST_WRITE as u32);
    if linux.run()?.is_some() || !linux.completed || linux.inbox.is_some() {
        return Err(());
    }
    line!("KW_OVMF_OK linux_resumed=1");
    Ok(())
}
