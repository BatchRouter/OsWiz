//! Fixed, ordered app slots. Only a guest-side caller can allocate a slot.
//! There is no remote application name, command, file or window handle.
use super::*;

#[derive(Clone, Copy, Debug, PartialEq)]
pub(super) enum Input {
    Key(u16),
    Click(u16, u16),
}

#[derive(Clone, Copy, PartialEq, Debug)]
pub(super) struct Size {
    pub width: u16,
    pub height: u16,
}

pub(super) const FIXED: Size = Size {
    width: W,
    height: H,
};

impl Size {
    pub fn checked(width: i32, height: i32) -> io::Result<Self> {
        if !(1..=960).contains(&width) || !(1..=640).contains(&height) {
            return Err(io::Error::other("expected a 1..960 by 1..640 client"));
        }
        Ok(Self {
            width: width as u16,
            height: height as u16,
        })
    }
    pub fn bytes(self) -> usize {
        usize::from(self.width) * usize::from(self.height) * 4
    }
}

fn bad() -> io::Error {
    io::Error::other("invalid guest app exchange")
}

fn words(out: &mut impl Write, nums: [u16; 4]) -> io::Result<()> {
    out.write_all(&nums.map(u16::to_le_bytes).concat())
}

fn header(out: &mut impl Write, id: u16, count: u16, op: u16, size: Size) -> io::Result<()> {
    let (w, h) = if op == 3 {
        (0, 0)
    } else {
        (size.width, size.height)
    };
    out.write_all(b"WZA1")?;
    words(out, [id, w, h, (op << 8) | count])
}

fn delta(out: &mut impl Write, old: &[u8], new: &[u8], size: Size) -> io::Result<()> {
    if old.len() != size.bytes() || new.len() != size.bytes() {
        return Err(bad());
    }
    let (mut x, mut y, mut right, mut bottom) = (size.width, size.height, 0, 0);
    for (i, (a, b)) in old
        .as_chunks::<4>()
        .0
        .iter()
        .zip(new.as_chunks::<4>().0)
        .enumerate()
    {
        if a[..3] == b[..3] {
            continue;
        }
        let (u, v) = (
            (i % size.width as usize) as u16,
            (i / size.width as usize) as u16,
        );
        x = x.min(u);
        y = y.min(v);
        right = right.max(u + 1);
        bottom = bottom.max(v + 1);
    }
    if right == 0 {
        return words(out, [0; 4]);
    }
    words(out, [x, y, right - x, bottom - y])?;
    for j in y..bottom {
        let start = usize::from(j) * usize::from(size.width);
        out.write_all(&new[(start + usize::from(x)) * 4..(start + usize::from(right)) * 4])?;
    }
    Ok(())
}

pub(super) fn stream<T>(
    input: impl Read,
    output: impl Write,
    slots: Vec<(&str, T)>,
    render: impl FnMut(&mut T, Option<Input>) -> io::Result<Vec<u8>>,
) -> io::Result<()> {
    stream_sized(
        input,
        output,
        slots
            .into_iter()
            .map(|(label, client)| (label, FIXED, client))
            .collect(),
        render,
    )
}

pub(super) fn stream_sized<T>(
    mut input: impl Read,
    mut output: impl Write,
    slots: Vec<(&str, Size, T)>,
    mut render: impl FnMut(&mut T, Option<Input>) -> io::Result<Vec<u8>>,
) -> io::Result<()> {
    if !(1..=4).contains(&slots.len()) {
        return Err(bad());
    }
    let count = slots.len() as u16;
    let mut active = Vec::new();
    for (label, size, mut client) in slots {
        Size::checked(size.width.into(), size.height.into())?;
        if label.is_empty() || label.len() > 48 || !label.bytes().all(|v| (32..=126).contains(&v)) {
            return Err(bad());
        }
        let pixels = render(&mut client, None)?;
        if pixels.len() != size.bytes() {
            return Err(bad());
        }
        let mut title = [0u8; 48];
        title[..label.len()].copy_from_slice(label.as_bytes());
        header(&mut output, active.len() as u16 + 1, count, 1, size)?;
        output.write_all(&title)?;
        output.write_all(&pixels)?;
        active.push(Some((client, size, pixels)));
    }
    output.flush()?;
    while active.iter().any(Option::is_some) {
        let mut packet = [0; 8];
        input.read_exact(&mut packet)?;
        let [id, op, a, b] = [0, 2, 4, 6].map(|i| u16::from_le_bytes([packet[i], packet[i + 1]]));
        if id == 0 || id > count {
            return Err(bad());
        }
        let slot = &mut active[usize::from(id - 1)];
        let (client, dimensions, previous) = slot.as_mut().ok_or_else(bad)?;
        let size = *dimensions;
        let event = match (op, a, b) {
            (1, 8 | 13 | 32..=126, 0) => Input::Key(a),
            (2, _, _) if a < size.width && b < size.height => Input::Click(a, b),
            (3, 0, 0) => {
                *slot = None;
                header(&mut output, id, count, 3, size)?;
                output.flush()?;
                continue;
            }
            _ => return Err(bad()),
        };
        let pixels = render(client, Some(event))?;
        if pixels.len() != size.bytes() {
            return Err(bad());
        }
        header(&mut output, id, count, 2, size)?;
        delta(&mut output, previous, &pixels, size)?;
        output.flush()?;
        *previous = pixels;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn dirty_region_including_last_pixel() {
        let mut patch = Vec::new();
        let old = vec![0; SIZE];
        let mut new = old.clone();
        new[3] = 255;
        delta(&mut patch, &old, &new, FIXED).unwrap();
        assert_eq!(patch, [0; 8]);
        patch.clear();
        let n = SIZE - 4 * (W as usize + 2);
        new[n] = 42;
        new[SIZE - 2] = 127;
        delta(&mut patch, &old, &new, FIXED).unwrap();
        assert_eq!(&patch[..8], &[62, 1, 174, 0, 2, 0, 2, 0]);
        assert_eq!(patch.len(), 24);
        assert_eq!(patch[8], 42);
        assert_eq!(patch[22], 127);
    }
    #[test]
    fn close_is_per_slot() {
        let mut packets = Vec::new();
        for event in [
            [2, 2, 3, 7],
            [1, 1, 65, 0],
            [1, 3, 0, 0],
            [2, 1, 8, 0],
            [2, 3, 0, 0],
        ] {
            words(&mut packets, event).unwrap();
        }
        let mut calls = Vec::new();
        let mut out = Vec::new();
        stream(
            &packets[..],
            &mut out,
            vec![("A", 1), ("B", 2)],
            |id, event| {
                calls.push((*id, event));
                Ok(vec![0; SIZE])
            },
        )
        .unwrap();
        assert_eq!(
            calls,
            [
                (1, None),
                (2, None),
                (2, Some(Input::Click(3, 7))),
                (1, Some(Input::Key(65))),
                (2, Some(Input::Key(8)))
            ]
        );
        assert_eq!(&out[..12], b"WZA1\x01\0\x40\x01\xb0\0\x02\x01");
        assert_eq!(out.len(), 2 * (SIZE + 60) + 3 * 20 + 2 * 12);
        assert_eq!(&out[out.len() - 12..], b"WZA1\x02\0\0\0\0\0\x02\x03");
    }
    #[test]
    fn reject_invalid_input_before_delivery() {
        for event in [
            [0, 1, 65, 0],
            [3, 1, 65, 0],
            [1, 1, 65, 0],
            [2, 2, W, 0],
            [2, 2, 0, H],
            [2, 3, 0, 1],
            [2, 1, 27, 0],
            [2, 4, 0, 0],
        ] {
            let mut packets = Vec::new();
            words(&mut packets, [1, 3, 0, 0]).unwrap();
            words(&mut packets, event).unwrap();
            assert!(stream(
                &packets[..],
                io::sink(),
                vec![("A", ()), ("B", ())],
                |_, event| {
                    assert_eq!(event, None);
                    Ok(vec![0; SIZE])
                }
            )
            .is_err());
        }
    }
}

#[cfg(test)]
mod sized_tests {
    use super::*;

    #[test]
    fn variable_geometry_and_last_pixel() {
        for (w, h) in [(0, 1), (960, 641), (961, 640), (5, -1)] {
            assert!(Size::checked(w, h).is_err());
        }
        let size = Size::checked(7, 3).unwrap();
        let mut events = Vec::new();
        for packet in [[1, 2, 6, 2], [1, 3, 0, 0], [2, 3, 0, 0]] {
            words(&mut events, packet).unwrap();
        }
        let mut out = Vec::new();
        let small = Size::checked(1, 1).unwrap();
        stream_sized(
            events.as_slice(),
            &mut out,
            vec![("A", size, size), ("B", small, small)],
            |size, event| {
                let mut pixels = vec![0; size.bytes()];
                if let Some(Input::Click(x, y)) = event {
                    pixels[usize::from(y * size.width + x) * 4] = 45;
                }
                Ok(pixels)
            },
        )
        .unwrap();
        assert_eq!(&out[..12], b"WZA1\x01\0\x07\0\x03\0\x02\x01");
        let patch = size.bytes() + small.bytes() + 120;
        assert_eq!(
            &out[patch + 12..patch + 24],
            &[6, 0, 2, 0, 1, 0, 1, 0, 45, 0, 0, 0]
        );
        for packet in [[1, 2, 7, 0], [1, 2, 0, 3]] {
            let mut input = Vec::new();
            words(&mut input, packet).unwrap();
            assert!(stream_sized(
                input.as_slice(),
                io::sink(),
                vec![("A", size, ())],
                |_, event| {
                    assert!(event.is_none());
                    Ok(vec![0; size.bytes()])
                }
            )
            .is_err());
        }
    }
}
