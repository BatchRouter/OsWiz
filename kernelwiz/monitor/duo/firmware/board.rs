//! Observed Q35 MCH and ICH9 configuration subset. Only slot 2 sees
//! these devices. Unsupported accesses and lock transitions stop the test.
use super::*;

pub(super) const TSEG: usize = 8 * M;
pub(super) const TOP: usize = if READER { B_BYTES } else { B_BYTES - TSEG };

#[derive(Default)]
pub(super) struct Board {
    pub(super) address: u32,
    pub(super) detected: bool,
    tseg_query: bool,
    smbase_query: bool,
    root_complex: bool,
    bar: u8,
    layout: u8,
    pub(super) protected: bool,
}

impl Board {
    pub(super) fn write(
        &mut self,
        vm: &mut Machine,
        port: u64,
        size: u64,
        value: u32,
    ) -> Result<(), ()> {
        if port == 0xcf8 && size == 4 {
            self.address = value;
            return Ok(());
        }
        let reg = self.address.checked_add((port - 0xcfc) as u32).ok_or(())?;
        match (reg, size, value) {
            (0x80000050, 2, 0xffff) if !READER => self.tseg_query = true,
            (0x8000009c, 1, 0xff) if self.tseg_query => self.smbase_query = true,
            (0x8000f8f0, 4, 0xfed1c001) if READER || self.smbase_query => self.root_complex = true,
            (0x80000060, 4, 0) if self.root_complex => self.bar = 1,
            (0x80000064, 4, 0) if self.bar == 1 => self.bar = 2,
            (0x80000060, 4, 0xe0000001) if self.bar == 2 => self.bar = 3,
            (0x80000052, 2, 2) if !READER && self.bar == 3 => self.layout = 1,
            (0x800000b0, 2, n) if self.layout == 1 && n == (B_BYTES >> 16) as u32 => {
                self.layout = 2
            }
            (0x800000a4, 4, n) if self.layout == 2 && n == B_BYTES as u32 => self.layout = 3,
            (0x800000a8, 4, n) if self.layout == 3 && n == B_BYTES as u32 => self.layout = 4,
            (0x800000ac, 4, n) if self.layout == 4 && n == TOP as u32 => self.layout = 5,
            // Extended SMRAM control, 8 MiB TSEG with T_EN. Withdraw the
            // last four 2 MiB nested RAM leaves before resuming execution.
            (0x8000009e, 1, 0x3d) if self.layout == 5 => {
                let start = 0x7000 + TOP / (2 * M) * 8;
                vm.ctl[start..start + 32].fill(0);
                vm.ctl[0x5c] = 1;
                self.layout = 6;
            }
            (0x8000009d, 1, 0x0a) if self.layout == 6 && !self.protected => {
                self.protected = true;
                line!("KW_OVMF_TSEG mib=8 npt=absent");
            }
            _ => return Err(()),
        }
        Ok(())
    }

    pub(super) fn read(&mut self, port: u64, size: u64) -> Result<u32, ()> {
        if port == 0xcf8 && size == 4 {
            return Ok(self.address);
        }
        let reg = self.address.checked_add((port - 0xcfc) as u32).ok_or(())?;
        match (reg, size) {
            (0x80000002, 2) => {
                self.detected = true;
                Ok(0x29c0)
            }
            (0x8000f844, 1) => Ok(0x80),
            (0x8000f840, 4) => Ok(0x601),
            (0x80000050, 2) if self.tseg_query => Ok((TSEG / M) as u32),
            (0x8000009c, 1) if self.smbase_query => Ok(1),
            (0x8000009d, 1) => Ok(if self.protected { 0x0a } else { 2 }),
            (0x8000009e, 1) => Ok(if self.layout >= 6 { 0x3d } else { 0x38 }),
            (0x800000ac, 4) if self.layout >= 5 => Ok(TOP as u32),
            _ => Err(()),
        }
    }

    pub(super) fn ready(&self) -> bool {
        if READER {
            self.root_complex && self.bar == 3
        } else {
            self.protected
        }
    }
    // Present the same values through the two private PCIe configuration
    // pages that DXE needs. Real device or host configuration is never used.
    pub(super) fn config_pages(&self, mch: &mut [u8], lpc: &mut [u8]) -> Result<(), ()> {
        if (!READER && !self.protected) || self.bar != 3 || !self.root_complex {
            return Err(());
        }
        dword(mch, 0, 0x29c08086);
        if !READER {
            dword(mch, 0x50, 0x20008);
        }
        dword(mch, 0x60, 0xe0000001);
        if !READER {
            dword(mch, 0x9c, 0x003d0a01);
        }
        dword(mch, 0xa4, B_BYTES as u32);
        dword(mch, 0xa8, B_BYTES as u32);
        dword(mch, 0xac, TOP as u32);
        dword(mch, 0xb0, (B_BYTES >> 16) as u32);
        dword(lpc, 0, 0x29188086);
        dword(lpc, 0x40, 0x601);
        dword(lpc, 0x44, 0x80);
        dword(lpc, 0xf0, 0xfed1c001);
        Ok(())
    }
}
