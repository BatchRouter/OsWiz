//! Fixed WZA1 selections and opt-in WZL2 or lab WZL3 launcher slots.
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
    pub fn editor(width: u16, height: u16) -> io::Result<Self> {
        if !(W..=1152).contains(&width) || !(H..=640).contains(&height) {
            return Err(bad());
        }
        Ok(Self { width, height })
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
    let (w, h) = if matches!(op, 3 | 4) {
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
    for (label, size, client) in slots {
        let slot = Slot::start(label, size, client, &mut render)?;
        slot.keyframe(&mut output, active.len() as u16 + 1, count)?;
        active.push(Some(slot));
    }
    output.flush()?;
    while active.iter().any(Option::is_some) {
        let mut packet = [0; 8];
        input.read_exact(&mut packet)?;
        let [id, op, a, b] = decode(packet);
        let slot = active
            .get_mut(usize::from(id.wrapping_sub(1)))
            .ok_or_else(bad)?;
        update(slot, &mut output, id, count, [op, a, b], false, &mut render)?;
    }
    Ok(())
}

struct Slot<T> {
    // A failed launcher window keeps its ID until the viewer closes it.
    // Input already in flight must never reach a replacement process.
    client: Option<T>,
    size: Size,
    resizable: bool,
    read_only: bool,
    title: [u8; 48],
    pixels: Vec<u8>,
}

impl<T> Slot<T> {
    fn start(
        label: &str,
        size: Size,
        mut client: T,
        render: &mut impl FnMut(&mut T, Option<Input>) -> io::Result<Vec<u8>>,
    ) -> io::Result<Self> {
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
        Ok(Self {
            client: Some(client),
            size,
            title,
            resizable: false,
            read_only: false,
            pixels,
        })
    }

    fn keyframe(&self, out: &mut impl Write, id: u16, count: u16) -> io::Result<()> {
        header(out, id, count, 1, self.size)?;
        out.write_all(&self.title)?;
        out.write_all(&self.pixels)
    }
}

fn decode(packet: [u8; 8]) -> [u16; 4] {
    [0, 2, 4, 6].map(|i| u16::from_le_bytes([packet[i], packet[i + 1]]))
}

#[link(name = "user32")]
extern "system" {
    fn DrawTextW(dc: Handle, text: *const u16, len: i32, rect: *mut [i32; 4], flags: u32) -> i32;
    fn GetSysColor(index: i32) -> u32;
}

#[link(name = "gdi32")]
extern "system" {
    fn SetTextColor(dc: Handle, color: u32) -> u32;
    fn SetBkMode(dc: Handle, mode: i32) -> i32;
}

// Keep WZA1 compatible with deployed desktops. Paint only a fixed status
// on a new private bitmap. Never forward a native error, title or stale pixels.
fn unavailable(size: Size) -> io::Result<Vec<u8>> {
    render_sized(size, false, |dc| {
        let text = wide("Windows lost this app.\n\nClose this window and reopen the app.\nUnsaved changes may be lost.");
        let mut area = [0, 0, i32::from(size.width), i32::from(size.height)];
        area[1] = (area[3] - 96).max(0) / 2;
        // DEFAULT_GUI_FONT, COLOR_WINDOWTEXT, TRANSPARENT,
        // DT_CENTER | DT_WORDBREAK | DT_NOPREFIX
        unsafe {
            if SelectObject(dc, GetStockObject(17)) == 0
                || SetTextColor(dc, GetSysColor(8)) == u32::MAX
                || SetBkMode(dc, 1) == 0
                || DrawTextW(dc, text.as_ptr(), -1, &mut area, 0x811) == 0
            {
                return Err(io::Error::other("could not paint app status"));
            }
        }
        Ok(())
    })
}

fn update<T>(
    slot: &mut Option<Slot<T>>,
    output: &mut impl Write,
    id: u16,
    count: u16,
    [op, a, b]: [u16; 3],
    launcher: bool,
    render: &mut impl FnMut(&mut T, Option<Input>) -> io::Result<Vec<u8>>,
) -> io::Result<()> {
    let current = slot.as_mut().ok_or_else(bad)?;
    let size = current.size;
    let event = match (op, a, b) {
        (1, 8 | 13 | 32..=126, 0) => Input::Key(a),
        (2, _, _) if a < size.width && b < size.height => Input::Click(a, b),
        (3, 0, 0) => {
            *slot = None;
            header(output, id, count, 3, size)?;
            return output.flush();
        }
        _ => return Err(bad()),
    };
    let Some(client) = current.client.as_mut() else {
        header(output, id, count, 2, size)?;
        words(output, [0; 4])?;
        return output.flush();
    };
    let pixels = match render(client, (!current.read_only).then_some(event)) {
        Ok(pixels) => pixels,
        Err(_) if launcher => {
            current.client = None;
            eprintln!("Windows app slot {id} stopped responding");
            unavailable(size)?
        }
        Err(error) => return Err(error),
    };
    if pixels.len() != size.bytes() {
        return Err(bad());
    }
    header(output, id, count, 2, size)?;
    delta(output, &current.pixels, &pixels, size)?;
    current.pixels = pixels;
    output.flush()
}

pub(super) fn launcher<T>(
    mut input: impl Read,
    mut output: impl Write,
    mut open: impl FnMut(u16, u16) -> io::Result<(String, Size, T)>,
    mut render: impl FnMut(&mut T, Option<Input>) -> io::Result<Vec<u8>>,
    mut resize: impl FnMut(&mut T, Size) -> io::Result<Option<Vec<u8>>>,
) -> io::Result<()> {
    const COUNT: u16 = 4;
    let mut active: [Option<Slot<T>>; COUNT as usize] = [const { None }; COUNT as usize];
    const LAB: bool = cfg!(oswiz_lab_about);
    output.write_all(if LAB { b"WZL3" } else { b"WZL2" })?;
    words(&mut output, [0, if LAB { 7 } else { 3 }, 1, 0])?;
    output.flush()?;
    loop {
        let mut packet = [0; 8];
        let n = input.read(&mut packet)?;
        if n == 0 {
            return Ok(());
        }
        input.read_exact(&mut packet[n..])?;
        let [id, op, a, b] = decode(packet);
        let slot = active
            .get_mut(usize::from(id.wrapping_sub(1)))
            .ok_or_else(bad)?;
        if op == 5 {
            let current = slot.as_mut().filter(|s| s.resizable).ok_or_else(bad)?;
            let requested = Size::editor(a, b)?;
            let Some(client) = current.client.as_mut() else {
                header(&mut output, id, COUNT, 6, current.size)?;
                output.flush()?;
                continue;
            };
            match resize(client, requested)? {
                Some(pixels) if pixels.len() == requested.bytes() => {
                    header(&mut output, id, COUNT, 5, requested)?;
                    output.write_all(&pixels)?;
                    current.size = requested;
                    current.pixels = pixels;
                }
                None if render(client, None)? == current.pixels => {
                    header(&mut output, id, COUNT, 6, current.size)?;
                }
                _ => return Err(bad()),
            }
            output.flush()?;
            continue;
        }
        if op != 4 {
            update(slot, &mut output, id, COUNT, [op, a, b], true, &mut render)?;
            continue;
        }
        let about = LAB && a == 3;
        if slot.is_some() || !(matches!(a, 1 | 2) || about) || b != 0 {
            return Err(bad());
        }
        // Prepare the entire first frame before writing any bytes. Transport
        // errors cannot be recovered as per-slot launch failures.
        match open(id, a)
            .and_then(|(label, size, client)| Slot::start(&label, size, client, &mut render))
        {
            Ok(mut app) => {
                app.resizable = a == 1;
                app.read_only = about;
                app.keyframe(&mut output, id, COUNT)?;
                *slot = Some(app);
            }
            Err(error) => {
                eprintln!("Guest app {id} unavailable: {error}");
                header(&mut output, id, COUNT, 4, FIXED)?;
            }
        }
        output.flush()?;
    }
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
            [2, 5, W, H],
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

#[cfg(test)]
mod launcher_tests {
    use super::*;

    #[cfg(not(oswiz_lab_about))]
    const READY: &[u8] = b"WZL2\0\0\x03\0\x01\0\0\0";
    #[cfg(oswiz_lab_about)]
    const READY: &[u8] = b"WZL3\0\0\x07\0\x01\0\0\0";

    fn packets(events: &[[u16; 4]]) -> Vec<u8> {
        events
            .iter()
            .flatten()
            .flat_map(|x| x.to_le_bytes())
            .collect()
    }

    #[test]
    #[cfg(oswiz_lab_about)]
    fn about_is_view_only_in_every_slot_and_close_restores_input_on_reuse() {
        let mut events = Vec::new();
        for id in 1..=4 {
            events.extend([[id, 4, 3, 0], [id, 1, 65, 0], [id, 2, 0, 0]]);
        }
        for id in 1..=4 {
            events.extend([[id, 3, 0, 0], [id, 4, 2, 0], [id, 2, 0, 0]]);
        }
        let mut calls = Vec::new();
        let mut out = Vec::new();
        launcher(
            packets(&events).as_slice(),
            &mut out,
            |id, alias| Ok(("A".into(), Size::checked(1, 1)?, (id, alias))),
            |client, event| {
                calls.push((*client, event));
                Ok(vec![0; 4])
            },
            |_, _| unreachable!(),
        )
        .unwrap();
        assert_eq!(&out[..12], READY);
        assert_eq!(calls.len(), 20);
        for (i, id) in (1..=4).enumerate() {
            assert_eq!(calls[3 * i..3 * i + 3], [((id, 3), None); 3]);
            assert_eq!(calls[12 + 2 * i], ((id, 2), None));
            assert_eq!(calls[13 + 2 * i], ((id, 2), Some(Input::Click(0, 0))));
        }
    }

    #[test]
    fn resize_replaces_the_delta_base_and_refusal_preserves_it() {
        let input = packets(&[
            [3, 4, 1, 0],
            [3, 5, 1152, 640],
            [3, 5, 800, 400],
            [3, 2, 1151, 639],
            [3, 1, 65, 0],
            [3, 5, W, H],
            [3, 3, 0, 0],
        ]);
        let mut out = Vec::new();
        launcher(
            &input[..],
            &mut out,
            |_, _| Ok(("Note".into(), FIXED, vec![0; SIZE])),
            |pixels, event| {
                let last = pixels.len() - 4;
                match event {
                    Some(Input::Click(1151, 639)) => pixels[last] = 9,
                    Some(Input::Key(65)) => pixels[last] = 10,
                    None => (),
                    _ => unreachable!(),
                }
                Ok(pixels.clone())
            },
            |pixels, size| {
                if size.width == 800 {
                    return Ok(None);
                }
                *pixels = vec![7; size.bytes()];
                Ok(Some(pixels.clone()))
            },
        )
        .unwrap();
        let mut rest = &out[12 + 60 + SIZE..];
        let full = Size::editor(1152, 640).unwrap().bytes();
        assert_eq!(&rest[..12], b"WZA1\x03\0\x80\x04\x80\x02\x04\x05");
        assert!(rest[12..12 + full].iter().all(|&b| b == 7));
        rest = &rest[12 + full..];
        assert_eq!(&rest[..12], b"WZA1\x03\0\x80\x04\x80\x02\x04\x06");
        rest = &rest[12..];
        for byte in [9, 10] {
            assert_eq!(&rest[..12], b"WZA1\x03\0\x80\x04\x80\x02\x04\x02");
            assert_eq!(&rest[12..20], &packets(&[[1151, 639, 1, 1]]));
            assert_eq!(&rest[20..24], &[byte, 7, 7, 7]);
            rest = &rest[24..];
        }
        assert_eq!(&rest[..12], b"WZA1\x03\0\x40\x01\xb0\0\x04\x05");
        assert_eq!(&rest[12 + SIZE..], b"WZA1\x03\0\0\0\0\0\x04\x03");
    }

    #[test]
    fn invalid_resize_never_sends_a_success_or_false_rollback() {
        for alias in 1..=if cfg!(oswiz_lab_about) { 3 } else { 2 } {
            for malformed in [true, false] {
                let input = packets(&[[1, 4, alias, 0], [1, 5, 600, 300]]);
                let mut out = Vec::new();
                assert!(launcher(
                    &input[..],
                    &mut out,
                    |_, _| Ok(("Example".into(), FIXED, 0)),
                    |color, _| Ok(vec![*color; SIZE]),
                    |color, _| {
                        assert_eq!(alias, 1);
                        *color = 1;
                        Ok(malformed.then(Vec::new))
                    }
                )
                .is_err());
                assert_eq!(out.len(), 12 + 60 + SIZE);
            }
        }
    }

    #[test]
    fn independent_documents_and_reopen_from_empty() {
        let input = packets(&[
            [4, 4, 1, 0],
            [1, 4, 1, 0],
            [4, 1, 65, 0],
            [4, 3, 0, 0],
            [1, 2, 0, 0],
            [1, 3, 0, 0],
            [4, 4, 2, 0],
            [4, 3, 0, 0],
        ]);
        let mut out = Vec::new();
        let mut calls = Vec::new();
        launcher(
            input.as_slice(),
            &mut out,
            |id, alias| Ok(("A".into(), Size::checked(1, 1)?, (id, alias))),
            |client, event| {
                calls.push((*client, event));
                Ok(vec![0; 4])
            },
            |_, _| unreachable!(),
        )
        .unwrap();
        assert_eq!(
            calls,
            [
                ((4, 1), None),
                ((1, 1), None),
                ((4, 1), Some(Input::Key(65))),
                ((1, 1), Some(Input::Click(0, 0))),
                ((4, 2), None)
            ]
        );
        assert_eq!(&out[..12], READY);
        assert_eq!(&out[12..25], b"WZA1\x04\0\x01\0\x01\0\x04\x01A");
        assert_eq!(&out[25..76], &[0; 51]);
        assert_eq!(&out[140..152], b"WZA1\x04\0\x01\0\x01\0\x04\x02");
        assert_eq!(&out[160..172], b"WZA1\x04\0\0\0\0\0\x04\x03");
        assert_eq!(&out[204..268], &out[12..76]);
        assert_eq!(&out[268..], &out[160..172]);
    }

    #[test]
    fn a_failed_client_discards_queued_input_without_losing_other_apps() {
        let input = packets(&[
            [1, 4, 1, 0],
            [2, 4, 1, 0],
            [1, 2, 17, 8],
            [1, 1, 65, 0],
            [1, 5, 800, 360],
            [2, 1, 66, 0],
            [1, 3, 0, 0],
            [1, 4, 1, 0],
            [1, 1, 67, 0],
        ]);
        let mut out = Vec::new();
        let mut calls = Vec::new();
        let mut generation = 0;
        launcher(
            &input[..],
            &mut out,
            |_, _| {
                generation += 1;
                Ok(("Document".into(), FIXED, generation))
            },
            |client, event| {
                calls.push((*client, event));
                if event == Some(Input::Click(17, 8)) {
                    return Err(io::Error::other("sensitive test detail"));
                }
                let mut pixels = vec![0; SIZE];
                if let Some(Input::Key(ch)) = event {
                    pixels[0] = ch as u8;
                }
                Ok(pixels)
            },
            |_, _| unreachable!(),
        )
        .unwrap();
        assert_eq!(
            calls,
            [
                (1, None),
                (2, None),
                (1, Some(Input::Click(17, 8))),
                (2, Some(Input::Key(66))),
                (3, None),
                (3, Some(Input::Key(67))),
            ]
        );
        let mut expected = Vec::new();
        header(&mut expected, 1, 4, 2, FIXED).unwrap();
        let status = unavailable(FIXED).unwrap();
        assert!(status.chunks_exact(4).any(|p| p[..3] != status[..3]));
        delta(&mut expected, &vec![0; SIZE], &status, FIXED).unwrap();
        expected.extend(b"WZA1\x01\0\x40\x01\xb0\0\x04\x02");
        expected.extend([0; 8]);
        expected.extend(b"WZA1\x01\0\x40\x01\xb0\0\x04\x06");
        expected.extend(b"WZA1\x02\0\x40\x01\xb0\0\x04\x02");
        expected.extend(packets(&[[0, 0, 1, 1]]));
        expected.extend([66, 0, 0, 0]);
        expected.extend(b"WZA1\x01\0\0\0\0\0\x04\x03");
        let rest = &out[12 + 2 * (60 + SIZE)..];
        assert!(rest.starts_with(&expected));
        let reopened = &rest[expected.len()..];
        assert_eq!(&reopened[..12], &out[12..24]);
        assert_eq!(&reopened[60 + SIZE + 20..], &[67, 0, 0, 0]);
    }

    #[test]
    fn client_failure_does_not_mask_invalid_events_or_transport_failures() {
        let input = packets(&[[1, 4, 1, 0], [1, 1, 65, 0], [1, 2, W, 0]]);
        let run = |out: &mut dyn Write| {
            launcher(
                &input[..],
                out,
                |_, _| Ok(("Test".into(), FIXED, ())),
                |_, event| {
                    if event.is_none() {
                        Ok(vec![0; SIZE])
                    } else {
                        Err(bad())
                    }
                },
                |_, _| unreachable!(),
            )
        };
        assert_eq!(
            run(&mut Vec::new()).unwrap_err().kind(),
            io::ErrorKind::Other
        );
        let mut short = vec![0; 12 + 60 + SIZE + 21];
        assert_eq!(
            run(&mut short.as_mut_slice()).unwrap_err().kind(),
            io::ErrorKind::WriteZero
        );
    }

    #[test]
    fn failed_launch_and_first_capture_leave_other_slot_alive() {
        let input = packets(&[
            [1, 4, 1, 0],
            [2, 4, 2, 0],
            [2, 4, 2, 0],
            [2, 4, 2, 0],
            [1, 1, 65, 0],
            [2, 4, 2, 0],
        ]);
        let mut out = Vec::new();
        let mut attempt = 0;
        launcher(
            input.as_slice(),
            &mut out,
            |_, _| {
                attempt += 1;
                if attempt == 2 {
                    return Err(bad());
                }
                Ok(("A".into(), Size::checked(1, 1)?, attempt))
            },
            |client, event| match (*client, event) {
                (1, None) | (5, None) => Ok(vec![0; 4]),
                (1, Some(Input::Key(65))) => Ok(vec![1; 4]),
                (3, None) => Err(bad()),
                (4, None) => Ok(vec![]),
                _ => panic!("unexpected capture"),
            },
            |_, _| unreachable!(),
        )
        .unwrap();
        assert_eq!(&out[76..112], b"WZA1\x02\0\0\0\0\0\x04\x04".repeat(3));
        assert_eq!(&out[112..124], b"WZA1\x01\0\x01\0\x01\0\x04\x02");
        assert_eq!(&out[136..148], b"WZA1\x02\0\x01\0\x01\0\x04\x01");
        assert_eq!(out.len(), 200);
    }

    #[test]
    fn empty_eof_truncation_and_invalid_transitions() {
        let run = |input: &[u8]| {
            let mut out = Vec::new();
            launcher(
                input,
                &mut out,
                |_, _| Ok(("A".into(), Size::checked(1, 1)?, ())),
                |_, event| {
                    assert_eq!(event, None);
                    Ok(vec![0; 4])
                },
                |_, _| unreachable!(),
            )?;
            Ok::<_, io::Error>(out)
        };
        assert_eq!(run(&[]).unwrap(), READY);
        assert_eq!(
            run(&[1; 7]).unwrap_err().kind(),
            io::ErrorKind::UnexpectedEof
        );
        for event in [
            [0, 4, 1, 0],
            [5, 4, 1, 0],
            [2, 4, 0, 0],
            #[cfg(not(oswiz_lab_about))]
            [2, 4, 3, 0],
            [2, 4, 4, 0],
            [2, 4, 3, 1],
            [2, 4, 1, 1],
            [1, 4, 2, 0],
            [2, 1, 65, 0],
            [2, 3, 0, 0],
            [1, 2, 1, 0],
            [1, 3, 1, 0],
            [2, 5, W, H],
            [1, 5, W - 1, H],
            [1, 5, W, H - 1],
            [1, 5, 1153, H],
            [1, 5, W, 641],
        ] {
            assert!(run(&packets(&[[1, 4, 1, 0], event])).is_err());
        }
    }
}
