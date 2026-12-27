//! Single-CPU x86-64 loader for boot modules and embedded programs.
//! Inputs are boot modules or immutable files in the OsWiz image. Linux PIE images supply their own interpreter.
use crate::{BASE, PAGE};
pub const MACH_BASE: u64 = 0x1_0000_0000;
pub const SIZE: usize = 512 * PAGE;
pub const PIE_BASE: u64 = 0x2000_0000;
pub const PIE_SIZE: usize = 64 * 1024 * 1024;
pub const EXTENDED_SIZE: usize = 416 * 1024 * 1024;
pub const PROCESSES: usize = 4;
pub const PAGES: usize = EXTENDED_SIZE / PAGE;
pub const INTERP_OFFSET: usize = 48 * 1024 * 1024;
const STACK_SIZE: usize = 2 * 1024 * 1024;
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
#[derive(Clone)]
pub struct Image {
    pub slot: usize,
    pub session: bool,
    pub arena: usize,
    capacity: usize,
    pub display: bool,
    pub events: crate::events::Events,
    pub streams: [u8; 8],
    pub files: crate::bootfs::Files<'static>,
    pub kind: Kind,
    pub base: u64,
    pub entry: u64,
    pub pages: [u8; PAGES],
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
    #[cfg(feature = "desktop")]
    pub fn probe() -> Self {
        let mut img = Self::new(Kind::Linux);
        img.entry = BASE;
        img.pages.fill(0);
        img.pages[0] = R | X;
        img.pages[SIZE / PAGE - 1] = R | W;
        img
    }

    fn new(kind: Kind) -> Self {
        let mut img = Self {
            slot: 0,
            session: false,
            arena: 0,
            capacity: SIZE,
            display: false,
            streams: [0; 8],
            events: Default::default(),
            files: Default::default(),
            kind,
            base: if kind == Kind::Mac { MACH_BASE } else { BASE },
            entry: 0,
            pages: [0; PAGES],
        };
        let stack = if kind == Kind::Linux {
            STACK
        } else {
            SIZE - 16 * PAGE
        };
        img.pages[stack / PAGE..SIZE / PAGE].fill(R | W);
        img
    }
    pub fn pie(&self) -> bool {
        self.base == PIE_BASE
    }
    pub fn capacity(&self) -> usize {
        self.capacity
    }
    pub fn limit(&self) -> usize {
        if self.pie() {
            self.capacity - STACK_SIZE - PAGE
        } else {
            LINUX_LIMIT
        }
    }
    pub fn stack_pointer(&self) -> usize {
        self.capacity() - if self.session { 8192 } else { 1024 }
    }
    pub fn range(&self, addr: u64, size: u64, need: u8) -> Option<core::ops::Range<usize>> {
        let start = usize::try_from(addr.checked_sub(self.base)?).ok()?;
        let end = start.checked_add(usize::try_from(size).ok()?)?;
        if size == 0
            || end > self.capacity()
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
            self.limit()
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
    pub fn load_pie(b: &[u8], ld: &[u8], mem: &mut [u8]) -> Option<Self> {
        if !matches!(mem.len(), PIE_SIZE | EXTENDED_SIZE) {
            return None;
        }
        mem.fill(0);
        let mut img = Self::new(Kind::Linux);
        img.base = PIE_BASE;
        img.pages.fill(0);
        img.capacity = mem.len();
        img.pages[(mem.len() - STACK_SIZE) / PAGE..mem.len() / PAGE].fill(R | W);
        img.elf(b, mem, PIE_BASE)?;
        img.range(img.entry, 1, R | X)?;
        img.elf(ld, mem, PIE_BASE + INTERP_OFFSET as u64)?;
        img.range(img.entry, 1, R | X)?;
        Some(img)
    }
    fn elf(&mut self, b: &[u8], mem: &mut [u8], bias: u64) -> Option<()> {
        let main_pie = bias == PIE_BASE;
        let mut interp = false;
        let mut dynamic = false;
        if b.get(..7)? != b"\x7fELF\x02\x01\x01"
            || u16at(b, 16)? != if self.pie() { 3 } else { 2 }
            || u16at(b, 18)? != 62
            || u32at(b, 20)? != 1
            || u16at(b, 52)? != 64
            || u16at(b, 54)? != 56
        {
            return None;
        }
        self.entry = bias.checked_add(u64at(b, 24)?)?;
        let count = u16at(b, 56)? as usize;
        if count > 64 {
            return None;
        }
        let off = u64at(b, 32)? as usize;
        let mut tls = None;
        for ph in b.get(off..)?.get(..count * 56)?.as_chunks::<56>().0 {
            match u32at(ph, 0)? {
                1 => {
                    let addr = bias.checked_add(u64at(ph, 16)?)?;
                    let at = u64at(ph, 8)? as usize;
                    let data = b.get(at..)?.get(..u64at(ph, 32)? as usize)?;
                    if addr as usize % PAGE != at % PAGE {
                        return None;
                    }
                    if main_pie
                        && addr.checked_add(u64at(ph, 40)?)?
                            > PIE_BASE + INTERP_OFFSET as u64 - PAGE as u64
                    {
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
                2 if self.pie() && !dynamic => dynamic = true,
                3 if main_pie && !interp => {
                    let at = u64at(ph, 8)? as usize;
                    if b.get(at..)?.get(..u64at(ph, 32)? as usize)?
                        != b"/lib64/ld-linux-x86-64.so.2\0"
                    {
                        return None;
                    }
                    interp = true;
                }
                2 | 3 => return None,
                0x6474e551 if u32at(ph, 4)? & 1 != 0 => return None,
                7 if tls.is_none() => tls = Some(ph),
                7 => return None,
                _ => {}
            }
        }
        if interp != main_pie || dynamic != self.pie() {
            return None;
        }
        // The runtime locates the TLS initializer via AT_PHDR and installs
        // its own FS base. Only accept one readable, file-backed template.
        if let Some(ph) = tls {
            let addr = bias.checked_add(u64at(ph, 16)?)?;
            let at = u64at(ph, 8)? as usize;
            let size = u64at(ph, 32)? as usize;
            let total = u64at(ph, 40)?;
            let align = u64at(ph, 48)?;
            if size as u64 > total
                || total == 0
                || total > self.limit() as u64
                || !align.is_power_of_two()
                || align > PAGE as u64
                || addr % align != at as u64 % align
            {
                return None;
            }
            let range = self.range(addr, total, R)?;
            if range.end > self.limit()
                || mem.get(range.start..range.start + size)? != b.get(at..)?.get(..size)?
            {
                return None;
            }
        }
        Some(())
    }
    /// Initial x86-64 stack. The dynamic caller populates the last 16 bytes with CPU entropy.
    pub fn linux_stack(&self, file: &[u8], mem: &mut [u8], command: &[u8]) -> Option<()> {
        self.initial_stack(file, mem, command, None)
    }
    /// Exec supplies two bounded blocks of NUL-terminated argument and environment strings.
    pub fn initial_stack(
        &self,
        file: &[u8],
        mem: &mut [u8],
        command: &[u8],
        exec: Option<(&[u8], &[u8])>,
    ) -> Option<()> {
        if self.kind != Kind::Linux || mem.len() != self.capacity() || command.len() > 255 {
            return None;
        }
        let offset = u64at(file, 32)?;
        let count = u16at(file, 56)? as u64;
        let phdr = self.base.checked_add(offset)?;
        let table = self.range(phdr, count.checked_mul(56)?, R)?;
        if mem.get(table.clone())? != file.get(table)? {
            return None;
        }
        let mut words = [0u64; 128];
        let count_words = if self.session { 128 } else { 64 };
        let mut cursor = self.stack_pointer() + 8 * count_words;
        let end = mem.len() - 16;
        let mut argc = 0;
        let (arguments, sep) = match exec {
            Some((args, _)) if self.session => (args, 0),
            Some(_) => return None,
            None => (command, b' '),
        };
        for arg in arguments.split(|&v| v == sep).filter(|a| !a.is_empty()) {
            if argc == 16 || arg.contains(&0) || cursor + arg.len() + 1 > end {
                return None;
            }
            argc += 1;
            words[argc] = self.base + cursor as u64;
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
        let mut aux_at = argc + 3;
        if let Some((_, env)) = exec {
            for var in env.split(|&b| b == 0).filter(|v| !v.is_empty()) {
                if aux_at > 90 || cursor + var.len() + 1 > end {
                    return None;
                }
                words[aux_at - 1] = self.base + cursor as u64;
                mem[cursor..cursor + var.len()].copy_from_slice(var);
                cursor += var.len() + 1;
                aux_at += 1;
            }
        } else if self.display {
            if !self.pie() {
                return None;
            }
            for var in [
                b"DISPLAY=:71".as_slice(),
                b"HOME=/home/wiz",
                b"XDG_RUNTIME_DIR=/run/user/1000",
                b"LANG=C",
                b"WINIT_UNIX_BACKEND=x11",
                b"XFILESEARCHPATH=/%N",
                b"XCOMPOSEFILE=/Compose",
                b"MALLOC_ARENA_MAX=1",
                b"RAYON_NUM_THREADS=1",
            ] {
                if cursor + var.len() + 1 > end {
                    return None;
                }
                words[aux_at - 1] = self.base + cursor as u64;
                mem.get_mut(cursor..cursor + var.len())?
                    .copy_from_slice(var);
                cursor += var.len() + 1;
                aux_at += 1;
            }
        }
        let aux = [
            3,
            phdr,
            4,
            56,
            5,
            count,
            6,
            PAGE as u64,
            7,
            if self.pie() {
                PIE_BASE + INTERP_OFFSET as u64
            } else {
                0
            },
            9,
            if self.pie() {
                PIE_BASE.checked_add(u64at(file, 24)?)?
            } else {
                self.entry
            },
            17,
            100,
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
            if self.pie() { 25 } else { 0 },
            if self.pie() {
                PIE_BASE + self.capacity as u64 - 16
            } else {
                0
            },
            0,
            0,
        ];
        words[aux_at..aux_at + aux.len()].copy_from_slice(&aux);
        for (dest, word) in mem[self.stack_pointer()..]
            .as_chunks_mut::<8>()
            .0
            .iter_mut()
            .zip(words.into_iter().take(count_words))
        {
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
                    b"GetFullPathNameW" => 192,
                    b"CreateFileW" => 256,
                    b"ReadFile" => 320,
                    b"CloseHandle" => 384,
                    _ => return None,
                };
                let dest = iat + index * 8;
                if stub as usize >= bridge.len() {
                    return None;
                }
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
            Kind::Linux => img.elf(b, mem, 0)?,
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
