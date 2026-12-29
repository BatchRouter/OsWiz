//! Narrow RFB 3.8 client for a private local, one-display QEMU pipe.
//! No listening port, clipboard integration, file transfer or remote endpoints.
use std::io::{self, Read, Write};
use std::sync::{Mutex, mpsc::Sender};
pub type Size = (usize, usize);
type Frame = Mutex<Vec<u8>>;

/// Keep the same viewport for painting, incremental invalidation and input.
#[derive(Clone, Copy, PartialEq, Debug)]
pub struct View {
    pub left: i32,
    pub top: i32,
    pub width: i32,
    pub height: i32,
}

impl View {
    pub fn fit((w, h): Size, width: i32, height: i32) -> Self {
        let (width, height) = (width.max(1), height.max(1));
        let (w, h) = (w as i64, h as i64);
        let x = i64::from(width).min(i64::from(height) * w / h).max(1) as i32;
        let y = i64::from(height).min(i64::from(width) * h / w).max(1) as i32;
        Self {
            left: (width - x) / 2,
            top: (height - y) / 2,
            width: x,
            height: y,
        }
    }

    pub fn contains(self, x: i32, y: i32) -> bool {
        (self.left..self.left + self.width).contains(&x)
            && (self.top..self.top + self.height).contains(&y)
    }

    pub fn pointer(self, guest: Size, x: i32, y: i32) -> (u16, u16) {
        (
            project(x - self.left, self.width, guest.0),
            project(y - self.top, self.height, guest.1),
        )
    }
}

/// Half-open guest pixel bounds. Union rectangles before posting to Win32.
#[derive(Clone, Copy, PartialEq, Debug)]
pub struct Damage(pub usize, pub usize, pub usize, pub usize);

impl Damage {
    pub fn include(self, next: Self) -> Self {
        Self(
            self.0.min(next.0),
            self.1.min(next.1),
            self.2.max(next.2),
            self.3.max(next.3),
        )
    }

    pub fn client(self, guest: Size, client: Size) -> Self {
        // Round outward and allow a pixel for the GDI stretch boundary.
        Self(
            (self.0 * client.0 / guest.0).saturating_sub(1),
            (self.1 * client.1 / guest.1).saturating_sub(1),
            ((self.2 * client.0).div_ceil(guest.0) + 1).min(client.0),
            ((self.3 * client.1).div_ceil(guest.1) + 1).min(client.1),
        )
    }
}

pub fn buttons(wp: usize) -> u8 {
    // Win32 sends left, right and middle as 1, 2 and 16. RFB uses 1, 4 and 2.
    (wp & 1) as u8 | ((wp & 2) << 1) as u8 | ((wp & 16) >> 3) as u8
}

/// Keep sub-notch deltas from high-resolution wheels and trackpads.
#[derive(Default)]
pub struct Wheel(i32);
impl Wheel {
    pub fn steps(&mut self, delta: i16) -> i32 {
        self.0 += i32::from(delta);
        let steps = self.0 / 120;
        self.0 %= 120;
        steps
    }
}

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
    require(matches!(
        (width, height),
        (1152, 720) | (1440, 900) | (1920, 1080)
    ))?;
    take::<16>(r)?;
    let name_len = u32::from_be_bytes(take(r)?) as usize;
    skip(r, name_len)?;
    // Truecolor little-endian BGRX, raw pixels, CopyRect and a separate cursor.
    w.write_all(&[
        0, 0, 0, 0, 32, 24, 0, 1, 0, 255, 0, 255, 0, 255, 16, 8, 0, 0, 0, 0,
    ])?;
    w.write_all(&[2, 0, 0, 3, 0, 0, 0, 0, 0, 0, 0, 1, 255, 255, 255, 17])?;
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
    display: impl Fn(Damage),
) -> io::Result<()> {
    let mut data = Vec::new();
    loop {
        match take::<1>(r)?[0] {
            0 => {
                take::<1>(r)?;
                let n = word(r)?;
                require(n <= 8192)?;
                let mut damage: Option<Damage> = None;
                for _ in 0..n {
                    let (x, y, w, h) = (word(r)?, word(r)?, word(r)?, word(r)?);
                    let encoding = i32::from_be_bytes(take(r)?);
                    if encoding == -239 {
                        skip(r, (w * 4 + w.div_ceil(8)) * h)?;
                        continue;
                    }
                    require(
                        matches!(encoding, 0 | 1)
                            && w > 0
                            && h > 0
                            && x + w <= dims.0
                            && y + h <= dims.1,
                    )?;
                    let rect = Damage(x, y, x + w, y + h);
                    damage = Some(damage.map_or(rect, |old| old.include(rect)));
                    if encoding == 1 {
                        // RFC 6143 section 7.7.2. A scroll can overlap the
                        // source. Work bottom-up for downward movement.
                        let (sx, sy) = (word(r)?, word(r)?);
                        require(sx + w <= dims.0 && sy + h <= dims.1)?;
                        let mut pixels = frame.lock().unwrap();
                        for row in 0..h {
                            let i = if y > sy { h - 1 - row } else { row };
                            let from = ((sy + i) * dims.0 + sx) * 4;
                            let to = ((y + i) * dims.0 + x) * 4;
                            pixels.copy_within(from..from + w * 4, to);
                        }
                        continue;
                    }
                    data.resize(w * h * 4, 0);
                    r.read_exact(&mut data)?;
                    let mut pixels = frame.lock().unwrap();
                    for (i, row) in data.chunks_exact(w * 4).enumerate() {
                        let at = ((i + y) * dims.0 + x) * 4;
                        pixels[at..at + w * 4].copy_from_slice(row);
                    }
                }
                if let Some(rect) = damage {
                    display(rect);
                }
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
    fn full_hd_handshake_requests_every_pixel_and_preserves_old_guests() {
        for (w, h, ok) in [
            (1152u16, 720u16, true),
            (1440, 900, true),
            (1920, 1080, true),
            (1920, 1200, false),
        ] {
            let mut hello = b"RFB 003.008\n\x01\x01\0\0\0\0".to_vec();
            hello.extend(w.to_be_bytes());
            hello.extend(h.to_be_bytes());
            hello.extend([0; 20]);
            let mut requests = vec![];
            let reply = handshake(&mut hello.as_slice(), &mut requests);
            assert_eq!(reply.is_ok(), ok);
            if ok {
                let size = (w as usize, h as usize);
                assert_eq!(reply.unwrap(), size);
                assert!(requests.ends_with(&update(false, size)));
            }
        }
    }

    #[test]
    fn full_hd_letterboxing_and_input_agree() {
        let guest = (1920, 1080);
        for (w, h, x, y) in [
            (1920, 1080, 0, 0),
            (1600, 1000, 0, 50),
            (1600, 720, 160, 0),
            (1280, 720, 0, 0),
        ] {
            let view = View::fit(guest, w, h);
            assert_eq!((view.left, view.top), (x, y));
            assert_eq!(view.pointer(guest, x, y), (0, 0));
            assert_eq!(view.pointer(guest, w - 1 - x, h - 1 - y), (1919, 1079));
            assert!(!view.contains(x - 1, y));
            assert!(!view.contains(x, h - y));
            assert_eq!(view.pointer(guest, w, h), (1919, 1079));
        }
    }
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
    fn fractional_wheel_and_direction_changes() {
        let mut wheel = Wheel::default();
        assert_eq!(wheel.steps(-30), 0);
        assert_eq!(wheel.steps(30), 0);
        assert_eq!(wheel.steps(90), 0);
        assert_eq!(wheel.steps(150), 2);
        assert_eq!(wheel.steps(-270), -2);
        assert_eq!(wheel.steps(-90), -1);
    }

    #[test]
    fn overlapping_copyrect_and_invalid_sources() {
        use std::sync::mpsc;
        for (x, y, sx, sy) in [
            (1u8, 1u8, 0u8, 0u8),
            (0, 0, 1, 1),
            (1, 0, 0, 0),
            (0, 0, 2, 0),
            (0, 0, 0, 2),
        ] {
            let bytes = [0, 0, 0, 1, 0, x, 0, y, 0, 3, 0, 3, 0, 0, 0, 1, 0, sx, 0, sy];
            let old: Vec<u8> = (0..64).collect();
            let frame = Mutex::new(old.clone());
            let (tx, rx) = mpsc::channel();
            let err = stream(&mut bytes.as_slice(), &frame, &tx, (4, 4), |_| {}).unwrap_err();
            let mut expected = old.clone();
            if sx > 1 || sy > 1 {
                assert!(rx.try_recv().is_err());
                assert_eq!(err.kind(), io::ErrorKind::Other);
            } else {
                assert_eq!(rx.try_recv().unwrap(), update(true, (4, 4)));
                for i in 0..3 {
                    let src = ((sy + i) * 16 + sx * 4) as usize;
                    let dst = ((y + i) * 16 + x * 4) as usize;
                    expected[dst..dst + 12].copy_from_slice(&old[src..src + 12]);
                }
            }
            assert_eq!(frame.into_inner().unwrap(), expected);
        }
    }
    #[test]
    fn wheel_and_drag_preserve_buttons() {
        assert_eq!(buttons(2 | 4 | 8), 4);
        assert_eq!(buttons(16), 2);
        assert_eq!(buttons((120 << 16) | 1 | 2 | 16), 7);
    }

    #[test]
    fn small_updates_cover_the_changed_pixels_after_scaling() {
        let clock = Damage(1300, 20, 1400, 64);
        let edge = Damage(1439, 899, 1440, 900);
        let guest = (1440, 900);
        let client = (1080, 675);
        assert_eq!(clock.client(guest, client), Damage(974, 14, 1051, 49));
        assert_eq!(edge.client(guest, client), Damage(1078, 673, 1080, 675));
        assert_eq!(clock.include(edge), Damage(1300, 20, 1440, 900));
        assert_eq!(edge.client(guest, (0, 0)), Damage(0, 0, 0, 0));
    }

    #[test]
    fn stream_skips_cursor_only_redraws_and_unions_raw_rectangles() {
        use std::{cell::RefCell, sync::mpsc};
        let mut bytes = vec![0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 255, 255, 255, 17];
        bytes.extend([0, 0, 0, 2]);
        for (x, y, color) in [(1u8, 2u8, 12u8), (4, 5, 45)] {
            bytes.extend([0, x, 0, y, 0, 1, 0, 1, 0, 0, 0, 0, color, 1, 2, 0]);
        }
        let changes = RefCell::new(Vec::new());
        let frame = Mutex::new(vec![0; 8 * 8 * 4]);
        let (tx, rx) = mpsc::channel();
        let err = stream(&mut bytes.as_slice(), &frame, &tx, (8, 8), |d| {
            changes.borrow_mut().push(d)
        })
        .unwrap_err();
        assert_eq!(err.kind(), io::ErrorKind::UnexpectedEof);
        assert_eq!(*changes.borrow(), [Damage(1, 2, 5, 6)]);
        assert_eq!(rx.try_iter().count(), 2);
        let pix = frame.lock().unwrap();
        assert_eq!(pix[(8 * 2 + 1) * 4], 12);
        assert_eq!(pix[(8 * 5 + 4) * 4], 45);
    }

    #[test]
    fn reject_wrong_display() {
        assert!(handshake(&mut &b"RFB 003.003\n"[..], &mut Vec::new()).is_err());
    }
}
