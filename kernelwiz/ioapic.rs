//! Private I/O APIC register state for the single-vCPU firmware guest.
//! Mirrors QEMU hw/intc/ioapic.c's v0x20 register window. No IRQ delivery.

const PINS: usize = 24;
const MASKED: u32 = 1 << 16;
const STATUS: u32 = (1 << 12) | (1 << 14); // delivery status and remote IRR
const VERSION: u32 = ((PINS as u32 - 1) << 16) | 0x20;

pub struct IoApic {
    selector: u8,
    id: u32,
    // Low and high dwords alternate, starting at selector 0x10.
    routes: [[u32; 2]; PINS],
}

impl Default for IoApic {
    fn default() -> Self {
        Self {
            selector: 0,
            id: 1 << 24, // matches the MADT
            routes: [[MASKED, 0]; PINS],
        }
    }
}

impl IoApic {
    /// The MADT routes legacy IRQ0 to GSI 2. Accept only the observed
    /// unmasked, fixed, active-high edge targeting logical CPU mask 1.
    pub fn legacy_clock(&self) -> Option<u8> {
        match self.routes[2] {
            [0x8d1, 0x0100_0000] => Some(0xd1),
            _ => None,
        }
    }
    pub fn selector(&self) -> u8 {
        self.selector
    }

    pub fn read(&self, offset: usize) -> Option<u32> {
        match offset {
            0 => Some(u32::from(self.selector)),
            0x10 => Some(match self.selector {
                0 | 2 => self.id, // ID and arbitration ID
                1 => VERSION,
                0x10..=0x3f => {
                    let index = usize::from(self.selector - 0x10);
                    self.routes[index / 2][index & 1]
                }
                _ => 0,
            }),
            0x40 => Some(0), // write-only directed EOI
            _ => None,
        }
    }

    pub fn write(&mut self, offset: usize, value: u32) -> Option<()> {
        match offset {
            0 => self.selector = value as u8,
            0x10 => match self.selector {
                0 => self.id = value & 0x0f00_0000,
                0x10..=0x3f => {
                    let index = usize::from(self.selector - 0x10);
                    let route = &mut self.routes[index / 2];
                    // Hardware owns delivery status and remote IRR. Both
                    // stay clear while the model only stores configuration.
                    if index & 1 == 0 {
                        route[0] = value & !STATUS;
                    } else {
                        route[1] = value;
                    }
                }
                _ => (), // version, arbitration ID and reserved selectors
            },
            0x40 => (), // no outstanding interrupt to acknowledge
            _ => return None,
        }
        Some(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn legacy_clock_requires_both_route_halves() {
        let mut apic = IoApic::default();
        assert_eq!(apic.legacy_clock(), None);
        apic.write(0, 0x14).unwrap();
        apic.write(0x10, 0x8d1).unwrap();
        assert_eq!(apic.legacy_clock(), None);
        apic.write(0, 0x15).unwrap();
        apic.write(0x10, 1 << 24).unwrap();
        assert_eq!(apic.legacy_clock(), Some(0xd1));
        apic.write(0, 0x14).unwrap();
        for value in [0x108d1, 0x88d1, 0xd1, 0x8d0] {
            apic.write(0x10, value).unwrap();
            assert_eq!(apic.legacy_clock(), None);
        }
    }

    #[test]
    fn identity_version_and_arbitration() {
        let mut apic = IoApic::default();
        assert_eq!(apic.read(0), Some(0));
        assert_eq!(apic.read(0x10), Some(0x0100_0000));
        apic.write(0x10, 0xabff_ffff).unwrap();
        for (reg, expected) in [(1, 0x0017_0020), (2, 0x0b00_0000)] {
            apic.write(0, 0xffff_ff00 | reg).unwrap();
            assert_eq!(u32::from(apic.selector()), reg);
            assert_eq!(apic.read(0), Some(reg));
            apic.write(0x10, 0).unwrap();
            assert_eq!(apic.read(0x10), Some(expected));
        }
        apic.write(0, 0).unwrap();
        assert_eq!(apic.read(0x10), Some(0x0b00_0000));
    }

    #[test]
    fn all_routes_reset_masked_and_keep_independent_halves() {
        let mut apic = IoApic::default();
        for reg in 0x10..=0x3f {
            apic.write(0, reg).unwrap();
            let reset = if reg & 1 == 0 { 0x10000 } else { 0 };
            assert_eq!(apic.read(0x10), Some(reset));
            apic.write(0x10, 0x0100_5000 | reg).unwrap();
        }
        for reg in 0x10..=0x3f {
            apic.write(0, reg).unwrap();
            let expected = if reg & 1 == 0 {
                0x0100_0000
            } else {
                0x0100_5000
            };
            assert_eq!(apic.read(0x10), Some(expected | reg));
        }
    }

    #[test]
    fn reserved_selectors_eoi_and_bad_offsets() {
        let mut apic = IoApic::default();
        for reg in [3, 0x0f, 0x40, 0xff] {
            apic.write(0, reg).unwrap();
            apic.write(0x10, u32::MAX).unwrap();
            assert_eq!(apic.read(0x10), Some(0));
        }
        apic.write(0, 0x3e).unwrap();
        apic.write(0x10, 0xa051).unwrap();
        apic.write(0x40, 0x51).unwrap();
        assert_eq!(apic.read(0x40), Some(0));
        for offset in [1, 4, 0x11, 0x20, 0x100, usize::MAX] {
            assert_eq!(apic.read(offset), None);
            assert_eq!(apic.write(offset, 0), None);
        }
        assert_eq!(apic.selector(), 0x3e);
        assert_eq!(apic.read(0x10), Some(0xa051));
    }
}
