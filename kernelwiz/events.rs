//! Per-process, bounded event counters, timers and a single epoll set.
//! Timestamps are nanoseconds on the guest monotonic clock.
pub const FIRST: u64 = 40;
pub const EPOLL: u64 = 48;
pub const ONESHOT: u32 = 1 << 30;
#[derive(Clone, Copy, Default)]
pub enum Source {
    #[default]
    Closed,
    Counter(u64),
    Timer {
        deadline: u64,
        period: u64,
    },
}
#[derive(Clone, Copy)]
pub struct Interest {
    pub mask: u32,
    pub token: u64,
    pub enabled: bool,
}
#[derive(Clone, Default)]
pub struct Events {
    pub present: bool,
    pub sources: [Source; 8],
    pub watches: [Option<Interest>; 16],
}
impl Source {
    pub fn readable(&self, now: u64) -> bool {
        match self {
            Self::Counter(value) => *value != 0,
            Self::Timer { deadline, .. } => *deadline != 0 && *deadline <= now,
            Self::Closed => false,
        }
    }
    pub fn consume(&mut self, now: u64) -> Result<u64, i64> {
        if !self.readable(now) {
            return Err(11);
        }
        match self {
            Self::Counter(value) => Ok(core::mem::take(value)),
            Self::Timer { deadline, period } => {
                let missed = (now - *deadline).checked_div(*period).unwrap_or(0);
                let ticks = missed + 1;
                *deadline = if *period == 0 {
                    0
                } else {
                    deadline.saturating_add(period.saturating_mul(ticks))
                };
                Ok(ticks)
            }
            Self::Closed => Err(9),
        }
    }
    pub fn signal(&mut self, add: u64) -> Result<(), i64> {
        if add == u64::MAX {
            return Err(22);
        }
        let Self::Counter(value) = self else {
            return Err(22);
        };
        *value = value
            .checked_add(add)
            .filter(|n| *n != u64::MAX)
            .ok_or(11)?;
        Ok(())
    }
}
impl Events {
    pub fn open(&mut self, source: Source) -> Result<u64, i64> {
        let index = self
            .sources
            .iter()
            .position(|s| matches!(s, Source::Closed))
            .ok_or(24)?;
        self.sources[index] = source;
        Ok(FIRST + index as u64)
    }
    pub fn control(&mut self, op: u64, index: usize, mask: u32, token: u64) -> Result<u64, i64> {
        if !self.present {
            return Err(9);
        }
        let slot = self.watches.get_mut(index).ok_or(9)?;
        if mask & !(ONESHOT | 0x1f) != 0 {
            return Err(22);
        }
        match (op, slot.is_some()) {
            (1, true) => return Err(17),
            (2 | 3, false) => return Err(2),
            (2, true) => *slot = None,
            (1 | 3, _) => {
                *slot = Some(Interest {
                    mask,
                    token,
                    enabled: true,
                })
            }
            _ => return Err(22),
        }
        Ok(0)
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn counters_and_overrun() {
        let mut c = Source::Counter(3);
        assert_eq!(c.signal(u64::MAX - 3), Err(11));
        c.signal(5).unwrap();
        assert_eq!(c.consume(0), Ok(8));
        assert_eq!(c.consume(0), Err(11));
        let mut timer = Source::Timer {
            deadline: 10,
            period: 3,
        };
        assert_eq!(timer.consume(9), Err(11));
        assert_eq!(timer.consume(16), Ok(3));
        assert!(!timer.readable(18));
        assert_eq!(timer.consume(19), Ok(1));
    }
    #[test]
    fn rearm_and_remove() {
        let mut set = Events {
            present: true,
            ..Default::default()
        };
        set.control(1, 1, 1 | ONESHOT, 7).unwrap();
        assert_eq!(set.control(1, 1, 1, 3), Err(17));
        set.watches[1].as_mut().unwrap().enabled = false;
        set.control(3, 1, 1, 42).unwrap();
        let event = set.watches[1].unwrap();
        assert!(event.enabled);
        assert_eq!(event.token, 42);
        set.control(2, 1, 0, 0).unwrap();
        assert_eq!(set.control(3, 1, 1, 5), Err(2));
    }
}
