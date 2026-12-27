//! Polled modern virtio-input for QEMU's virtio-tablet-pci on a PC bus.
//! Use the PCI_CFG capability to address the registers, avoiding a direct
//! mapping of other devices sharing the same 2 MiB MMIO page.
use super::{Event, HEIGHT, WIDTH, pci};
use core::arch::asm;
use core::ptr::{read_volatile, write_volatile};
use core::sync::atomic::{AtomicBool, Ordering, fence};

const INPUT_ID: u32 = 0x1052_1af4;
const COUNT: usize = 64;
const NO_INTERRUPTS: u16 = 1;
const DEVICE_WRITES: u16 = 2;
const VERSION_1: u32 = 1; // bit 32 in the upper feature word
const STATUS: u32 = 20;
const ACK: u32 = 1;
const DRIVER: u32 = ACK | 2;
const FEATURES_OK: u32 = DRIVER | 8;
const DRIVER_OK: u32 = FEATURES_OK | 4;

// Identity-mapped kernel BSS at 8..32 MiB. No user mapping aliases this
// memory. Keep the queue and event records alive until the VM shuts down.
#[repr(C, align(4096))]
struct Queue {
    descriptors: [[u64; 2]; COUNT],
    available_flags: u16,
    available_index: u16,
    available: [u16; COUNT],
    used_flags: u16,
    used_index: u16,
    used: [[u32; 2]; COUNT],
    events: [u64; COUNT],
}

static mut QUEUE: Queue = Queue {
    descriptors: [[0; 2]; COUNT],
    available_flags: NO_INTERRUPTS,
    available_index: 0,
    available: [0; COUNT],
    used_flags: 0,
    used_index: 0,
    used: [[0; 2]; COUNT],
    events: [0; COUNT],
};
static mut TABLET: Option<Tablet> = None;
static ACTIVE: AtomicBool = AtomicBool::new(false);

struct Tablet {
    port: Config,
    notify: u32,
    consumed: u16,
    x: i32,
    y: i32,
    left: bool,
    right: bool,
}

struct Config {
    slot: u32,
    window: u32,
    common: u32,
    device: u32,
    notify: u32,
}

impl Config {
    fn find(slot: u32) -> Option<Self> {
        let mut cap = pci(slot, 0x34) & 0xfc;
        let mut regions = [None; 6];
        // Walk only aligned offsets in the conventional PCI config header.
        for _ in 0..48 {
            if !(0x40..=0xec).contains(&cap) {
                break;
            }
            let header = pci(slot, cap);
            let kind = (header >> 24) as usize;
            let size = (header >> 16) & 255;
            if header & 255 == 9 && kind < regions.len() && size >= 16 {
                let bar = pci(slot, cap + 4) & 255;
                if kind == 5 && size >= 20 {
                    regions[kind] = Some(cap);
                } else if bar == 4 {
                    regions[kind] = Some(pci(slot, cap + 8));
                }
            }
            cap = (header >> 8) & 0xfc;
        }
        Some(Self {
            slot,
            window: regions[5]?,
            common: regions[1]?,
            notify: regions[2]?,
            device: regions[4]?,
        })
    }

    fn write_pci(&self, offset: u32, width: u32, value: u32) {
        let address = 0x8000_0000 | (self.slot << 11) | offset;
        // SAFETY: single-CPU kernel, bus zero function zero, PCI config
        // mechanism #1, aligned configuration registers of this device only.
        unsafe {
            asm!("out dx, eax", in("dx") 0xcf8u16, in("eax") address, options(nostack));
            match width {
                1 => asm!("out dx, al", in("dx") 0xcfcu16, in("al") value as u8, options(nostack)),
                2 => asm!("out dx, ax", in("dx") 0xcfcu16, in("ax") value as u16, options(nostack)),
                _ => asm!("out dx, eax", in("dx") 0xcfcu16, in("eax") value, options(nostack)),
            }
        }
    }

    fn select(&self, offset: u32, width: u32) {
        self.write_pci(self.window + 4, 1, 4); // Modern QEMU registers are in BAR4.
        self.write_pci(self.window + 8, 4, offset);
        self.write_pci(self.window + 12, 4, width);
    }

    fn read(&self, offset: u32, width: u32) -> u32 {
        self.select(offset, width);
        pci(self.slot, self.window + 16) & (u32::MAX >> (32 - width * 8))
    }

    fn write(&self, offset: u32, width: u32, value: u32) {
        self.select(offset, width);
        self.write_pci(self.window + 16, width, value);
    }

    fn write_common(&self, offset: u32, width: u32, value: u32) {
        self.write(self.common + offset, width, value);
    }

    fn read_common(&self, offset: u32, width: u32) -> u32 {
        self.read(self.common + offset, width)
    }

    fn standard_axis(&self, axis: u32) -> bool {
        // VIRTIO_INPUT_CFG_ABS_INFO, then the axis number. Reject devices
        // advertising other ranges or lacking either absolute coordinate.
        self.write(self.device, 2, 0x12 | (axis << 8));
        self.read(self.device + 2, 1) >= 8
            && self.read(self.device + 8, 4) == 0
            && self.read(self.device + 12, 4) == 32767
    }

    fn start(&self) -> bool {
        self.write_common(STATUS, 1, 0);
        if self.read_common(STATUS, 1) != 0 {
            return false;
        }
        self.write_common(STATUS, 1, ACK);
        self.write_common(STATUS, 1, DRIVER);
        self.write_common(0, 4, 1); // device_feature_select
        if self.read_common(4, 4) & VERSION_1 == 0 {
            return false;
        }
        // Negotiate only VERSION_1. Use split descriptors and poll eventq.
        for (page, features) in [(0, 0), (1, VERSION_1)] {
            self.write_common(8, 4, page);
            self.write_common(12, 4, features);
        }
        self.write_common(STATUS, 1, FEATURES_OK);
        if self.read_common(STATUS, 1) != FEATURES_OK
            || !self.standard_axis(0)
            || !self.standard_axis(1)
        {
            return false;
        }
        self.write_common(22, 2, 0); // eventq is queue zero
        if self.read_common(24, 2) != COUNT as u32 || self.read_common(30, 2) != 0 {
            return false;
        }
        let q = &raw mut QUEUE;
        // SAFETY: the device is reset and cannot access the unconfigured
        // queue yet. Every field and packet lives in static supervisor RAM.
        unsafe {
            for i in 0..COUNT {
                let dst = &raw mut (*q).events[i];
                (*q).descriptors[i] = [dst as u64, 8 | (u64::from(DEVICE_WRITES) << 32)];
                (*q).available[i] = i as u16;
            }
            (*q).available_index = COUNT as u16;
            for (offset, address) in [
                (32, &raw const (*q).descriptors as u64),
                (40, &raw const (*q).available_flags as u64),
                (48, &raw const (*q).used_flags as u64),
            ] {
                self.write_common(offset, 4, address as u32);
                self.write_common(offset + 4, 4, (address >> 32) as u32);
            }
        }
        fence(Ordering::Release);
        self.write_common(28, 2, 1);
        self.write_common(STATUS, 1, DRIVER_OK);
        self.write(self.notify, 2, 0);
        self.read_common(STATUS, 1) == DRIVER_OK
    }
}

pub(super) fn init() -> bool {
    if active() {
        return true;
    }
    for slot in 0..32 {
        if pci(slot, 0) != INPUT_ID {
            continue;
        }
        let Some(port) = Config::find(slot) else {
            continue;
        };
        // Enable PCI memory and bus mastering, disable INTx. Both virtqueues
        // remain polled and this guest has only its PIT interrupt unmasked.
        let command = pci(slot, 4) & 0xffff;
        port.write_pci(4, 2, command | 0x406);
        if !port.start() {
            port.write_common(STATUS, 1, 0);
            port.write_pci(4, 2, command);
            continue;
        }
        // SAFETY: initialization runs once before input polling on a single CPU.
        unsafe {
            TABLET = Some(Tablet {
                notify: port.notify,
                port,
                consumed: 0,
                x: 905,
                y: 570,
                left: false,
                right: false,
            });
        }
        ACTIVE.store(true, Ordering::Release);
        return true;
    }
    false
}

pub(super) fn active() -> bool {
    ACTIVE.load(Ordering::Acquire)
}

fn pixel(v: u32, size: usize) -> i32 {
    ((v.min(32767) * (size - 1) as u32 + 16383) / 32767) as i32
}

impl Tablet {
    fn packet(&mut self, data: u64) -> Option<Event> {
        let value = (data >> 32) as u32;
        match (data as u16, (data >> 16) as u16) {
            (3, 0) => self.x = pixel(value, WIDTH),
            (3, 1) => self.y = pixel(value, HEIGHT),
            (1, 0x110) => self.left = value != 0,
            (1, 0x111) => self.right = value != 0,
            // Report one coherent position and button state per SYN_REPORT.
            (0, 0) => {
                return Some(Event::Absolute {
                    x: self.x,
                    y: self.y,
                    left: self.left,
                    right: self.right,
                });
            }
            _ => {}
        }
        None
    }

    fn poll(&mut self) -> Option<Event> {
        let q = &raw mut QUEUE;
        // SAFETY: the indices and event data are shared with the emulated
        // device. Read each DMA field with volatile access and check IDs before
        // indexing. The guest requeues each buffer only after copying it.
        unsafe {
            let pending = read_volatile(&raw const (*q).used_index).wrapping_sub(self.consumed);
            if pending == 0 || pending as usize > COUNT {
                return None;
            }
            fence(Ordering::Acquire);
            let mut result = None;
            for _ in 0..pending {
                let slot = self.consumed as usize % COUNT;
                let [id, len] = read_volatile(&raw const (*q).used[slot]);
                if id >= COUNT as u32 {
                    return None;
                }
                if len == 8 {
                    result = self.packet(read_volatile(&raw const (*q).events[id as usize]));
                }
                write_volatile(&raw mut (*q).available[slot], id as u16);
                self.consumed = self.consumed.wrapping_add(1);
                if result.is_some() {
                    break;
                }
            }
            fence(Ordering::Release);
            write_volatile(
                &raw mut (*q).available_index,
                self.consumed.wrapping_add(COUNT as u16),
            );
            self.port.write(self.notify, 2, 0);
            result
        }
    }
}

pub(super) fn poll() -> Option<Event> {
    let tablet = &raw mut TABLET;
    // SAFETY: the kernel polls from the single desktop syscall path. There
    // is no concurrent or interrupt-driven input handler.
    unsafe { (*tablet).as_mut()?.poll() }
}
