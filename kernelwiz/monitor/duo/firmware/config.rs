//! Minimal read-only firmware configuration transport. Only the pinned
//! firmware's short REP INSB requests on writable identity mappings.
use super::board::TOP;
use super::*;

fn writable(ram: &[u8], mut tab: usize, dst: usize) -> bool {
    const ADDR: usize = 0x000f_ffff_ffff_f000;
    for level in [39, 30, 21, 12] {
        tab &= ADDR;
        if tab >= ram.len() {
            return false;
        }
        let entry = get(ram, tab + ((dst >> level) & 511) * 8) as usize;
        if entry & 3 != 3 {
            return false;
        }
        tab = entry & ADDR;
        if level == 12 || entry & 0x80 != 0 {
            return level != 39 && tab == dst & !((1 << level) - 1);
        }
    }
    false
}

fn copy(vm: &mut Machine, data: &[u8]) -> Result<(), ()> {
    let dst = vm.regs[4] as usize;
    if vm.regs[1] != data.len() as u64
        || !(0x81c000..=TOP - data.len()).contains(&dst)
        || get(vm.ctl, 0x570) & 0x400 != 0
        || get(vm.ctl, 0x4d0) & 0x400 == 0
        || get(vm.ctl, 0x548) & 0x1000 != 0
    {
        return Err(());
    }
    // SAFETY: slot 2 is stopped. Its ordinary memory is disjoint from
    // control pages and slot 1. Exclude TSEG whenever configured.
    let ram = unsafe { slice::from_raw_parts_mut((ALIAS + RAM_B) as *mut u8, TOP) };
    let cr3 = get(vm.ctl, 0x550) as usize;
    if !writable(ram, cr3, dst) || !writable(ram, cr3, dst + data.len() - 1) {
        return Err(());
    }
    ram[dst..dst + data.len()].copy_from_slice(data);
    vm.regs[1] = 0;
    vm.regs[4] += data.len() as u64;
    Ok(())
}

#[derive(Default)]
pub(super) struct Config {
    pub(super) key: Option<u16>,
    stage: u8,
}

impl Config {
    pub(super) fn ready(&self) -> bool {
        self.stage == 4 && self.key.is_none()
    }
    pub(super) fn read(&mut self, vm: &mut Machine) -> Result<(), ()> {
        let key = self.key.take().ok_or(())?;
        let (bytes, next): (&[u8], _) = match (self.stage, key) {
            (0, 0) => (b"QEMU", 1),
            (1, 1) => (&1u32.to_le_bytes(), 2),
            (2 | 3, 0x19) => (&[0; 4], 3),
            (3, 5) => (&1u16.to_le_bytes(), 4),
            // PEI and DXE drivers can each repeat their own discovery.
            (4, 0) => (b"QEMU", 4),
            (4, 1) => (&1u32.to_le_bytes(), 4),
            (4, 0x19) => (&[0; 4], 4),
            // No direct Linux boot payload in the firmware slot.
            (4, 0x17 | 0x08 | 0x0b | 0x14) if READER => (&[0; 4], 4),
            (4, 0xe) if READER => (&[0; 2], 4), // FW_CFG_BOOT_MENU
            _ => return Err(()),
        };
        copy(vm, bytes)?;
        if self.stage != 4 && next == 4 {
            line!("KW_OVMF_CONFIG signature=QEMU revision=1 files=0 cpus=1");
        }
        self.stage = next;
        Ok(())
    }
}
