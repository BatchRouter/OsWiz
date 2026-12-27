//! Trusted direct Linux boot for the TCG monitor lab. No firmware or persistent disk.
use super::*;

const IMAGE: usize = 16 * M;
const INITRD: usize = 224 * M;
const PARAMS: usize = 0x90000;
const CMDLINE: usize = 0x20000;
const CMD: &[u8] = b"quiet noapic nolapic nosmp acpi=off pci=off tsc=reliable clocksource=tsc no_timer_check i8042.nopnp i8042.noaux i8042.nokbd earlyprintk=serial,ttyS0,115200 console=ttyS0,115200 panic=-1 ";

fn u32_at(src: &[u8], p: usize) -> usize {
    u32::from_le_bytes(src[p..p + 4].try_into().unwrap()) as usize
}
fn prepare(src: &[u8], ram: &mut [u8]) -> bool {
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
            || (MEDIA && src[7] == 4 && cpio.starts_with(&[0x1f, 0x8b, 8])))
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
        4 if MEDIA => b"rdinit=/init rootfstype=ramfs oswiz.mode=desktop oswiz.link=1\0",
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
    if !prepare(src, ram) {
        line!("SVM_REJECT linux image");
        return false;
    }
    #[cfg(feature = "svm-media")]
    let mut display = if src[7] == 4 {
        let Some(screen) = bridge::Screen::start() else {
            line!("KW_DISPLAY_REJECT");
            return false;
        };
        Some(screen)
    } else {
        None
    };
    vm.reset(IMAGE + 512, true);
    vm.regs[13] = PARAMS as u64;
    // Only the virtual COM1 in this disposable QEMU process is forwarded.
    // Forwarding its UART registers also preserves IRQ-driven console writes.
    let mut lcr = 3;
    let mut mcr = 0u8;
    let mut line_buf = [0u8; 128];
    let mut used = 0;
    let mut stage = if src[7] == 3 { 0 } else { 1 };
    line!("SVM_LINUX_ENTER ram_mib={} entry=0x1000200", LIMIT / M);
    for serial in 1..=2000000u32 {
        if vm.enter() != 0x7b {
            vm.detail();
            return false;
        }
        let c = &mut vm.ctl;
        let info = get(c, INFO1);
        let next = get(c, INFO2);
        let port = (info >> 16) as usize;
        let acc = get(c, RAX);
        let size = (info >> 4) & 7;
        if info & 12 != 0 || !matches!(size, 1 | 2 | 4) {
            vm.detail();
            return false;
        }
        #[cfg(feature = "svm-media")]
        if size == 4
            && (0x5740..=0x5768).contains(&port)
            && let Some(screen) = display.as_mut()
        {
            if !screen.io(c, ram, port, info & 1 == 1) {
                line!("KW_DISPLAY_INVALID");
                return false;
            }
            qword(c, RIP, next);
            continue;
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
        } else if port == 0x3f8 && lcr & 0x80 == 0 && mcr & 16 == 0 {
            let b = acc as u8;
            crate::output(0x3f8, b);
            if b == b'\n' {
                let text = &line_buf[..used];
                if text.starts_with(b"OSWIZ_FAIL")
                    || text.windows(12).any(|s| s == b"Kernel panic")
                    || text.windows(4).any(|s| s == b"BUG:")
                {
                    return false;
                }
                let expected: [&[u8]; 4] = [
                    b"OSWIZ_STORAGE_OK ext4=linux ntfs=windows uid=1000",
                    b"OSWIZ_ELF_OK uid=1000 exit=0",
                    b"OSWIZ_READY",
                    b"OSWIZ_DONE",
                ];
                if text == expected[stage] {
                    stage += 1;
                    if stage == 4 {
                        line!("SVM_LINUX_OK io_exits={serial}");
                        return true;
                    }
                }
                used = 0;
            } else if b != b'\r' && used < line_buf.len() {
                line_buf[used] = b;
                used += 1;
            }
        } else if (0x3f8..=0x3ff).contains(&port) {
            // Exclude the 8250 driver loopback probe from the visible transcript.
            if port == 0x3fc {
                mcr = acc as u8;
            }
            if port == 0x3fb {
                lcr = acc as u8;
            }
            crate::output(port as u16, acc as u8);
        }
        qword(c, RIP, next);
    }
    line!("SVM_IO_LIMIT");
    false
}
