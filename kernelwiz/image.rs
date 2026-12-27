//! Fixed-address, single-CPU loader for the bundled x86-64 programs.
//! Inputs are boot modules or immutable files in the OsWiz image. No dynamic linker or CRT.
use crate::{BASE, PAGE};
pub const MACH_BASE: u64 = 0x1_0000_0000;
pub const SIZE: usize = 512 * PAGE;
pub const BRIDGE: usize = SIZE - 18 * PAGE;
pub const LINUX_SP: usize = SIZE - 1024;
// Static Rust binaries may put large I/O buffers on the initial stack.
pub const STACK: usize = SIZE - 64 * PAGE;
pub const LINUX_LIMIT: usize = STACK - PAGE;
pub const R: u8 = 4;
pub const W: u8 = 2;
pub const X: u8 = 1;
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Linux,
    Windows,
    Mac,
}
pub struct Image {
    pub files: crate::bootfs::Files<'static>,
    pub kind: Kind,
    pub base: u64,
    pub entry: u64,
    pub pages: [u8; 512],
}
fn bytes<const N: usize>(data: &[u8], i: usize) -> Option<[u8; N]> {
    data.get(i..i.checked_add(N)?)?.try_into().ok()
}
fn u16at(b: &[u8], i: usize) -> Option<u16> {
    Some(u16::from_le_bytes(bytes(b, i)?))
}
fn u32at(b: &[u8], i: usize) -> Option<usize> {
    Some(u32::from_le_bytes(bytes(b, i)?) as usize)
}
fn u64at(b: &[u8], i: usize) -> Option<u64> {
    Some(u64::from_le_bytes(bytes(b, i)?))
}
fn name(b: &[u8], i: usize) -> Option<&[u8]> {
    let part = b.get(i..)?;
    part.get(..part.iter().take(128).position(|v| *v == 0)?)
}
impl Image {
    fn new(kind: Kind) -> Self {
        let mut img = Self {
            files: Default::default(),
            kind,
            base: if kind == Kind::Mac { MACH_BASE } else { BASE },
            entry: 0,
            pages: [0; 512],
        };
        let stack = if kind == Kind::Linux {
            STACK
        } else {
            SIZE - 16 * PAGE
        };
        img.pages[stack / PAGE..].fill(R | W);
        img
    }
    pub fn range(&self, addr: u64, size: u64, need: u8) -> Option<core::ops::Range<usize>> {
        let start = usize::try_from(addr.checked_sub(self.base)?).ok()?;
        let end = start.checked_add(usize::try_from(size).ok()?)?;
        if size == 0
            || end > SIZE
            || !self.pages[start / PAGE..=(end - 1) / PAGE]
                .iter()
                .all(|p| p & need == need)
        {
            return None;
        }
        Some(start..end)
    }
    fn segment(
        &mut self,
        mem: &mut [u8],
        addr: u64,
        len: u64,
        file: &[u8],
        flags: u8,
    ) -> Option<()> {
        let offset = usize::try_from(addr.checked_sub(self.base)?).ok()?;
        let end = offset.checked_add(usize::try_from(len).ok()?)?;
        let limit = if self.kind == Kind::Linux {
            LINUX_LIMIT
        } else {
            BRIDGE
        };
        if len == 0 || end > limit || file.len() > end - offset || !matches!(flags, 4..=6) {
            return None;
        }
        let pages = &mut self.pages[offset / PAGE..=(end - 1) / PAGE];
        if pages.iter().any(|&p| p != 0) {
            return None;
        }
        pages.fill(flags);
        mem.get_mut(offset..end)?
            .get_mut(..file.len())?
            .copy_from_slice(file);
        Some(())
    }
    fn elf(&mut self, b: &[u8], mem: &mut [u8]) -> Option<()> {
        if b.get(..7)? != b"\x7fELF\x02\x01\x01"
            || u16at(b, 16)? != 2
            || u16at(b, 18)? != 62
            || u32at(b, 20)? != 1
            || u16at(b, 52)? != 64
            || u16at(b, 54)? != 56
        {
            return None;
        }
        self.entry = u64at(b, 24)?;
        let count = u16at(b, 56)? as usize;
        if count > 64 {
            return None;
        }
        let off = u64at(b, 32)? as usize;
        let mut tls = None;
        for ph in b.get(off..)?.get(..count * 56)?.as_chunks::<56>().0 {
            match u32at(ph, 0)? {
                1 => {
                    let addr = u64at(ph, 16)?;
                    let at = u64at(ph, 8)? as usize;
                    let data = b.get(at..)?.get(..u64at(ph, 32)? as usize)?;
                    if addr as usize % PAGE != at % PAGE {
                        return None;
                    }
                    self.segment(
                        mem,
                        addr,
                        u64at(ph, 40)?,
                        data,
                        u32at(ph, 4)?.try_into().ok()?,
                    )?;
                }
                2 | 3 => return None,
                7 if tls.is_none() => tls = Some(ph),
                7 => return None,
                _ => {}
            }
        }
        // Static libc locates the TLS initializer via AT_PHDR and installs
        // its own FS base. Only accept one readable, file-backed template.
        if let Some(ph) = tls {
            let addr = u64at(ph, 16)?;
            let at = u64at(ph, 8)? as usize;
            let size = u64at(ph, 32)? as usize;
            let total = u64at(ph, 40)?;
            let align = u64at(ph, 48)?;
            if size as u64 > total
                || total == 0
                || total > LINUX_LIMIT as u64
                || !align.is_power_of_two()
                || align > PAGE as u64
                || addr % align != at as u64 % align
            {
                return None;
            }
            let range = self.range(addr, total, R)?;
            if range.end > LINUX_LIMIT
                || mem.get(range.start..range.start + size)? != b.get(at..)?.get(..size)?
            {
                return None;
            }
        }
        Some(())
    }
    /// Initial x86-64 process stack for fixed-address static Linux binaries.
    /// No environment, dynamic interpreter or invented random bytes.
    pub fn linux_stack(&self, file: &[u8], mem: &mut [u8], command: &[u8]) -> Option<()> {
        if self.kind != Kind::Linux || mem.len() != SIZE || command.len() > 255 {
            return None;
        }
        let offset = u64at(file, 32)?;
        let count = u16at(file, 56)? as u64;
        let phdr = BASE.checked_add(offset)?;
        let table = self.range(phdr, count.checked_mul(56)?, R)?;
        if mem.get(table.clone())? != file.get(table)? {
            return None;
        }
        let mut words = [0u64; 64];
        let mut cursor = LINUX_SP + 512;
        let mut argc = 0;
        for arg in command.split(|&v| v == b' ').filter(|a| !a.is_empty()) {
            if argc == 16 || arg.contains(&0) {
                return None;
            }
            argc += 1;
            words[argc] = BASE + cursor as u64;
            mem[cursor..cursor + arg.len()].copy_from_slice(arg);
            cursor += arg.len();
            mem[cursor] = 0;
            cursor += 1;
        }
        if argc == 0 {
            return None;
        }
        words[0] = argc as u64;
        // argv and envp are both null terminated, then the auxiliary vector.
        let aux = [
            3,
            phdr,
            4,
            56,
            5,
            count,
            6,
            PAGE as u64,
            9,
            self.entry,
            11,
            1000,
            12,
            1000,
            13,
            1000,
            14,
            1000,
            23,
            0,
            31,
            words[1],
            0,
            0,
        ];
        words[argc + 3..argc + 3 + aux.len()].copy_from_slice(&aux);
        for (dest, word) in mem[LINUX_SP..].as_chunks_mut::<8>().0.iter_mut().zip(words) {
            dest.copy_from_slice(&word.to_le_bytes());
        }
        Some(())
    }
    fn mach(&mut self, b: &[u8], mem: &mut [u8]) -> Option<()> {
        if u32at(b, 4)? != 0x1000007 || u32at(b, 12)? != 2 {
            return None;
        }
        let mut cmds = b.get(32..)?.get(..u32at(b, 20)?)?;
        let n = u32at(b, 16)?;
        if n > 128 {
            return None;
        }
        let mut main = None;
        let mut text = None;
        for _ in 0..n {
            let size = u32at(cmds, 4)?;
            if size < 8 || size % 8 != 0 {
                return None;
            }
            let cmd = cmds.get(..size)?;
            cmds = &cmds[size..];
            match u32at(cmd, 0)? {
                0x19 => {
                    let addr = u64at(cmd, 24)?;
                    let len = u64at(cmd, 32)?;
                    let offset = u64at(cmd, 40)? as usize;
                    let count = u64at(cmd, 48)? as usize;
                    let prot = u32at(cmd, 60)?;
                    if addr == 0 && prot == 0 && count == 0 && len == MACH_BASE {
                        continue;
                    }
                    if prot > 7 {
                        return None;
                    }
                    let flags = (((prot & 1) << 2) | (prot & 2) | ((prot & 4) >> 2)) as u8;
                    if cmd.get(8..15)? == b"__TEXT\0" {
                        text = Some((addr, offset, count));
                    }
                    self.segment(mem, addr, len, b.get(offset..)?.get(..count)?, flags)?;
                }
                0x80000028 if main.is_none() => main = Some(u64at(cmd, 8)? as usize),
                0xc if name(cmd, u32at(cmd, 8)?)? == b"/usr/lib/libSystem.B.dylib" => {}
                0xe if name(cmd, u32at(cmd, 8)?)? == b"/usr/lib/dyld" => {}
                0x80000022 | 0x22 => {
                    for pos in [12, 20, 28, 36] {
                        if u32at(cmd, pos)? != 0 {
                            return None;
                        }
                    }
                }
                0xb if u32at(cmd, 28)? != 0 => return None,
                0xc | 0xe | 0x80000034 | 0x80000018 | 0x8000001f | 0x80000023 | 0x80000028 => {
                    return None;
                }
                _ => {}
            }
        }
        if !cmds.is_empty() {
            return None;
        }
        let (addr, offset, count) = text?;
        let at = main?.checked_sub(offset)?;
        if at >= count {
            return None;
        }
        self.entry = addr.checked_add(at as u64)?;
        Some(())
    }
    fn pe(&mut self, b: &[u8], mem: &mut [u8], bridge: &[u8]) -> Option<()> {
        let h = b.get(u32at(b, 60)?..)?;
        if h.get(..4)? != b"PE\0\0" || u16at(h, 4)? != 0x8664 || u16at(h, 22)? & 0x2002 != 2 {
            return None;
        }
        let sections = u16at(h, 6)? as usize;
        let opt = h.get(24..)?.get(..u16at(h, 20)? as usize)?;
        if u16at(opt, 0)? != 0x20b
            || u64at(opt, 24)? != BASE
            || u32at(opt, 32)? != PAGE
            || u32at(opt, 56)? > BRIDGE
            || sections > 64
            || u32at(opt, 108)? < 2
        {
            return None;
        }
        self.entry = BASE + u32at(opt, 16)? as u64;
        let header = u32at(opt, 60)?;
        self.segment(mem, BASE, header as u64, b.get(..header)?, R)?;
        for s in h
            .get(24 + opt.len()..)?
            .get(..sections * 40)?
            .as_chunks::<40>()
            .0
        {
            let pos = u32at(s, 12)?;
            let raw = u32at(s, 16)?;
            let len = u32at(s, 8)?.max(raw);
            let flags = (u32at(s, 36)? >> 29) as u8;
            let prot = (flags & 1) | ((flags & 2) << 1) | ((flags & 4) >> 1);
            if pos % PAGE != 0 || pos + len > u32at(opt, 56)? {
                return None;
            }
            let data = b.get(u32at(s, 20)?..)?.get(..raw)?;
            self.segment(mem, BASE + pos as u64, len as u64, data, prot)?;
        }
        if bridge.len() > PAGE || bridge.len() < 129 {
            return None;
        }
        mem[BRIDGE..BRIDGE + bridge.len()].copy_from_slice(bridge);
        self.pages[BRIDGE / PAGE] = R | X;
        let imports = u32at(opt, 120)?;
        let size = u32at(opt, 124)?;
        if size == 0 {
            return Some(());
        }
        self.range(BASE + imports as u64, size as u64, R)?;
        for j in 0..(size / 20).min(16) {
            let at = imports + j * 20;
            if mem[at..at + 20].iter().all(|&v| v == 0) {
                return Some(());
            }
            let dll = name(mem, u32at(mem, at + 12)?)?;
            if !dll.eq_ignore_ascii_case(b"kernel32.dll") {
                return None;
            }
            let iat = u32at(mem, at + 16)?;
            let lookup = match u32at(mem, at)? {
                0 => iat,
                k => k,
            };
            for index in 0..=64 {
                let rva = u64at(mem, lookup + index * 8)?;
                if rva == 0 {
                    break;
                }
                if index == 64 {
                    return None;
                }
                let func = name(mem, (rva as usize).checked_add(2)?)?;
                let stub = match func {
                    b"GetStdHandle" => 0,
                    b"WriteFile" => 64,
                    b"ExitProcess" => 128,
                    _ => return None,
                };
                let dest = iat + index * 8;
                self.range(BASE + dest as u64, 8, R)?;
                if dest + 8 > BRIDGE
                    || self.pages[dest / PAGE] & X != 0
                    || self.pages[(dest + 7) / PAGE] & X != 0
                {
                    return None;
                }
                mem[dest..dest + 8].copy_from_slice(&(BASE + BRIDGE as u64 + stub).to_le_bytes());
            }
        }
        None
    }
    pub fn load(b: &[u8], mem: &mut [u8], bridge: &[u8]) -> Option<Self> {
        if mem.len() != SIZE {
            return None;
        }
        mem.fill(0);
        let mut img = match b.get(..4)? {
            b"\x7fELF" => Self::new(Kind::Linux),
            b"\xcf\xfa\xed\xfe" => Self::new(Kind::Mac),
            [b'M', b'Z', _, _] => Self::new(Kind::Windows),
            _ => return None,
        };
        match img.kind {
            Kind::Linux => img.elf(b, mem)?,
            Kind::Mac => img.mach(b, mem)?,
            Kind::Windows => img.pe(b, mem, bridge)?,
        }
        img.range(img.entry, 1, R | X)?;
        if img.entry >= img.base + BRIDGE as u64 {
            return None;
        }
        Some(img)
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn mapping_rejects_aliases_bounds_and_writable_code() {
        let mut img = Image::new(Kind::Linux);
        let mut mem = [0; 8192];
        assert!(img.segment(&mut mem, BASE, 4096, b"code", R | X).is_some());
        assert!(img.segment(&mut mem, BASE + 8, 80, b"alias", R).is_none());
        assert!(
            img.segment(&mut mem, BASE + 4096, 4096, b"", R | W | X)
                .is_none()
        );
        assert!(
            img.segment(&mut mem, BASE + 4096, u64::MAX, b"", R)
                .is_none()
        );
        assert!(img.range(BASE, 4096, X).is_some());
        assert!(img.range(BASE, 4096, W).is_none());
        assert!(img.range(BASE, 4097, R).is_none());
        assert!(img.range(BASE + STACK as u64, 4096, W).is_some());
        assert!(img.range(BASE + STACK as u64 - 1, 2, W).is_none());
        assert!(img.range(BASE + 8, u64::MAX, R).is_none());
    }
}
