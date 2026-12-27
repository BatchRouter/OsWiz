//! Project selected regular files in a trusted uncompressed initramfs.
//! An independent Linux FAT reader verifies the constructed guest view.
use kernelwiz::folder::{SIZE, View};

fn field(header: &[u8], start: usize) -> Option<usize> {
    let s = core::str::from_utf8(header.get(start..start + 8)?).ok()?;
    usize::from_str_radix(s, 16).ok()
}

pub(super) fn project(src: &[u8], dst: &mut [u8]) -> Option<usize> {
    let mut view = View::default();
    let mut disk = None;
    let mut count = 0usize;
    let mut off = 0usize;
    loop {
        let header = src.get(off..off + 110)?;
        if header.get(..6)? != b"070701" {
            return None;
        }
        let size = field(header, 54)?;
        let names = field(header, 94)?;
        let start = off + 110;
        let name = src.get(start..start + names)?.strip_suffix(&[0])?;
        let pos = (start + names).next_multiple_of(4);
        let bytes = src.get(pos..pos + size)?;
        if name == b"TRAILER!!!" {
            break;
        }
        if let Some(short) = name.strip_prefix(b"shared/Projects/") {
            if field(header, 14)? & 0o170000 != 0o100000 {
                return None;
            }
            view.add(short, bytes)?;
            count += 1;
        } else if name == b"project.fat" {
            if size != SIZE || disk.is_some() || field(header, 14)? & 0o170777 != 0o100444 {
                return None;
            }
            disk = Some(pos..pos + size);
        }
        off = (pos + size).next_multiple_of(4);
    }
    if count == 0 {
        return None;
    }
    view.render(dst.get_mut(disk?)?)?;
    Some(count)
}
