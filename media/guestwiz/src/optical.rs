//! Read the native builder's small ISO 9660 profile. Never mount either installer.
//! Trust comes from verifying the whole OsWiz image before boot. The embedded
//! hashes detect corruption and make sure we project the intended files.
use super::invalid;
use linux_raw_sys::loop_device::{
    LO_FLAGS_AUTOCLEAR, LO_FLAGS_READ_ONLY, LOOP_CONFIGURE, loop_config,
};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Seek, SeekFrom};
use std::os::fd::AsRawFd;
use std::os::unix::fs::{FileTypeExt, MetadataExt, OpenOptionsExt, PermissionsExt, fchown};
use std::path::Path;

const SECTOR: u64 = 2048;
const WINDOWS: &str = "windows/setup.iso";
const INTEL: &str = "macos/intel.iso";
// Same partitioned base system as media/macos/recovery_iso.py.
const BASE_BYTES: u64 = 2_011_959_296;
const BASE_HASH: &str = "777b370ac88401396f50c9ded6c2d17ef7d45e7531868a603659c7aeecfa00eb";

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
struct Region {
    start: u64,
    len: u64,
}

impl Region {
    fn end(self) -> u64 {
        self.start + self.len
    }
    fn sector(self, reader: &mut (impl Read + Seek), index: u64) -> io::Result<[u8; 2048]> {
        if index >= self.len / SECTOR {
            return invalid("sector outside volume");
        }
        let mut buf = [0; 2048];
        reader.seek(SeekFrom::Start(self.start + index * SECTOR))?;
        reader.read_exact(&mut buf)?;
        Ok(buf)
    }

    fn root(self, reader: &mut (impl Read + Seek), label: &[u8]) -> io::Result<Self> {
        let pvd = self.sector(reader, 16)?;
        if &pvd[..7] != b"\x01CD001\x01"
            || pvd[40..72].trim_ascii_end() != label
            || both(&pvd[80..88])? * SECTOR != self.len
            || pvd[128..132] != [0, 8, 8, 0]
            || pvd[156] != 34
        {
            return invalid("wrong optical volume");
        }
        let (name, root, flags) = self.record(&pvd[156..190])?;
        if name != [0] || flags != 2 || root.len != SECTOR {
            return invalid("unexpected optical root");
        }
        Ok(root)
    }

    fn record(self, data: &[u8]) -> io::Result<(&[u8], Self, u8)> {
        if data.len() < 34
            || usize::from(data[0]) != data.len()
            || data[1] != 0
            || data[26..32] != [0, 0, 1, 0, 0, 1]
            || data[32] == 0
            || 33 + usize::from(data[32]) > data.len()
        {
            return invalid("invalid ISO directory record");
        }
        let name = &data[33..33 + usize::from(data[32])];
        let part = Self {
            start: self.start + both(&data[2..10])? * SECTOR,
            len: both(&data[10..18])?,
        };
        if part.start < self.start + 17 * SECTOR || part.len == 0 || part.end() > self.end() {
            return invalid("record outside optical volume");
        }
        Ok((name.strip_suffix(b";1").unwrap_or(name), part, data[25]))
    }

    fn find(self, data: &[u8; 2048], key: &[u8], dir: bool) -> io::Result<Self> {
        let mut rest = &data[..];
        let mut result: Option<Self> = None;
        let mut more = false;
        while let Some(&size) = rest.first() {
            if size == 0 {
                break;
            }
            let Some((raw, tail)) = rest.split_at_checked(size as usize) else {
                return invalid("split optical record");
            };
            rest = tail;
            let (name, part, flags) = self.record(raw)?;
            if !name.eq_ignore_ascii_case(key) {
                if more {
                    return invalid("interleaved optical file");
                }
                continue;
            }
            if dir && (flags != 2 || part.len != SECTOR)
                || !dir && !matches!(flags, 0 | 128)
                || flags == 128 && !part.len.is_multiple_of(SECTOR)
            {
                return invalid("wrong optical record type");
            }
            if let Some(first) = &mut result {
                if !more || first.end() != part.start {
                    return invalid("duplicate or fragmented optical file");
                }
                first.len += part.len;
            } else {
                result = Some(part);
            }
            more = flags == 128;
        }
        match result {
            Some(part) if !more && rest.iter().all(|b| *b == 0) => Ok(part),
            _ => invalid("missing or incomplete optical entry"),
        }
    }
}

fn both(field: &[u8]) -> io::Result<u64> {
    let n = u32::from_le_bytes(field[..4].try_into().unwrap());
    if n.to_be_bytes() != field[4..] {
        return invalid("inconsistent optical length");
    }
    Ok(u64::from(n))
}

struct Layout {
    win: Region,
    mac: Region,
    base: Region,
    manifest: Value,
}

// A prepared Windows VM already has its system disk. Its companion needs
// only the two Sierra projections. The Windows DVD remains inaccessible.
#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Profile {
    Installers,
    Recovery,
    Deploy,
}

impl Profile {
    fn regions(self, layout: &Layout) -> impl Iterator<Item = (u32, Region)> {
        [(0, layout.win), (1, layout.mac), (2, layout.base)]
            .into_iter()
            .skip(usize::from(self == Self::Recovery))
            .take(if self == Self::Deploy { 1 } else { 3 })
    }
}

impl Layout {
    fn read(reader: &mut (impl Read + Seek), len: u64) -> io::Result<Self> {
        let disc = Region { start: 0, len };
        let root = disc.root(reader, b"OSWIZ")?.sector(reader, 0)?;
        let meta = disc.find(&root, b"manifest.json", false)?;
        if meta.len > 64 << 10 {
            return invalid("oversized disc manifest");
        }
        reader.seek(SeekFrom::Start(meta.start))?;
        let manifest: Value = serde_json::from_reader(reader.take(meta.len))?;
        if manifest["format"] != 1
            || manifest["profile"] != "ShellWiz"
            || manifest["desktop_mode"] != "kernelwiz-handoff-v1"
            || manifest["guest_media"] != "ahci-v1"
            || manifest["windows"]["profile"] != "tiny11"
            || manifest["macos"]["profile"] != "intel-efi"
        {
            return invalid("expected a combined Tiny11 and Intel handoff disc");
        }
        let windows = disc.find(&root, b"windows", true)?.sector(reader, 0)?;
        let macos = disc.find(&root, b"macos", true)?.sector(reader, 0)?;
        let win = disc.find(&windows, b"setup.iso", false)?;
        let mac = disc.find(&macos, b"intel.iso", false)?;
        if win.start < mac.end() && mac.start < win.end() {
            return invalid("overlapping installers");
        }
        for (name, part) in [(WINDOWS, win), (INTEL, mac)] {
            let item = &manifest["files"][name];
            if !(65536..=32 << 30).contains(&part.len)
                || !part.len.is_multiple_of(SECTOR)
                || item["bytes"] != part.len
                || !item["sha256"]
                    .as_str()
                    .is_some_and(|s| s.len() == 64 && s.bytes().all(|b| b.is_ascii_hexdigit()))
            {
                return invalid("unexpected installer extent");
            }
        }
        let mac_root = mac.root(reader, b"OSWIZ_RECOVERY")?;
        let base = mac.find(&mac_root.sector(reader, 0)?, b"base.gpt", false)?;
        if base.len != BASE_BYTES || base.start < mac_root.end() {
            return invalid("expected the partitioned recovery disc");
        }
        Ok(Self {
            win,
            mac,
            base,
            manifest,
        })
    }

    // Hash the nested partition in the same pass to avoid a second DVD read.
    fn verify(
        &self,
        reader: &mut (impl Read + Seek),
        profile: Profile,
        mut progress: impl FnMut(u64) -> io::Result<()>,
    ) -> io::Result<()> {
        let mut block = vec![0; 2 << 20];
        let mut recovery = Sha256::new();
        let mut done = 0;
        let mut last = 0;
        let total = match profile {
            Profile::Installers => self.win.len + self.mac.len,
            Profile::Recovery => self.mac.len,
            Profile::Deploy => self.win.len,
        };
        for (name, part) in [(WINDOWS, self.win), (INTEL, self.mac)] {
            if (profile == Profile::Recovery && name == WINDOWS)
                || (profile == Profile::Deploy && name == INTEL)
            {
                continue;
            }
            reader.seek(SeekFrom::Start(part.start))?;
            let mut section = Sha256::new();
            let mut pos = part.start;
            while pos < part.end() {
                let length = (part.end() - pos).min(block.len() as u64);
                let bytes = &mut block[..length as usize];
                reader.read_exact(bytes)?;
                section.update(&*bytes);
                let start = pos.max(self.base.start);
                let stop = (pos + length).min(self.base.end());
                if start < stop {
                    recovery.update(&bytes[(start - pos) as usize..(stop - pos) as usize]);
                }
                pos += length;
                done += length;
                let percent = done * 100 / total;
                if percent > last {
                    progress(percent)?;
                    last = percent;
                }
            }
            if self.manifest["files"][name]["sha256"] != format!("{:x}", section.finalize()) {
                return invalid("installer digest mismatch");
            }
        }
        if profile != Profile::Deploy && format!("{:x}", recovery.finalize()) != BASE_HASH {
            return invalid("recovery volume digest mismatch");
        }
        Ok(())
    }
}

fn device(name: &str, major: u32, minor: u32) -> io::Result<File> {
    let file = OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW)
        .open(Path::new("/dev").join(name))?;
    let info = file.metadata()?;
    if !info.file_type().is_block_device()
        || info.rdev() != libc::makedev(major, minor)
        || info.uid() != 0
        || info.mode() & 0o077 != 0
    {
        return invalid("expected a private block device");
    }
    Ok(file)
}

fn capacity(name: &str) -> io::Result<u64> {
    let dir = Path::new("/sys/block").join(name);
    if fs::read_to_string(dir.join("ro"))?.trim_end() != "1" {
        return invalid("writable optical device");
    }
    let sectors = fs::read_to_string(dir.join("size"))?;
    match sectors.trim_end().parse::<u64>() {
        Ok(n) if n > 0 && n <= (80 << 21) && n.is_multiple_of(4) => Ok(n * 512),
        _ => invalid("invalid optical device size"),
    }
}

// Hold the selected devices open until their QEMU processes have exited.
// AUTOCLEAR detaches on last close, including on partial startup failure.
pub struct Views {
    _handles: Vec<File>,
    pub profile: Profile,
}

impl Views {
    pub fn open(
        profile: Profile,
        second: bool,
        progress: impl FnMut(u64) -> io::Result<()>,
    ) -> io::Result<Self> {
        let (name, minor) = match (profile, second) {
            (_, false) => ("sr0", 0),
            (Profile::Recovery | Profile::Deploy, true) => ("sr1", 1),
            _ => return invalid("installer preview requires the boot DVD"),
        };
        let mut dvd = device(name, 11, minor)?;
        let layout = Layout::read(&mut dvd, capacity(name)?)?;
        println!("OW_LINUX_DVD_FOUND");
        layout.verify(&mut dvd, profile, progress)?;
        let attach = |index: u32, region: Region| -> io::Result<File> {
            let name = format!("loop{index}");
            let file = device(&name, 7, index)?;
            // SAFETY: Linux loop_config contains only integer fields and arrays.
            // Zeroed reserved fields and no encryption or partition scanning.
            let mut spec: loop_config = unsafe { std::mem::zeroed() };
            spec.fd = dvd.as_raw_fd() as u32;
            spec.block_size = SECTOR as u32;
            spec.info.lo_offset = region.start;
            spec.info.lo_sizelimit = region.len;
            spec.info.lo_flags = LO_FLAGS_READ_ONLY as u32 | LO_FLAGS_AUTOCLEAR as u32;
            // SAFETY: both descriptors and the complete kernel ABI struct
            // remain live for the ioctl. CONFIGURE rejects occupied devices.
            if unsafe { libc::ioctl(file.as_raw_fd(), LOOP_CONFIGURE as _, &spec) } < 0 {
                return Err(io::Error::last_os_error());
            }
            if capacity(&name)? != region.len {
                return invalid("unexpected optical projection size");
            }
            Ok(file)
        };
        let views = Self {
            _handles: profile
                .regions(&layout)
                .map(|(index, part)| attach(index, part))
                .collect::<io::Result<_>>()?,
            profile,
        };
        println!("OW_LINUX_DVD_VERIFIED");
        Ok(views)
    }
}

impl Drop for Views {
    fn drop(&mut self) {
        for file in &self._handles {
            let _ = fchown(file, Some(0), Some(0));
            let _ = file.set_permissions(fs::Permissions::from_mode(0o600));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;

    fn number(bytes: &mut [u8], n: u32) {
        bytes[..4].copy_from_slice(&n.to_le_bytes());
        bytes[4..8].copy_from_slice(&n.to_be_bytes());
    }

    fn entry(name: &[u8], sector: u32, bytes: u32, flags: u8) -> Vec<u8> {
        let mut data = vec![0; 33 + name.len()];
        data[0] = data.len() as u8;
        number(&mut data[2..10], sector);
        number(&mut data[10..18], bytes);
        data[25] = flags;
        data[26..32].copy_from_slice(&[0, 0, 1, 0, 0, 1]);
        data[32] = name.len() as u8;
        data[33..].copy_from_slice(name);
        data
    }

    fn directory(records: &[Vec<u8>]) -> [u8; 2048] {
        let raw = records.concat();
        let mut data = [0; 2048];
        data[..raw.len()].copy_from_slice(&raw);
        data
    }

    #[test]
    fn resolves_nested_sectors_without_reading_or_mounting_the_images() {
        // Allocate only the descriptor and directory prefix of a synthetic DVD.
        let mut bytes = vec![0; 84 * 2048];
        let mac_len = BASE_BYTES as u32 + 20 * 2048;
        let size = 64 * 2048 + mac_len;
        for (start, length, label) in [(0, size, "OSWIZ"), (64, mac_len, "OSWIZ_RECOVERY")] {
            let pvd = &mut bytes[(start + 16) * 2048..][..2048];
            pvd[..7].copy_from_slice(b"\x01CD001\x01");
            pvd[40..72].fill(b' ');
            pvd[40..40 + label.len()].copy_from_slice(label.as_bytes());
            number(&mut pvd[80..88], length / 2048);
            pvd[128..132].copy_from_slice(&[0, 8, 8, 0]);
            pvd[156..190].copy_from_slice(&entry(&[0], 18, 2048, 2));
        }
        let manifest = serde_json::json!({
            "format":1, "profile":"ShellWiz", "desktop_mode":"kernelwiz-handoff-v1",
            "guest_media":"ahci-v1", "windows":{"profile":"tiny11"}, "macos":{"profile":"intel-efi"},
            "files":{(WINDOWS):{"bytes":65536,"sha256":"0".repeat(64)},
                     (INTEL):{"bytes":mac_len,"sha256":"1".repeat(64)}}
        }).to_string();
        bytes[21 * 2048..][..manifest.len()].copy_from_slice(manifest.as_bytes());
        for (index, entries) in [
            (
                18,
                vec![
                    entry(b"MANIFEST.JSON;1", 21, manifest.len() as u32, 0),
                    entry(b"WINDOWS", 19, 2048, 2),
                    entry(b"MACOS", 20, 2048, 2),
                ],
            ),
            (19, vec![entry(b"SETUP.ISO;1", 32, 65536, 0)]),
            (20, vec![entry(b"INTEL.ISO;1", 64, mac_len, 0)]),
            (82, vec![entry(b"BASE.GPT;1", 20, BASE_BYTES as u32, 0)]),
        ] {
            bytes[index * 2048..][..2048].copy_from_slice(&directory(&entries));
        }
        let read = |bytes: &[u8]| Layout::read(&mut Cursor::new(bytes), u64::from(size));
        let result = read(&bytes).unwrap();
        assert_eq!(
            Profile::Recovery.regions(&result).collect::<Vec<_>>(),
            [(1, result.mac), (2, result.base)]
        );
        assert_eq!(Profile::Installers.regions(&result).count(), 3);
        assert_eq!(
            Profile::Deploy.regions(&result).collect::<Vec<_>>(),
            [(0, result.win)]
        );
        assert_eq!(result.base.start, 84 * SECTOR);
        assert_eq!(result.win.end(), result.mac.start);
        assert_eq!(result.base.end(), result.mac.end());
        for i in [
            16 * 2048,
            18 * 2048 + 32,
            21 * 2048,
            80 * 2048 + 40,
            82 * 2048 + 10,
        ] {
            bytes[i] ^= 1;
            assert!(read(&bytes).is_err());
            bytes[i] ^= 1;
        }
        number(&mut bytes[19 * 2048 + 2..], 33);
        assert!(read(&bytes).is_err());
    }

    #[test]
    fn contiguous_large_dvds_only() {
        let disc = Region {
            start: 0,
            len: 10 << 30,
        };
        let first = entry(b"SETUP.ISO;1", 32, 0xfffff800, 128);
        let next = entry(b"SETUP.ISO;1", 32 + 0x1fffff, 4096, 0);
        let find = |parts: &[Vec<u8>]| disc.find(&directory(parts), b"setup.iso", false);
        assert_eq!(
            find(&[first.clone(), next.clone()]).unwrap(),
            Region {
                start: 32 * SECTOR,
                len: (1 << 32) + 2048
            }
        );
        assert!(find(std::slice::from_ref(&first)).is_err());
        assert!(find(&[next.clone(), next.clone()]).is_err());
        assert!(find(&[first.clone(), entry(b"SETUP.ISO;1", 33, 4096, 0)]).is_err());
        assert!(find(&[first, entry(b"OTHER", 77, 2048, 0), next]).is_err());
    }

    #[test]
    fn rejects_inconsistent_bounds_and_record_lengths() {
        let region = Region {
            start: 32 * SECTOR,
            len: 40 * SECTOR,
        };
        let part = entry(b"BASE.GPT;1", 38, 4096, 0);
        assert_eq!(region.record(&part).unwrap().1.end(), region.end());
        for n in 0..part.len() {
            assert!(region.record(&part[..n]).is_err());
        }
        for i in [0, 1, 2, 6, 10, 14, 26, 27, 28, 30, 32] {
            let mut bad = part.clone();
            bad[i] ^= 0x80;
            assert!(region.record(&bad).is_err());
        }
        assert!(region.record(&entry(b"BASE.GPT;1", 39, 4096, 0)).is_err());
        assert!(region.record(&entry(b"BASE.GPT;1", 16, 2048, 0)).is_err());
        assert!(
            region
                .find(&directory(&[entry(b"ROOT", 18, 2048, 0)]), b"root", true)
                .is_err()
        );
    }

    #[test]
    fn detects_corruption_and_honors_cancellation_before_exposing_devices() {
        let layout = Layout {
            win: Region {
                start: 0,
                len: 2048,
            },
            mac: Region {
                start: 2048,
                len: 4096,
            },
            base: Region {
                start: 4096,
                len: 2048,
            },
            manifest: serde_json::json!({"files":{
                (WINDOWS):{"sha256":format!("{:x}",Sha256::digest([0;2048]))},
                (INTEL):{"sha256":format!("{:x}",Sha256::digest([0;4096]))}
            }}),
        };
        let mut media = Cursor::new(vec![0; 6144]);
        let mut win_only = Cursor::new(vec![0; 2048]);
        layout
            .verify(&mut win_only, Profile::Deploy, |n| {
                assert_eq!(n, 100);
                Ok(())
            })
            .unwrap();
        win_only.get_mut()[1024] = 1;
        assert_eq!(
            layout
                .verify(&mut win_only, Profile::Deploy, |_| Ok(()))
                .unwrap_err()
                .to_string(),
            "installer digest mismatch"
        );
        assert_eq!(
            layout
                .verify(&mut media, Profile::Installers, |_| Err(
                    io::ErrorKind::Interrupted.into()
                ))
                .unwrap_err()
                .kind(),
            io::ErrorKind::Interrupted
        );
        let mut progress = Vec::new();
        let error = layout
            .verify(&mut media, Profile::Installers, |n| {
                progress.push(n);
                Ok(())
            })
            .unwrap_err();
        assert_eq!(error.to_string(), "recovery volume digest mismatch");
        assert_eq!(progress, [33, 100]);
        for index in [0, 2048, 6143] {
            media.get_mut()[index] = 1;
            assert_eq!(
                layout
                    .verify(&mut media, Profile::Installers, |_| Ok(()))
                    .unwrap_err()
                    .to_string(),
                "installer digest mismatch"
            );
            media.get_mut()[index] = 0;
        }
        media.get_mut().truncate(6143);
        assert_eq!(
            layout
                .verify(&mut media, Profile::Installers, |_| Ok(()))
                .unwrap_err()
                .kind(),
            io::ErrorKind::UnexpectedEof
        );
    }

    #[test]
    fn app_console_hashes_only_the_sierra_image_and_its_recovery_partition() {
        let layout = Layout {
            win: Region {
                start: 0,
                len: 2048,
            },
            mac: Region {
                start: 2048,
                len: 4096,
            },
            base: Region {
                start: 4096,
                len: 2048,
            },
            manifest: serde_json::json!({"files":{
                (WINDOWS):{"sha256":"unused"},
                (INTEL):{"sha256":format!("{:x}",Sha256::digest([0;4096]))}
            }}),
        };
        let mut media = Cursor::new(vec![0; 6144]);
        let mut progress = Vec::new();
        let result = layout.verify(&mut media, Profile::Recovery, |n| {
            progress.push(n);
            Ok(())
        });
        assert_eq!(progress, [100]);
        assert_eq!(
            result.unwrap_err().to_string(),
            "recovery volume digest mismatch"
        );
        for point in [2048, 4096, 6143] {
            media.get_mut()[point] = 1;
            assert_eq!(
                layout
                    .verify(&mut media, Profile::Recovery, |_| Ok(()))
                    .unwrap_err()
                    .to_string(),
                "installer digest mismatch"
            );
            media.get_mut()[point] = 0;
        }
    }
}
