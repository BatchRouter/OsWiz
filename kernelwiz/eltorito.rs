//! Single-sector El Torito catalog and FAT12 x64 optical boot profile.
//! CRC32 covers only the file bytes, excluding the final cluster's slack.
const SECTOR: usize = 2048;
const BLOCK: usize = 512;
const MAX_IMAGE: usize = 1_474_560;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Loader {
    pub catalog: u32,
    /// Optical LBA of the FAT image containing the loader.
    pub lba: u32,
    pub bytes: u32,
    pub crc32: u32,
}

fn number<const N: usize>(data: &[u8], at: usize) -> Option<[u8; N]> {
    data.get(at..at.checked_add(N)?)?.try_into().ok()
}

fn short(data: &[u8], at: usize) -> Option<u16> {
    Some(u16::from_le_bytes(number(data, at)?))
}

fn word(data: &[u8], at: usize) -> Option<u32> {
    Some(u32::from_le_bytes(number(data, at)?))
}

fn candidate(platform: u8, item: &[u8], result: &mut Option<(u32, u16)>) -> Option<()> {
    match item[0] {
        0 => return Some(()),
        0x88 if platform != 0xef => return Some(()),
        0x88 => (),
        _ => return None,
    }
    if result.is_some() || item[1] != 0 || item[5] != 0 || item[12..].iter().any(|&b| b != 0) {
        return None;
    }
    *result = Some((word(item, 8)?, short(item, 6)?));
    Some(())
}

fn catalog_entry(catalog: &[u8; SECTOR]) -> Option<(u32, u16)> {
    let checksum = catalog[..32]
        .as_chunks::<2>()
        .0
        .iter()
        .fold(0u16, |sum, pair| {
            sum.wrapping_add(u16::from_le_bytes([pair[0], pair[1]]))
        });
    if catalog[0] != 1
        || catalog[2..4] != [0, 0]
        || catalog[30..32] != [0x55, 0xaa]
        || checksum != 0
    {
        return None;
    }
    let mut result = None;
    candidate(catalog[1], &catalog[32..64], &mut result)?;
    let mut rest = &catalog[64..];
    while rest.iter().any(|&b| b != 0) {
        let header = rest.get(..32)?;
        let count = usize::from(short(header, 2)?);
        if !matches!(header[0], 0x90 | 0x91) || count == 0 {
            return None;
        }
        let end = 32 + count * 32;
        for item in rest.get(32..end)?.as_chunks::<32>().0 {
            candidate(header[1], item, &mut result)?;
        }
        rest = &rest[end..];
        if (header[0] == 0x91) != rest.iter().all(|&b| b == 0) {
            return None;
        }
    }
    result
}

fn find(directory: &[u8], name: &[u8; 11], folder: bool) -> Option<(usize, usize)> {
    let mut found = None;
    for item in directory.as_chunks::<32>().0 {
        if item[0] == 0 {
            break;
        }
        if item[0] == 0xe5 || item[11] == 15 || !item[..11].eq_ignore_ascii_case(name) {
            continue;
        }
        let size = word(item, 28)? as usize;
        if found.is_some()
            || item[11] & 0xc8 != 0
            || (item[11] & 16 != 0) != folder
            || short(item, 20)? != 0
            || (folder && size != 0)
        {
            return None;
        }
        found = Some((usize::from(short(item, 26)?), size));
    }
    found
}

// Reuse the same chain buffer for each directory and then the file. A single
// visited map catches both cycles and cross-links with either parent.
fn fat_loader<'a>(image: &[u8], scratch: &'a mut [u8]) -> Option<&'a [u8]> {
    let boot = image.get(..BLOCK)?;
    let spc = usize::from(boot[13]);
    let reserved = usize::from(short(boot, 14)?);
    let entries = usize::from(short(boot, 17)?);
    let sectors = usize::from(short(boot, 19)?);
    let fat_blocks = usize::from(short(boot, 22)?);
    if boot[510..] != [0x55, 0xaa]
        || short(boot, 11)? != 512
        || !spc.is_power_of_two()
        || spc > 128
        || reserved == 0
        || boot[16] != 2
        || entries == 0
        || !entries.is_multiple_of(16)
        || fat_blocks == 0
        || sectors * BLOCK != image.len()
        || word(boot, 32)? != 0
    {
        return None;
    }
    let root = reserved + 2 * fat_blocks;
    let data = root + entries / 16;
    let clusters = sectors.checked_sub(data)? / spc;
    if !(1..4085).contains(&clusters) || (clusters + 2) * 3 > fat_blocks * 1024 {
        return None;
    }
    let mirror = (reserved + fat_blocks) * BLOCK;
    let fat = image.get(reserved * BLOCK..mirror)?;
    if fat[..3] != [boot[21], 255, 255] || fat != image.get(mirror..root * BLOCK)? {
        return None;
    }
    let (used, out) = scratch.split_at_mut_checked(clusters + 2)?;
    used.fill(0);
    let mut directory = image.get(root * BLOCK..data * BLOCK)?;
    let stride = spc * BLOCK;
    for name in [b"EFI        ", b"BOOT       ", b"BOOTX64 EFI"] {
        let folder = name != b"BOOTX64 EFI";
        let (mut cluster, size) = find(directory, name, folder)?;
        let mut length: usize = 0;
        loop {
            if !(2..used.len().min(0xff0)).contains(&cluster) || used[cluster] != 0 {
                return None;
            }
            used[cluster] = 1;
            let at = data * BLOCK + (cluster - 2) * stride;
            let end = length.checked_add(stride)?;
            out.get_mut(length..end)?
                .copy_from_slice(image.get(at..at + stride)?);
            length = end;
            let pair = usize::from(short(fat, cluster * 3 / 2)?);
            cluster = (pair >> (4 * (cluster & 1))) & 0xfff;
            if cluster >= 0xff8 {
                break;
            }
        }
        if !folder {
            if size == 0 || length.checked_sub(size)? >= stride {
                return None;
            }
            return out.get(..size);
        }
        directory = &out[..length];
    }
    None
}

fn check_pe(file: &[u8]) -> Option<()> {
    let pe = word(file, 60)? as usize;
    if file.get(..2)? != b"MZ" || pe < 64 {
        return None;
    }
    let header = file.get(pe..)?.get(..24)?;
    let count = usize::from(short(header, 6)?);
    let optional = usize::from(short(header, 20)?);
    if &header[..4] != b"PE\0\0"
        || short(header, 4)? != 0x8664
        || short(header, 22)? & 2 == 0
        || !(1..=96).contains(&count)
        || optional < 112
    {
        return None;
    }
    let start = pe.checked_add(24)?;
    let table = start.checked_add(optional)?;
    let end = table.checked_add(count * 40)?;
    let opt = file.get(start..table)?;
    let entry = word(opt, 16)?;
    if short(opt, 0)? != 0x20b || short(opt, 68)? != 10 || entry == 0 {
        return None;
    }
    let mut executable = false;
    for section in file.get(table..end)?.as_chunks::<40>().0 {
        let rva = word(section, 12)?;
        let size = word(section, 16)?;
        let offset = word(section, 20)? as usize;
        if size != 0 && (offset < end || offset.checked_add(size as usize)? > file.len()) {
            return None;
        }
        if rva <= entry && entry < rva.checked_add(size)? && word(section, 36)? & 0x2000_0000 != 0 {
            executable = true;
        }
    }
    executable.then_some(())
}

fn crc32(bytes: &[u8]) -> u32 {
    update_crc32(0, bytes)
}

/// Update the standard reflected CRC-32 across disjoint reads. Start at zero.
/// A transfer checksum is independent of the host's whole-disc SHA-256 pin.
pub fn update_crc32(previous: u32, bytes: &[u8]) -> u32 {
    static TABLE: [u32; 256] = {
        let mut table = [0; 256];
        let mut i = 0;
        while i < 256 {
            let mut crc = i as u32;
            let mut bit = 0;
            while bit < 8 {
                crc = (crc >> 1) ^ if crc & 1 == 0 { 0 } else { 0xedb8_8320 };
                bit += 1;
            }
            table[i] = crc;
            i += 1;
        }
        table
    };
    !bytes.iter().fold(!previous, |crc, &b| {
        (crc >> 8) ^ TABLE[usize::from(crc as u8 ^ b)]
    })
}

/// The reader must reject missing or partial sectors. All LBAs are relative
/// to the optical volume. Scratch holds the FAT image and one assembled chain.
pub fn inspect(
    mut read: impl FnMut(u32, &mut [u8; SECTOR]) -> bool,
    scratch: &mut [u8],
) -> Option<Loader> {
    let sector: &mut [u8; SECTOR] = scratch.get_mut(..SECTOR)?.try_into().ok()?;
    if !read(16, sector)
        || &sector[..7] != b"\x01CD001\x01"
        || short(sector, 128)? != 2048
        || u16::from_be_bytes(number(sector, 130)?) != 2048
    {
        return None;
    }
    let volume = word(sector, 80)?;
    if volume <= 17
        || volume != u32::from_be_bytes(number(sector, 84)?)
        || !read(17, sector)
        || &sector[..7] != b"\x00CD001\x01"
        || !sector[7..39].starts_with(b"EL TORITO SPECIFICATION")
        || sector[30..39].iter().any(|&b| !matches!(b, 0 | b' '))
    {
        return None;
    }
    let catalog = word(sector, 71)?;
    if !(18..volume).contains(&catalog) || !read(catalog, sector) {
        return None;
    }
    let (lba, count) = catalog_entry(sector)?;
    if !(18..volume).contains(&lba) || lba == catalog || !read(lba, sector) {
        return None;
    }
    let length = usize::from(short(sector, 19)?) * BLOCK;
    let blocks = length.div_ceil(SECTOR);
    let end = lba.checked_add(blocks as u32)?;
    let allocated = usize::from(count) * BLOCK;
    if length == 0
        || length > MAX_IMAGE
        || end > volume
        || (lba..end).contains(&catalog)
        || (count > 1
            && (length > allocated || lba.checked_add(allocated.div_ceil(SECTOR) as u32)? > volume))
    {
        return None;
    }
    // The first sector is already in place. Never reread it after checking the BPB.
    let (image, work) = scratch.split_at_mut_checked(blocks * SECTOR)?;
    for (i, chunk) in image
        .as_chunks_mut::<SECTOR>()
        .0
        .iter_mut()
        .enumerate()
        .skip(1)
    {
        if !read(lba + i as u32, chunk) {
            return None;
        }
    }
    let loader = fat_loader(&image[..length], work)?;
    check_pe(loader)?;
    Some(Loader {
        catalog,
        lba,
        bytes: loader.len() as u32,
        crc32: crc32(loader),
    })
}

#[cfg(test)]
mod tests {
    extern crate std;
    use self::std::{vec, vec::Vec};
    use super::*;

    const CAT: usize = 19 * SECTOR;
    const FAT: usize = 20 * SECTOR;
    const DATA: usize = FAT + 4 * BLOCK;
    const FILE: usize = DATA + 2 * BLOCK;
    const TAIL: usize = DATA + 5 * BLOCK;

    fn put16(bytes: &mut [u8], at: usize, value: u16) {
        bytes[at..at + 2].copy_from_slice(&value.to_le_bytes());
    }
    fn put32(bytes: &mut [u8], at: usize, value: u32) {
        bytes[at..at + 4].copy_from_slice(&value.to_le_bytes());
    }

    fn fixture() -> Vec<u8> {
        let mut dvd = vec![0; 23 * SECTOR];
        let pvd = &mut dvd[16 * SECTOR..];
        pvd[..7].copy_from_slice(b"\x01CD001\x01");
        put32(pvd, 80, 23);
        pvd[84..88].copy_from_slice(&23u32.to_be_bytes());
        put16(pvd, 128, 2048);
        pvd[130..132].copy_from_slice(&2048u16.to_be_bytes());
        let boot = &mut dvd[17 * SECTOR..];
        boot[..30].copy_from_slice(b"\x00CD001\x01EL TORITO SPECIFICATION");
        put32(boot, 71, 19);
        let cat = &mut dvd[CAT..];
        cat[0] = 1;
        put16(cat, 28, 0u16.wrapping_sub(0xaa56));
        put16(cat, 30, 0xaa55);
        cat[64..68].copy_from_slice(&[0x91, 0xef, 1, 0]);
        cat[96] = 0x88;
        put16(cat, 102, 12);
        put32(cat, 104, 20);
        let volume = &mut dvd[FAT..];
        volume[11..24].copy_from_slice(&[0, 2, 1, 1, 0, 2, 16, 0, 12, 0, 0xf0, 1, 0]);
        put16(volume, 510, 0xaa55);
        for at in [BLOCK, 2 * BLOCK] {
            // Directories 2 and 3, then a fragmented 4 -> 7 -> EOC file.
            volume[at..at + 12]
                .copy_from_slice(&[0xf0, 255, 255, 255, 255, 255, 7, 0, 0, 0, 0xf0, 255]);
        }
        for (at, name, attr, cluster, size) in [
            (DATA - BLOCK, b"EFI        ", 16, 2, 0),
            (DATA, b"boot       ", 16, 3, 0),
            (DATA + BLOCK, b"BOOTX64 EFI", 32, 4, 800),
        ] {
            dvd[at..at + 11].copy_from_slice(name);
            dvd[at + 11] = attr;
            put16(&mut dvd, at + 26, cluster);
            put32(&mut dvd, at + 28, size);
        }
        let file = &mut dvd[FILE..];
        file[..2].copy_from_slice(b"MZ");
        put32(file, 60, 64);
        file[64..68].copy_from_slice(b"PE\0\0");
        for (offset, value) in [
            (68, 0x8664),
            (70, 1),
            (84, 240),
            (86, 2),
            (88, 0x20b),
            (156, 10),
        ] {
            put16(file, offset, value);
        }
        for (offset, value) in [
            (104, 4096),
            (340, 4096),
            (344, 288),
            (348, 512),
            (364, 0x60000020),
        ] {
            put32(file, offset, value);
        }
        dvd[TAIL + 287] = 76;
        dvd[TAIL + 288] = 99;
        dvd
    }

    fn probe(dvd: &[u8], capacity: usize) -> Option<Loader> {
        let mut scratch = vec![0x37; capacity];
        inspect(
            |lba, sector| {
                assert!(lba < 23);
                let at = lba as usize * SECTOR;
                let Some(data) = dvd.get(at..at + SECTOR) else {
                    return false;
                };
                sector.copy_from_slice(data);
                true
            },
            &mut scratch,
        )
    }

    #[test]
    fn fragmented_loader_crc_excludes_slack() {
        let mut dvd = fixture();
        assert_eq!(crc32(b"123456789"), 0xcbf4_3926);
        for at in 0..=9 {
            let (a, b) = b"123456789".split_at(at);
            let first = update_crc32(0, a);
            assert_eq!(update_crc32(first, &[]), first);
            assert_eq!(update_crc32(first, b), 0xcbf4_3926);
        }
        for count in [0, 1, 12] {
            put16(&mut dvd, CAT + 102, count);
            dvd[TAIL + 288] ^= 0xff;
            assert_eq!(
                probe(&dvd, 8192),
                Some(Loader {
                    catalog: 19,
                    lba: 20,
                    bytes: 800,
                    crc32: 0xf619_2edd
                })
            );
        }
        dvd[TAIL + 287] ^= 1;
        assert_ne!(probe(&dvd, 8192).unwrap().crc32, 0xf619_2edd);
    }

    #[test]
    fn rejects_bad_geometry_catalog_path_and_pe() {
        for (at, value) in [
            (16 * SECTOR + 80, 22),
            (17 * SECTOR + 7, 0),
            (17 * SECTOR + 71, 23),
            (CAT + 28, 0),
            (CAT + 64, 0x90),
            (CAT + 65, 0),
            (CAT + 66, 255),
            (CAT + 97, 1),
            (CAT + 102, 11),
            (CAT + 104, 23),
            (FAT + 13, 3),
            (FAT + 19, 13),
            (FAT + 16, 1),
            (FAT + 2 * BLOCK + 3, 0),
            (DATA, 0),
            (DATA + BLOCK + 11, 16),
            (DATA + BLOCK + 26, 2),
            (DATA + BLOCK + 30, 1),
            (FILE, 0),
            (FILE + 63, 255),
            (FILE + 68, 1),
            (FILE + 156, 3),
            (FILE + 351, 1),
            (FILE + 367, 0),
        ] {
            let mut dvd = fixture();
            dvd[at] = value;
            assert!(probe(&dvd, 8192).is_none(), "offset {at}");
        }
    }

    #[test]
    fn rejects_duplicate_paths_catalog_entries_and_bad_chains() {
        for at in [CAT + 96, DATA + BLOCK] {
            let mut dvd = fixture();
            dvd.copy_within(at..at + 32, at + 32);
            if at == CAT + 96 {
                dvd[CAT + 66] = 2;
            }
            assert!(probe(&dvd, 8192).is_none());
        }
        for target in [0, 1, 2, 4, 0xff7, 0xfff] {
            let mut dvd = fixture();
            for offset in [BLOCK, 2 * BLOCK] {
                put16(&mut dvd, FAT + offset + 6, target);
            }
            assert!(probe(&dvd, 8192).is_none());
        }
    }

    #[test]
    fn missing_sectors_and_short_scratch() {
        let dvd = fixture();
        for end in [0, 17 * SECTOR, CAT + 5, FAT + 499, dvd.len() - 1] {
            assert!(probe(&dvd[..end], 8192).is_none());
        }
        for capacity in [0, SECTOR - 1, SECTOR, 3 * SECTOR + 10 + 1023] {
            assert!(probe(&dvd, capacity).is_none());
        }
    }
}
