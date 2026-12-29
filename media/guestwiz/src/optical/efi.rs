//! ISO 9660 / El Torito profile shared with media/macos/intel_media.py.
//! An EFI catalog does not establish architecture, provenance or bootability.
use super::{Region, SECTOR, both, invalid};
use std::io::{self, Read, Seek};

fn little(data: &[u8]) -> u64 {
    u64::from(u32::from_le_bytes(data[..4].try_into().unwrap()))
}

pub(super) fn probe(mac: Region, reader: &mut (impl Read + Seek)) -> io::Result<bool> {
    let pvd = mac.sector(reader, 16)?;
    let blocks = both(&pvd[80..88])?;
    if &pvd[..7] != b"\x01CD001\x01" || pvd[128..132] != [0, 8, 8, 0] || blocks > mac.len / SECTOR {
        return invalid("invalid Intel primary volume");
    }
    let boot = mac.sector(reader, 17)?;
    if &boot[..30] != b"\x00CD001\x01EL TORITO SPECIFICATION" || boot[30..39] != [0; 9] {
        return invalid("missing El Torito boot record");
    }
    let catalog = little(&boot[71..]);
    let mut end = 18;
    loop {
        if end >= blocks.min(80) {
            return invalid("missing Intel volume terminator");
        }
        let descriptor = mac.sector(reader, end)?;
        if &descriptor[1..7] != b"CD001\x01" || !matches!(descriptor[0], 2 | 3 | 255) {
            return invalid("invalid Intel volume descriptor");
        }
        if descriptor[0] == 255 {
            break;
        }
        end += 1;
    }
    let root = both(&pvd[158..166])?;
    let size = both(&pvd[166..174])?;
    let limit = root + size / SECTOR;
    if pvd[156..158] != [34, 0]
        || pvd[181] != 2
        || pvd[188..190] != [1, 0]
        || root <= end
        || size == 0
        || !size.is_multiple_of(SECTOR)
        || limit > blocks
        || catalog <= end
        || catalog >= blocks
        || (root..limit).contains(&catalog)
    {
        return invalid("invalid Intel root or catalog bounds");
    }
    let mut found = false;
    entries(&mac.sector(reader, catalog)?, |platform, entry| {
        if !matches!(entry[0], 0 | 0x88) {
            return invalid("invalid El Torito indicator");
        }
        if platform == 0xef && entry[0] == 0x88 {
            let count = u64::from(u16::from_le_bytes([entry[6], entry[7]]));
            let start = little(&entry[8..]);
            // Load counts are in 512-byte units, addresses in ISO sectors.
            let stop = start + count.div_ceil(4);
            if entry[1] != 0
                || count == 0
                || start <= end
                || stop > blocks
                || (start..stop).contains(&catalog)
                || (start < limit && root < stop)
            {
                return invalid("invalid EFI image bounds");
            }
            found = true;
        }
        Ok(())
    })?;
    if !found {
        return invalid("missing EFI boot entry");
    }

    // Never downgrade a damaged private recovery disc to an ordinary EFI ISO.
    // The pinned profile has a single-sector directory containing BASE.GPT.
    let recovery = pvd[40..72].trim_ascii_end() == b"OSWIZ_RECOVERY";
    if !recovery
        && (pvd[40..72].starts_with(b"OSWIZ_RECOVERY")
            || (size == SECTOR
                && mac
                    .sector(reader, root)?
                    .windows(9)
                    .any(|s| matches!(s[0], 8 | 10) && s[1..].eq_ignore_ascii_case(b"BASE.GPT"))))
    {
        return invalid("unexpected recovery label");
    }
    Ok(recovery)
}

fn entries(
    data: &[u8; 2048],
    mut visit: impl FnMut(u8, &[u8]) -> io::Result<()>,
) -> io::Result<()> {
    let checksum = data[..32]
        .as_chunks::<2>()
        .0
        .iter()
        .fold(0u16, |sum, p| sum.wrapping_add(u16::from_le_bytes(*p)));
    if data[0] != 1 || data[2..4] != [0, 0] || data[30..32] != [0x55, 0xaa] || checksum != 0 {
        return invalid("invalid El Torito validation entry");
    }
    visit(data[1], &data[32..64])?;
    let mut rest = &data[64..];
    if rest.iter().all(|b| *b == 0) {
        return Ok(());
    }
    while let Some((header, tail)) = rest.split_at_checked(32) {
        let count = usize::from(u16::from_le_bytes([header[2], header[3]]));
        if !matches!(header[0], 0x90 | 0x91) || count == 0 || count > tail.len() / 32 {
            return invalid("invalid El Torito section");
        }
        let (items, next) = tail.split_at(count * 32);
        for entry in items.as_chunks::<32>().0 {
            visit(header[1], entry)?;
        }
        if header[0] == 0x91 {
            if next.iter().any(|b| *b != 0) {
                return invalid("trailing El Torito data");
            }
            return Ok(());
        }
        rest = next;
    }
    invalid("missing final El Torito section")
}
