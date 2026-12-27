//! Bounded, guest-only descriptors for pipes, socket pairs and runtime sockets.
//! No syscall here opens a host descriptor or forwards a guest pathname.
use super::{Frame, Image, PROCESSES, R, Result64, W, backing, store, string};

const FIRST: usize = 12;
const END: usize = 32;
const SOCKETS: usize = 40;
const PAIRS: usize = 12;
const CAP: usize = 1024;
#[derive(Clone, Copy, PartialEq)]
enum Kind {
    Empty,
    Read,
    Write,
    Packet,
    Stream,
    Lock,
    Bound,
    Listener,
}
#[derive(Clone, Copy)]
struct End {
    kind: Kind,
    side: usize,
    cloexec: bool,
}
const EMPTY: End = End {
    kind: Kind::Empty,
    side: 0,
    cloexec: false,
};

struct Buffer {
    data: [u8; CAP],
    used: usize,
}
pub(in crate::process::linux::threads) struct Channels {
    fd: [[End; SOCKETS]; PROCESSES],
    buffers: [Buffer; PAIRS * 2],
    directory: bool,
    locked: Option<usize>,
    address: [u8; 108],
    length: usize,
    pending: Option<End>,
}
const DIR: &[u8] = b"/run/user/1000/shellwiz";
impl Channels {
    pub(in crate::process::linux::threads) const fn new() -> Self {
        Self {
            fd: [[EMPTY; SOCKETS]; PROCESSES],
            buffers: [const {
                Buffer {
                    data: [0; CAP],
                    used: 0,
                }
            }; PAIRS * 2],
            directory: false,
            locked: None,
            address: [0; 108],
            length: 0,
            pending: None,
        }
    }
    pub(super) fn reset(&mut self) {
        *self = Self::new();
    }
    pub(super) fn inherit(&mut self, parent: usize, slot: usize) {
        self.fd[slot] = self.fd[parent];
        // Connected display streams are owned exclusively by the original process.
        self.fd[slot][END..].fill(EMPTY);
    }
    pub(super) fn close_exec(&mut self, slot: usize) {
        for i in FIRST..SOCKETS {
            if self.fd[slot][i].cloexec {
                self.close(slot, i);
            }
        }
    }
    pub(super) fn close_all(&mut self, slot: usize) {
        for i in FIRST..SOCKETS {
            self.close(slot, i);
        }
    }
    fn close(&mut self, slot: usize, i: usize) {
        let e = core::mem::replace(&mut self.fd[slot][i], EMPTY);
        if e.kind == Kind::Lock && self.locked == Some(slot) {
            self.locked = None
        }
        if matches!(e.kind, Kind::Bound | Kind::Listener) {
            self.length = 0;
            self.pending = None;
        }
    }
    fn live(&self, side: usize) -> bool {
        self.pending.is_some_and(|e| e.side == side)
            || self.fd.iter().flatten().any(|e| {
                matches!(
                    e.kind,
                    Kind::Read | Kind::Write | Kind::Packet | Kind::Stream
                ) && e.side == side
            })
    }
    fn sides(&mut self) -> Result<usize, i64> {
        let i = (0..PAIRS * 2)
            .step_by(2)
            .find(|&n| !self.live(n) && !self.live(n + 1))
            .ok_or(23)?;
        self.buffers[i].used = 0;
        self.buffers[i + 1].used = 0;
        Ok(i)
    }
    fn free(&self, slot: usize) -> Result<usize, i64> {
        (FIRST..END)
            .find(|&i| self.fd[slot][i].kind == Kind::Empty)
            .ok_or(24)
    }
    fn pair(&mut self, img: &Image, addr: u64, flags: u64, packet: bool) -> Result64 {
        if flags & !0x80000 != 0 {
            return Err(22);
        }
        img.range(addr, 8, W).ok_or(14)?;
        let slot = img.slot;
        let a = self.free(slot)?;
        let b = (a + 1..END)
            .find(|&i| self.fd[slot][i].kind == Kind::Empty)
            .ok_or(24)?;
        let side = self.sides()?;
        self.fd[slot][a] = End {
            kind: if packet { Kind::Packet } else { Kind::Read },
            side,
            cloexec: flags != 0,
        };
        self.fd[slot][b] = End {
            kind: if packet { Kind::Packet } else { Kind::Write },
            side: side + 1,
            cloexec: flags != 0,
        };
        store(img, addr, &(a as u32).to_le_bytes())?;
        store(img, addr + 4, &(b as u32).to_le_bytes())
    }
    fn transfer(&mut self, img: &Image, f: &Frame, e: End) -> Result64 {
        if f.len == 0 {
            return Ok(0);
        }
        let writing = matches!(f.nr, 1 | 44);
        if !matches!(
            e.kind,
            Kind::Stream | Kind::Read | Kind::Write | Kind::Packet
        ) || (writing && e.kind == Kind::Read)
            || (!writing && e.kind == Kind::Write)
        {
            return Err(9);
        }
        let peer = self.live(e.side ^ 1);
        let b = &mut self.buffers[e.side ^ usize::from(writing)];
        if writing {
            if !peer {
                return Err(32);
            }
            if e.kind == Kind::Packet && f.len > CAP as u64 {
                return Err(90);
            }
            if b.used != 0 && e.kind == Kind::Packet {
                return Err(11);
            }
            let n = (f.len as usize).min(CAP - b.used);
            if n == 0 {
                return Err(11);
            }
            let from = img.range(f.ptr, n as u64, R).ok_or(14)?.start;
            // SAFETY: user and supervisor buffers are disjoint, both lengths checked.
            unsafe {
                core::ptr::copy_nonoverlapping(
                    backing(img).add(from),
                    b.data.as_mut_ptr().add(b.used),
                    n,
                );
            }
            b.used += n;
            Ok(n as u64)
        } else {
            if b.used == 0 {
                return if peer { Err(11) } else { Ok(0) };
            }
            let n = (f.len as usize).min(b.used);
            store(img, f.ptr, &b.data[..n])?;
            b.data.copy_within(n..b.used, 0);
            b.used = if e.kind == Kind::Packet {
                0
            } else {
                b.used - n
            };
            Ok(n as u64)
        }
    }
    fn path(&mut self, img: &Image, f: &Frame) -> Option<Result64> {
        let mut path = [0; 128];
        let ptr = if f.nr == 257 { f.ptr } else { f.fd };
        let n = string(img, ptr, &mut path).ok()?;
        let path = &path[..n];
        if f.nr == 83 && path == DIR {
            return Some(if core::mem::replace(&mut self.directory, true) {
                Err(17)
            } else {
                Ok(0)
            });
        }
        if f.nr == 87 && self.length > 0 && self.address[..self.length] == *path {
            self.length = 0;
            return Some(Ok(0));
        }
        if !self.directory
            || f.nr != 257
            || !path.starts_with(b"/run/user/1000/shellwiz/")
            || !path.ends_with(b".lock")
        {
            return None;
        }
        if f.len & 0x43 != 0x41 {
            return Some(Err(30));
        }
        Some(self.free(img.slot).map(|i| {
            self.fd[img.slot][i] = End {
                kind: Kind::Lock,
                side: 0,
                cloexec: f.len & 0x80000 != 0,
            };
            i as u64
        }))
    }
    fn address(&mut self, img: &Image, f: &Frame, i: usize) -> Option<Result64> {
        if !(END..SOCKETS).contains(&i) || img.streams[i - END] == 0 || !(3..=110).contains(&f.len)
        {
            return None;
        }
        let from = img.range(f.ptr, f.len, R)?.start;
        // SAFETY: bounded sockaddr_un in the stopped caller's readable memory.
        let bytes = unsafe { core::slice::from_raw_parts(backing(img).add(from), f.len as usize) };
        if !bytes.starts_with(b"\x01\0/run/user/1000/") {
            return None;
        }
        let name = bytes[2..].strip_suffix(&[0]).unwrap_or(&bytes[2..]);
        let cloexec = img.streams[i - END] & 8 != 0;
        if f.nr == 49 {
            if self.length != 0 {
                return Some(Err(98));
            }
            self.length = name.len();
            self.address[..self.length].copy_from_slice(name);
            self.fd[img.slot][i] = End {
                kind: Kind::Bound,
                side: 0,
                cloexec,
            };
            return Some(Ok(0));
        }
        if &self.address[..self.length] != name
            || !self.fd.iter().flatten().any(|e| e.kind == Kind::Listener)
        {
            return Some(Err(111));
        }
        if self.pending.is_some() {
            return Some(Err(11));
        }
        Some(self.sides().map(|side| {
            self.fd[img.slot][i] = End {
                kind: Kind::Stream,
                side,
                cloexec,
            };
            self.pending = Some(End {
                kind: Kind::Stream,
                side: side + 1,
                cloexec: true,
            });
            0
        }))
    }
    pub(in crate::process::linux::threads) fn call(
        &mut self,
        img: &mut Image,
        f: &Frame,
    ) -> Option<Result64> {
        let slot = img.slot;
        let i = f.fd as usize;
        match f.nr {
            22 | 293 => {
                return Some(self.pair(img, f.fd, if f.nr == 293 { f.ptr } else { 0 }, false));
            }
            53 if f.fd == 1 && f.len == 0 && f.ptr & 0xff == 5 => {
                return Some(self.pair(img, f.r10, f.ptr & !0xff, true));
            }
            83 | 87 | 257 => return self.path(img, f),
            42 | 49 => return self.address(img, f, i),
            _ => {}
        }
        if !(FIRST..SOCKETS).contains(&i) {
            return None;
        }
        let e = self.fd[slot][i];
        if e.kind == Kind::Empty {
            return None;
        }
        Some(match f.nr {
            0 | 1 | 44 | 45 => self.transfer(img, f, e),
            3 => {
                self.close(slot, i);
                if i >= END {
                    img.streams[i - END] = 0;
                }
                Ok(0)
            }
            72 => match f.ptr {
                1 => Ok(e.cloexec as u64),
                2 => {
                    self.fd[slot][i].cloexec = f.len & 1 != 0;
                    Ok(0)
                }
                3 => Ok(match e.kind {
                    Kind::Read => 0,
                    Kind::Write | Kind::Lock => 1,
                    _ => 2,
                }),
                _ => Err(22),
            },
            73 if e.kind == Kind::Lock => match f.ptr {
                2 | 6 if self.locked.is_none() || self.locked == Some(slot) => {
                    self.locked = Some(slot);
                    Ok(0)
                }
                2 | 6 => Err(11),
                8 if self.locked == Some(slot) => {
                    self.locked = None;
                    Ok(0)
                }
                _ => Err(22),
            },
            50 if e.kind == Kind::Bound => {
                self.fd[slot][i].kind = Kind::Listener;
                Ok(0)
            }
            43 | 288 if e.kind == Kind::Listener => (|| {
                let mut next = self.pending.ok_or(11)?;
                let dest = self.free(slot)?;
                if f.ptr != 0 {
                    store(img, f.ptr, &1u16.to_le_bytes())?;
                    store(img, f.len, &2u32.to_le_bytes())?;
                }
                next.cloexec = f.nr == 288 && f.r10 & 0x80000 != 0;
                self.fd[slot][dest] = next;
                self.pending = None;
                Ok(dest as u64)
            })(),
            _ => return None,
        })
    }
}
