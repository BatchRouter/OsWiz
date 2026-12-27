//! Bounded peripherals for the plain OVMF reader profile. No host input.
//! Only the serial manager probe sends input at the reviewed DVD prompt.
use super::*;

const START: bool = cfg!(feature = "svm-handoff");
const LOADING: &[u8] = b"Loading files...";
const PROMPT: &[u8] = b"Press any key to boot from CD or DVD";

#[derive(Default)]
pub(super) struct Devices {
    com: [u8; 8],
    cmos: [u8; 16],
    drives: [blk::Drive; 2],
    pm1: u32,
    seen: usize,
    debug: usize,
    pending: bool,
    delivered: bool,
    dots: u8,
    prompt_ended: bool,
    timer: bool,
    windows: usize,
    loading: usize,
}

impl Devices {
    pub(super) fn initialize(&mut self) -> Result<(), ()> {
        let cap = optical::capacity().ok_or(())?;
        self.drives[0].configure(None);
        self.drives[1].configure(Some(cap));
        // Deterministic BCD 2026-01-01. Static time is only for this probe.
        self.cmos = [0, 0, 0, 0, 0, 0, 5, 1, 1, 0x26, 0x26, 2, 0, 128, 0, 0];
        if WHOLE_WIM {
            line!("KW_EFI_FULL dvd={cap} ram_mib=1024");
        } else if MANAGER {
            line!("KW_EFI_MANAGER dvd={cap} ram_mib=1024");
        } else if START {
            line!("KW_EFI_HANDOFF dvd={cap}");
        } else {
            line!("KW_EFI_READER dvd={cap}");
        }
        Ok(())
    }

    fn trace(&mut self, b: u8) -> Result<(), ()> {
        if self.debug >= 1024 || !(b == b'\n' || (32..=126).contains(&b)) {
            return Err(());
        }
        if self.debug == 0 {
            // SAFETY: vCPU stopped, only this guest's normal RAM is read.
            let ram = unsafe { slice::from_raw_parts((ALIAS + RAM_B) as *const u8, B_BYTES) };
            let n = kernelwiz::efi::verify(ram).ok_or(())?;
            line!("KW_EFI_SERVICES crc=system,boot,runtime tables={n}");
        }
        crate::put(b);
        self.debug += 1;
        Ok(())
    }

    fn serial(&mut self, byte: u8) {
        if MANAGER && self.seen == PROMPT.len() {
            if !self.prompt_ended {
                if byte == b'.' {
                    // UART polling can discard the first keystroke. Permit
                    // one space per countdown dot for at most three dots,
                    // and retire input permanently on the first other byte.
                    if self.dots < 3 {
                        self.pending = true;
                        self.dots += 1;
                    }
                } else {
                    self.prompt_ended = true;
                    self.pending = false;
                }
            }
            if self.delivered && self.loading < LOADING.len() {
                if byte == LOADING[self.loading] {
                    self.loading += 1;
                    if self.loading == LOADING.len() {
                        line!("KW_EFI_COM1 Loading files...");
                    }
                } else {
                    self.loading = usize::from(byte == LOADING[0]);
                }
            }
            return;
        }
        if !START || self.debug == 0 || self.seen == PROMPT.len() {
            return;
        }
        if byte == PROMPT[self.seen] {
            self.seen += 1;
            if self.seen == PROMPT.len() {
                line!("KW_EFI_COM1 Press any key to boot from CD or DVD");
            }
        } else {
            self.seen = usize::from(byte == PROMPT[0]);
        }
    }

    pub(super) fn output(&mut self, port: u64, width: u64, value: u32, rtc: u8) -> Result<(), ()> {
        match (port, width) {
            (0x6000..=0x607f, _) => {
                let i = io_pages::drive(port, port & 63 == 16)?;
                self.drives[i].write(port, width, value)?;
            }
            (0xe9, 1) => self.trace(value as u8)?,
            (0x604, 2 | 4) => self.pm1 = value,
            (0x600 | 0x602, 2) => (),
            (0x3f8..=0x3ff, 1) => {
                self.com[(port - 0x3f8) as usize] = value as u8;
                if port == 0x3f8 && self.com[3] & 0x80 == 0 {
                    self.serial(value as u8);
                }
            }
            (0x2f8..=0x2ff | 0x60 | 0x64, 1) => (),
            (0x20 | 0x21 | 0xa0 | 0xa1 | 0x4d0 | 0x4d1 | 0x40..=0x43, 1) => (),
            // Registers C and D are read-only. In particular, writing D
            // must not clear the valid-RAM/time bit used by UEFI GetTime.
            (0x71, 1) if matches!(rtc, 12 | 13) => (),
            (0x71, 1) if rtc < 16 => self.cmos[rtc as usize] = value as u8,
            _ => return Err(()),
        }
        Ok(())
    }

    pub(super) fn input(&mut self, port: u64, width: u64, rtc: u8) -> Result<u32, ()> {
        match (port, width) {
            (0x6000..=0x607f, _) => self.drives[io_pages::drive(port, false)?].read(port, width),
            (0x604, 2 | 4) => Ok(self.pm1),
            (0x600 | 0x602, 2) => Ok(0),
            (0x3fd, 1) if self.pending => Ok(0x61),
            (0x3f8, 1) if self.com[3] & 0x80 == 0 && self.pending => {
                self.pending = false;
                if !self.delivered {
                    line!("KW_EFI_INPUT com1=space");
                    self.delivered = true;
                }
                Ok(32)
            }
            (0x3fd, 1) => Ok(0x60),
            (0x3fe, 1) => Ok(0xb0),
            (0x3fa, 1) => Ok(0xc1),
            (0x3f8..=0x3ff, 1) => Ok(self.com[(port - 0x3f8) as usize] as u32),
            (0x2f8..=0x2ff | 0x60 | 0x64 | 0x21 | 0xa1, 1) => Ok(255),
            (0x20 | 0xa0 | 0x4d0 | 0x4d1, 1) => Ok(0),
            (0x70, 1) => Ok(rtc as u32),
            (0x71, 1) if rtc == 0x32 => Ok(0x20),
            (0x71, 1) if rtc < 16 => Ok(self.cmos[rtc as usize] as u32),
            _ => Err(()),
        }
    }

    /// Model a bounded series of timer pulses after the DVD prompt, without
    /// host input. The cadence counts open interrupt windows in this
    /// pinned TCG fixture only. It does not reflect elapsed time.
    /// Require the firmware's enabled periodic APIC timer, an open
    /// interrupt window and no pending injection on this stopped vCPU.
    pub(super) fn progress(&mut self, vm: &mut Machine) -> Result<bool, ()> {
        if self.drives[1].wim_bytes == blk::TARGET {
            if !self.timer
                || !self.delivered
                || self.loading != LOADING.len()
                || self.drives[0].reads == 0
            {
                return Err(());
            }
            let crc = self.drives[1].wim_crc;
            if crc != blk::CHECKSUM {
                line!("KW_EFI_BAD_CRC crc={crc:08x}");
                return Err(());
            }
            if WHOLE_WIM {
                line!(
                    "KW_EFI_WIM lba=10688 bytes={} crc32={crc:08x} stop=file",
                    blk::TARGET
                );
            } else {
                line!("KW_EFI_WIM lba=10688 bytes={} stop=prefix", blk::TARGET);
            }
            return self.stop();
        }
        if (self.pending || self.delivered)
            && self.windows < 6000
            && get(vm.ctl, 0x570) & 512 != 0
            && get(vm.ctl, 0x68) & 1 == 0
        {
            self.windows += 1;
            // The DVD countdown can advance in only four open windows per
            // dot. Poll promptly during input, then reduce the tick rate.
            let initial = self.windows < 24 && self.windows % 4 == 1;
            if !initial && !self.windows.is_multiple_of(250) {
                return Ok(false);
            }
            // SAFETY: the serial prompt requires ECAM and APIC setup.
            // Slot 2 is stopped. This private APIC shadow is page zero
            // of the region immediately following its firmware.
            let page = unsafe { slice::from_raw_parts((ALIAS + FLASH + SIZE) as *const u8, 4096) };
            if get(page, 0x320) != 0x20020
                || get(page, 0xf0) & 0x100 == 0
                || get(page, 0x80) != 0
                || get(vm.ctl, 0xa8) & (1 << 31) != 0
            {
                return Err(());
            }
            qword(vm.ctl, 0xa8, 0x80000020);

            if !self.timer {
                self.timer = true;
                line!("KW_EFI_TIMER vector=32");
            }
        }
        Ok(false)
    }

    pub(super) fn finish(&self, code: u32) -> Result<bool, ()> {
        if MANAGER {
            return Err(());
        }
        let [a, b] = &self.drives;
        if self.debug == 0
            || a.reads == 0
            || b.reads == 0
            || if START {
                code != 0x12 || self.seen != PROMPT.len()
            } else {
                code != 0x10
            }
        {
            return Err(());
        }
        self.stop()
    }

    fn stop(&self) -> Result<bool, ()> {
        let [a, b] = &self.drives;
        line!("KW_EFI_STOP reader_reads={} dvd_reads={}", a.reads, b.reads);
        Ok(true)
    }
}
