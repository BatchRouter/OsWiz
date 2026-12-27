//! Read-only stage sampling for a stopped x64 lab guest. This identifies a
//! mapped image by its own metadata, not its provenance or boot completion.
//! Layouts: Intel SDM vol. 3A ch. 4, Microsoft PE/COFF (PE32+ and .edata).
const PAGE: u64 = 4096;
const FRAME: u64 = 0x000f_ffff_ffff_f000;
const LIMIT: u64 = 32 * 1024 * 1024;

#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub enum Stage {
    Ntoskrnl,
    Winload,
    Bootmgfw,
    Hal,
}

struct Guest<'a> {
    ram: &'a [u8],
    root: u64,
}

fn canonical(va: u64) -> bool {
    matches!(va >> 47, 0 | 0x1ffff)
}

impl Guest<'_> {
    // Resolve only the requested 4 KiB subpage, even for large mappings.
    // NX is cumulative across all levels for the instruction pointer. PE
    // metadata can legitimately be mapped read-only and non-executable.
    fn physical(&self, va: u64, execute: bool) -> Option<u64> {
        if !canonical(va) {
            return None;
        }
        let mut frame = self.root;
        for shift in [39, 30, 21, 12] {
            let at = usize::try_from(frame + ((va >> shift) & 511) * 8).ok()?;
            let entry = u64::from_le_bytes(self.ram.get(at..)?.get(..8)?.try_into().ok()?);
            if entry & 1 == 0 || (execute && entry >> 63 != 0) {
                return None;
            }
            frame = entry & FRAME;
            if shift != 12 && entry & 0x80 != 0 {
                // PML4E cannot be a leaf. In a PDPTE/PDE large leaf, bit 12
                // is PAT, but the remaining low frame bits are reserved.
                let offset = (1u64 << shift) - 1;
                if shift == 39 || frame & offset & !PAGE != 0 {
                    return None;
                }
                frame = (frame & !offset) | (va & offset & FRAME);
                break;
            }
        }
        Some(frame | (va & (PAGE - 1)))
    }
    fn page(&self, va: u64, execute: bool) -> Option<&[u8]> {
        let frame = self.physical(va, execute)? & FRAME;
        self.ram
            .get(usize::try_from(frame).ok()?..)?
            .get(..PAGE as usize)
    }

    fn read<const N: usize>(&self, mut va: u64) -> Option<[u8; N]> {
        let mut result = [0; N];
        let mut remaining = result.as_mut_slice();
        while !remaining.is_empty() {
            let page = self.page(va, false)?;
            let chunk = &page[(va % PAGE) as usize..];
            let n = remaining.len().min(chunk.len());
            remaining[..n].copy_from_slice(&chunk[..n]);
            remaining = &mut remaining[n..];
            if !remaining.is_empty() {
                va = va.checked_add(n as u64)?;
            }
        }
        Some(result)
    }

    fn image(&self, base: u64, rip: u64) -> Option<Stage> {
        let dos = self.page(base, false)?;
        if !dos.starts_with(b"MZ") {
            return None;
        }
        let pe = word(dos, 60)?;
        // This profile caps header displacement independently of SizeOfImage.
        if !(64..=65536).contains(&pe) {
            return None;
        }
        let header = self.read::<24>(base.checked_add(pe)?)?;
        let sections = short(&header, 6)?;
        let optional = short(&header, 20)?;
        if &header[..4] != b"PE\0\0"
            || short(&header, 4)? != 0x8664
            || short(&header, 22)? & 2 == 0
            || !(1..=96).contains(&sections)
            || optional < 120
        {
            return None;
        }
        let opt = self.read::<120>(base.checked_add(pe + 24)?)?;
        let size = word(&opt, 56)?;
        let headers = word(&opt, 60)?;
        let align = word(&opt, 32)?;
        let dirs = word(&opt, 108)?;
        let export = word(&opt, 112)?;
        let export_size = word(&opt, 116)?;
        let table = pe + 24 + optional;
        let ip = rip.checked_sub(base)?;
        if short(&opt, 0)? != 0x20b
            || !align.is_power_of_two()
            || !size.is_multiple_of(align)
            || headers < table + sections * 40
            || headers > ip
            || ip >= size
            || !canonical(base.checked_add(size - 1)?)
            || dirs == 0
            || dirs > (optional - 112) / 8
            || export < headers
            || export_size < 40
            || export + export_size > size
        {
            return None;
        }
        let directory = self.read::<40>(base.checked_add(export)?)?;
        let name = word(&directory, 12)?;
        if word(&directory, 0)? != 0 || name < headers || name >= size {
            return None;
        }
        // Section RVAs describe the loaded image. Raw file offsets and the
        // preferred ImageBase are not valid addresses after relocation.
        let mut end = headers;
        let mut code = false;
        let mut has_directory = false;
        let mut name_end = 0;
        for i in 0..sections {
            let s = self.read::<40>(base.checked_add(table + i * 40)?)?;
            let start = word(&s, 12)?;
            let length = word(&s, 8)?;
            if start < end || !start.is_multiple_of(align) || start + length > size {
                return None;
            }
            end = start + length;
            if (start..end).contains(&ip) {
                code = word(&s, 36)? & 0x2000_0000 != 0;
            }
            if start <= export && export + 40 <= end {
                has_directory = true;
            }
            if (start..end).contains(&name) {
                name_end = end;
            }
        }
        if !code || !has_directory || name_end == 0 {
            return None;
        }
        let mut module = [0; 13];
        for i in 0..module.len() {
            if name + i as u64 >= name_end {
                return None;
            }
            let [b] = self.read::<1>(base.checked_add(name + i as u64)?)?;
            if b == 0 {
                return match &module[..i] {
                    b"ntoskrnl.exe" => Some(Stage::Ntoskrnl),
                    b"winload.efi" => Some(Stage::Winload),
                    b"bootmgfw.efi" => Some(Stage::Bootmgfw),
                    b"hal.dll" => Some(Stage::Hal),
                    _ => None,
                };
            }
            module[i] = b.to_ascii_lowercase();
        }
        None
    }
}

// Widen before RVA and table arithmetic. All sums are of bounded PE fields.
fn short(data: &[u8], at: usize) -> Option<u64> {
    Some(u16::from_le_bytes(data.get(at..at + 2)?.try_into().ok()?).into())
}
fn word(data: &[u8], at: usize) -> Option<u64> {
    Some(u32::from_le_bytes(data.get(at..at + 4)?.try_into().ok()?).into())
}

/// Sample only four-level paging, with guest physical memory starting at zero.
/// Search at most 8192 virtual page bases. Missing mappings do not end a scan.
pub fn identify(ram: &[u8], cr3: u64, rip: u64) -> Option<Stage> {
    if cr3 >> 52 != 0 {
        return None;
    }
    let guest = Guest {
        ram,
        root: cr3 & FRAME,
    };
    guest.page(rip, true)?;
    let first = rip & !(PAGE - 1);
    for i in 0..LIMIT / PAGE {
        let base = first.checked_sub(i * PAGE)?;
        if let Some(stage) = guest.image(base, rip) {
            return Some(stage);
        }
    }
    None
}

/// Accept only a supported dword MOV fitting on one executable page.
/// Check the guest translation and the VMCB's direction independently.
pub fn device_access(
    ram: &[u8],
    cr3: u64,
    ip: u64,
    regs: &[u64; 16],
    gpa: u64,
    write: bool,
) -> Option<crate::mmio::Access> {
    if cr3 >> 52 != 0 {
        return None;
    }
    let guest = Guest {
        ram,
        root: cr3 & FRAME,
    };
    let bytes = guest.page(ip, true)?.get((ip & (PAGE - 1)) as usize..)?;
    let op = crate::mmio::decode(bytes, ip, regs)?;
    (guest.physical(op.address, false)? == gpa
        && write == matches!(op.transfer, crate::mmio::Transfer::Store(_)))
    .then_some(op)
}

#[cfg(test)]
mod tests {
    extern crate std;
    use self::std::{vec, vec::Vec};
    use super::*;

    const V: u64 = 0xffff_8000_0001_0000;
    const IP: u64 = V + 0x1123;
    const ROOT: usize = 0x1000 + 256 * 8;
    const PDPT: usize = 0x2000;
    const PD: usize = 0x3000;
    const PT: usize = 0x4000 + 16 * 8;
    const HEAD: usize = 0x10000;
    const OPT: usize = HEAD + 0x80 + 24;
    const TEXT: usize = OPT + 240;
    const EXPORT: usize = TEXT + 40;
    const NX: u64 = 1 << 63;

    fn set<const N: usize>(mem: &mut [u8], at: usize, bytes: [u8; N]) {
        mem[at..at + N].copy_from_slice(&bytes);
    }
    fn map(mem: &mut [u8], at: usize, entry: u64) {
        set(mem, at, entry.to_le_bytes());
    }
    fn put(mem: &mut [u8], at: usize, n: u32) {
        set(mem, at, n.to_le_bytes());
    }

    fn image(shift: u32, name: &[u8]) -> Vec<u8> {
        let mut mem = vec![0; 0x20000];
        map(&mut mem, ROOT, 0x2001);
        map(&mut mem, PDPT, 0x3001);
        map(&mut mem, PD, 0x4001);
        // In the small-page case the export directory crosses discontiguous
        // physical frames. Metadata is NX, code has the small-page PAT bit.
        let (first, second) = match shift {
            12 => {
                map(&mut mem, PT, 0x10001 | NX);
                map(&mut mem, PT + 8, 0x14081);
                map(&mut mem, PT + 16, 0x18001 | NX);
                map(&mut mem, PT + 24, 0x1d001 | NX);
                (0x18000, 0x1d000)
            }
            21 | 30 => {
                // Both large-page formats permit PAT at bit 12.
                map(&mut mem, if shift == 21 { PD } else { PDPT }, 0x1081);
                (0x12000, 0x13000)
            }
            _ => unreachable!(),
        };
        set(&mut mem, HEAD, *b"MZ");
        put(&mut mem, HEAD + 60, 0x80);
        set(&mut mem, HEAD + 0x80, *b"PE\0\0");
        put(&mut mem, HEAD + 0x84, 0x0002_8664);
        put(&mut mem, HEAD + 0x94, 0x0002_00f0);
        put(&mut mem, OPT, 0x20b);
        put(&mut mem, OPT + 32, 0x1000);
        put(&mut mem, OPT + 56, 0x4000);
        put(&mut mem, OPT + 60, 0x400);
        put(&mut mem, OPT + 108, 16);
        put(&mut mem, OPT + 112, 0x2ff0);
        put(&mut mem, OPT + 116, 0x100);
        put(&mut mem, TEXT + 8, 0x800);
        put(&mut mem, TEXT + 12, 0x1000);
        put(&mut mem, TEXT + 36, 0x6000_0020);
        put(&mut mem, EXPORT + 8, 0x2000);
        put(&mut mem, EXPORT + 12, 0x2000);
        put(&mut mem, EXPORT + 36, 0x4000_0040);
        put(&mut mem, first + 0xffc, 0x3040);
        mem[second + 0x40..second + 0x40 + name.len()].copy_from_slice(name);
        mem
    }

    #[test]
    fn fault_must_match_mapped_device_direction_and_executable_page() {
        let mut ram = image(12, b"ntoskrnl.exe");
        let mut regs = [0; 16];
        regs[1] = V + 0x4010;
        map(&mut ram, PT + 32, 0xfec00003 | NX);
        set(&mut ram, 0x14123, [0x8b, 0x01]); // mov eax,[rcx]
        let access = |r: &[u8], gpa, write| device_access(r, 0x1000, IP, &regs, gpa, write);
        assert_eq!(access(&ram, 0xfec00010, false).unwrap().next_ip, IP + 2);
        assert_eq!(access(&ram, 0xfec00010, true), None);
        assert_eq!(access(&ram, 0xfec00000, false), None);
        map(&mut ram, PT + 8, 0x14081 | NX);
        assert_eq!(access(&ram, 0xfec00010, false), None);
    }

    #[test]
    fn exact_names_and_all_leaf_sizes() {
        for (name, stage) in [
            (b"ntoskrnl.exe".as_slice(), Stage::Ntoskrnl),
            (b"WinLoad.EFI", Stage::Winload),
            (b"bootmgfw.efi", Stage::Bootmgfw),
            (b"HAL.DLL", Stage::Hal),
        ] {
            for shift in [12, 21, 30] {
                let ram = image(shift, name);
                assert_eq!(identify(&ram, 0x1fed, IP), Some(stage));
            }
        }
    }

    #[test]
    fn invalid_or_non_executable_translation() {
        let ram = image(12, b"hal.dll");
        assert_eq!(identify(&ram, 0x1000, 0x0000_8000_0001_1123), None);
        assert_eq!(identify(&ram, u64::MAX, IP), None);
        assert_eq!(identify(&ram[..0x1d001], 0x1000, IP), None);
        for (at, bad) in [
            (ROOT, 0x2081),
            (ROOT, 0x2001 | NX),
            (PDPT, 0x2081),
            (PD, 0x2081),
            (PD, 0x4001 | NX),
            (PT + 8, 0x14001 | NX),
            (PT + 8, 0x14000),
            (PT + 16, 0),
            (PT + 24, FRAME | 1),
        ] {
            let mut copy = ram.clone();
            map(&mut copy, at, bad);
            assert_eq!(identify(&copy, 0x1000, IP), None);
        }
    }

    #[test]
    fn rejects_bad_headers_sections_or_export_names() {
        let ram = image(12, b"ntoskrnl.exe");
        for (at, bad) in [
            (HEAD, 0),
            (HEAD + 60, u32::MAX),
            (HEAD + 0x80, 0),
            (HEAD + 0x84, 0x0002_014c),
            (HEAD + 0x94, 0x0002_0070),
            (OPT, 0x10b),
            (OPT + 32, 0),
            (OPT + 56, 0),
            (OPT + 60, 0x100),
            (OPT + 108, 0),
            (OPT + 108, 17),
            (OPT + 112, u32::MAX),
            (OPT + 116, 39),
            (OPT + 116, u32::MAX),
            (TEXT + 36, 0x4000_0020),
            (TEXT + 8, 0x123),
            (EXPORT + 8, u32::MAX),
            (EXPORT + 12, 0x1000),
            (0x18ffc, 0x4000),
            (0x18ffc, 0x200),
        ] {
            let mut copy = ram.clone();
            put(&mut copy, at, bad);
            assert_eq!(identify(&copy, 0x1000, IP), None, "field {at:#x}");
        }
        for name in [
            b"ntoskrnl.exe.fake".as_slice(),
            b"xhal.dll",
            b"winload",
            b"",
        ] {
            assert_eq!(identify(&image(12, name), 0x1000, IP), None);
        }
    }

    #[test]
    fn skips_unmapped_holes_but_stops_at_scan_limit() {
        let mut ram = image(12, b"bootmgfw.efi");
        // Put the executable section just inside the last page the scan visits.
        let far = LIMIT - PAGE;
        let ip = V + far + 8;
        map(&mut ram, PD + ((ip >> 21) & 511) as usize * 8, 0x5001);
        map(&mut ram, 0x5000 + ((ip >> 12) & 511) as usize * 8, 0x14001);
        put(&mut ram, OPT + 56, LIMIT as u32 + 4096);
        // Place the export section first, then the code section.
        let (left, right) = ram.split_at_mut(EXPORT);
        left[TEXT..EXPORT].swap_with_slice(&mut right[..40]);
        put(&mut ram, EXPORT + 12, far as u32);
        assert_eq!(identify(&ram, 0x1000, ip), Some(Stage::Bootmgfw));
        map(
            &mut ram,
            0x5000 + (((ip + PAGE) >> 12) & 511) as usize * 8,
            0x14001,
        );
        put(&mut ram, EXPORT + 12, LIMIT as u32);
        assert_eq!(identify(&ram, 0x1000, ip + PAGE), None);
    }
}
