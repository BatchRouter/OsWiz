//! Scale the bounded P6 screendump before encoding it for SetupWiz.
use super::invalid;
use std::io;

fn pair(line: &[u8]) -> Option<(usize, usize)> {
    let (a, b) = std::str::from_utf8(line).ok()?.split_once(' ')?;
    Some((a.parse().ok()?, b.parse().ok()?))
}

fn parse(data: &[u8]) -> io::Result<(usize, usize, &[u8])> {
    let mut fields = data.splitn(4, |&v| v == b'\n');
    if fields.next() != Some(&b"P6"[..]) {
        return invalid("invalid frame magic");
    }
    let Some((w @ 1..=4096, h @ 1..=3072)) = fields.next().and_then(pair) else {
        return invalid("invalid frame dimensions");
    };
    if fields.next() != Some(&b"255"[..]) {
        return invalid("invalid frame depth");
    }
    let Some(pixels) = fields.next().filter(|s| s.len() == w * h * 3) else {
        return invalid("invalid frame length");
    };
    Ok((w, h, pixels))
}

pub fn encode(data: &[u8]) -> io::Result<Vec<u8>> {
    let (w, h, pixels) = parse(data)?;
    let scale = (w as f64 / 960.).max(h as f64 / 600.).max(1.);
    let width = ((w as f64 / scale).round() as usize).max(1);
    let height = ((h as f64 / scale).round() as usize).max(1);
    let mut rgb = Vec::with_capacity(width * height * 3);
    for y in 0..height {
        for x in 0..width {
            let at = (y * h / height * w + x * w / width) * 3;
            rgb.extend_from_slice(&pixels[at..at + 3]);
        }
    }
    let mut result = Vec::new();
    let mut encoder = png::Encoder::new(&mut result, width as u32, height as u32);
    encoder.set_color(png::ColorType::Rgb);
    encoder.set_compression(png::Compression::Fast);
    let mut writer = encoder.write_header()?;
    writer.write_image_data(&rgb)?;
    writer.finish()?;
    Ok(result)
}

/// The first record explicitly selects the read-only EFI viewer. Use
/// patches after that so the next refresh preserves the user's placement.
#[derive(Default)]
pub struct Console {
    seq: u32,
    size: (u16, u16),
}

impl Console {
    pub fn write(&mut self, out: &mut impl io::Write, data: &[u8]) -> io::Result<()> {
        let (w, h, pixels) = parse(data)?;
        let step = w.div_ceil(672).max(h.div_ceil(480));
        let width = w.div_ceil(step) as u16;
        let height = h.div_ceil(step) as u16;
        let op = if self.size == (width, height) {
            2u32
        } else {
            1
        };
        let mut bytes = Vec::with_capacity(40 + 4 * width as usize * height as usize);
        bytes.extend_from_slice(if self.seq == 0 { b"WZE1" } else { b"WZM1" });
        self.seq = self
            .seq
            .checked_add(1)
            .ok_or_else(|| io::Error::other("end of console sequence"))?;
        self.size = (width, height);
        let x = 1920 - 24 - u32::from(width.max(360));
        let y = (1080 - 100 - u32::from(height)) / 2;
        for field in [std::process::id(), 1, self.seq, x, y] {
            bytes.extend_from_slice(&field.to_le_bytes());
        }
        for field in [width, height, 0, 0, width, height] {
            bytes.extend_from_slice(&field.to_le_bytes());
        }
        bytes.extend_from_slice(&op.to_le_bytes());
        for row in pixels.chunks_exact(3 * w).step_by(step) {
            for px in row.as_chunks::<3>().0.iter().step_by(step) {
                bytes.extend_from_slice(&[px[2], px[1], px[0], 0]);
            }
        }
        out.write_all(&bytes)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn read_only_efi_records_are_bounded_and_keep_local_location() {
        let mut viewer = Console::default();
        let mut frame = Vec::new();
        viewer.write(&mut frame, b"P6\n1 1\n255\nABC").unwrap();
        assert_eq!(&frame[..4], b"WZE1");
        assert_eq!(&frame[36..], b"\x01\0\0\0CBA\0");
        frame.clear();
        viewer.write(&mut frame, b"P6\n1 1\n255\n123").unwrap();
        assert_eq!(&frame[..4], b"WZM1");
        assert_eq!(&frame[36..], b"\x02\0\0\x00321\0");
        let mut large = b"P6\n1280 800\n255\n".to_vec();
        large.resize(large.len() + 1280 * 800 * 3, 0);
        frame.clear();
        viewer.write(&mut frame, &large).unwrap();
        assert_eq!(frame.len(), 40 + 640 * 400 * 4);
        assert_eq!(frame[36], 1);
        assert_eq!(frame[12], 3);
        assert!(viewer.write(&mut frame, b"P6\n1 1\n255\n").is_err());
    }
    #[test]
    fn exact_frame_including_binary_newline() {
        let data = b"P6\n1 1\n255\n\n\0\xff";
        let result = encode(data).unwrap();
        assert_eq!(&result[..8], b"\x89PNG\r\n\x1a\n");
        assert!(encode(&data[..data.len() - 1]).is_err());
        assert!(encode(&[data.as_slice(), b"\n"].concat()).is_err());
    }
    #[test]
    fn capped_and_scaled() {
        for d in [
            "0 1",
            "1 0",
            "4097 1",
            "1 3073",
            "10000000000000000000000 2",
        ] {
            assert!(encode(format!("P6\n{d}\n255\n").as_bytes()).is_err());
        }
        let mut data = b"P6\n1280 800\n255\n".to_vec();
        data.resize(data.len() + 1280 * 800 * 3, 128);
        let png = encode(&data).unwrap();
        assert_eq!(&png[16..24], &[0, 0, 3, 192, 0, 0, 2, 88]);
    }
}
