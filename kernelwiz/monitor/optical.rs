//! One-sector PIO reads in the explicit, single-CPU QEMU TCG lab profile.
//! L1 owns the secondary IDE channel while this runs. Only ide.1 unit 1
//! receives commands. No device-control writes, resets or guest CDBs.
//! Only the separate svm-nt module uses DMA for the bulk DVD transfer.

#[cfg(feature = "svm-nt")]
pub(super) mod dma;
use crate::{input, output};
use core::arch::asm;

const DATA: u16 = 0x170;
const FEATURE_ERROR: u16 = 0x171;
const REASON: u16 = 0x172;
const COUNT_LOW: u16 = 0x174;
const COUNT_HIGH: u16 = 0x175;
const SELECT: u16 = 0x176;
const COMMAND_STATUS: u16 = 0x177;
const ALT_STATUS: u16 = 0x376;
const BUSY: u8 = 0x80;
const FAULT: u8 = 0x20;
const DRQ: u8 = 8;
const ERR: u8 = 1;

fn select_file(key: u16) {
    // SAFETY: this is L1's emulated PIO fw_cfg device in the lab profile.
    // The guest firmware uses a separate software-backed configuration.
    unsafe {
        asm!("out dx, ax", in("dx") 0x510u16, in("ax") key, options(nomem, nostack));
    }
}

fn bytes<const N: usize>() -> [u8; N] {
    core::array::from_fn(|_| input(0x511))
}

/// The ordinary firmware lab never selects or commands a DVD.
pub(super) fn enabled() -> bool {
    select_file(0);
    if bytes::<4>() != *b"QEMU" {
        return false;
    }
    if let Some(key) = find(b"opt/oswiz/cdprobe\0", 8) {
        select_file(key);
        return bytes::<8>() == *b"OSWIZDVD";
    }
    false
}

#[cfg(feature = "svm-reader")]
pub(super) fn ramfb() -> Option<u16> {
    select_file(1);
    if u32::from_le_bytes(bytes()) & 2 == 0 {
        return None;
    }
    find(b"etc/ramfb\0", 28)
}

fn find(label: &[u8], length: u32) -> Option<u16> {
    select_file(0x19);
    let count = u32::from_be_bytes(bytes());
    if count > 512 {
        return None;
    }
    for _ in 0..count {
        let size = u32::from_be_bytes(bytes());
        let key = u16::from_be_bytes(bytes());
        let reserved = u16::from_be_bytes(bytes());
        let name = bytes::<56>();
        if name.starts_with(label)
            && (0x20..0x4000).contains(&key)
            && reserved == 0
            && size == length
        {
            return Some(key);
        }
    }
    None
}

fn settled() -> Option<u8> {
    // Alternate status leaves the device interrupt latch alone. Allow for
    // the drive-select/command delay, then bound a stalled device's wait.
    for _ in 0..4 {
        input(ALT_STATUS);
    }
    // Host file I/O can be delayed by WSL file sharing. Keep the wait
    // finite without rejecting a healthy drive during a short stall.
    let limit = if cfg!(feature = "svm-wim") {
        50_000_000
    } else {
        5_000_000
    };
    for _ in 0..limit {
        let status = input(ALT_STATUS);
        if status == 0xff {
            return None;
        }
        if status & BUSY == 0 {
            return Some(status);
        }
    }
    None
}

fn phase(reason: u8, drq: u8) -> bool {
    if settled().is_none() {
        return false;
    }
    // Acknowledge only the selected slave's completed phase. The low three
    // reason bits encode C/D, I/O and REL (overlapped operation is forbidden).
    let status = input(COMMAND_STATUS);
    status & (BUSY | FAULT | DRQ | ERR) == drq && input(REASON) & 7 == reason
}

fn packet(cdb: [u8; 12], destination: &mut [u8]) -> bool {
    if !matches!(destination.len(), 8 | 18 | 2048) {
        return false;
    }
    let [low, high] = (destination.len() as u16).to_le_bytes();
    output(FEATURE_ERROR, 0); // PIO, no overlap
    output(COUNT_LOW, low);
    output(COUNT_HIGH, high);
    output(COMMAND_STATUS, 0xa0); // ATA PACKET
    if !phase(1, DRQ) {
        return false;
    }
    for pair in cdb.as_chunks::<2>().0 {
        let word = u16::from_le_bytes([pair[0], pair[1]]);
        // SAFETY: CPL0 in the gated disposable VM. The selected virtual
        // slave requested a 12-byte command, never a media data-out phase.
        unsafe {
            asm!("out dx, ax", in("dx") DATA, in("ax") word, options(nomem, nostack));
        }
    }
    // QEMU supplies one complete data-in phase for either supported size.
    if !phase(2, DRQ) || input(COUNT_LOW) != low || input(COUNT_HIGH) != high {
        return false;
    }
    #[cfg(feature = "svm-wim")]
    // SAFETY: this is the same verified data-in phase as the scalar
    // loop. RDI covers exactly the exclusive, even-length output slice.
    // The WIM profile uses string I/O for the large sequential transfer.
    unsafe {
        asm!("cld","rep insw",in("dx") DATA,inout("rdi") destination.as_mut_ptr()=>_,
             inout("rcx") destination.len()/2=>_,options(nostack));
    }
    #[cfg(not(feature = "svm-wim"))]
    for pair in destination.as_chunks_mut::<2>().0 {
        let word: u16;
        // SAFETY: L1 exclusively polls the emulated slave. The verified byte
        // count bounds these reads, and each word fits the current pair.
        unsafe {
            asm!("in ax, dx", in("dx") DATA, out("ax") word, options(nomem, nostack));
        }
        pair.copy_from_slice(&word.to_le_bytes());
    }
    phase(3, 0)
}

/// Read one logical block. Callers must discard the buffer on failure.
pub(super) fn sector(lba: u32, dst: &mut [u8; 2048]) -> bool {
    // Do not change selection during an active transfer on either device.
    if lba > i32::MAX as u32 || !matches!(settled(), Some(s) if s & DRQ == 0) {
        return false;
    }
    output(SELECT, 0xb0); // Secondary slave only
    if !matches!(settled(), Some(s) if s & (DRQ | FAULT) == 0) || input(SELECT) & 0x10 == 0 {
        return false;
    }
    let mut read = [0u8; 12];
    read[0] = 0xa8; // SCSI READ(12)
    read[2..6].copy_from_slice(&lba.to_be_bytes());
    read[9] = 1; // one block, big-endian transfer length
    for attempt in 0..3 {
        if packet(read, dst) {
            return true;
        }
        // QEMU can report NOT READY then UNIT ATTENTION after insertion.
        // REQUEST SENSE clears pending attention without resetting the bus.
        if attempt == 2 || input(ALT_STATUS) & (BUSY | FAULT | DRQ | ERR) != ERR {
            break;
        }
        let mut sense = [0u8; 18];
        if !packet([3, 0, 0, 0, 18, 0, 0, 0, 0, 0, 0, 0], &mut sense)
            || !matches!(sense[2] & 15, 2 | 6)
        {
            break;
        }
    }
    false
}

/// READ CAPACITY(10) on the secondary slave selected by sector().
#[cfg(feature = "svm-reader")]
pub(super) fn capacity() -> Option<usize> {
    let mut res = [0; 8];
    let mut data = [0; 12];
    data[0] = 0x25;
    if input(SELECT) & 16 == 0 || !packet(data, &mut res) || res[4..] != 2048u32.to_be_bytes() {
        return None;
    }
    let blocks = u32::from_be_bytes(res[..4].try_into().ok()?).checked_add(1)?;
    (blocks <= u32::MAX / 4).then_some(blocks as usize * 2048)
}
