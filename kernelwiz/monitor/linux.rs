//! Trusted direct Linux boot for the TCG monitor lab. No firmware or persistent disk.
use super::*;

pub(super) const IMAGE: usize = 16 * M;
const INITRD: usize = 224 * M;
pub(super) const PARAMS: usize = 0x90000;
const CMDLINE: usize = 0x20000;
const CMD: &[u8] = b"quiet noapic nolapic nosmp acpi=off pci=off tsc=reliable clocksource=tsc no_timer_check i8042.nopnp i8042.noaux i8042.nokbd earlyprintk=serial,ttyS0,115200 console=ttyS0,115200 panic=-1 ";

fn u32_at(src: &[u8], p: usize) -> usize {
    u32::from_le_bytes(src[p..p + 4].try_into().unwrap()) as usize
}
pub(super) fn prepare(src: &[u8], ram: &mut [u8], slot: u8) -> bool {
    if src.len() < 16 {
        return false;
    }
    let n = u32_at(src, 8);
    let r = u32_at(src, 12);
    if n < 4096 || r < 110 || n + r + 16 != src.len() || r > LIMIT - INITRD {
        return false;
    }
    let (bz, cpio) = src[16..].split_at(n);
    if &bz[0x202..0x206] != b"HdrS"
        || bz[0x1fe..0x200] != [0x55, 0xaa]
        || u16::from_le_bytes([bz[0x206], bz[0x207]]) < 0x20c
        || bz[0x211] & 1 == 0
        || bz[0x236] & 1 == 0
        || !(cpio.starts_with(b"070701")
            || (MEDIA && matches!(src[7], 4 | 7) && cpio.starts_with(&[0x1f, 0x8b, 8])))
    {
        return false;
    }
    let offset = (1 + if bz[0x1f1] == 0 {
        4
    } else {
        bz[0x1f1] as usize
    }) * 512;
    let end = 0x202 + bz[0x201] as usize;
    let need = u32_at(bz, 0x260);
    if end < 0x264
        || n <= offset + 512
        || need > INITRD - IMAGE
        || n - offset > need
        || get(bz, 0x258) != IMAGE as u64
    {
        return false;
    }
    ram[IMAGE..IMAGE + n - offset].copy_from_slice(&bz[offset..]);
    ram[INITRD..INITRD + r].copy_from_slice(cpio);
    if src[7] == 3 {
        let Some(count) = projection::project(cpio, &mut ram[INITRD..INITRD + r]) else {
            line!("SVM_REJECT folder projection");
            return false;
        };
        line!("SVM_FOLDER_READY files={count} format=FAT16 read_only=1");
    }
    let mode: &[u8] = match src[7] {
        1 => b"rdinit=/init oswiz.mode=smoke\0",
        2 => b"rdinit=/init oswiz.mode=console\0",
        3 => b"rdinit=/storage-start oswiz.mode=smoke\0",
        4 | 7 if MEDIA => b"rdinit=/init rootfstype=ramfs oswiz.mode=desktop oswiz.link=1\0",
        5 if !MEDIA && slot == 1 => b"rdinit=/init oswiz.mode=pair oswiz.slot=1 nohz=off\0",
        5 if !MEDIA && slot == 2 => b"rdinit=/init oswiz.mode=pair oswiz.slot=2 nohz=off\0",
        6 if !MEDIA && slot == 1 => b"rdinit=/init oswiz.mode=firmware oswiz.slot=1 nohz=off\0",
        _ => return false,
    };
    let split = CMDLINE + CMD.len();
    ram[CMDLINE..split].copy_from_slice(CMD);
    ram[split..split + mode.len()].copy_from_slice(mode);
    let p = &mut ram[PARAMS..PARAMS + 4096];
    p.fill(0);
    p[0x1f1..end].copy_from_slice(&bz[0x1f1..end]);
    p[0x210] = 0xff;
    dword(p, 0x214, IMAGE as u32);
    dword(p, 0x218, INITRD as u32);
    dword(p, 0x21c, r as u32);
    dword(p, 0x228, CMDLINE as u32);
    p[0x1e8] = 3;
    for (i, (start, len, kind)) in [(0, 0x9f000, 1), (0x9f000, 0x61000, 2), (M, LIMIT - M, 1)]
        .into_iter()
        .enumerate()
    {
        let pos = 0x2d0 + i * 20;
        qword(p, pos, start as u64);
        qword(p, pos + 8, len as u64);
        dword(p, pos + 16, kind);
    }
    true
}

pub(super) fn boot(vm: &mut Machine, ram: &mut [u8], src: &[u8]) -> bool {
    #[cfg(feature = "svm-uefi")]
    let (src, mut pending) = {
        if src[7] != 7 || src.len() < 16 + duo::firmware::SIZE || !duo::supported() {
            line!("KW_DESKTOP_UEFI_REJECT");
            return false;
        }
        let (payload, flash) = src.split_at(src.len() - duo::firmware::SIZE);
        (payload, Some(flash))
    };
    #[cfg(not(feature = "svm-uefi"))]
    if src[7] == 7 {
        return false;
    }
    if !prepare(src, ram, 0) {
        line!("SVM_REJECT linux image");
        return false;
    }
    #[cfg(feature = "svm-media")]
    let mut display = if matches!(src[7], 4 | 7) {
        let Some(screen) = bridge::Screen::start() else {
            line!("KW_DISPLAY_REJECT");
            return false;
        };
        Some(screen)
    } else {
        None
    };
    vm.reset(IMAGE + 512, true);
    #[cfg(feature = "svm-uefi")]
    vm.init_fx();
    vm.regs[13] = PARAMS as u64;
    let mut uart = Uart::new(src[7] == 3);
    line!("SVM_LINUX_ENTER ram_mib={} entry=0x1000200", LIMIT / M);
    // The interactive desktop polls the bridge for its entire lifetime.
    // Keep the finite exit budget for all unattended lab payloads.
    let budget = if MEDIA && matches!(src[7], 4 | 7) {
        u64::MAX
    } else {
        2_000_000
    };
    for serial in 1..=budget {
        #[cfg(feature = "svm-uefi")]
        let reason = vm.switch();
        #[cfg(not(feature = "svm-uefi"))]
        let reason = vm.enter();
        if reason != 0x7b {
            vm.detail();
            return false;
        }
        let c = &mut vm.ctl;
        let info = get(c, INFO1);
        let next = get(c, INFO2);
        #[cfg(feature = "svm-media")]
        let port = (info >> 16) as usize;
        let size = (info >> 4) & 7;
        if info & 12 != 0 || !matches!(size, 1 | 2 | 4) {
            vm.detail();
            return false;
        }
        #[cfg(feature = "svm-media")]
        if size == 4
            && (0x5740..=0x5778).contains(&port)
            && let Some(screen) = display.as_mut()
        {
            if !screen.io(c, ram, port, info & 1 == 1) {
                line!("KW_DISPLAY_INVALID");
                return false;
            }
            qword(c, RIP, next);
            // Yield once after Linux has submitted its first actual frame.
            #[cfg(feature = "svm-uefi")]
            if port == 0x5744
                && let Some(flash) = pending.take()
            {
                line!("KW_DESKTOP_UEFI_START");
                if duo::firmware::exercise(duo::secondary(), flash).is_err() {
                    line!("KW_DESKTOP_UEFI_FAILURE");
                    return false;
                }
                line!("KW_DESKTOP_UEFI_RESUME");
            }
            continue;
        }
        match uart.io(c) {
            Err(()) => return false,
            Ok(true) => {
                line!("SVM_LINUX_OK io_exits={serial}");
                return true;
            }
            Ok(false) => {}
        }
        qword(c, RIP, next);
    }
    line!("SVM_IO_LIMIT");
    false
}

// Keep the UART parser and completion state private to each Linux guest.
// Only the foreground guest can access the disposable QEMU UART.
pub(super) struct Uart {
    lcr: u8,
    mcr: u8,
    line_buf: [u8; 128],
    used: usize,
    stage: usize,
}

impl Uart {
    pub(super) fn new(storage: bool) -> Self {
        Self {
            lcr: 3,
            mcr: 0,
            line_buf: [0; 128],
            used: 0,
            stage: if storage { 0 } else { 1 },
        }
    }

    pub(super) fn io(&mut self, c: &mut [u8]) -> Result<bool, ()> {
        let info = get(c, INFO1);
        let port = (info >> 16) as usize;
        let acc = get(c, RAX);
        let size = (info >> 4) & 7;
        if info & 12 != 0 || !matches!(size, 1 | 2 | 4) {
            return Err(());
        }
        if info & 1 == 1 {
            let value = if (0x3f8..=0x3ff).contains(&port) {
                crate::input(port as u16)
            } else {
                0xff
            };
            let mask = (1u64 << (size * 8)) - 1;
            let high = if size == 4 { 0 } else { acc & !mask };
            qword(
                c,
                RAX,
                high | if value == 0xff { mask } else { value as u64 },
            );
        } else if port == 0x3f8 && self.lcr & 0x80 == 0 && self.mcr & 16 == 0 {
            let b = acc as u8;
            crate::output(0x3f8, b);
            if b == b'\n' {
                let text = &self.line_buf[..self.used];
                if text.starts_with(b"OSWIZ_FAIL")
                    || text.windows(12).any(|s| s == b"Kernel panic")
                    || text.windows(4).any(|s| s == b"BUG:")
                {
                    return Err(());
                }
                let expected: [&[u8]; 4] = [
                    b"OSWIZ_STORAGE_OK ext4=linux ntfs=windows uid=1000",
                    b"OSWIZ_ELF_OK uid=1000 exit=0",
                    b"OSWIZ_READY",
                    b"OSWIZ_DONE",
                ];
                if expected.get(self.stage) == Some(&text) {
                    self.stage += 1;
                    if self.stage == 4 {
                        self.used = 0;
                        return Ok(true);
                    }
                }
                self.used = 0;
            } else if b != b'\r' && self.used < self.line_buf.len() {
                self.line_buf[self.used] = b;
                self.used += 1;
            }
        } else if (0x3f8..=0x3ff).contains(&port) {
            // Exclude the 8250 driver loopback probe from the visible transcript.
            if port == 0x3fc {
                self.mcr = acc as u8;
            }
            if port == 0x3fb {
                self.lcr = acc as u8;
            }
            crate::output(port as u16, acc as u8);
        }
        Ok(false)
    }
}
