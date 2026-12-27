//! Physical region descriptors for the monitor's fixed DVD scratch area.
//! The child device never supplies a DMA address or PCI configuration.
pub const MAX_BYTES: usize = 4 << 20;
const CHUNK: usize = 65536;
pub const COUNT: usize = MAX_BYTES / CHUNK;
const SECTOR: usize = 2048;

pub fn build(table: &mut [u64; COUNT], address: usize, bytes: usize, lba: u32) -> Option<u32> {
    if !address.is_multiple_of(CHUNK)
        || bytes == 0
        || bytes > MAX_BYTES
        || !bytes.is_multiple_of(SECTOR)
        || address.checked_add(bytes)? > (u32::MAX as usize).saturating_add(1)
    {
        return None;
    }
    let sectors = (bytes / SECTOR) as u32;
    if lba.checked_add(sectors)? > 2_496_509 {
        return None;
    }
    table.fill(0);
    for off in (0..bytes).step_by(CHUNK) {
        let n = (bytes - off).min(CHUNK);
        let last = if off + n == bytes { 0x8000_0000 } else { 0 };
        // A byte count of zero encodes a full 64 KiB segment.
        let control = (n as u64 & 0xffff) | last;
        table[off / CHUNK] = ((address + off) as u64 | (control << 32)).to_le();
    }
    Some(sectors)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn exact_last_page_and_padded_tail() {
        let mut table = [0xff; COUNT];
        let base = 0x60900000;
        assert_eq!(build(&mut table, base, MAX_BYTES, 0), Some(2048));
        assert_eq!(table[0], 0x60900000);
        assert_eq!(table[1], 0x60910000);
        assert_eq!(table[63], 0x80000000_60cf0000);
        assert_eq!(build(&mut table, base, 20480, 273856), Some(10));
        assert_eq!(table[0], 0x80005000_60900000);
        assert_eq!(table[1..], [0; COUNT - 1]);
        assert_eq!(build(&mut table, base, 2048, 2_496_508), Some(1));
    }
    #[test]
    fn rejects_wrap_and_out_of_bounds_without_publishing() {
        let mut t = [1; COUNT];
        for (addr, n, lba) in [
            (0x10001, 2048, 0),
            (0x10000, 0, 0),
            (0x10000, 1, 0),
            (0x10000, MAX_BYTES + 2048, 0),
            (0xffff0000, MAX_BYTES, 0),
            (0x10000, 2048, u32::MAX),
            (0x10000, 4096, 2_496_508),
        ] {
            assert_eq!(build(&mut t, addr, n, lba), None);
            assert_eq!(t, [1; COUNT]);
        }
    }
}
