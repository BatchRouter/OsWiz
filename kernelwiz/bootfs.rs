//! Read-only filesystem carried by a single POSIX ustar boot module.
//! Files borrow the verified boot memory. Nothing is extracted to a host path.
pub const STANDARD_ARCHIVE: usize = 48 * 1024 * 1024;
pub const MAX_ARCHIVE: usize = 80 * 1024 * 1024;
const COUNT: usize = 48;
const BLOCK: usize = 512;

#[derive(Clone, Copy, Debug)]
pub struct File<'a> {
    pub name: &'a [u8],
    pub data: &'a [u8],
    pub ino: u64,
}

#[derive(Clone, Copy)]
pub struct Handle<'a> {
    pub file: File<'a>,
    pub offset: u64,
    pub cloexec: bool,
    pub flags: u64,
}

#[derive(Clone)]
pub struct Files<'a> {
    entries: [Option<File<'a>>; COUNT],
    descriptors: [Option<Handle<'a>>; 8],
}

impl Default for Files<'_> {
    fn default() -> Self {
        Self {
            entries: [None; COUNT],
            descriptors: [None; 8],
        }
    }
}

fn octal(field: &[u8]) -> Option<usize> {
    let digits = field.split(|b| matches!(b, b' ' | 0)).next()?;
    if digits.is_empty() || field[digits.len()..].iter().any(|b| !matches!(b, b' ' | 0)) {
        return None;
    }
    digits.iter().try_fold(0usize, |n, &b| match b {
        b'0'..=b'7' => n.checked_mul(8)?.checked_add((b - b'0') as usize),
        _ => None,
    })
}

impl<'a> Files<'a> {
    pub fn parse(mut bytes: &'a [u8]) -> Option<Self> {
        if !bytes.len().is_multiple_of(BLOCK) || bytes.len() > MAX_ARCHIVE {
            return None;
        }
        let mut files = Self::default();
        for index in 0..=COUNT {
            let header = bytes.get(..BLOCK)?;
            if header.iter().all(|&b| b == 0) {
                return (index > 0 && bytes.len() >= 2 * BLOCK && bytes.iter().all(|&b| b == 0))
                    .then_some(files);
            }
            if index == COUNT
                || &header[257..265] != b"ustar\0\x30\x30"
                || !matches!(header[156], 0 | b'0')
                || header[345..500].iter().any(|&b| b != 0)
                || header[157..257].iter().any(|&b| b != 0)
            {
                return None;
            }
            let sum = header[..148]
                .iter()
                .chain(&header[156..])
                .map(|&b| b as usize)
                .sum::<usize>()
                + 8 * 32;
            if octal(&header[148..156])? != sum {
                return None;
            }
            let end = header[..100].iter().position(|&b| b == 0).unwrap_or(100);
            let name = &header[..end];
            let mounted = index > 0
                && crate::paths::mount_name(name)
                && files
                    .first()
                    .is_some_and(|file| file.data.starts_with(b"MZ"));
            if name.is_empty()
                || matches!(name, b"." | b"..")
                || !mounted
                    && !name.iter().all(|b| {
                        b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-' | b'+')
                    })
                || header[end..100].iter().any(|&b| b != 0)
                || if mounted {
                    files
                        .entries
                        .iter()
                        .flatten()
                        .any(|f| f.name.eq_ignore_ascii_case(name))
                } else {
                    files.lookup(name).is_some()
                }
            {
                return None;
            }
            let size = octal(&header[124..136])?;
            let payload = bytes.get(BLOCK..)?;
            let data = payload.get(..size)?;
            bytes = payload.get(size.next_multiple_of(BLOCK)..)?;
            files.entries[index] = Some(File {
                name,
                data,
                ino: index as u64 + 2,
            });
        }
        None
    }
    pub fn close_exec(&mut self) {
        for slot in &mut self.descriptors {
            if slot.is_some_and(|handle| handle.cloexec) {
                *slot = None;
            }
        }
    }
    pub fn first(&self) -> Option<File<'a>> {
        self.entries[0]
    }
    pub fn lookup(&self, path: &[u8]) -> Option<File<'a>> {
        let path = path
            .strip_prefix(b"/")
            .or_else(|| path.strip_prefix(b"./"))
            .unwrap_or(path);
        if path.contains(&b'/') {
            return None;
        }
        self.entries
            .iter()
            .flatten()
            .find(|f| f.name == path)
            .copied()
    }
    pub fn windows(&self, path: &crate::paths::DosPath) -> Option<File<'a>> {
        self.entries
            .iter()
            .flatten()
            .find(|f| f.name.eq_ignore_ascii_case(path.key()))
            .copied()
    }
    pub fn open(&mut self, file: File<'a>, flags: u64) -> Result<u64, i64> {
        let slot = self
            .descriptors
            .iter()
            .position(Option::is_none)
            .ok_or(24)?;
        self.descriptors[slot] = Some(Handle {
            file,
            offset: 0,
            cloexec: flags & 0x80000 != 0,
            flags: flags & 0x8800,
        });
        Ok(slot as u64 + 3)
    }
    fn slot(&mut self, fd: u64) -> Result<&mut Option<Handle<'a>>, i64> {
        self.descriptors
            .get_mut(fd.checked_sub(3).ok_or(9)? as usize)
            .ok_or(9)
    }
    pub fn get(&mut self, fd: u64) -> Result<&mut Handle<'a>, i64> {
        self.slot(fd)?.as_mut().ok_or(9)
    }
    pub fn has(&self, fd: u64) -> bool {
        fd.checked_sub(3)
            .and_then(|i| self.descriptors.get(i as usize))
            .is_some_and(Option::is_some)
    }
    pub fn close(&mut self, fd: u64) -> Result<u64, i64> {
        self.slot(fd)?.take().ok_or(9)?;
        Ok(0)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn header(block: &mut [u8], name: &[u8]) {
        block[..name.len()].copy_from_slice(name);
        block[124..136].copy_from_slice(b"00000000003\0");
        block[156] = b'0';
        block[257..265].copy_from_slice(b"ustar\x0000");
        checksum(block);
    }
    fn checksum(h: &mut [u8]) {
        h[148..156].fill(b' ');
        let mut sum = h[..512].iter().map(|&v| v as usize).sum::<usize>();
        for b in h[148..154].iter_mut().rev() {
            *b = b'0' + (sum % 8) as u8;
            sum /= 8;
        }
        h[154] = 0;
    }
    #[test]
    fn dos_mounts_are_private_and_case_unambiguous() {
        let mut archive = [0u8; 4096];
        header(&mut archive[..512], b"probe.exe");
        header(&mut archive[1024..1536], b"windows/d/Test 1.dat");
        assert!(Files::parse(&archive).is_none());
        archive[512..515].copy_from_slice(b"MZ!");
        let fs = Files::parse(&archive).unwrap();
        assert!(fs.lookup(b"/windows/d/Test 1.dat").is_none());
        assert_eq!(
            fs.windows(&crate::paths::DosPath::parse(b"TEST 1.DAT").unwrap())
                .unwrap()
                .ino,
            3
        );
        header(&mut archive[2048..2560], b"windows/d/test 1.DAT");
        assert!(Files::parse(&archive).is_none());
    }
    #[test]
    fn accept_cpp_runtime_without_allowing_subdirectories() {
        let mut data = [0; 2048];
        header(&mut data, b"libstdc++.so.6");
        let files = Files::parse(&data).unwrap();
        assert!(files.lookup(b"/libstdc++.so.6").is_some());
        assert!(files.lookup(b"../libstdc++.so.6").is_none());
        data[4] = b'/';
        checksum(&mut data);
        assert!(Files::parse(&data).is_none());
    }
    #[test]
    fn independent_handles_and_reuse() {
        let mut data = [0; 2048];
        header(&mut data, b"one");
        data[512..515].copy_from_slice(b"abc");
        let mut fs = Files::parse(&data).unwrap();
        let file = fs.lookup(b"/one").unwrap();
        assert_eq!(file.data, b"abc");
        assert_eq!(fs.lookup(b"./one").unwrap().ino, file.ino);
        assert!(fs.lookup(b"../one").is_none());
        for fd in 3..11 {
            assert_eq!(fs.open(file, 0), Ok(fd));
        }
        assert_eq!(fs.open(file, 0), Err(24));
        fs.get(3).unwrap().offset = 2;
        assert_eq!(fs.get(4).unwrap().offset, 0);
        assert_eq!(fs.close(3), Ok(0));
        assert_eq!(fs.close(3), Err(9));
        assert_eq!(fs.open(file, 0x80000), Ok(3));
        assert_eq!(fs.get(3).unwrap().offset, 0);
        assert!(fs.get(3).unwrap().cloexec);
        assert!(!fs.has(u64::MAX));
        assert!(Files::default().get(3).is_err());
    }
    #[test]
    fn reject_ambiguous_or_incomplete_archives() {
        let mut base = [0; 3072];
        header(&mut base, b"one");
        assert!(Files::parse(&base[..1536]).is_none());
        for (i, b) in [
            (0, b'/'),
            (156, b'2'),
            (345, b'a'),
            (124, b'7'),
            (131, b'8'),
            (157, b'x'),
            (2550, 1),
        ] {
            let mut bad = base;
            bad[i] = b;
            checksum(&mut bad);
            assert!(Files::parse(&bad).is_none());
        }
        base[148] ^= 1;
        assert!(Files::parse(&base).is_none());
        checksum(&mut base);
        header(&mut base[1024..], b"one");
        assert!(Files::parse(&base).is_none());
        base[1024] = b't';
        checksum(&mut base[1024..]);
        assert!(Files::parse(&base).is_some());
    }
}
