//! Fixed Sierra observations only. Missing serial markers are inconclusive.
use std::io;

pub(super) const LIMIT: usize = 8192;

// Keep in sync with media/macos/recovery_trace.py.
const MARKERS: &[(&str, &[u8])] = &[
    ("efi_exit_event", b"OSWIZ_EFI EXIT_BOOT_SERVICES"),
    ("loader_cache_error", b"Error loading kernel cache"),
    ("darwin_16", b"Darwin Kernel Version 16."),
    ("root_wait", b"Still waiting for root device"),
    ("root_device_error", b"vfs_mountroot: can't setup bdevvp"),
    ("root_mount_error", b"cannot mount root, errno = "),
    ("base_system_mount", b"mounted OS X Base System"),
    ("launchd", b"com.apple.xpc.launchd"),
    ("uhci", b"UHCIPCI::attach"),
    ("hid", b"IOHIDEventDriver::attach"),
    ("display_client", b"IOFramebufferUserClient::attach"),
    ("display_shared", b"IOFramebufferSharedUserClient::attach"),
    ("console_update", b"IOConsoleUsers: time("),
    ("init_exit", b"pid 1 exited --"),
    ("busy_first", b"busy timeout[0], (240s)"),
    ("busy_extended_ok", b"busy extended ok[1], (240s,"),
    ("busy_second", b"busy timeout[1], (240s)"),
    ("dsmos_wait", b"Waiting for DSMOS..."),
    ("dsmos_arrival", b"DSMOS has arrived"),
];

// Two XNU messages have variable fields. Validate the entire record before
// reporting it. A page hash warning and the en0 fallback share the prefixes.
const OVERLAP: usize = 128;
const STRUCTURED: &[(&str, &[u8])] = &[
    ("vm_pages", b"vm_page_bootstrap: "),
    ("disk_selected", b"BSD root: disk"),
];

fn number(bytes: &[u8]) -> Option<&[u8]> {
    let digits = bytes.iter().take_while(|b| b.is_ascii_digit()).count();
    (1..=10).contains(&digits).then(|| &bytes[digits..])
}

fn valid_fields(label: &str, data: &[u8]) -> Option<()> {
    let mut rest = number(data)?;
    if label == "vm_pages" {
        rest = number(rest.strip_prefix(b" free pages and ")?)?.strip_prefix(b" wired pages")?;
    } else {
        for _ in 0..2 {
            if let Some(partition) = rest.strip_prefix(b"s") {
                rest = number(partition)?;
            }
        }
        rest = number(rest.strip_prefix(b", major ")?)?;
        rest = number(rest.strip_prefix(b", minor ")?)?;
    }
    matches!(rest.first(), Some(b'\r' | b'\n')).then_some(())
}

#[derive(Default)]
pub(super) struct Observer {
    tail: Vec<u8>,
    seen: [bool; MARKERS.len() + STRUCTURED.len()],
}

impl Observer {
    pub(super) fn feed(&mut self, data: &[u8]) -> Vec<&'static str> {
        let mut labels = Vec::new();
        for chunk in data.chunks(LIMIT) {
            let mut window = Vec::with_capacity(self.tail.len() + chunk.len());
            window.extend_from_slice(&self.tail);
            window.extend_from_slice(chunk);
            let mut hits = Vec::new();
            for (i, &(label, marker)) in MARKERS.iter().chain(STRUCTURED).enumerate() {
                if !self.seen[i]
                    && let Some((pos, _)) =
                        window.windows(marker.len()).enumerate().find(|(pos, w)| {
                            *w == marker
                                && (i < MARKERS.len()
                                    || valid_fields(label, &window[pos + marker.len()..]).is_some())
                        })
                {
                    self.seen[i] = true;
                    hits.push((pos, label));
                }
            }
            hits.sort_unstable();
            labels.extend(hits.into_iter().map(|(_, label)| label));
            self.tail.clear();
            self.tail
                .extend_from_slice(&window[window.len().saturating_sub(OVERLAP)..]);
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
        assert!(observer.tail.len() <= OVERLAP);
    }

    #[test]
    fn structured_boot_lines_survive_all_splits_and_ignore_similar_warnings() {
        let input = b"vm_page_bootstrap: WARNING -- strange page hash\nBSD root: en0\n\
            vm_page_bootstrap: 147810 free pages and 1024 wired pages\r\n\
            Still waiting for root device\nBSD root: disk12s1s3, major 1, minor 223\n\
            mounted OS X Base System";
        for cut in 0..=input.len() {
            let mut observer = Observer::default();
            let mut labels = observer.feed(&input[..cut]);
            labels.extend(observer.feed(&input[cut..]));
            assert_eq!(
                labels,
                [
                    "vm_pages",
                    "root_wait",
                    "disk_selected",
                    "base_system_mount"
                ]
            );
            assert!(observer.feed(input).is_empty());
        }
        assert!(
            Observer::default()
                .feed(
                    b"BSD root: disk4, major 1, minor ?\n\
            BSD root: disk0, major 4,\nminor 1\n\
            vm_page_bootstrap: 1 free pages and 2 wired pages"
                )
                .is_empty()
        );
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
