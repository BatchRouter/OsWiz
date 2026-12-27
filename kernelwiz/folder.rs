//! A bounded read-only FAT16 projection of one folder. No heap, no device access.
//! All file bytes are borrowed. A sector can be synthesized independently.
const SECTOR: usize = 512;
const SECTORS: usize = 8192;
const FAT_SECTORS: usize = 32;
const ROOT: usize = 1 + FAT_SECTORS * 2;
const DATA: usize = ROOT + 2;
pub const SIZE: usize = SECTORS * SECTOR;
const END: usize = SECTORS - DATA + 2;
const LABEL: &[u8; 11] = b"OSWIZ      ";
const PROJECTS: &[u8; 11] = b"PROJECTS   ";

#[derive(Clone, Copy)]
struct Entry<'a> {
    name: [u8; 11],
    data: &'a [u8],
    first: usize,
    count: usize,
}

#[derive(Default)]
pub struct View<'a> {
    entries: [Option<Entry<'a>>; 14],
    next: usize,
}

fn name83(name: &[u8]) -> Option<[u8; 11]> {
    let mut result = [b' '; 11];
    let mut parts = name.split(|b| *b == b'.');
    let base = parts.next()?;
    let ext = parts.next();
    if base.is_empty()
        || base.len() > 8
        || ext.is_some_and(|s| s.is_empty() || s.len() > 3)
        || parts.next().is_some()
    {
        return None;
    }
    for (offset, part) in [(0, base), (8, ext.unwrap_or_default())] {
        for (i, c) in part.iter().enumerate() {
            if !c.is_ascii_alphanumeric() && !b"-_".contains(c) {
                return None;
            }
            result[offset + i] = c.to_ascii_uppercase();
        }
    }
    let stem = &result[..base.len()];
    if matches!(stem, b"PRN" | b"CON" | b"AUX" | b"NUL")
        || (stem.len() == 4 && matches!(&stem[..3], b"COM" | b"LPT") && stem[3].is_ascii_digit())
    {
        return None;
    }
    Some(result)
}

fn word(dst: &mut [u8], i: usize, n: usize) {
    dst[i..i + 2].copy_from_slice(&(n as u16).to_le_bytes());
}

fn dir(dst: &mut [u8], slot: usize, name: &[u8; 11], attrs: u8, cluster: usize, len: usize) {
    let entry = &mut dst[slot * 32..][..32];
    entry[..11].copy_from_slice(name);
    entry[11] = attrs;
    word(entry, 24, 0x21); // Deterministic FAT date, 1980-01-01.
    word(entry, 26, cluster);
    entry[28..32].copy_from_slice(&(len as u32).to_le_bytes());
}

impl<'a> View<'a> {
    pub fn add(&mut self, name: &[u8], data: &'a [u8]) -> Option<()> {
        let name = name83(name)?;
        if self.entries.iter().flatten().any(|e| e.name == name) {
            return None;
        }
        let first = self.next.max(3);
        let count = data.len().div_ceil(SECTOR);
        if count > END - first {
            return None;
        }
        let slot = self.entries.iter_mut().find(|e| e.is_none())?;
        *slot = Some(Entry {
            name,
            data,
            first,
            count,
        });
        self.next = first + count;
        Some(())
    }

    fn link(&self, cluster: usize) -> usize {
        match cluster {
            0 => 0xfff8,
            1 | 2 => 0xffff,
            _ => {
                for e in self.entries.iter().flatten() {
                    if (e.first..e.first + e.count).contains(&cluster) {
                        return if cluster + 1 == e.first + e.count {
                            0xffff
                        } else {
                            cluster + 1
                        };
                    }
                }
                0
            }
        }
    }

    pub fn sector(&self, lba: usize, out: &mut [u8; SECTOR]) -> Option<()> {
        if lba >= SECTORS {
            return None;
        }
        out.fill(0);
        if lba == 0 {
            out[..11].copy_from_slice(b"\xeb\x3c\x90OSWIZ   ");
            word(out, 11, SECTOR);
            out[13] = 1;
            word(out, 14, 1);
            out[16] = 2;
            word(out, 17, 32);
            word(out, 19, SECTORS);
            out[21] = 0xf8;
            word(out, 22, FAT_SECTORS);
            word(out, 24, 32);
            word(out, 26, 16);
            out[36] = 0x80;
            out[38] = 0x29;
            out[39..43].copy_from_slice(b"KW01");
            out[43..54].copy_from_slice(LABEL);
            out[54..62].copy_from_slice(b"FAT16   ");
            word(out, 510, 0xaa55);
        } else if lba < ROOT {
            let start = (lba - 1) % FAT_SECTORS * (SECTOR / 2);
            for i in 0..SECTOR / 2 {
                word(out, 2 * i, self.link(start + i));
            }
        } else if lba == ROOT {
            dir(out, 0, LABEL, 8, 0, 0);
            dir(out, 1, PROJECTS, 0x10, 2, 0);
        } else if lba == DATA {
            dir(out, 0, b".          ", 0x10, 2, 0);
            dir(out, 1, b"..         ", 0x10, 0, 0);
            for (i, e) in self.entries.iter().flatten().enumerate() {
                dir(
                    out,
                    i + 2,
                    &e.name,
                    1,
                    if e.count == 0 { 0 } else { e.first },
                    e.data.len(),
                );
            }
        } else if lba > DATA {
            let cluster = lba - DATA + 2;
            for e in self.entries.iter().flatten() {
                if (e.first..e.first + e.count).contains(&cluster) {
                    let pos = (cluster - e.first) * SECTOR;
                    let len = (e.data.len() - pos).min(SECTOR);
                    out[..len].copy_from_slice(&e.data[pos..pos + len]);
                    break;
                }
            }
        }
        Some(())
    }

    pub fn render(&self, disk: &mut [u8]) -> Option<()> {
        if disk.len() != SIZE {
            return None;
        }
        for (lba, block) in disk.as_chunks_mut::<SECTOR>().0.iter_mut().enumerate() {
            self.sector(lba, block)?;
        }
        Some(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rejects_ambiguous_names_and_overflow() {
        let mut v = View::default();
        for bad in [
            "",
            "../b",
            "x/y",
            "X.",
            "A..B",
            "longername.txt",
            "a.long",
            "NUL",
            "lpt1.bin",
            "c:abc",
            "a b",
            "a\\b",
            "ø",
        ] {
            assert!(v.add(bad.as_bytes(), b"x").is_none());
        }
        v.add(b"Test.TXT", b"").unwrap();
        assert!(v.add(b"test.txt", b"x").is_none());
        for c in b'A'..=b'M' {
            v.add(&[c], b"").unwrap();
        }
        assert!(v.add(b"N", b"").is_none());
        assert!(v.render(&mut [0; 16]).is_none());
    }
    #[test]
    fn random_reads_mirrors_and_chain_end() {
        let mut v = View::default();
        let data = [0xa5; 513];
        v.add(b"two.bin", &data).unwrap();
        v.add(b"next", b"Z").unwrap();
        let mut a = [0; 512];
        let mut b = [0; 512];
        v.sector(1, &mut a).unwrap();
        v.sector(1 + FAT_SECTORS, &mut b).unwrap();
        assert_eq!(a, b);
        assert_eq!(&a[6..12], &[4, 0, 255, 255, 255, 255]);
        v.sector(DATA + 3, &mut a).unwrap();
        assert_eq!(a[0], b'Z');
        v.sector(DATA + 2, &mut a).unwrap();
        assert_eq!(a[0], 0xa5);
        assert!(a[1..].iter().all(|n| *n == 0));
        v.sector(DATA + 1, &mut a).unwrap();
        assert!(a.iter().all(|n| *n == 0xa5));
        assert!(v.sector(SECTORS, &mut a).is_none());
    }
}
