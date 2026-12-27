//! Synchronous legacy virtio-blk for one stopped guest and a read-only disk.
//! No indirect descriptors, EVENT_IDX, interrupts, or concurrent DMA.
use core::ops::Range;
use core::sync::atomic::{Ordering, fence};

const PAGE: usize = 4096;
const SIZE: usize = 128;
const AVAIL: usize = 16 * SIZE;
const USED: usize = PAGE;
const QUEUE_BYTES: usize = USED + 4 + 8 * SIZE + 2; // include the reserved event word
const SECTOR: usize = 512;
const NEXT: u16 = 1;
const WRITE: u16 = 2;

fn number<const N: usize>(data: &[u8], at: usize) -> Option<[u8; N]> {
    data.get(at..at.checked_add(N)?)?.try_into().ok()
}

fn short(data: &[u8], at: usize) -> Option<u16> {
    Some(u16::from_le_bytes(number(data, at)?))
}

fn overlaps(a: &Range<usize>, b: &Range<usize>) -> bool {
    a.start < b.end && b.start < a.end
}

struct Descriptor {
    buffer: Range<usize>,
    next: u16,
}

fn descriptor(ram: &[u8], queue: &Range<usize>, index: u16, flags: u16) -> Option<Descriptor> {
    let index = usize::from(index);
    if index >= SIZE {
        return None;
    }
    let entry = &ram[queue.clone()][index * 16..][..16];
    if short(entry, 12)? != flags {
        return None;
    }
    let addr = usize::try_from(u64::from_le_bytes(number(entry, 0)?)).ok()?;
    let len = usize::try_from(u32::from_le_bytes(number(entry, 8)?)).ok()?;
    let buffer = addr..addr.checked_add(len)?;
    if len == 0 || buffer.end > ram.len() || overlaps(&buffer, queue) {
        return None;
    }
    Some(Descriptor {
        buffer,
        next: short(entry, 14)?,
    })
}

/// Handle one OVMF request while the guest is stopped. The caller retains
/// the last returned index across kicks. A rejection leaves all RAM unchanged.
pub fn service(ram: &mut [u8], pfn: u32, last: u16, disk: &[u8]) -> Option<u16> {
    serve(ram, pfn, last, disk.len(), |offset, len| {
        disk.get(offset..offset + len)
    })
}

/// Take input from an independent bounded source. The callback either
/// returns exactly the requested span or aborts the transaction.
pub fn serve<'a>(
    ram: &mut [u8],
    pfn: u32,
    last: u16,
    capacity: usize,
    fetch: impl FnOnce(usize, usize) -> Option<&'a [u8]>,
) -> Option<u16> {
    if pfn == 0 || !capacity.is_multiple_of(SECTOR) {
        return None;
    }
    let base = usize::try_from(pfn).ok()?.checked_mul(PAGE)?;
    let queue = base..base.checked_add(QUEUE_BYTES)?;
    let ring = ram.get(queue.clone())?;
    let next = last.wrapping_add(1);
    // NO_INTERRUPT is the only defined available flag. Keep notifications
    // enabled in the device-owned used ring, as the monitor relies on kicks.
    if short(ring, AVAIL)? & !1 != 0
        || short(ring, AVAIL + 2)? != next
        || short(ring, USED)? != 0
        || short(ring, USED + 2)? != last
    {
        return None;
    }
    let slot = usize::from(last) % SIZE;
    let head = short(ring, AVAIL + 4 + slot * 2)?;
    // The three distinct exact flags also rule out cycles and indirect chains.
    let header = descriptor(ram, &queue, head, NEXT)?;
    let data = descriptor(ram, &queue, header.next, NEXT | WRITE)?;
    let status = descriptor(ram, &queue, data.next, WRITE)?;
    let header = header.buffer;
    let data = data.buffer;
    let status = status.buffer;
    if header.len() != 16
        || !data.len().is_multiple_of(SECTOR)
        || status.len() != 1
        || overlaps(&header, &data)
        || overlaps(&header, &status)
        || overlaps(&data, &status)
    {
        return None;
    }
    let request = &ram[header];
    // VIRTIO_BLK_T_IN only. The legacy I/O priority field is advisory.
    if u32::from_le_bytes(number(request, 0)?) != 0 {
        return None;
    }
    let sector = u64::from_le_bytes(number(request, 8)?);
    let offset = usize::try_from(sector).ok()?.checked_mul(SECTOR)?;
    if offset.checked_add(data.len())? > capacity {
        return None;
    }
    let source = fetch(offset, data.len())?;
    if source.len() != data.len() {
        return None;
    }
    let written = u32::try_from(data.len()).ok()?.checked_add(1)?;

    // All bounds and non-overlap checks precede the first write. The used
    // length includes the OK status byte, never the device-readable header.
    let used = base + USED;
    let element = used + 4 + slot * 8;
    ram[data].copy_from_slice(source);
    ram[status.start] = 0;
    ram[element..element + 4].copy_from_slice(&u32::from(head).to_le_bytes());
    ram[element + 4..element + 8].copy_from_slice(&written.to_le_bytes());
    fence(Ordering::Release);
    ram[used + 2..used + 4].copy_from_slice(&next.to_le_bytes());
    Some(next)
}

#[cfg(test)]
mod tests {
    extern crate std;
    use self::std::{vec, vec::Vec};
    use super::*;

    const Q: usize = PAGE;
    const H: usize = Q + 17 * 16;
    const D: usize = Q + 127 * 16;
    const S: usize = Q + 3 * 16;
    const HDR: usize = 128;
    const BUF: usize = PAGE * 3;
    const STATUS: usize = BUF + 1024;

    fn set(ram: &mut [u8], pos: usize, bytes: &[u8]) {
        ram[pos..pos + bytes.len()].copy_from_slice(bytes);
    }

    fn fixture(last: u16) -> Vec<u8> {
        let mut ram = vec![0; STATUS + 1];
        set(&mut ram, Q + AVAIL, &1u16.to_le_bytes());
        set(&mut ram, Q + AVAIL + 2, &last.wrapping_add(1).to_le_bytes());
        set(
            &mut ram,
            Q + AVAIL + 4 + (usize::from(last) % SIZE) * 2,
            &17u16.to_le_bytes(),
        );
        set(&mut ram, Q + USED + 2, &last.to_le_bytes());
        for (at, addr, len, flags, next) in [
            (H, HDR, 16u32, NEXT, 127u16),
            (D, BUF, 1024, NEXT | WRITE, 3),
            (S, STATUS, 1, WRITE, 0xffff), // next ignored without NEXT
        ] {
            set(&mut ram, at, &(addr as u64).to_le_bytes());
            set(&mut ram, at + 8, &len.to_le_bytes());
            set(&mut ram, at + 12, &flags.to_le_bytes());
            set(&mut ram, at + 14, &next.to_le_bytes());
        }
        set(&mut ram, HDR + 8, &1u64.to_le_bytes());
        ram[STATUS] = 0xff;
        ram
    }

    fn disk() -> Vec<u8> {
        let mut disk = vec![0; 3 * SECTOR];
        disk[SECTOR..2 * SECTOR].fill(0xa5);
        disk[2 * SECTOR..].fill(0x5a);
        disk
    }

    #[test]
    fn exact_completion_and_index_wrap() {
        let disk = disk();
        for last in [0u16, 127, 128, u16::MAX] {
            let mut ram = fixture(last);
            let mut expected = ram.clone();
            let next = last.wrapping_add(1);
            let at = Q + USED + 4 + (usize::from(last) % SIZE) * 8;
            set(&mut expected, BUF, &disk[SECTOR..]);
            expected[STATUS] = 0;
            set(&mut expected, at, &17u32.to_le_bytes());
            set(&mut expected, at + 4, &1025u32.to_le_bytes());
            set(&mut expected, Q + USED + 2, &next.to_le_bytes());
            assert_eq!(service(&mut ram, 1, last, &disk), Some(next));
            assert_eq!(ram, expected);
            assert_eq!(service(&mut ram, 1, next, &disk), None);
            assert_eq!(ram, expected);
        }
    }

    fn reject(mut ram: Vec<u8>, pfn: u32, disk: &[u8]) {
        let before = ram.clone();
        assert_eq!(service(&mut ram, pfn, 0, disk), None);
        assert_eq!(ram, before);
    }

    #[test]
    fn malformed_ring_or_chain_is_atomic() {
        let disk = disk();
        for (at, value) in [
            (Q + AVAIL, 2u16),
            (Q + AVAIL + 2, 0),
            (Q + AVAIL + 2, 2),
            (Q + AVAIL + 4, 128),
            (Q + USED, 1),
            (Q + USED + 2, 1),
            (H + 8, 15),
            (H + 12, 5),
            (H + 14, 128),
            (D + 8, 0),
            (D + 8, 513),
            (D + 12, NEXT),
            (D + 14, 17),
            (S + 8, 2),
            (S + 12, WRITE | NEXT),
            (HDR, 1),
            (HDR, 4),
        ] {
            let mut ram = fixture(0);
            set(&mut ram, at, &value.to_le_bytes());
            reject(ram, 1, &disk);
        }
    }

    #[test]
    fn ranges_cannot_alias_or_wrap() {
        let disk = disk();
        for (at, addr) in [
            (H, Q),
            (D, Q - 1),
            (S, Q + USED + 2),
            (S, Q + QUEUE_BYTES - 1),
            (D, HDR + 15),
            (S, HDR),
            (S, STATUS - 1),
            (S, STATUS + 1),
            (D, usize::MAX),
            (HDR + 8, usize::MAX),
            (HDR + 8, 2),
        ] {
            let mut ram = fixture(0);
            set(&mut ram, at, &(addr as u64).to_le_bytes());
            reject(ram, 1, &disk);
        }
        reject(fixture(0), 0, &disk);
        reject(fixture(0), u32::MAX, &disk);
        reject(fixture(0), 1, &disk[1..]);
        reject(vec![0; Q + QUEUE_BYTES - 1], 1, &disk);
    }

    #[test]
    fn short_or_failed_fetch_never_marks_a_request_used() {
        let disk = disk();
        for response in [None, Some(&disk[..512]), Some(&disk[..])] {
            let mut ram = fixture(0);
            let before = ram.clone();
            assert_eq!(
                serve(&mut ram, 1, 0, disk.len(), |at, len| {
                    assert_eq!((at, len), (512, 1024));
                    response
                }),
                None
            );
            assert_eq!(ram, before);
        }
        let mut ram = fixture(0);
        let before = ram.clone();
        assert_eq!(
            serve(&mut ram, 1, 0, 512, |_, _| panic!("out of range request")),
            None
        );
        assert_eq!(ram, before);
    }
}
