//! Validate the x64 UEFI system-table graph produced by the pinned OVMF.
//! Input is the ordinary RAM of a stopped guest, below its SMRAM range.
//! CRC32 checks firmware metadata integrity, never publisher identity.

const SYSTEM: &[u8; 8] = b"IBI SYST";
const ALIGNMENT: usize = 4 << 20;
const REVISION: u32 = 0x0002_0046;

fn crc(bytes: &[u8]) -> u32 {
    let mut value = u32::MAX;
    for (pos, b) in bytes.iter().enumerate() {
        // Both the debug pointer and the table headers store the CRC at 16.
        if !(16..20).contains(&pos) {
            value ^= u32::from(*b);
        }
        for _ in 0..8 {
            value = (value >> 1) ^ (0xedb8_8320 & 0u32.wrapping_sub(value & 1));
        }
    }
    !value
}

fn pointer(src: &[u8], offset: usize) -> Option<usize> {
    let addr = u64::from_le_bytes(src.get(offset..)?.get(..8)?.try_into().ok()?);
    usize::try_from(addr).ok().filter(|n| *n >= 4096)
}

fn valid_crc(table: &[u8]) -> bool {
    table[16..20] == crc(table).to_le_bytes()
}

fn table<'a>(ram: &'a [u8], at: usize, sig: &[u8; 8], len: usize) -> Option<&'a [u8]> {
    let data = ram.get(at..)?.get(..len)?;
    (at.is_multiple_of(8)
        && &data[..8] == sig
        && data[8..12] == REVISION.to_le_bytes()
        && data[12..16] == (len as u32).to_le_bytes()
        && data[20..24] == [0; 4]
        && valid_crc(data))
    .then_some(data)
}

fn linked(ram: &[u8], record: &[u8]) -> Option<usize> {
    if record.get(..8)? != SYSTEM || !valid_crc(record) {
        return None;
    }
    let system = table(ram, pointer(record, 8)?, SYSTEM, 120)?;
    let rt = table(ram, pointer(system, 88)?, b"RUNTSERV", 136)?;
    let bs = table(ram, pointer(system, 96)?, b"BOOTSERV", 376)?;
    // LoadImage, StartImage, GetTime and GetVariable are only inspected.
    for (header, pos) in [(bs, 200), (bs, 208), (rt, 24), (rt, 72)] {
        ram.get(pointer(header, pos)?)?;
    }
    let count = usize::try_from(u64::from_le_bytes(system[104..112].try_into().ok()?)).ok()?;
    if !(1..=256).contains(&count) {
        return None;
    }
    ram.get(pointer(system, 112)?..)?.get(..count * 24)?;
    Some(count)
}

/// Follow the 4 MiB aligned EFI_SYSTEM_TABLE_POINTER, excluding static
/// table templates and stale or ambiguous records.
pub fn verify(ram: &[u8]) -> Option<usize> {
    let mut matches = ram
        .chunks(ALIGNMENT)
        .filter_map(|block| linked(ram, block.get(..24)?));
    let count = matches.next()?;
    matches.next().is_none().then_some(count)
}

#[cfg(test)]
mod tests {
    use super::*;
    extern crate std;
    use std::{vec, vec::Vec};

    fn addr(data: &mut [u8], p: usize, n: u64) {
        data[p..p + 8].copy_from_slice(&n.to_le_bytes());
    }
    fn seal(data: &mut [u8]) {
        let c = crc(data);
        data[16..20].copy_from_slice(&c.to_le_bytes());
    }
    fn fixture() -> Vec<u8> {
        let mut ram = vec![0; ALIGNMENT + 24];
        ram[..8].copy_from_slice(SYSTEM);
        addr(&mut ram, 8, 0x1000);
        seal(&mut ram[..24]);
        addr(&mut ram, 0x1000 + 88, 0x2000);
        addr(&mut ram, 0x1000 + 96, 0x3000);
        addr(&mut ram, 0x1000 + 104, 6);
        addr(&mut ram, 0x1000 + 112, 0x4000);
        for at in [0x3000 + 200, 0x3000 + 208, 0x2000 + 24, 0x2000 + 72] {
            addr(&mut ram, at, 0x5000);
        }
        for (off, sig, size) in [
            (0x1000, SYSTEM, 120),
            (0x2000, b"RUNTSERV", 136),
            (0x3000, b"BOOTSERV", 376),
        ] {
            let hdr = &mut ram[off..off + size];
            hdr[..8].copy_from_slice(sig);
            hdr[8..12].copy_from_slice(&REVISION.to_le_bytes());
            hdr[12..16].copy_from_slice(&(size as u32).to_le_bytes());
            seal(hdr);
        }
        ram
    }

    #[test]
    fn checksum_and_table_links() {
        assert_eq!(crc(b"123456789"), 0xcbf43926);
        let mut ram = fixture();
        assert_eq!(verify(&ram), Some(6));
        for offset in [0, 16, 0x1000 + 32, 0x2000 + 34, 0x3000 + 36] {
            ram[offset] ^= 1;
            assert_eq!(verify(&ram), None);
            ram[offset] ^= 1;
        }
        ram.copy_within(0..24, ALIGNMENT);
        assert_eq!(verify(&ram), None);
    }

    #[test]
    fn reject_invalid_addresses_even_after_checksum() {
        let mut ram = fixture();
        for n in [0, 1, 0x1001, u64::MAX] {
            addr(&mut ram, 8, n);
            seal(&mut ram[..24]);
            assert_eq!(verify(&ram), None);
        }
        let mut ram = fixture();
        addr(&mut ram, 0x3000 + 200, u64::MAX);
        seal(&mut ram[0x3000..0x3000 + 376]);
        assert_eq!(verify(&ram), None);
        assert_eq!(verify(&ram[..23]), None);
    }
}
