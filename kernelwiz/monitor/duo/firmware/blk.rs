//! Two legacy virtio-blk devices with one polling queue each.
use super::*;

const IMAGE: &[u8; 1_474_560] = include_bytes!(concat!(env!("OUT_DIR"), "/reader.img"));
// Only the independently reviewed DVD has this WIM extent.
pub(super) const TARGET: usize = if WHOLE_WIM { 538_987_776 } else { 16 * M };
pub(super) const CHECKSUM: u32 = if WHOLE_WIM { 0x8fec27c3 } else { 0xdce9a2af };
const BOOT_WIM: usize = 10688 * 2048;
const RO: u32 = 1 << 5;
const BLOCK_SIZE: u32 = 1 << 6;

#[derive(Default)]
pub(super) struct Drive {
    bytes: usize,
    pfn: u32,
    status: u32,
    features: u32,
    // Lifetime evidence survives the queue reset on firmware shutdown.
    // The device ring cursor itself must restart at zero.
    pub(super) reads: u32,
    cursor: u16,
    pub(super) wim_bytes: usize,
    pub(super) wim_crc: u32,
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
                    reads: self.reads,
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
        let last = self.cursor;
        let mut wim = 0;
        let mut crc = self.wim_crc;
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
                #[cfg(feature = "svm-nt")]
                if !optical::dma::blocks(
                    (at / 2048) as u32,
                    dst,
                    FLASH + SIZE + 33 * 4096,
                    FLASH + 5 * M,
                ) {
                    line!("KW_NT_DMA_REFUSED at={at} len={len}");
                    return None;
                }
                #[cfg(not(feature = "svm-nt"))]
                for (i, b) in dst.as_chunks_mut::<2048>().0.iter_mut().enumerate() {
                    if !optical::sector((at / 2048 + i) as u32, b) {
                        return None;
                    }
                }
                // Count consecutive requests only, beginning at the WIM header.
                // Exclude the last sector's padding from the file checksum.
                if MANAGER
                    && at == BOOT_WIM + self.wim_bytes
                    && self.wim_bytes < TARGET
                    && (len == M || (self.wim_bytes != 0 && TARGET - self.wim_bytes < M))
                {
                    if self.wim_bytes == 0 && !dst.starts_with(b"MSWIM\0\0\0") {
                        return None;
                    }
                    wim = len.min(TARGET - self.wim_bytes);
                    crc = kernelwiz::eltorito::update_crc32(crc, &dst[..wim]);
                }
                Some(dst)
            })
        };
        if next != Some(last.wrapping_add(1)) {
            return Err(());
        }
        self.wim_bytes += wim;
        self.wim_crc = crc;
        if BOARD && wim != 0 && self.wim_bytes.is_multiple_of(128 * M) {
            line!("KW_EFI_TRANSFER bytes={}", self.wim_bytes);
        }
        self.cursor = last.wrapping_add(1);
        self.reads += 1;
        Ok(())
    }
}
