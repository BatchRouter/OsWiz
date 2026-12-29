//! Scale the bounded P6 screendump before encoding it for SetupWiz.
use super::invalid;
use std::io;

fn pair(line: &[u8]) -> Option<(usize, usize)> {
    let (a, b) = std::str::from_utf8(line).ok()?.split_once(' ')?;
    Some((a.parse().ok()?, b.parse().ok()?))
}

pub fn encode(data: &[u8]) -> io::Result<Vec<u8>> {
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

#[cfg(test)]
mod tests {
    use super::*;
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
