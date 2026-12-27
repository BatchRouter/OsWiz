//! Strict DOS path subset for the diskless PE lab. No host path conversion.
//! Current directory is D:\, and only the two archive mounts exist.
const PREFIX: &[u8] = b"windows/";
const MAX: usize = 100; // USTAR name field
pub struct DosPath {
    key: [u8; MAX],
    len: usize,
}

fn valid(part: &[u8]) -> bool {
    if part.is_empty()
        || matches!(part.last(), Some(b' ' | b'.'))
        || part
            .iter()
            .any(|b| !(0x20..=0x7e).contains(b) || b"<>:\"/\\|?*".contains(b))
    {
        return false;
    }
    let mut stem = part.split(|&b| b == b'.').next().unwrap_or_default();
    while let Some(shorter) = stem.strip_suffix(b" ") {
        stem = shorter;
    }
    ![
        b"CON".as_slice(),
        b"PRN",
        b"AUX",
        b"NUL",
        b"CONIN$",
        b"CONOUT$",
    ]
    .iter()
    .any(|s| s.eq_ignore_ascii_case(stem))
        && !(stem.len() == 4
            && matches!(stem[3], b'1'..=b'9')
            && (stem[..3].eq_ignore_ascii_case(b"COM") || stem[..3].eq_ignore_ascii_case(b"LPT")))
}

pub fn mount_name(key: &[u8]) -> bool {
    (key.starts_with(b"windows/c/") || key.starts_with(b"windows/d/"))
        && key.len() <= MAX
        && key[10..].split(|&b| b == b'/').all(valid)
}

impl DosPath {
    pub fn parse(raw: &[u8]) -> Option<Self> {
        let sep = |b: &u8| matches!(b, b'\\' | b'/');
        if raw.is_empty() || raw.len() >= 260 || raw.last().is_some_and(sep) {
            return None;
        }
        let (drive, mut tail) = if raw.get(1) == Some(&b':') {
            let letter = raw[0].to_ascii_lowercase();
            if !matches!(letter, b'c' | b'd') || !raw.get(2).is_some_and(sep) {
                return None;
            }
            (letter, &raw[2..])
        } else {
            (b'd', raw)
        };
        if tail.first().is_some_and(sep) {
            tail = &tail[1..];
        }
        let mut path = Self {
            key: [0; MAX],
            len: 9,
        };
        path.key[..8].copy_from_slice(PREFIX);
        path.key[8] = drive;
        for part in tail.split(sep) {
            match part {
                b"." => continue,
                b".." => {
                    let pos = path.key[..path.len].iter().rposition(|&b| b == b'/')?;
                    if pos < 9 {
                        return None;
                    }
                    path.len = pos;
                }
                _ if valid(part) => {
                    let end = path.len + 1 + part.len();
                    if end > MAX {
                        return None;
                    }
                    path.key[path.len] = b'/';
                    path.key[path.len + 1..end].copy_from_slice(part);
                    path.len = end;
                }
                _ => return None,
            }
        }
        (path.len > 9).then_some(path)
    }
    pub fn key(&self) -> &[u8] {
        &self.key[..self.len]
    }
    pub fn full(&self) -> impl Iterator<Item = u16> + '_ {
        [self.key[8].to_ascii_uppercase(), b':']
            .into_iter()
            .chain(self.key[9..self.len].iter().copied())
            .map(|b| u16::from(if b == b'/' { b'\\' } else { b }))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn drives_and_relative_files() {
        for p in [
            br"d:\Games\Demo.exe".as_slice(),
            br"Games/./old/../Demo.exe",
            br"\Games\Demo.exe",
        ] {
            let path = DosPath::parse(p).unwrap();
            assert_eq!(path.key(), b"windows/d/Games/Demo.exe");
            assert!(
                path.full()
                    .eq(br"D:\Games\Demo.exe".iter().copied().map(u16::from))
            );
        }
        assert_eq!(
            DosPath::parse(br"C:\Program Files (x86)\Steam")
                .unwrap()
                .key(),
            b"windows/c/Program Files (x86)/Steam"
        );
    }
    #[test]
    fn reject_ambiguous_names() {
        for p in [
            br"\\host\drive".as_slice(),
            br"\\?\D:\foo",
            br"D:foo",
            br"E:\x",
            br"c:\..\x",
            br"..\foo",
            br"test:stream",
            b"con.txt",
            b"aux .cfg",
            b"Nul",
            b"lpt1",
            b"com9",
            b"x.",
            b"x ",
            b"\xff",
            b"x\0",
            b"foo//x",
            b"/",
            b"*/o",
            &[b'x'; 260],
        ] {
            assert!(DosPath::parse(p).is_none(), "{p:?}");
        }
        for k in [
            b"windows/d/../x".as_slice(),
            b"windows/C/x",
            b"windows/d//x",
            br"windows/d/a\b",
            b"windows/d/prn.dat",
        ] {
            assert!(!mount_name(k));
        }
    }
}
