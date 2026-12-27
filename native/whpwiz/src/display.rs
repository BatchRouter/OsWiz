//! Bounded request/reply transport. Only the dedicated display VM uses stdio.
use std::io::{self, Error, Read, Write};
const HEADER: usize = 16;
pub const SIZE: usize = HEADER + 65536;
fn word(buf: &[u8], offset: usize) -> u32 {
    u32::from_le_bytes(buf[offset..offset + 4].try_into().unwrap())
}
pub fn exchange(mem: &mut [u8], input: &mut impl Read, output: &mut impl Write) -> io::Result<()> {
    let (op, channel, len) = (word(mem, 0), word(mem, 4), word(mem, 8) as usize);
    if !(1..=5).contains(&op)
        || channel >= 32
        || len > SIZE - HEADER
        || (op != 2 && op != 3 && len != 0)
    {
        return Err(Error::other("Invalid display request"));
    }
    output.write_all(&mem[..HEADER + if op == 2 { len } else { 0 }])?;
    output.flush()?;
    input.read_exact(&mut mem[..4])?;
    let result = word(mem, 0) as i32;
    if result > 0 {
        let n = result as usize;
        if op == 4 && n <= 0xffff {
            return Ok(());
        }
        if n > len {
            return Err(Error::other("Oversized display response"));
        }
        if op == 3 {
            input.read_exact(&mut mem[HEADER..HEADER + n])?;
        }
    }
    Ok(())
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bounded_exchange() {
        let mut mem = vec![0; SIZE];
        let mut out = Vec::new();
        mem[0] = 3;
        mem[8] = 2;
        exchange(&mut mem, &mut &b"\x02\0\0\0ab"[..], &mut out).unwrap();
        assert_eq!(&mem[16..18], b"ab");
        assert_eq!(out.len(), 16);
        mem[0] = 3;
        assert!(exchange(&mut mem, &mut &b"\x03\0\0\0abc"[..], &mut out).is_err());
        mem[4] = 32;
        assert!(exchange(&mut mem, &mut &b"\0\0\0\0"[..], &mut out).is_err());
        mem[4] = 0;
        mem[10] = 1;
        assert!(exchange(&mut mem, &mut &b"\0\0\0\0"[..], &mut out).is_err());
    }
}
