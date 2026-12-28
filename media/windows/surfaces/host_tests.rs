//! Run with rustc --edition 2021 --test host.rs -o host-tests.exe
use super::*;

fn exercise(events: &[[u16; 4]]) -> Vec<(u16, Vec<u8>)> {
    let input: Vec<u8> = events
        .iter()
        .flatten()
        .flat_map(|x| x.to_le_bytes())
        .collect();
    let mut output = Vec::new();
    notepad::selected::synthetic_controls(&input, &mut output).unwrap();
    let mut frames = Vec::new();
    let mut bytes = output.as_slice();
    while !bytes.is_empty() {
        assert_eq!(&bytes[..4], b"WZF1");
        let [id, width, height, reserved] =
            [4, 6, 8, 10].map(|i| u16::from_le_bytes([bytes[i], bytes[i + 1]]));
        assert_eq!(reserved, 0);
        assert!(id == 1 || id == 2);
        let len = match (width, height) {
            (320, 176) => 320 * 176 * 4,
            (0, 0) => 0,
            _ => panic!("unexpected geometry"),
        };
        frames.push((id, bytes[12..12 + len].to_vec()));
        bytes = &bytes[12 + len..];
    }
    frames
}

#[test]
fn edit_roundtrip_and_selection() {
    let frames = exercise(&[
        [1, 1, 65, 0],
        [1, 1, 65, 0],
        [1, 1, 8, 0],
        [2, 2, 70, 42],
        [1, 1, 13, 0],
        [1, 1, 33, 0],
        [1, 1, 8, 0],
        [1, 1, 8, 0],
    ]);
    assert_eq!(
        frames.iter().map(|f| f.0).collect::<Vec<_>>(),
        [1, 2, 1, 1, 1, 2, 1, 1, 1, 1]
    );
    for (a, b) in [(0, 2), (2, 3), (1, 5), (6, 7)] {
        assert!(frames[a].1 != frames[b].1);
    }
    assert!(frames[2] == frames[4] && frames[4] == frames[9]);
    assert!(frames[6] == frames[8]);
}

#[test]
fn reject_invalid_events_and_close_independently() {
    for first in [1, 2] {
        let survivor = 3 - first;
        let click_or_key = if survivor == 1 {
            [1, 1, 88, 0]
        } else {
            [2, 2, 30, 66]
        };
        let frames = exercise(&[
            [0, 3, 0, 0],
            [3, 3, 0, 0],
            [1, 1, 7, 0],
            [1, 1, 42, 1],
            [2, 2, 320, 0],
            [2, 2, 0, 176],
            [2, 1, 65, 0],
            [1, 3, 1, 0],
            [first, 3, 0, 0],
            [first, 3, 0, 0],
            click_or_key,
            [survivor, 3, 0, 0],
        ]);
        assert_eq!(frames.len(), 5);
        assert!(frames[2] == (first, vec![]));
        assert_eq!(frames[3].0, survivor);
        assert!(frames[3].1 != frames[survivor as usize - 1].1);
        assert!(frames[4] == (survivor, vec![]));
    }
}

#[test]
fn guest_device_writes_stay_bounded_and_handle_short_writes() {
    struct Device(Vec<u8>);
    impl Write for Device {
        fn write(&mut self, data: &[u8]) -> io::Result<usize> {
            assert!(data.len() <= 4096);
            let take = data.len().min(731);
            self.0.extend_from_slice(&data[..take]);
            Ok(take)
        }
        fn flush(&mut self) -> io::Result<()> {
            panic!("device flush unsupported");
        }
    }
    let mut device = Device(Vec::new());
    let mut writer = PortWriter(&mut device);
    let data: Vec<_> = (0..SIZE).map(|i| i as u8).collect();
    writer.write_all(&data).unwrap();
    writer.flush().unwrap();
    assert_eq!(device.0, data);
}
