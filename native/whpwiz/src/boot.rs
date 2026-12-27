//! The flat Multiboot v1 subset emitted by the KernelWiz linker.
use std::io::{self, Error};

const BASE: usize = 0x800000;
pub const INFO: usize = 0x9000;
const TABLE: usize = INFO + 4096;
const RAM: usize = 32 * 1024 * 1024;
const LARGE: usize = 192 * 1024 * 1024;
const SESSION: usize = 1760 * 1024 * 1024;
const EXTENDED: usize = 512 * 1024 * 1024;
const STANDARD_ARCHIVE: usize = 48 * 1024 * 1024;

pub fn memory_size(app: Option<(&[u8], &str)>) -> usize {
    match app {
        Some((file, cmd))
            if cmd.split(' ').next() == Some("session.tar")
                && file.get(257..263) == Some(b"ustar\0") =>
        {
            SESSION
        }
        Some((file, _)) if file.get(257..263) == Some(b"ustar\0") => {
            if file.len() > STANDARD_ARCHIVE {
                EXTENDED
            } else if file.len() > 2 * 1024 * 1024 {
                LARGE
            } else {
                RAM
            }
        }
        _ => RAM,
    }
}

fn words(ram: &mut [u8], at: usize, values: &[u32]) {
    for (out, v) in ram[at..].as_chunks_mut::<4>().0.iter_mut().zip(values) {
        out.copy_from_slice(&v.to_le_bytes());
    }
}

/// The caller supplies newly allocated zero pages for the kernel BSS.
pub fn load(ram: &mut [u8], kernel: &[u8], app: Option<(&[u8], &str)>) -> io::Result<u64> {
    let size = memory_size(app);
    if ram.len() != size || !(33..=RAM - BASE).contains(&kernel.len()) {
        return Err(Error::other("Invalid memory or kernel length"));
    }
    let h = kernel[..32].as_chunks::<4>().0;
    let [magic, flags, sum, addr, load, end, bss, entry] =
        std::array::from_fn(|i| u32::from_le_bytes(h[i]));
    let bss = bss as usize;
    if magic != 0x1badb002
        || flags != 0x10003
        || magic.wrapping_add(flags).wrapping_add(sum) != 0
        || addr as usize != BASE
        || load != addr
        || end != 0
        || bss > RAM
        || bss < BASE + kernel.len()
        || !(BASE + 32..BASE + kernel.len()).contains(&(entry as usize))
    {
        return Err(Error::other("Not a KernelWiz flat Multiboot image"));
    }
    ram[BASE..BASE + kernel.len()].copy_from_slice(kernel);
    words(
        ram,
        INFO,
        &[1, 640, (size / 1024 - 1024) as u32, 0, 0, 0, 0],
    );
    if let Some((bytes, command)) = app {
        let args = bss.next_multiple_of(4096);
        let start = args + 4096;
        if bytes.is_empty()
            || bytes.len()
                > match size {
                    EXTENDED | SESSION => 80 * 1024 * 1024,
                    LARGE => STANDARD_ARCHIVE,
                    _ => 2 * 1024 * 1024,
                }
            || start + bytes.len()
                > if size >= EXTENDED {
                    96 * 1024 * 1024
                } else {
                    size.min(64 * 1024 * 1024)
                }
            || !(1..256).contains(&command.len())
            || !command.bytes().all(|b| (32..=126).contains(&b))
        {
            return Err(Error::other("Invalid module length or command"));
        }
        let end = start + bytes.len();
        ram[args..args + command.len()].copy_from_slice(command.as_bytes());
        ram[args + command.len()] = 0;
        ram[start..end].copy_from_slice(bytes);
        words(
            ram,
            INFO,
            &[9, 640, (size / 1024 - 1024) as u32, 0, 0, 1, TABLE as u32],
        );
        words(ram, TABLE, &[start as u32, end as u32, args as u32, 0]);
    }
    Ok(entry.into())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn large_ustar_needs_its_own_memory_profile() {
        let mut bytes = vec![0; 2 * 1024 * 1024 + 1];
        assert_eq!(memory_size(Some((&bytes, "x"))), RAM);
        bytes[257..263].copy_from_slice(b"ustar\0");
        assert_eq!(memory_size(Some((&bytes, "x"))), LARGE);
        assert_eq!(memory_size(Some((&bytes[..2048], "x"))), RAM);
        assert_eq!(memory_size(None), RAM);
        bytes.resize(STANDARD_ARCHIVE, 0);
        assert_eq!(memory_size(Some((&bytes, "x"))), LARGE);
        assert_eq!(
            memory_size(Some((&bytes, "session.tar --session"))),
            SESSION
        );
        assert_eq!(memory_size(Some((&bytes, "session.tarx"))), LARGE);
        bytes.push(0);
        assert_eq!(memory_size(Some((&bytes, "x"))), EXTENDED);
    }

    #[test]
    fn rejects_bad_headers_and_aliases() {
        let mut ram = vec![0; RAM];
        let mut kernel = [0; 64];
        words(
            &mut kernel,
            0,
            &[
                0x1badb002, 0x10003, 0xe4514ffb, 0x800000, 0x800000, 0, 0x910083, 0x800020,
            ],
        );
        assert_eq!(
            load(&mut ram, &kernel, Some((b"file", "linux.elf"))).unwrap(),
            0x800020
        );
        assert_eq!(&ram[0x912000..0x912004], b"file");
        assert_eq!(&ram[0x911000..0x91100a], b"linux.elf\0");
        for (off, value) in [
            (0, 0),
            (8, 1),
            (12, 0),
            (16, 0),
            (20, 1),
            (24, 0x800001),
            (24, 0x3000000),
            (28, 0x800040),
        ] {
            let mut bad = kernel;
            words(&mut bad, off, &[value]);
            assert!(load(&mut ram, &bad, None).is_err());
        }
        assert!(load(&mut ram, &kernel, Some((b"file", "bad\0args"))).is_err());
        words(&mut kernel, 24, &[RAM as u32]);
        assert!(load(&mut ram, &kernel, Some((b"file", "linux.elf"))).is_err());
    }
}
