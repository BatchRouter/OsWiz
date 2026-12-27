//! Single-vCPU HPET probe. Only the pinned boot's legacy edge-triggered
//! one-shot is supported. Never forward a guest address, IRQ or value to
//! host hardware. See the IA-PC HPET specification, sections 2 and 3.
const PERIOD_FS: u32 = 10_000_000;
const ENABLE: u32 = 1;
const LEGACY: u32 = 2;
const WIDTH32: u32 = 1 << 8;
const IRQ_ENABLE: u32 = 1 << 2;
const CAPS: u32 = 0x30;
const LIVE: u32 = WIDTH32 | IRQ_ENABLE;

#[derive(Default)]
pub struct Hpet {
    origin: u64,
    running: bool,
    legacy: bool,
    cfg: [u32; 3],
    deadline: Option<u32>,
    fired: bool,
    previous: u32,
    elapsed: bool,
    probed: u8,
}

impl Hpet {
    fn counter(&self, now: u64) -> u64 {
        if self.running {
            now.wrapping_sub(self.origin)
        } else {
            0
        }
    }

    pub fn read(&mut self, offset: usize, now: u64) -> Option<u32> {
        Some(match offset {
            0 => {
                self.probed |= 1;
                crate::acpi::HPET_ID
            }
            4 => {
                self.probed |= 2;
                PERIOD_FS
            }
            0x10 => u32::from(self.running) | (u32::from(self.legacy) << 1),
            0xf0 => self.counter(now) as u32,
            0xf4 => (self.counter(now) >> 32) as u32,
            0x100 | 0x120 | 0x140 => {
                let i = (offset - 0x100) / 0x20;
                self.probed |= 4 << i;
                self.cfg[i] | CAPS
            }
            0x108 => self.deadline.unwrap_or(u32::MAX),
            _ => return None,
        })
    }

    pub fn write(&mut self, offset: usize, value: u32, now: u64) -> Option<()> {
        match offset {
            // The observed driver starts the shared counter in legacy mode.
            // Rewriting the same configuration must not reset the clock.
            0x10 if value == ENABLE | LEGACY && self.probed == 31 => {
                if !self.running {
                    self.origin = now;
                }
                self.running = true;
                self.legacy = true;
            }
            0x100 | 0x120 | 0x140 => {
                let i = (offset - 0x100) / 0x20;
                let cfg = value & !CAPS;
                if cfg & !LIVE != 0 || (cfg & IRQ_ENABLE != 0 && (i != 0 || cfg != LIVE)) {
                    return None;
                }
                self.cfg[i] = cfg;
            }
            0x108 if self.running && self.legacy && self.cfg[0] == LIVE => {
                self.previous = self.counter(now) as u32;
                self.deadline = Some(value);
                self.elapsed = false;
                self.fired = false;
            }
            _ => return None,
        }
        Some(())
    }

    /// The caller samples more often than one full 32-bit comparator wrap.
    /// Once asserted, keep the edge pending until the vCPU can accept it.
    pub fn pending(&mut self, now: u64) -> bool {
        let Some(deadline) = self.deadline else {
            return false;
        };
        if self.fired || !self.running || self.cfg[0] != LIVE {
            return false;
        }
        let current = self.counter(now) as u32;
        self.elapsed |= deadline.wrapping_sub(self.previous) <= current.wrapping_sub(self.previous);
        self.previous = current;
        self.elapsed
    }

    pub fn delivered(&mut self) {
        self.fired = true;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn running() -> Hpet {
        let mut h = Hpet::default();
        for r in [0, 4, 0x100, 0x120, 0x140] {
            h.read(r, 0).unwrap();
        }
        h.write(0x10, 3, 200).unwrap();
        h.write(0x100, 0x134, 200).unwrap();
        h
    }

    #[test]
    fn configuration_does_not_restart_the_counter() {
        let mut h = running();
        h.write(0x10, 3, 400).unwrap();
        assert_eq!(h.read(0xf0, 500), Some(300));
        assert_eq!(h.read(0xf4, 500 + (1 << 32)), Some(1));
        assert_eq!(h.read(0x100, 800), Some(0x134));
        assert_eq!(h.write(0x120, 0x134, 900), None);
        assert_eq!(h.write(0x100, 0x13c, 900), None);
        assert_eq!(h.read(0x150, 900), None);
        assert_eq!(h.write(0x10, 0, 900), None);
        assert_eq!(Hpet::default().write(0x10, 3, 0), None);
    }

    #[test]
    fn only_one_edge_per_arm_and_rearm() {
        let mut h = running();
        h.write(0x108, 10, 200).unwrap();
        assert!(!h.pending(209));
        assert!(h.pending(210));
        assert!(h.pending(211));
        h.delivered();
        assert!(!h.pending(212));
        h.write(0x108, 20, 212).unwrap();
        assert!(!h.pending(219));
        assert!(h.pending(222));
    }

    #[test]
    fn wraps_through_zero() {
        let mut h = running();
        let rollover = 200 + (1u64 << 32);
        h.write(0x108, 2, rollover - 4).unwrap();
        assert!(!h.pending(rollover - 1));
        assert!(!h.pending(rollover + 1));
        assert!(h.pending(rollover + 3));
    }
}
