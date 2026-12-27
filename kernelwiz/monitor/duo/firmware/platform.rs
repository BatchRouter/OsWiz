//! Q35 discovery for the secure DXE probe and optional plain UEFI reader.
//! Firmware port accesses never touch real devices.
use super::*;
use super::{
    board::{Board, TOP},
    config::Config,
    io_pages,
};

#[derive(Default)]
struct Pc {
    #[cfg(feature = "svm-reader")]
    reader: reader::Devices,
    board: Board,
    config: Config,
    pic: u8,
    apic: bool,
    rtc: u8,
    cpu: Option<u32>,
    present: bool,
    enumerated: bool,
    tick: u32,
    tpm_probed: bool,
    ecam: bool,
    #[cfg(feature = "svm-reader")]
    exited: bool,
    #[cfg(feature = "svm-nt")]
    nt: nt::Probe,
}

impl Pc {
    fn output(&mut self, vm: &mut Machine, port: u64, width: u64, value: u32) -> Result<(), ()> {
        #[cfg(feature = "svm-nt")]
        if self.exited && matches!(port, 0xcf8 | 0xcfc..=0xcff) {
            // SAFETY: stopped CPU and private shadows, never host PCI.
            let pages =
                unsafe { slice::from_raw_parts_mut((ALIAS + FLASH + SIZE) as *mut u8, 11 * 4096) };
            return kernelwiz::pciconfig::write(&mut self.board.address, pages, port, width, value);
        }
        match (port, width, value) {
            (0xcf8..=0xcff, _, _) if port == 0xcf8 || port >= 0xcfc => {
                self.board.write(vm, port, width, value)?
            }
            (0x92, 1, 2) => (),
            (0x21, 1, 0xff) => self.pic |= 1,
            (0xa1, 1, 0xff) => self.pic |= 2,
            (0x70, 1, _) => self.rtc = value as u8 & 127,
            (0x71, 1, 0) if !READER && self.rtc == 0xf => (),
            (0x510, 2, _) if self.apic && self.config.key.is_none() => {
                self.config.key = Some(value as u16)
            }
            (0xcd8, 4, 0 | 1) if self.config.ready() => self.cpu = Some(value),
            (0xcdd, 1, 0) if self.cpu == Some(0) => (),
            #[cfg(feature = "svm-reader")]
            _ if self.ecam || port == 0x71 => self.reader.output(port, width, value, self.rtc)?,
            _ => return Err(()),
        }
        Ok(())
    }

    fn input(&mut self, port: u64, width: u64) -> Result<u32, ()> {
        #[cfg(feature = "svm-nt")]
        if self.exited && matches!(port, 0xcf8 | 0xcfc..=0xcff) {
            // SAFETY: same private range as the write path above.
            let pages =
                unsafe { slice::from_raw_parts((ALIAS + FLASH + SIZE) as *const u8, 11 * 4096) };
            let result = kernelwiz::pciconfig::read(self.board.address, pages, port, width)?;
            if self.board.address == 0x80000000 && (port, width, result) == (0xcfc, 2, 0x8086) {
                self.nt.bridge();
            }
            return Ok(result);
        }
        let below_4g = ((B_BYTES / M - 16) * 16) as u16;
        match (port, width) {
            (0xcf8, 4) | (0xcfc..=0xcff, _) => self.board.read(port, width),
            (0x92, 1) => Ok(2),
            (0x71, 1) if matches!(self.rtc, 0xf | 0x5b..=0x5d) => Ok(0),
            (0x71, 1) if matches!(self.rtc, 0x34 | 0x35) => {
                Ok(below_4g.to_le_bytes()[(self.rtc - 0x34) as usize] as u32)
            }
            (0xcd8, 4) if self.cpu == Some(0) => Ok(0),
            (0xcdc, 1) if self.cpu == Some(0) => {
                self.present = true;
                Ok(1)
            }
            (0xce0, 4) if self.cpu == Some(1) && self.present && !self.enumerated => {
                self.enumerated = true;
                line!("KW_OVMF_CPU present=0 next_selector=1");
                Ok(0)
            }
            // Deterministic 24-bit ACPI PM timer, stepped per read. This
            // exercises delay loops only. It does not measure host time.
            (0x608, 4) if self.board.ready() => {
                #[cfg(feature = "svm-nt")]
                if self.nt.armed {
                    return Ok(self.nt.pm(self.tick));
                }
                self.tick = (self.tick + if READER { 1024 } else { 128 }) & 0x00ff_ffff;
                Ok(self.tick)
            }
            #[cfg(feature = "svm-reader")]
            _ if self.ecam || port == 0x71 => self.reader.input(port, width, self.rtc),
            _ => Err(()),
        }
    }

    fn verify_dxe(&self, vm: &Machine) -> Result<(), ()> {
        let cr3 = get(vm.ctl, 0x550);
        if !self.enumerated
            || !self.config.ready()
            || !self.ecam
            || !self.board.protected
            || !self.tpm_probed
            || cr3 == 0x800000
            || cr3 >= TOP as u64
            || !(0x1000000..TOP as u64).contains(&get(vm.ctl, RIP))
            || vm.ctl[0x7000 + TOP / (2 * M) * 8..0x7000 + B_BYTES / (2 * M) * 8]
                .iter()
                .any(|b| *b != 0)
        {
            return Err(());
        }
        // SAFETY: the firmware slot is stopped and all inspected addresses
        // are within its own ordinary RAM, below the protected region.
        let ram = unsafe { slice::from_raw_parts((ALIAS + RAM_B) as *const u8, TOP) };
        let count = kernelwiz::efi::verify(ram).ok_or(())?;
        line!("KW_OVMF_DXE crc=system,boot,runtime tables={count} stop=smi-enable-read");
        Ok(())
    }

    fn io(&mut self, vm: &mut Machine) -> Result<bool, ()> {
        let info = get(vm.ctl, INFO1);
        let port = info >> 16;
        let next = get(vm.ctl, INFO2);
        let acc = get(vm.ctl, RAX);
        let width = (info >> 4) & 7;
        if !matches!(width, 1 | 2 | 4) || !(1..=3).contains(&next.wrapping_sub(get(vm.ctl, RIP))) {
            return Err(());
        }
        let mask = (1u64 << (width * 8)) - 1;
        if port == 0x511 && info & 0x7d == 0x1d && self.apic {
            self.config.read(vm)?;
        } else if info & 12 != 0 {
            return Err(());
        } else if info & 1 == 0 {
            #[cfg(feature = "svm-reader")]
            if port == 0xf4 && width == 4 && self.ecam {
                #[cfg(feature = "svm-nt")]
                if acc as u32 == 0x14 && !self.exited && self.reader.handoff() {
                    self.exited = true;
                    line!("KW_NT_EXIT callback=1");
                    qword(vm.ctl, RIP, next);
                    return Ok(false);
                }
                return self.reader.finish(acc as u32);
            }
            self.output(vm, port, width, (acc & mask) as u32)?;
        } else if !READER && port == 0x630 && width == 4 {
            // Stop before answering. There is no SMI injection, SMM or
            // authenticated variable implementation in this machine yet.
            self.verify_dxe(vm)?;
            return Ok(true);
        } else {
            let result = self.input(port, width)?;
            let high = if width == 4 { 0 } else { acc & !mask };
            qword(vm.ctl, RAX, high | u64::from(result));
        }
        qword(vm.ctl, RIP, next);
        Ok(false)
    }

    fn fault(&mut self, vm: &mut Machine) -> Result<(), ()> {
        #[cfg(feature = "svm-reader")]
        if self.ecam
            && (0xe0008000..0xe0018000).contains(&get(vm.ctl, INFO2))
            && get(vm.ctl, INFO1) & 0x17 == 7
        {
            return io_pages::write(vm);
        }
        if get(vm.ctl, INFO1) & 0x12 != 0 {
            return Err(());
        }
        match get(vm.ctl, INFO2) {
            0xfee000f0 if self.board.detected && self.pic == 3 && !self.apic => {
                io_pages::apic(vm);
                self.apic = true;
                line!("KW_OVMF_PLATFORM pci=0x29c0 pic=masked apic=0xfee000f0");
            }
            0xfed40000 if self.board.ready() && !self.tpm_probed => {
                io_pages::absent_tpm(vm);
                self.tpm_probed = true;
                line!("KW_OVMF_TPM absent=1");
            }
            0xe00f8040 if self.tpm_probed && !self.ecam => {
                io_pages::ecam(vm, &self.board)?;
                self.ecam = true;
                if READER {
                    line!("KW_OVMF_ECAM base=0xe0000000 access=private");
                } else {
                    line!("KW_OVMF_ECAM base=0xe0000000 access=read-only");
                }
            }
            _ => return Err(()),
        }
        Ok(())
    }
}

pub(super) fn enumerate(vm: &mut Machine) -> Result<(), ()> {
    let mut pc = Pc::default();
    #[cfg(feature = "svm-nt")]
    let _master = optical::dma::detect().ok_or(())?;
    #[cfg(feature = "svm-reader")]
    pc.reader.initialize()?;
    let budget = if WHOLE_WIM {
        1_800_000
    } else if READER {
        500_000
    } else {
        60_000
    };
    for _ in 0..budget {
        match get(vm.ctl, EXIT) {
            #[cfg(feature = "svm-nt")]
            0x400 if pc.exited && (0xfec00000..0xfec01000).contains(&get(vm.ctl, INFO2)) => {
                if pc.nt.access(vm)? {
                    // Remove the private APIC mapping created in io_pages::apic.
                    // Flush translations before trapping the next timer access.
                    qword(vm.ctl, 0x8000, 0);
                    vm.ctl[0x5c] = 1;
                    pc.nt.arm()?;
                }
            }
            #[cfg(feature = "svm-nt")]
            0x400 if pc.nt.armed && (0xfee00000..0xfee01000).contains(&get(vm.ctl, INFO2)) => {
                if pc.nt.access(vm)? {
                    pc.reader.stop()?;
                    return Ok(());
                }
            }
            #[cfg(feature = "svm-hpet")]
            0x400 if pc.nt.armed && (0xfed00000..0xfed00400).contains(&get(vm.ctl, INFO2)) => {
                pc.nt.access(vm)?;
            }
            #[cfg(feature = "svm-reader")]
            0x6e | 0x87 if BOARD => pc.reader.clock(vm)?,
            0x400 => pc.fault(vm)?,
            0x7b => {
                if pc.io(vm)? {
                    return Ok(());
                }
            }
            _ => return Err(()),
        }
        #[cfg(feature = "svm-reader")]
        if MANAGER && !pc.exited && pc.reader.progress(vm)? {
            return Ok(());
        }
        vm.switch();
    }
    Err(())
}
