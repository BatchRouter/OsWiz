//! Early platform model for one pinned OVMF build. All I/O is local.
//! Stop at the second selector probe. Never send these ports to the host.
use super::*;

const APIC: usize = FLASH + SIZE;
const _: () = assert!(APIC + 4096 <= 1024 * M && B_BYTES >= 16 * M);

fn shadow_apic(vm: &mut Machine) {
    // SAFETY: the aligned scratch page above the ROM is owned by this
    // stopped VM. It only stores registers. No timer or IRQ delivery.
    let mem = unsafe { slice::from_raw_parts_mut((ALIAS + APIC) as *mut u8, 4096) };
    mem.fill(0);
    dword(mem, 0x30, 0x50014);
    dword(mem, 0xf0, 0xff);
    for off in [0x320, 0x330, 0x340, 0x350, 0x360, 0x370] {
        dword(mem, off, 1 << 16);
    }
    // A single 4 KiB leaf at GPA 0xfee00000. No physical APIC mapping.
    qword(vm.ctl, 0x9fb8, (CONTROL_B + 0x8000) as u64 | 7);
    qword(vm.ctl, 0x8000, APIC as u64 | 7);
    vm.ctl[0x5c] = 1;
}

// Only forward REP INSB on the known writable identity-mapped PEI stack.
// Neither a guest pointer nor a guest count becomes an unchecked host address.
fn copy_config(vm: &mut Machine, data: &[u8]) -> Result<(), ()> {
    let dst = vm.regs[4] as usize;
    if vm.regs[1] != data.len() as u64
        || !(0x81f000..=0x820000 - data.len()).contains(&dst)
        || get(vm.ctl, 0x570) & 0x400 != 0
        || get(vm.ctl, 0x550) != 0x800000
        || get(vm.ctl, 0x4d0) & 0x400 == 0
    {
        return Err(());
    }
    // SAFETY: slot 2 is stopped. This private range is disjoint from the
    // VMCB, ROM, control tables, scratch page and slot 1 RAM.
    let ram = unsafe { slice::from_raw_parts_mut((ALIAS + RAM_B) as *mut u8, B_BYTES) };
    // OVMF uses 2 MiB identity mappings at this point. Require a present
    // writable walk with the expected physical targets at all three levels.
    let addr = 0x000f_ffff_ffff_f000;
    if get(ram, 0x800000) & (addr | 3) != 0x801003
        || get(ram, 0x801000) & (addr | 0x83) != 0x802003
        || get(ram, 0x802020) & (addr | 0x83) != 0x800083
    {
        return Err(());
    }
    ram[dst..dst + data.len()].copy_from_slice(data);
    vm.regs[1] = 0;
    vm.regs[4] += data.len() as u64;
    Ok(())
}

#[derive(Default)]
struct Pc {
    pci: u32,
    bridge: bool,
    pic: u8,
    apic: bool,
    rtc: u8,
    key: Option<u16>,
    stage: u8,
    cpu: Option<u32>,
    present: bool,
}

impl Pc {
    fn config(&mut self, vm: &mut Machine) -> Result<(), ()> {
        let (bytes, next): (&[u8], _) = match (self.stage, self.key.take().ok_or(())?) {
            (0, 0) => (b"QEMU", 1),
            (1, 1) => (&1u32.to_le_bytes(), 2),
            (2 | 3, 0x19) => (&[0; 4], 3),
            (3, 5) => (&1u16.to_le_bytes(), 4),
            _ => return Err(()),
        };
        copy_config(vm, bytes)?;
        self.stage = next;
        if next == 4 {
            line!("KW_OVMF_CONFIG signature=QEMU revision=1 files=0 cpus=1");
        }
        Ok(())
    }

    fn io(&mut self, vm: &mut Machine) -> Result<bool, ()> {
        let info = get(vm.ctl, INFO1);
        let port = info >> 16;
        let next = get(vm.ctl, INFO2);
        let acc = get(vm.ctl, RAX);
        let width = (info >> 4) & 7;
        if !matches!(width, 1 | 2 | 4) || !(1..=3).contains(&next.wrapping_sub(get(vm.ctl, RIP))) {
            return Err(());
        }
        let mask = (1u64 << (width * 8)) - 1;
        let value = (acc & mask) as u32;
        // The remaining PCI bus, interrupt controllers and CMOS contents
        // are deliberately absent. Stop on any unrecognized instruction.
        if port == 0x511 && info & 0x7d == 0x1d && self.apic {
            self.config(vm)?;
        } else if info & 12 != 0 {
            return Err(());
        } else if info & 1 == 0 {
            match (port, width, value) {
                (0xcf8, 4, _) => self.pci = value,
                (0x21, 1, 0xff) => self.pic |= 1,
                (0xa1, 1, 0xff) => self.pic |= 2,
                (0x70, 1, _) => self.rtc = value as u8 & 127,
                (0x71, 1, 0) if self.rtc == 0xf => (),
                (0x510, 2, _) if self.apic && self.key.is_none() => self.key = Some(value as u16),
                (0xaf00, 4, 0 | 1) if self.stage == 4 => self.cpu = Some(value),
                (0xaf05, 1, 0) if self.cpu == Some(0) => (),
                _ => return Err(()),
            }
        } else {
            let input = match (port, width) {
                (0xcf8, 4) => self.pci,
                (0xcfe, 2) if self.pci == 0x80000000 => {
                    self.bridge = true;
                    0x1237
                }
                (0xcfc, 1) if self.pci == 0x80000b80 => 1,
                (0xcfc, 4) if self.pci == 0x80000b40 => 0x601,
                (0x71, 1) if matches!(self.rtc, 0x0f | 0x5b..=0x5d) => 0,
                (0xaf00, 4) if self.cpu == Some(0) => 0,
                (0xaf04, 1) if self.cpu == Some(0) => {
                    self.present = true;
                    1
                }
                (0xaf08, 4) if self.cpu == Some(1) && self.present => {
                    line!("KW_OVMF_CPU present=0 next_selector=1");
                    return Ok(true);
                }
                _ => return Err(()),
            };
            let high = if width == 4 { 0 } else { acc & !mask };
            qword(vm.ctl, RAX, high | input as u64);
        }
        qword(vm.ctl, RIP, next);
        Ok(false)
    }
}

pub(super) fn enumerate(vm: &mut Machine) -> Result<(), ()> {
    let mut pc = Pc::default();
    for _ in 0..128 {
        match get(vm.ctl, EXIT) {
            0x400
                if get(vm.ctl, INFO2) == 0xfee000f0
                    && get(vm.ctl, INFO1) & 2 == 0
                    && pc.bridge
                    && pc.pic == 3
                    && !pc.apic =>
            {
                shadow_apic(vm);
                pc.apic = true;
                line!("KW_OVMF_PLATFORM pci=0x1237 pic=masked apic=0xfee000f0");
            }
            0x7b => {
                if pc.io(vm)? {
                    return Ok(());
                }
            }
            _ => return Err(()),
        }
        vm.switch();
    }
    Err(())
}
