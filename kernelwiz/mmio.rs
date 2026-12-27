//! Decode the single 32-bit memory operand of a 64-bit-mode MOV.
//! The caller separately verifies the fault direction and translated GPA.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Transfer {
    Load(usize),
    Store(u32),
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct Access {
    pub transfer: Transfer,
    pub next_ip: u64,
    pub address: u64,
}

pub fn decode(bytes: &[u8], ip: u64, regs: &[u64; 16]) -> Option<Access> {
    let mut at = 0;
    let rex = if (0x40..=0x47).contains(bytes.first()?) {
        at += 1;
        bytes[0]
    } else {
        0
    };
    let op = *bytes.get(at)?;
    let fields = *bytes.get(at + 1)?;
    at += 2;
    let mode = fields >> 6;
    if mode == 3 {
        return None;
    }
    let reg = usize::from(((fields >> 3) & 7) | ((rex & 4) << 1));
    let mut rm = fields & 7;
    let mut base = 0u64;
    let sib = rm == 4;
    if sib {
        let b = *bytes.get(at)?;
        at += 1;
        let index = ((b >> 3) & 7) | ((rex & 2) << 2);
        if index != 4 {
            base = regs[index as usize] << (b >> 6);
        }
        rm = b & 7;
    }
    let relative = mode == 0 && rm == 5;
    if !relative {
        base = base.wrapping_add(regs[(rm | ((rex & 1) << 3)) as usize]);
    }
    if mode == 1 {
        base = base.wrapping_add_signed(i64::from(*bytes.get(at)? as i8));
        at += 1;
    } else if relative || mode == 2 {
        let delta = i32::from_le_bytes(bytes.get(at..at + 4)?.try_into().ok()?);
        base = base.wrapping_add_signed(i64::from(delta));
        at += 4;
    }
    let transfer = match op {
        0x89 => Transfer::Store(regs[reg] as u32),
        0x8b => Transfer::Load(reg),
        0xc7 if reg == 0 => {
            let value = u32::from_le_bytes(bytes.get(at..at + 4)?.try_into().ok()?);
            at += 4;
            Transfer::Store(value)
        }
        _ => return None,
    };
    let next_ip = ip.checked_add(at as u64)?;
    if relative && !sib {
        base = base.wrapping_add(next_ip);
    }
    if !base.is_multiple_of(4) {
        return None;
    }
    Some(Access {
        transfer,
        next_ip,
        address: base,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn register_immediate_and_scaled_addressing() {
        let mut r = [0; 16];
        r[8] = 0x1000;
        r[9] = 0xffff_ffff_0123_4567;
        r[2] = 6;
        let cases: &[(&[u8], u64, Transfer)] = &[
            (
                &[0x45, 0x89, 0x48, 0x10],
                0x1010,
                Transfer::Store(0x0123_4567),
            ),
            (&[0x45, 0x8b, 0x4c, 0x90, 0xf8], 0x1010, Transfer::Load(9)),
            (&[0x41, 0xc7, 0x00, 1, 0, 0, 0], 0x1000, Transfer::Store(1)),
            (&[0x8b, 0x05, 0x0a, 0, 0, 0], 0x8010, Transfer::Load(0)),
            (
                &[0x89, 0x04, 0x25, 0, 0, 0xc0, 0xfe],
                0xffff_ffff_fec0_0000,
                Transfer::Store(0),
            ),
        ];
        for &(bytes, address, transfer) in cases {
            let next_ip = 0x8000 + bytes.len() as u64;
            assert_eq!(
                decode(bytes, 0x8000, &r),
                Some(Access {
                    transfer,
                    next_ip,
                    address
                })
            );
            for n in 0..bytes.len() {
                assert!(decode(&bytes[..n], 0x8000, &r).is_none());
            }
        }
    }

    #[test]
    fn reject_other_sizes_register_only_unsupported_and_unaligned() {
        for bytes in [
            &[0x89, 0xc1][..],
            &[0x48, 0x89, 0x00],
            &[0x88, 0x00],
            &[0x66, 0x89, 0x00],
            &[0x89, 0x40, 3],
            &[0xc7, 0x38, 1, 2, 3, 4],
            &[0x87, 0x00],
        ] {
            assert_eq!(decode(bytes, 0, &[0; 16]), None);
        }
    }
}
