//! ACPI 6.5 discovery page for the single-vCPU Q35 reader guest.
//! See ACPI §5.2 for table layouts and §20 for the AML encoding.

const XSDT: usize = 0x40;
const RSDT: usize = 0x80;
pub const FADT: usize = 0xc0;
pub const FACS: usize = 0x200;
pub const MADT: usize = 0x240;
pub const DSDT: usize = 0x2a0;
const HEADER: usize = 36;
const OEM: &[u8; 6] = b"OSWIZ ";

// IA-PC HPET 1.0a §3.2.4. Keep these fields in sync with the private
// register model and Q35-compatible guest physical address.
#[cfg(any(feature = "svm-hpet", test))]
pub const HPET_ID: u32 = 0x8086_a201;

#[cfg(any(feature = "svm-hpet", test))]
pub fn hpet() -> [u8; 56] {
    let mut table = [0; 56];
    put(&mut table, 36, HPET_ID.to_le_bytes());
    put(&mut table, 44, 0xfed0_0000u64.to_le_bytes());
    header(&mut table, b"HPET", 1);
    table
}

// Scope (_SB) with one ACPI0007 processor (_UID matches the MADT) and
// the PCIe root at segment 0, bus 0. No sleep states or PCI interrupt links.
// PkgLength includes its own encoding. The two DWords are EISA IDs.
const AML: &[u8] = b"\x10\x4f\x04_SB_\
    \x5b\x82\x1aCP00\x08_HID\x0dACPI0007\0\x08_UID\x00\
    \x5b\x82\x2bPCI0\x08_HID\x0c\x41\xd0\x0a\x08\x08_CID\x0c\x41\xd0\x0a\x03\
    \x08_UID\x00\x08_SEG\x00\x08_BBN\x00";

fn put<const N: usize>(data: &mut [u8], at: usize, bytes: [u8; N]) {
    data[at..at + N].copy_from_slice(&bytes);
}

fn checksum(data: &mut [u8], at: usize) {
    data[at] = 0;
    data[at] = data.iter().fold(0u8, |sum, byte| sum.wrapping_sub(*byte));
}

fn header(table: &mut [u8], signature: &[u8; 4], revision: u8) {
    put(table, 0, *signature);
    put(table, 4, (table.len() as u32).to_le_bytes());
    table[8] = revision;
    put(table, 10, *OEM);
    put(table, 16, *b"KERNELWZ");
    put(table, 24, 1u32.to_le_bytes());
    put(table, 28, *b"OSWZ");
    put(table, 32, 1u32.to_le_bytes());
    checksum(table, 9);
}

fn fixed(table: &mut [u8], facs: u64, dsdt: u64) {
    // The FACS pointers are mutually exclusive. X_DSDT is always valid.
    if let Ok(low) = u32::try_from(facs) {
        put(table, 36, low.to_le_bytes());
        put(table, 40, (dsdt as u32).to_le_bytes());
    } else {
        put(table, 132, facs.to_le_bytes());
    }
    put(table, 140, dsdt.to_le_bytes());
    // ACPI-only mode (no SMI command port). The reader provides word
    // PM1 status/enable/control registers and a 24-bit timer read as a dword.
    put(table, 46, 9u16.to_le_bytes());
    for (legacy, extended, len, port, bytes, access) in [
        (56, 148, 88, 0x600u32, 4, 2),
        (64, 172, 89, 0x604, 2, 2),
        (76, 208, 91, 0x608, 4, 3),
    ] {
        put(table, legacy, port.to_le_bytes());
        table[len] = bytes;
        put(table, extended, [1, bytes * 8, 0, access]); // System I/O GAS
        put(table, extended + 4, u64::from(port).to_le_bytes());
    }
    // Latencies above 100 and 1000 us indicate C2 and C3 are unsupported.
    put(table, 96, u16::MAX.to_le_bytes());
    put(table, 98, u16::MAX.to_le_bytes());
    table[112] = 1; // WBINVD, 24-bit timer, no reset register
    table[131] = 5;
    header(table, b"FACP", 6);
}

fn interrupts(table: &mut [u8]) {
    put(table, 36, 0xfee0_0000u32.to_le_bytes());
    table[40] = 1; // PC-AT dual PIC
    put(table, 44, [0, 8, 0, 0, 1, 0, 0, 0]); // UID 0, LAPIC 0, enabled
    put(table, 52, [1, 12, 1, 0]); // I/O APIC 1, GSI base 0
    put(table, 56, 0xfec0_0000u32.to_le_bytes());
    put(table, 64, [2, 10, 0, 0, 2, 0, 0, 0, 0, 0]); // ISA IRQ0 → GSI2
    put(table, 74, [2, 10, 0, 9, 9, 0, 0, 0, 13, 0]); // SCI9, high/level
    header(table, b"APIC", 6);
}

/// Build a zero-padded guest page with RSDP at guest physical address `base`.
/// Keep it in ACPI NVS if used directly. EFI can instead install FACS, DSDT,
/// FADT and MADT individually using the length at offset 4 of each table.
pub fn build(page: &mut [u8], base: u64) -> Option<usize> {
    let page: &mut [u8; 4096] = page.try_into().ok()?;
    if base & 4095 != 0 {
        return None;
    }
    page.fill(0);
    let end = DSDT + HEADER + AML.len();
    put(page, FACS, *b"FACS");
    put(page, FACS + 4, 64u32.to_le_bytes());
    page[FACS + 32] = 2;
    page[DSDT + HEADER..end].copy_from_slice(AML);
    header(&mut page[DSDT..end], b"DSDT", 2);
    fixed(
        &mut page[FADT..FADT + 276],
        base + FACS as u64,
        base + DSDT as u64,
    );
    interrupts(&mut page[MADT..MADT + 84]);

    // Page alignment guarantees all these pointers fit the same address width.
    let fadt = base + FADT as u64;
    let madt = base + MADT as u64;
    put(page, XSDT + HEADER, fadt.to_le_bytes());
    put(page, XSDT + HEADER + 8, madt.to_le_bytes());
    header(&mut page[XSDT..XSDT + HEADER + 16], b"XSDT", 1);
    if let Ok(low) = u32::try_from(base) {
        put(page, RSDT + HEADER, (fadt as u32).to_le_bytes());
        put(page, RSDT + HEADER + 4, (madt as u32).to_le_bytes());
        header(&mut page[RSDT..RSDT + HEADER + 8], b"RSDT", 1);
        put(page, 16, (low + RSDT as u32).to_le_bytes());
    }
    put(page, 0, *b"RSD PTR ");
    put(page, 9, *OEM);
    page[15] = 2;
    put(page, 20, 36u32.to_le_bytes());
    put(page, 24, (base + XSDT as u64).to_le_bytes());
    checksum(&mut page[..20], 8);
    checksum(&mut page[..36], 32);
    Some(end)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hpet_block_is_memory_mapped_and_checksummed() {
        let t = hpet();
        valid(&t);
        assert_eq!(&t[..4], b"HPET");
        assert_eq!(dword(&t, 36), 0x8086_a201);
        assert_eq!(dword(&t, 40), 0);
        assert_eq!(qword(&t, 44), 0xfed0_0000);
    }

    fn dword(data: &[u8], at: usize) -> u32 {
        u32::from_le_bytes(data[at..at + 4].try_into().unwrap())
    }

    fn qword(data: &[u8], at: usize) -> u64 {
        u64::from_le_bytes(data[at..at + 8].try_into().unwrap())
    }

    fn valid(data: &[u8]) {
        assert_eq!(data.iter().copied().fold(0u8, u8::wrapping_add), 0);
    }

    #[test]
    fn roots_and_links() {
        let mut page = [0xff; 4096];
        let base = 0x3fff_f000;
        let used = build(&mut page, base).unwrap();
        assert_eq!(&page[..8], b"RSD PTR ");
        valid(&page[..20]);
        valid(&page[..36]);
        assert_eq!(dword(&page, 16) as u64, base + RSDT as u64);
        assert_eq!(qword(&page, 24), base + XSDT as u64);
        for (i, offset) in [FADT, MADT].into_iter().enumerate() {
            let address = base + offset as u64;
            assert_eq!(dword(&page, RSDT + 36 + i * 4) as u64, address);
            assert_eq!(qword(&page, XSDT + 36 + i * 8), address);
        }
        for (offset, sig, len) in [
            (RSDT, b"RSDT", 44),
            (XSDT, b"XSDT", 52),
            (FADT, b"FACP", 276),
            (MADT, b"APIC", 84),
            (DSDT, b"DSDT", used - DSDT),
        ] {
            assert_eq!(&page[offset..offset + 4], sig);
            assert_eq!(dword(&page, offset + 4) as usize, len);
            valid(&page[offset..offset + len]);
        }
        assert_eq!(dword(&page, FADT + 36) as u64, base + FACS as u64);
        assert_eq!(qword(&page, FADT + 132), 0);
        assert_eq!(dword(&page, FADT + 40) as u64, base + DSDT as u64);
        assert_eq!(qword(&page, FADT + 140), base + DSDT as u64);
        assert_eq!(&page[FACS..FACS + 8], b"FACS\x40\0\0\0");
        assert!(page[used..].iter().all(|&b| b == 0));
    }

    #[test]
    fn guest_devices() {
        let mut page = [0; 4096];
        build(&mut page, 0x1000).unwrap();
        let fadt = &page[FADT..];
        assert_eq!(dword(fadt, 48), 0);
        assert_eq!(dword(fadt, 76), 0x608);
        assert_eq!(qword(fadt, 212), 0x608);
        assert_eq!(dword(fadt, 112) & (1 << 8), 0);
        let apic = &page[MADT..];
        assert_eq!(dword(apic, 36), 0xfee0_0000);
        assert_eq!(dword(apic, 48), 1);
        assert_eq!(dword(apic, 56), 0xfec0_0000);
        assert_eq!(dword(apic, 68), 2);
        assert_eq!(dword(apic, 78), 9);
        assert_eq!(
            usize::from(AML[1] & 15) + usize::from(AML[2]) * 16,
            AML.len() - 1
        );
    }

    #[test]
    fn high_addresses_and_invalid_pages() {
        let mut page = [0; 4096];
        assert_eq!(build(&mut page[..4095], 0x1000), None);
        assert_eq!(build(&mut page, 0x1001), None);
        let base = 1u64 << 32;
        build(&mut page, base).unwrap();
        assert_eq!(dword(&page, 16), 0);
        assert_eq!(qword(&page, 24), base + XSDT as u64);
        assert_eq!(qword(&page, FADT + 36), 0);
        assert_eq!(qword(&page, FADT + 132), base + FACS as u64);
        assert_eq!(qword(&page, FADT + 140), base + DSDT as u64);
        valid(&page[..36]);
        valid(&page[FADT..FADT + 276]);
    }
}
