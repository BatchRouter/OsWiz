//! Timers for the single-vCPU Windows hardware discovery probe.
//! Keep the 24-bit PM timer and local APIC on the same virtual clock.
const MASK: u32 = 0xff_ffff;
const PM_HZ: u64 = 3_579_545;
const NS: u64 = 1_000_000_000;

#[derive(Default)]
pub struct Timer {
    last: u32,
    ticks: u64,
    divisor: u32,
    initial: u32,
    started: u64,
    lvt: u32,
}

impl Timer {
    pub fn new(pm: u32) -> Self {
        Self {
            last: pm & MASK,
            lvt: 1 << 16,
            ..Self::default()
        }
    }

    /// The caller samples often enough to observe each 24-bit rollover.
    pub fn advance(&mut self, pm: u32) {
        self.ticks += u64::from(pm.wrapping_sub(self.last) & MASK);
        self.last = pm & MASK;
    }
    pub fn pm(&self, base: u32) -> u32 {
        base.wrapping_add(self.ticks as u32) & MASK
    }

    /// Convert the extended PM ticks to the HPET's 10 ns units, rounding down.
    pub fn hpet_ticks(&self) -> u64 {
        let hz = 100_000_000;
        self.ticks / PM_HZ * hz + self.ticks % PM_HZ * hz / PM_HZ
    }
    pub fn write(&mut self, reg: usize, value: u32) -> Option<()> {
        match reg {
            0x320 if value & !0x3_00ff == 0 => self.lvt = value,
            0x380 => {
                self.started = self.ticks;
                self.initial = value;
            }
            0x3e0 => self.divisor = value & 0xb,
            _ => return None,
        }
        Some(())
    }
    pub fn read(&self, reg: usize) -> Option<u32> {
        Some(match reg {
            0x320 => self.lvt,
            0x380 => self.initial,
            0x3e0 => self.divisor,
            0x390 => {
                let shift = (((self.divisor & 3) | ((self.divisor >> 1) & 4)) + 1) & 7;
                let elapsed = self.ticks - self.started;
                let ns = (elapsed / PM_HZ) * NS + (elapsed % PM_HZ) * NS / PM_HZ;
                let steps = ns >> shift;
                if self.lvt & (1 << 17) != 0 {
                    self.initial - (steps % (u64::from(self.initial) + 1)) as u32
                } else {
                    u64::from(self.initial).saturating_sub(steps) as u32
                }
            }
            _ => return None,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn hpet_shares_the_pm_epoch_across_rollover() {
        let mut clock = Timer::new(MASK - 3);
        clock.advance(0);
        assert_eq!(clock.hpet_ticks(), 4 * 100_000_000 / PM_HZ);
        clock.advance(PM_HZ as u32 - 4);
        assert_eq!(clock.hpet_ticks(), 100_000_000);
    }
    #[test]
    fn divider_and_one_shot() {
        for (reg, div) in [
            (0, 2),
            (1, 4),
            (2, 8),
            (3, 16),
            (8, 32),
            (9, 64),
            (10, 128),
            (11, 1),
        ] {
            let mut t = Timer::new(0);
            t.write(0x3e0, reg).unwrap();
            t.write(0x380, 2_000_000_000).unwrap();
            t.advance(PM_HZ as u32);
            assert_eq!(t.read(0x390), Some(2_000_000_000 - 1_000_000_000 / div));
        }
    }

    #[test]
    fn periodic_reloads_and_zero_disables() {
        let mut t = Timer::new(0);
        t.write(0x3e0, 11).unwrap();
        t.write(0x380, 999).unwrap();
        t.advance(4);
        assert_eq!(t.read(0x390), Some(0));
        t.write(0x320, 0x300ff).unwrap();
        t.write(0x380, 999).unwrap();
        t.advance(8);
        assert_eq!(t.read(0x390), Some(999 - (4 * NS / PM_HZ % 1000) as u32));
        t.write(0x380, 0).unwrap();
        t.advance(9);
        assert_eq!(t.read(0x390), Some(0));
        assert_eq!(t.write(0x390, 1), None);
        assert_eq!(t.write(0x320, 0x40000), None);
        assert_eq!(t.read(0x300), None);
    }

    #[test]
    fn pm_counter_wrap_and_max_count() {
        let mut t = Timer::new(MASK - 1);
        t.write(0x320, 0x300ff).unwrap();
        t.write(0x380, u32::MAX).unwrap();
        t.advance(1);
        assert_eq!(t.pm(MASK - 1), 1);
        assert_eq!(t.read(0x390), Some(u32::MAX - (3 * NS / PM_HZ / 2) as u32));
    }
}
