//! Linux x86-64 descriptor operations on the per-image boot files.
use super::{Frame, Image, R, Result64, backing, store};
use kernelwiz::bootfs::File;

fn lookup(img: &Image, address: u64) -> Result<File<'static>, i64> {
    let mut name = [0; 104];
    for i in 0..name.len() {
        let p = address.checked_add(i as u64).ok_or(14)?;
        let offset = img.range(p, 1, R).ok_or(14)?.start;
        // SAFETY: the single user thread is suspended. Each byte, including
        // the terminating NUL, is validated before reading its backing page.
        let byte = unsafe { backing(img).add(offset).read() };
        if byte == 0 {
            let path = &name[..i];
            let path: &[u8] = if img.display {
                match path {
                    b"/usr/share/X11/xkb" if img.files.lookup(b"evdev").is_some() => {
                        return Ok(File {
                            name: b"xkb",
                            data: &[],
                            ino: 1,
                        });
                    }
                    b"/usr/share/X11/xkb/rules/evdev" => b"evdev",
                    b"/usr/share/X11/locale/locale.alias" => b"locale.alias",
                    b"/usr/share/X11/locale/compose.dir" => b"compose.dir",
                    b"/usr/share/X11/locale/en_US.UTF-8/Compose" => b"Compose",
                    _ => path,
                }
            } else {
                path
            };
            let path = if img.pie() {
                path.strip_prefix(b"/lib/x86_64-linux-gnu/")
                    .or_else(|| path.strip_prefix(b"/usr/lib/x86_64-linux-gnu/"))
                    .unwrap_or(path)
            } else {
                path
            };
            return img.files.lookup(path).ok_or(2);
        }
        name[i] = byte;
    }
    Err(36)
}

fn stat(img: &Image, file: File<'_>, dest: u64) -> Result64 {
    // Linux x86-64 UAPI struct stat. This immutable filesystem has epoch
    // timestamps, fixed ownership and no uninitialized padding.
    let mut bytes = [0u8; 144];
    let len = file.data.len() as u64;
    let mode = if file.ino == 1 {
        0o40555
    } else if file.ino == 2 {
        0o100555
    } else {
        0o100444
    };
    for (offset, value) in [
        (0, 1u64),
        (8, file.ino),
        (16, 1),
        (24, mode | (1000u64 << 32)),
        (32, 1000),
        (48, len),
        (56, 4096),
        (64, len.div_ceil(512)),
    ] {
        bytes[offset..offset + 8].copy_from_slice(&value.to_le_bytes());
    }
    store(img, dest, &bytes)
}

fn open(img: &mut Image, path: u64, flags: u64) -> Result64 {
    // O_RDONLY plus O_CLOEXEC, O_LARGEFILE, O_NOFOLLOW and O_NONBLOCK.
    if flags & (3 | 0x40 | 0x200 | 0x400) != 0 {
        return Err(30);
    }
    if flags & !0xa8800 != 0 {
        return Err(22);
    }
    let file = lookup(img, path)?;
    if file.ino == 1 {
        return Err(21);
    }
    img.files.open(file, flags)
}

pub(super) fn service(img: &mut Image, f: &Frame) -> Result64 {
    match f.nr {
        0 if f.fd == 0 => Ok(0),
        0 | 17 => {
            let handle = *img.files.get(f.fd)?;
            let offset = if f.nr == 17 { f.r10 } else { handle.offset };
            if offset > i64::MAX as u64 {
                return Err(22);
            }
            let data = handle.file.data.get(offset as usize..).unwrap_or_default();
            let n = data.len().min(f.len as usize);
            if n > 0 {
                store(img, f.ptr, &data[..n])?;
                if f.nr == 0 {
                    img.files.get(f.fd)?.offset += n as u64;
                }
            }
            Ok(n as u64)
        }
        21 if img.display => {
            let file = lookup(img, f.fd)?;
            if f.ptr & !7 != 0 {
                return Err(22);
            }
            if f.ptr & 2 != 0 || f.ptr & 1 != 0 && file.ino > 2 {
                return Err(13);
            }
            Ok(0)
        }
        2 => open(img, f.fd, f.ptr),
        3 => img.files.close(f.fd),
        4 | 6 => stat(img, lookup(img, f.fd)?, f.ptr),
        5 => {
            let file = img.files.get(f.fd)?.file;
            stat(img, file, f.ptr)
        }
        8 => {
            if f.fd <= 2 {
                return Err(29);
            }
            let h = img.files.get(f.fd)?;
            let start = match f.len {
                0 => 0,
                1 => h.offset,
                2 => h.file.data.len() as u64,
                _ => return Err(22),
            };
            let offset = start
                .checked_add_signed(f.ptr as i64)
                .filter(|v| *v <= i64::MAX as u64)
                .ok_or(22)?;
            h.offset = offset;
            Ok(offset)
        }
        72 if f.fd <= 2 && f.ptr == 3 => Ok(u64::from(f.fd != 0)),
        72 => {
            let h = img.files.get(f.fd)?;
            match f.ptr {
                1 => Ok(u64::from(h.cloexec)),
                2 => {
                    h.cloexec = f.len & 1 != 0;
                    Ok(0)
                }
                3 => Ok(h.flags),
                _ => Err(22),
            }
        }
        257 if f.fd as i32 == -100 => open(img, f.ptr, f.len),
        262 if f.fd as i32 == -100 && f.r10 & !0x100 == 0 => stat(img, lookup(img, f.ptr)?, f.len),
        262 if f.r10 == 0x1000 => {
            let at = img.range(f.ptr, 1, R).ok_or(14)?.start;
            // SAFETY: the single suspended user task has one readable byte here.
            if unsafe { backing(img).add(at).read() } != 0 {
                return Err(20);
            }
            let file = img.files.get(f.fd)?.file;
            stat(img, file, f.len)
        }
        _ => Err(38),
    }
}
