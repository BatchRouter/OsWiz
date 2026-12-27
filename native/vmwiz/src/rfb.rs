//! Narrow RFB 3.8 client for a private local, one-display QEMU pipe.
//! No listening port, clipboard integration, file transfer or remote endpoints.
use std::io::{self, Read, Write};
use std::sync::{Mutex, mpsc::Sender};
pub type Size = (usize, usize);
type Frame = Mutex<Vec<u8>>;

fn take<const N: usize>(r: &mut impl Read) -> io::Result<[u8; N]> {
    let mut b = [0; N];
    r.read_exact(&mut b)?;
    Ok(b)
}
fn word(r: &mut impl Read) -> io::Result<usize> {
    Ok(u16::from_be_bytes(take(r)?) as usize)
}
fn require(ok: bool) -> io::Result<()> {
    if ok {
        Ok(())
    } else {
        Err(io::Error::other("Unsupported local QEMU display format"))
    }
}
fn skip(r: &mut impl Read, size: usize) -> io::Result<()> {
    require(size <= 4 * 1024 * 1024)?;
    let n = io::copy(&mut r.take(size as u64), &mut io::sink())?;
    require(n == size as u64)
}
pub fn handshake(r: &mut impl Read, w: &mut impl Write) -> io::Result<Size> {
    let version = take::<12>(r)?;
    require(&version == b"RFB 003.008\n")?;
    w.write_all(&version)?;
    let size = take::<1>(r)?[0] as usize;
    let mut types = vec![0; size];
    r.read_exact(&mut types)?;
    require(types.contains(&1))?;
    w.write_all(&[1])?;
    require(take::<4>(r)? == [0; 4])?;
    w.write_all(&[1])?;
    let (width, height) = (word(r)?, word(r)?);
    require(matches!((width, height), (1152, 720) | (1440, 900)))?;
    take::<16>(r)?;
    let name_len = u32::from_be_bytes(take(r)?) as usize;
    skip(r, name_len)?;
    // Truecolor, little endian BGRX. Request raw framebuffer and a separate
    // hardware cursor. ShellWiz paints its own cursor into the framebuffer.
    w.write_all(&[
        0, 0, 0, 0, 32, 24, 0, 1, 0, 255, 0, 255, 0, 255, 16, 8, 0, 0, 0, 0,
    ])?;
    w.write_all(&[2, 0, 0, 2, 0, 0, 0, 0, 255, 255, 255, 17])?;
    w.write_all(&update(false, (width, height)))?;
    w.flush()?;
    Ok((width, height))
}
fn update(incremental: bool, dims: Size) -> Vec<u8> {
    let mut msg = vec![3, incremental as u8, 0, 0, 0, 0];
    for d in [dims.0, dims.1] {
        msg.extend((d as u16).to_be_bytes());
    }
    msg
}
pub fn stream(
    r: &mut impl Read,
    frame: &Frame,
    tx: &Sender<Vec<u8>>,
    dims: Size,
    display: impl Fn(),
) -> io::Result<()> {
    let mut data = Vec::new();
    loop {
        match take::<1>(r)?[0] {
            0 => {
                take::<1>(r)?;
                let n = word(r)?;
                require(n <= 8192)?;
                for _ in 0..n {
                    let (x, y, w, h) = (word(r)?, word(r)?, word(r)?, word(r)?);
                    let encoding = i32::from_be_bytes(take(r)?);
                    if encoding == -239 {
                        skip(r, (w * 4 + w.div_ceil(8)) * h)?;
                        continue;
                    }
                    require(encoding == 0 && w > 0 && h > 0 && x + w <= dims.0 && y + h <= dims.1)?;
                    data.resize(w * h * 4, 0);
                    r.read_exact(&mut data)?;
                    let mut pixels = frame.lock().unwrap();
                    for (i, row) in data.chunks_exact(w * 4).enumerate() {
                        let at = ((i + y) * dims.0 + x) * 4;
                        pixels[at..at + w * 4].copy_from_slice(row);
                    }
                }
                display();
                tx.send(update(true, dims))
                    .map_err(|_| io::Error::other("Display closed"))?;
            }
            2 => {}
            3 => {
                take::<3>(r)?;
                let len = u32::from_be_bytes(take(r)?) as usize;
                skip(r, len)?;
            }
            _ => return Err(io::Error::other("Unexpected QEMU display message")),
        }
    }
}
pub fn project(point: i32, extent: i32, guest: usize) -> u16 {
    ((point.clamp(0, extent.max(1) - 1) as i64 * (guest - 1) as i64)
        / i64::from((extent - 1).max(1))) as u16
}
#[cfg(test)]
mod tests {
    use super::*;
    const W: usize = 1152;
    const H: usize = 720;
    #[test]
    fn corners_and_reversals() {
        for n in [1152, 720, 1920, 760] {
            assert_eq!(project(-2, n, W), 0);
            assert_eq!(project(n - 1, n, W), 1151);
            assert_eq!(project(n + 1, n, H), 719);
            for i in 1..n {
                assert!(project(i, n, W) >= project(i - 1, n, W));
            }
        }
    }
    #[test]
    fn reject_wrong_display() {
        assert!(handshake(&mut &b"RFB 003.003\n"[..], &mut Vec::new()).is_err());
    }
}
