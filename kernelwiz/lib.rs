#![no_std]
//! Small, testable subset of two x86-64 system call conventions.
use core::ops::Range;
pub mod acpi;
pub mod bootfs;
pub mod bootstage;
#[cfg(any(feature = "svm-media", test))]
pub mod cursor;
#[cfg(any(feature = "direct-media", test))]
pub mod direct;
#[cfg(test)]
#[path = "monitor/bridge/rows.rs"]
mod dirty_rows;
pub mod efi;
pub mod eltorito;
pub mod events;
pub mod folder;
#[cfg(any(feature = "svm-hpet", test))]
pub mod hpet;
pub mod image;
pub mod ioapic;
pub mod mmio;
pub mod paths;
pub mod pciconfig;
pub mod prd;
pub mod timer;

pub const BASE: u64 = 0x400000;
pub const PAGE: usize = 4096;

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Abi {
    Linux,
    Darwin,
}

#[derive(PartialEq, Debug)]
pub enum Call {
    Pid,
    Write,
    Exit,
    Unknown,
}

impl Abi {
    pub fn decode(self, nr: u64) -> Call {
        match (self, nr) {
            (Self::Linux, 39) | (Self::Darwin, 0x0200_0014) => Call::Pid,
            (Self::Linux, 1) | (Self::Darwin, 0x0200_0004) => Call::Write,
            (Self::Linux, 60) | (Self::Darwin, 0x0200_0001) => Call::Exit,
            _ => Call::Unknown,
        }
    }

    pub fn error(self, linux: i64, darwin: u64) -> (u64, bool) {
        match self {
            Self::Linux => ((-linux) as u64, false),
            Self::Darwin => (darwin, true),
        }
    }
}

pub fn span(address: u64, len: u64) -> Option<Range<usize>> {
    let start = address.checked_sub(BASE)?;
    let end = start.checked_add(len)?;
    (end <= PAGE as u64).then_some(start as usize..end as usize)
}

// Only the one-segment, fixed-address, freestanding probe layout is accepted.
pub fn elf_text(blob: &[u8]) -> Option<&[u8]> {
    fn number<const N: usize>(blob: &[u8], at: usize) -> Option<[u8; N]> {
        blob.get(at..at.checked_add(N)?)?.try_into().ok()
    }
    let short = |at| number(blob, at).map(u16::from_le_bytes);
    let word = |at| number(blob, at).map(u32::from_le_bytes);
    let long = |at| number(blob, at).map(u64::from_le_bytes);
    if blob.get(..7)? != b"\x7fELF\x02\x01\x01"
        || short(16)? != 2
        || short(18)? != 62
        || word(20)? != 1
        || long(24)? != BASE
        || long(32)? != 64
        || short(52)? != 64
        || short(54)? != 56
        || short(56)? != 1
        || word(64)? != 1
        || word(68)? != 5
        || long(80)? != BASE
        || long(96)? != long(104)?
    {
        return None;
    }
    let off = usize::try_from(long(72)?).ok()?;
    let size = usize::try_from(long(96)?).ok()?;
    if off < 120 || !(1..=PAGE).contains(&size) {
        return None;
    }
    blob.get(off..off.checked_add(size)?)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn separate_call_tables() {
        assert_eq!(Abi::Linux.decode(1), Call::Write);
        assert_eq!(Abi::Darwin.decode(1), Call::Unknown);
        assert_eq!(Abi::Darwin.decode(0x0200_0001), Call::Exit);
        assert_eq!(Abi::Linux.decode(0x0200_0001), Call::Unknown);
        assert_eq!(Abi::Linux.error(38, 78), ((-38i64) as u64, false));
        assert_eq!(Abi::Darwin.error(38, 78), (78, true));
    }
    #[test]
    fn validate_user_addresses() {
        assert_eq!(span(BASE, 4096), Some(0..4096));
        for (addr, len) in [
            (BASE - 1, 1),
            (BASE + 4096, 1),
            (BASE + 1, u64::MAX),
            (u64::MAX, 1),
        ] {
            assert_eq!(span(addr, len), None);
        }
    }
    #[test]
    fn reject_invalid_elf() {
        let mut b = [0u8; 121];
        b[..7].copy_from_slice(b"\x7fELF\x02\x01\x01");
        for (p, v) in [
            (16, 2),
            (18, 62),
            (20, 1),
            (26, 64),
            (32, 64),
            (52, 64),
            (54, 56),
            (56, 1),
            (64, 1),
            (68, 5),
            (72, 120),
            (82, 64),
            (96, 1),
            (104, 1),
            (120, 0xc3),
        ] {
            b[p] = v;
        }
        assert_eq!(elf_text(&b), Some(&b[120..]));
        for end in 0..b.len() {
            assert!(elf_text(&b[..end]).is_none());
        }
        for field in [0, 4, 5, 16, 18, 24, 32, 54, 56, 64, 68, 80, 104] {
            let mut bad = b;
            bad[field] ^= 1;
            assert!(elf_text(&bad).is_none());
        }
        b[72..80].fill(0xff);
        assert!(elf_text(&b).is_none());
    }
}
pub mod virtqueue;
