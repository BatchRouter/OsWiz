//! Linux x86-64 boot protocol for a disposable QEMU q35 machine.
//! Consume the Multiboot memory map before moving the payload. Preserve
//! firmware reservations, ACPI regions and holes above the image too.

const M: usize = 1 << 20;
pub const PARAMS: usize = 360 * M;
pub const COMMAND: &[u8] =
    b"console=ttyS0,115200 quiet panic=-1 rdinit=/init rootfstype=ramfs oswiz.mode=handoff\0";
pub const IMAGE: usize = 384 * M;
pub const INITRD: usize = 576 * M;
pub const ENTRY: usize = IMAGE + 0x200;
const E820: usize = 0x2d0;

pub struct Boot {
    pub page: [u8; 4096],
}

fn word(bytes: &[u8], offset: usize) -> usize {
    u32::from_le_bytes(bytes[offset..offset + 4].try_into().unwrap()) as usize
}

impl Boot {
    pub fn from_multiboot(mut map: &[u8]) -> Option<Self> {
        let mut page = [0; 4096];
        let mut last = 0;
        let mut ram = false;
        while !map.is_empty() {
            if map.len() < 24 || page[0x1e8] == 128 {
                return None;
            }
            let size = word(map, 0);
            if !(20..=map.len() - 4).contains(&size) {
                return None;
            }
            let addr = u64::from_le_bytes(map[4..12].try_into().ok()?);
            let len = u64::from_le_bytes(map[12..20].try_into().ok()?);
            let end = addr.checked_add(len)?;
            if len == 0 || addr < last {
                return None;
            }
            last = end;
            if word(map, 20) == 1 && addr <= M as u64 && end >= (1024 * M) as u64 {
                ram = true;
            }
            let at = E820 + usize::from(page[0x1e8]) * 20;
            page[at..at + 20].copy_from_slice(&map[4..24]);
            page[0x1e8] += 1;
            map = &map[size + 4..];
        }
        ram.then_some(Self { page })
    }

    /// The caller has already checked the outer media and bounded its size.
    pub fn load<'a>(&mut self, data: &'a [u8]) -> Option<(&'a [u8], &'a [u8])> {
        if data.len() < 16 || data.len() > 320 * M || &data[..8] != b"OSWIZL2\x08" {
            return None;
        }
        let (bz, archive) = data[16..].split_at_checked(word(data, 8))?;
        if archive.len() != word(data, 12)
            || !archive.starts_with(b"\x1f\x8b\x08")
            || bz.len() < 4096
            || bz[0x1fe..0x200] != [0x55, 0xaa]
            || &bz[0x202..0x206] != b"HdrS"
            || word(bz, 0x206) & 0xffff < 0x20c
            || bz[0x211] & 1 == 0
            || bz[0x234] != 1
            || bz[0x236] & 1 == 0
        {
            return None;
        }
        let hdr_end = 0x202 + usize::from(bz[0x201]);
        let sectors = match bz[0x1f1] {
            0 => 4,
            n => usize::from(n),
        };
        let body = bz.get(512 * (1 + sectors)..)?;
        let align = word(bz, 0x230);
        let space = word(bz, 0x260);
        if hdr_end < 0x264
            || !align.is_power_of_two()
            || !IMAGE.is_multiple_of(align)
            || body.len() <= 0x200
            || !(body.len()..=INITRD - IMAGE).contains(&space)
            || word(bz, 0x22c) < INITRD + archive.len() - 1
            || word(bz, 0x238) < COMMAND.len()
        {
            return None;
        }
        self.page[0x1f1..hdr_end].copy_from_slice(&bz[0x1f1..hdr_end]);
        self.page[0x210] = 0xff;
        for (off, value) in [
            (0x214, IMAGE),
            (0x218, INITRD),
            (0x21c, archive.len()),
            (0x228, PARAMS + 4096),
        ] {
            self.page[off..off + 4].copy_from_slice(&(value as u32).to_le_bytes());
        }
        Some((body, archive))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn map() -> [u8; 24] {
        let mut rec = [0; 24];
        rec[0] = 20;
        rec[12..20].copy_from_slice(&(2048u64 << 20).to_le_bytes());
        rec[20] = 1;
        rec
    }
    fn image() -> [u8; 4115] {
        let mut module = [0; 4115];
        module[..8].copy_from_slice(b"OSWIZL2\x08");
        module[8..12].copy_from_slice(&4096u32.to_le_bytes());
        module[12] = 3;
        module[4112..].copy_from_slice(b"\x1f\x8b\x08");
        let bz = &mut module[16..];
        bz[0x1fe..0x208].copy_from_slice(b"\x55\xaa\xeb\x6aHdrS\x0c\x02");
        for off in [0x211, 0x234, 0x236] {
            bz[off] = 1;
        }
        bz[0x22f] = 0x7f;
        bz[0x232] = 32;
        bz[0x239] = 1;
        bz[0x263] = 6;
        module
    }

    #[test]
    fn memory_map_and_header_are_preserved() {
        let mut boot = Boot::from_multiboot(&map()).unwrap();
        let data = image();
        let (body, archive) = boot.load(&data).unwrap();
        assert_eq!((body.len(), archive.len()), (1536, 3));
        assert_eq!(boot.page[0x1e8], 1);
        assert_eq!(&boot.page[E820..E820 + 20], &map()[4..]);
        assert_eq!(word(&boot.page, 0x214), IMAGE);
        assert_eq!(word(&boot.page, 0x218), INITRD);
        assert_eq!(word(&boot.page, 0x228), PARAMS + 4096);
    }

    #[test]
    fn require_contiguous_ram_and_bounded_records() {
        for (index, value) in [(0, 19), (0, 21), (15, 12), (20, 2)] {
            let mut record = map();
            record[index] = value;
            assert!(Boot::from_multiboot(&record).is_none());
        }
        assert!(Boot::from_multiboot(&map()[..23]).is_none());
        let mut two = [0u8; 48];
        two[..24].copy_from_slice(&map());
        two[24..].copy_from_slice(&map());
        assert!(Boot::from_multiboot(&two).is_none());
    }

    #[test]
    fn no_fallback_for_bad_modules_or_unsupported_boot_protocols() {
        let mut boot = Boot::from_multiboot(&map()).unwrap();
        for (i, v) in [
            (7, 4),
            (7, 7),
            (9, 17),
            (12, 4),
            (4112, 0),
            (0x211, 0),
            (0x216, 1),
            (0x221, 0),
            (0x244, 0),
            (0x246, 0),
            (0x242, 3),
            (0x273, 20),
            (0x23f, 0),
            (0x201, 12),
        ] {
            let mut data = image();
            data[i] = v;
            assert!(boot.load(&data).is_none(), "offset {i}");
        }
        for n in 0..image().len() {
            assert!(boot.load(&image()[..n]).is_none());
        }
    }
}
