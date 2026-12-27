//! PCI configuration mechanism #1 for the stopped slot 2 reader guest.
//! Borrow only its private scratch memory starting at FLASH + SIZE. Pages
//! follow firmware/io_pages.rs::ecam, including the holes between devices.

const PAGE: usize = 4096;
const ADDRESS: u64 = 0xcf8;
const DATA: u64 = 0xcfc;

// Return the byte index into the shared ECAM shadows, or None for open bus.
fn decode(address: u32, port: u64, width: u64) -> Result<Option<usize>, ()> {
    if !(DATA..=DATA + 3).contains(&port)
        || !matches!(width, 1 | 2 | 4)
        || !port.is_multiple_of(width)
    {
        return Err(());
    }
    // Enable, bus and devfn. The low two bits come from the data port.
    let page = match address & 0x80ff_ff00 {
        0x8000_0000 => 4,  // MCH
        0x8000_f800 => 5,  // LPC
        0x8000_0800 => 9,  // virtio-blk
        0x8000_1000 => 10, // virtio-blk
        _ => return Ok(None),
    };
    Ok(Some(
        page * PAGE + (address & 0xfc) as usize + (port - DATA) as usize,
    ))
}

/// Read a width-limited, little-endian port value for the guest accumulator.
#[allow(
    clippy::result_unit_err,
    reason = "Matches the monitor's port dispatch"
)]
pub fn read(address: u32, pages: &[u8], port: u64, width: u64) -> Result<u32, ()> {
    if (port, width) == (ADDRESS, 4) {
        return Ok(address);
    }
    let Some(index) = decode(address, port, width)? else {
        return Ok(u32::MAX >> (32 - width * 8));
    };
    let mut bytes = [0; 4];
    let size = width as usize;
    bytes[..size].copy_from_slice(pages.get(index..index + size).ok_or(())?);
    Ok(u32::from_le_bytes(bytes))
}

/// Latch CF8 or update just the writable lanes of an implemented register.
/// Chipset routing, identity, status and unimplemented BARs are read-only.
#[allow(
    clippy::result_unit_err,
    reason = "Matches the monitor's port dispatch"
)]
pub fn write(
    address: &mut u32,
    pages: &mut [u8],
    port: u64,
    width: u64,
    value: u32,
) -> Result<(), ()> {
    if (port, width) == (ADDRESS, 4) {
        *address = value & 0x80ff_fffc;
        return Ok(());
    }
    let Some(index) = decode(*address, port, width)? else {
        return Ok(());
    };
    let reg = index & 0xfc;
    let disk = index / PAGE >= 9;
    // Same command and 64-byte I/O BAR masks as firmware/io_pages.rs.
    let mask: u32 = match reg {
        0x04 => 0x0407,
        0x0c => 0xffff, // cache line size and latency only
        0x10 if disk => 0xffff_ffc0,
        0x3c => 0xff, // interrupt line only
        _ => return Ok(()),
    };
    let start = index & !3;
    let data = pages.get_mut(start..start + 4).ok_or(())?;
    let old = u32::from_le_bytes(data.try_into().unwrap());
    let shift = (index & 3) * 8;
    let lanes = (u32::MAX >> (32 - width * 8)) << shift;
    let writable = mask & lanes;
    let mut new = (old & !writable) | ((value << shift) & writable);
    if reg == 0x10 {
        new = (new & mask) | 1;
    }
    data.copy_from_slice(&new.to_le_bytes());
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn select_private_functions_and_byte_lanes() {
        let mut pages = [0; 11 * PAGE];
        let mut addr = 0;
        for (devfn, page, id) in [
            (0, 4, 0x29c0_8086u32),
            (248, 5, 0x2918_8086),
            (8, 9, 0x1001_1af4),
            (16, 10, 0x1001_1af4),
        ] {
            pages[page * PAGE..page * PAGE + 4].copy_from_slice(&id.to_le_bytes());
            pages[page * PAGE + 255] = page as u8;
            write(&mut addr, &mut pages, ADDRESS, 4, 0xff00_0003 | devfn << 8).unwrap();
            assert_eq!(read(addr, &pages, ADDRESS, 4), Ok(0x8000_0000 | devfn << 8));
            assert_eq!(read(addr, &pages, DATA, 4), Ok(id));
            assert_eq!(read(addr, &pages, DATA, 2), Ok(id & 0xffff));
            assert_eq!(read(addr, &pages, DATA + 2, 2), Ok(id >> 16));
            assert_eq!(read(addr, &pages, DATA + 1, 1), Ok((id >> 8) & 255));
            assert_eq!(read(addr | 0xfc, &pages, DATA + 3, 1), Ok(page as u32));
        }
    }

    #[test]
    fn disabled_absent_and_invalid_cycles_are_isolated() {
        let mut pages = [0x55; 11 * PAGE];
        for mut addr in [0, 0x8001_0000, 0x8000_0100, 0x8000_f900, 0x8000_1800] {
            for (width, ones) in [(1, 0xff), (2, 0xffff), (4, u32::MAX)] {
                assert_eq!(read(addr, &pages, DATA, width), Ok(ones));
                write(&mut addr, &mut pages, DATA, width, 0).unwrap();
            }
        }
        let mut addr = 0x8000_0804;
        for (port, width) in [
            (ADDRESS, 2),
            (0xcf9, 1),
            (0xcfd, 2),
            (0xcfe, 4),
            (0xd00, 1),
            (DATA, 0),
            (DATA, 3),
            (DATA, u64::MAX),
            (u64::MAX, 1),
        ] {
            assert!(read(addr, &pages, port, width).is_err());
            assert!(write(&mut addr, &mut pages, port, width, 0).is_err());
        }
        assert_eq!(addr, 0x8000_0804);
        assert!(read(addr, &pages[..9 * PAGE], DATA, 2).is_err());
        assert!(write(&mut addr, &mut pages[..9 * PAGE], DATA, 2, 1).is_err());
        assert!(pages.iter().all(|&b| b == 0x55));
    }

    #[test]
    fn command_and_bar_masks_apply_to_partial_writes() {
        let mut pages = [0; 11 * PAGE];
        let mut addr = 0x8000_0804;
        pages[9 * PAGE + 6] = 0xaa;
        write(&mut addr, &mut pages, DATA, 4, u32::MAX).unwrap();
        assert_eq!(read(addr, &pages, DATA, 4), Ok(0xaa_0407));
        write(&mut addr, &mut pages, DATA + 1, 1, 0).unwrap();
        assert_eq!(read(addr, &pages, DATA, 2), Ok(7));
        addr = 0x8000_0810;
        write(&mut addr, &mut pages, DATA, 4, u32::MAX).unwrap();
        assert_eq!(read(addr, &pages, DATA, 4), Ok(0xffff_ffc1));
        write(&mut addr, &mut pages, DATA, 4, 0x603e).unwrap();
        write(&mut addr, &mut pages, DATA + 2, 2, 0xdead_1234).unwrap();
        assert_eq!(read(addr, &pages, DATA, 4), Ok(0x1234_6001));
        assert_eq!(&pages[9 * PAGE + 16..9 * PAGE + 20], &[1, 0x60, 0x34, 0x12]);
        assert_eq!(read(0x8000_1010, &pages, DATA, 4), Ok(0));
    }

    #[test]
    fn protect_chipset_identity_and_unimplemented_bars() {
        let mut pages = [0; 11 * PAGE];
        for mut addr in [
            0x8000_0000,
            0x8000_009c,
            0x8000_f840,
            0x8000_0814,
            0x8000_1030,
        ] {
            write(&mut addr, &mut pages, DATA, 4, u32::MAX).unwrap();
        }
        assert!(pages.iter().all(|&b| b == 0));
    }
}
