//! Two legacy virtio-blk devices with one polling queue each.
use super::*;

const IMAGE: &[u8; 1_474_560] = include_bytes!(concat!(env!("OUT_DIR"), "/reader.img"));
// Only the independently reviewed DVD has this WIM extent.
pub(super) const PREFIX: usize = 16 * M;
const BOOT_WIM: usize = 10688 * 2048;
const RO: u32 = 1 << 5;
const BLOCK_SIZE: u32 = 1 << 6;

#[derive(Default)]
pub(super) struct Drive {
    bytes: usize,
    pfn: u32,
    status: u32,
    features: u32,
    pub(super) reads: u32,
    pub(super) wim_bytes: usize,
    dvd: bool,
}

impl Drive {
    pub(super) fn configure(&mut self, dvd: Option<usize>) {
        self.dvd = dvd.is_some();
        self.bytes = dvd.unwrap_or(IMAGE.len());
    }

    fn offered(&self) -> u32 {
        if self.dvd { RO | BLOCK_SIZE } else { RO }
    }

    pub(super) fn read(&self, port: u64, width: u64) -> Result<u32, ()> {
        match (port & 63, width) {
            (0, 4) => Ok(self.offered()),
            (4, 4) => Ok(self.features),
            (8, 4) => Ok(self.pfn),
            (12, 2) => Ok(128),
            (18, 1) => Ok(self.status),
            (19, 1) => Ok(0),
            // Capacity is always expressed in 512-byte sectors.
            (20, 4) => Ok((self.bytes / 512) as u32),
            (24, 4) => Ok(0),
            (40, 4) if self.dvd => Ok(2048),
            _ => Err(()),
        }
    }

    pub(super) fn write(&mut self, port: u64, width: u64, value: u32) -> Result<(), ()> {
        match (port & 63, width, value) {
            (4, 4, _) if value == self.offered() => self.features = value,
            (8, 4, _) if self.pfn == 0 && value != 0 => self.pfn = value,
            (14, 2, 0) => (),
            (18, 1, 0) => {
                *self = Self {
                    bytes: self.bytes,
                    dvd: self.dvd,
                    ..Default::default()
                }
            }
            (18, 1, 1 | 3 | 7) if value == (self.status << 1) | 1 => self.status = value,
            (16, 2, 0) if self.status == 7 && self.features == self.offered() => self.kick()?,
            _ => return Err(()),
        }
        Ok(())
    }

    fn kick(&mut self) -> Result<(), ()> {
        // SAFETY: only this stopped VM's ordinary RAM, disjoint from L1,
        // both device sources and the active Linux address space.
        let ram = unsafe { slice::from_raw_parts_mut((ALIAS + RAM_B) as *mut u8, B_BYTES) };
        let last = self.reads as u16;
        let mut wim = 0;
        let next = if !self.dvd {
            kernelwiz::virtqueue::service(ram, self.pfn, last, IMAGE)
        } else {
            // SAFETY: reuse the optical inspection scratch after its borrow
            // has ended. The nested page tables never expose it to guests.
            let buf =
                unsafe { slice::from_raw_parts_mut((ALIAS + FLASH + 5 * M) as *mut u8, 4 * M) };
            kernelwiz::virtqueue::serve(ram, self.pfn, last, self.bytes, |at, len| {
                if !at.is_multiple_of(2048) || !len.is_multiple_of(2048) {
                    return None;
                }
                let dst = buf.get_mut(..len)?;
                for (i, b) in dst.as_chunks_mut::<2048>().0.iter_mut().enumerate() {
                    if !optical::sector((at / 2048 + i) as u32, b) {
                        return None;
                    }
                }
                if MANAGER && at == BOOT_WIM + self.wim_bytes && len == M {
                    if self.wim_bytes == 0 && !dst.starts_with(b"MSWIM\0\0\0") {
                        return None;
                    }
                    wim = len;
                }
                Some(dst)
            })
        };
        if next != Some(last.wrapping_add(1)) {
            return Err(());
        }
        self.wim_bytes += wim;
        self.reads += 1;
        Ok(())
    }
}
