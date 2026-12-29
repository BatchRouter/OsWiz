//! Fixed Sierra observations only. Missing serial markers are inconclusive.
use std::io;

pub(super) const LIMIT: usize = 8192;

// Keep in sync with media/macos/recovery_trace.py.
const MARKERS: &[(&str, &[u8])] = &[
    ("efi_exit_event", b"OSWIZ_EFI EXIT_BOOT_SERVICES"),
    ("loader_cache_error", b"Error loading kernel cache"),
    ("darwin_16", b"Darwin Kernel Version 16."),
    ("base_system_mount", b"mounted OS X Base System"),
    ("launchd", b"com.apple.xpc.launchd"),
    ("uhci", b"UHCIPCI::attach"),
    ("hid", b"IOHIDEventDriver::attach"),
    ("display_client", b"IOFramebufferUserClient::attach"),
    ("dsmos_wait", b"Waiting for DSMOS..."),
    ("dsmos_arrival", b"DSMOS has arrived"),
];

#[derive(Default)]
pub(super) struct Observer {
    tail: Vec<u8>,
    seen: [bool; MARKERS.len()],
}

impl Observer {
    pub(super) fn feed(&mut self, data: &[u8]) -> Vec<&'static str> {
        let mut labels = Vec::new();
        let overlap = MARKERS.iter().map(|(_, m)| m.len()).max().unwrap() - 1;
        for chunk in data.chunks(LIMIT) {
            let mut window = Vec::with_capacity(self.tail.len() + chunk.len());
            window.extend_from_slice(&self.tail);
            window.extend_from_slice(chunk);
            let mut hits = Vec::new();
            for (i, &(label, marker)) in MARKERS.iter().enumerate() {
                if !self.seen[i]
                    && let Some(pos) = window.windows(marker.len()).position(|w| w == marker)
                {
                    self.seen[i] = true;
                    hits.push((pos, label));
                }
            }
            hits.sort_unstable();
            labels.extend(hits.into_iter().map(|(_, label)| label));
            self.tail.clear();
            self.tail
                .extend_from_slice(&window[window.len().saturating_sub(overlap)..]);
        }
        labels
    }
}

fn invalid() -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, "Invalid Sierra serial reply")
}

fn digit(byte: u8) -> io::Result<u8> {
    match byte {
        b'A'..=b'Z' => Ok(byte - b'A'),
        b'a'..=b'z' => Ok(byte - b'a' + 26),
        b'0'..=b'9' => Ok(byte - b'0' + 52),
        b'+' => Ok(62),
        b'/' => Ok(63),
        _ => Err(invalid()),
    }
}

/// QMP ringbuf-read uses padded standard base64. Never echo a rejected reply.
pub(super) fn decode(value: &str) -> io::Result<Vec<u8>> {
    if value.len() > LIMIT.div_ceil(3) * 4 || !value.len().is_multiple_of(4) {
        return Err(invalid());
    }
    let padding = if value.ends_with("==") {
        2
    } else {
        usize::from(value.ends_with('='))
    };
    let size = value.len() / 4 * 3 - padding;
    if size > LIMIT {
        return Err(invalid());
    }
    let mut result = Vec::with_capacity(size);
    let mut bits = 0u16;
    let mut count = 0;
    for &byte in &value.as_bytes()[..value.len() - padding] {
        bits = (bits << 6) | u16::from(digit(byte)?);
        count += 6;
        if count >= 8 {
            count -= 8;
            result.push((bits >> count) as u8);
            bits &= (1 << count) - 1;
        }
    }
    if bits != 0 {
        return Err(invalid());
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn every_marker_survives_every_split_once() {
        for &(name, marker) in MARKERS {
            for cut in 0..=marker.len() {
                let mut observer = Observer::default();
                let mut labels = observer.feed(&marker[..cut]);
                assert!(observer.feed(b"").is_empty());
                labels.extend(observer.feed(&marker[cut..]));
                assert_eq!(labels, [name]);
                assert!(observer.feed(marker).is_empty());
            }
        }
    }

    #[test]
    fn observations_follow_input_order_and_ignore_unfinished_text() {
        let input = b"\xff\0private DSMOS has arrived Waiting for DSMOS...\r\n\
                      DSMOS has arrived com.apple.xpc.launchd IOFramebufferUserClient::att";
        for width in [1, 7, input.len()] {
            let mut observer = Observer::default();
            let labels: Vec<_> = input.chunks(width).flat_map(|c| observer.feed(c)).collect();
            assert_eq!(labels, ["dsmos_arrival", "dsmos_wait", "launchd"]);
        }
    }

    #[test]
    fn large_feeds_keep_only_a_bounded_overlap() {
        let mut input = vec![0; LIMIT - 2];
        input.extend_from_slice(b"Darwin Kernel Version 16.7");
        input.resize(LIMIT * 3, 0xff);
        let mut observer = Observer::default();
        assert_eq!(observer.feed(&input), ["darwin_16"]);
        assert!(observer.tail.len() < MARKERS.iter().map(|(_, m)| m.len()).max().unwrap());
    }

    #[test]
    fn accepts_empty_binary_and_exact_limit() {
        assert!(decode("").unwrap().is_empty());
        assert_eq!(decode("Zg==").unwrap(), b"f");
        assert_eq!(decode("Zm8=").unwrap(), b"fo");
        assert_eq!(decode("Zm9vAP+/").unwrap(), b"foo\0\xff\xbf");
        let prefix = "AAAA".repeat(LIMIT / 3);
        assert_eq!(decode(&format!("{prefix}AAA=")).unwrap(), vec![0; LIMIT]);
        assert!(decode(&format!("{prefix}AAAA")).is_err());
        assert!(decode(&"AAAA".repeat(LIMIT)).is_err());
    }

    #[test]
    fn rejects_bad_alphabet_padding_and_unused_bits_without_echo() {
        for value in [
            "A",
            "AA",
            "AAA",
            "====",
            "A===",
            "A=AA",
            "AA=A",
            "AA==AAAA",
            "AAAA\nAAA",
            "AA-_",
            "éAA",
            "AB==",
            "AAB=",
            "private!",
        ] {
            let error = decode(value).unwrap_err();
            assert_eq!(error.kind(), io::ErrorKind::InvalidData);
            assert_eq!(error.to_string(), "Invalid Sierra serial reply");
        }
    }
}
