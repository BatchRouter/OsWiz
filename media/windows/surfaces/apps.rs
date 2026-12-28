//! Fixed, ordered app slots. Only a guest-side caller can allocate a slot.
//! There is no remote application name, command, file or window handle.
use super::*;

#[derive(Clone, Copy, Debug, PartialEq)]
pub(super) enum Input {
    Key(u16),
    Click(u16, u16),
}

fn bad() -> io::Error {
    io::Error::other("invalid guest app exchange")
}

fn words(out: &mut impl Write, nums: [u16; 4]) -> io::Result<()> {
    out.write_all(&nums.map(u16::to_le_bytes).concat())
}

fn header(out: &mut impl Write, id: u16, count: u16, op: u16) -> io::Result<()> {
    let (w, h) = if op == 3 { (0, 0) } else { (W, H) };
    out.write_all(b"WZA1")?;
    words(out, [id, w, h, (op << 8) | count])
}

fn delta(out: &mut impl Write, old: &[u8], new: &[u8]) -> io::Result<()> {
    if old.len() != SIZE || new.len() != SIZE {
        return Err(bad());
    }
    let (mut x, mut y, mut right, mut bottom) = (W, H, 0, 0);
    for (i, (a, b)) in old.chunks_exact(4).zip(new.chunks_exact(4)).enumerate() {
        if a[..3] == b[..3] {
            continue;
        }
        let (u, v) = ((i % W as usize) as u16, (i / W as usize) as u16);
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
        let start = usize::from(j) * usize::from(W);
        out.write_all(&new[(start + usize::from(x)) * 4..(start + usize::from(right)) * 4])?;
    }
    Ok(())
}

pub(super) fn stream<T>(
    mut input: impl Read,
    mut output: impl Write,
    slots: Vec<(&str, T)>,
    mut render: impl FnMut(&mut T, Option<Input>) -> io::Result<Vec<u8>>,
) -> io::Result<()> {
    if !(1..=4).contains(&slots.len()) {
        return Err(bad());
    }
    let count = slots.len() as u16;
    let mut active = Vec::new();
    for (label, mut client) in slots {
        if label.is_empty() || label.len() > 48 || !label.bytes().all(|v| (32..=126).contains(&v)) {
            return Err(bad());
        }
        let pixels = render(&mut client, None)?;
        if pixels.len() != SIZE {
            return Err(bad());
        }
        let mut title = [0u8; 48];
        title[..label.len()].copy_from_slice(label.as_bytes());
        header(&mut output, active.len() as u16 + 1, count, 1)?;
        output.write_all(&title)?;
        output.write_all(&pixels)?;
        active.push(Some((client, pixels)));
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
        let (client, previous) = slot.as_mut().ok_or_else(bad)?;
        let event = match (op, a, b) {
            (1, 8 | 13 | 32..=126, 0) => Input::Key(a),
            (2, _, _) if a < W && b < H => Input::Click(a, b),
            (3, 0, 0) => {
                *slot = None;
                header(&mut output, id, count, 3)?;
                output.flush()?;
                continue;
            }
            _ => return Err(bad()),
        };
        let pixels = render(client, Some(event))?;
        if pixels.len() != SIZE {
            return Err(bad());
        }
        header(&mut output, id, count, 2)?;
        delta(&mut output, previous, &pixels)?;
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
        delta(&mut patch, &old, &new).unwrap();
        assert_eq!(patch, [0; 8]);
        patch.clear();
        let n = SIZE - 4 * (W as usize + 2);
        new[n] = 42;
        new[SIZE - 2] = 127;
        delta(&mut patch, &old, &new).unwrap();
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
