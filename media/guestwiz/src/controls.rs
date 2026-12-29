//! Fixed-size Windows preview controls. The caller owns focus and VM state.
use super::invalid;
use serde_json::{Value, json};
use std::io;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(super) enum Event {
    Stop,
    WindowsAck,
    IntelAck,
    Engage,
    Release,
    Motion(u16, u16),
    Button(u8, u16, u16),
    Key(u8, u8),
}

#[derive(Default)]
pub(super) struct Decoder {
    packet: [u8; 5],
    used: usize,
}

impl Decoder {
    pub(super) fn push(&mut self, byte: u8) -> io::Result<Option<Event>> {
        if self.used == 0 {
            match byte {
                b'X' => return Ok(Some(Event::Stop)),
                b'F' => return Ok(Some(Event::WindowsAck)),
                b'a' => return Ok(Some(Event::IntelAck)),
                b'C' => return Ok(Some(Event::Engage)),
                b'Z' => return Ok(Some(Event::Release)),
                b'K' | b'M' | b'L' | b'R' | b'U' | b'D' => {}
                _ => return invalid("unknown preview control"),
            }
        }
        // A payload byte can equal any control tag, including X.
        self.packet[self.used] = byte;
        self.used += 1;
        let [tag, a, b, c, d] = self.packet;
        if tag == b'K' && self.used == 3 {
            self.used = 0;
            key_name(a, b)?;
            return Ok(Some(Event::Key(a, b)));
        }
        if self.used < 5 {
            return Ok(None);
        }
        self.used = 0;
        let x = u16::from_le_bytes([a, b]);
        let y = u16::from_le_bytes([c, d]);
        coordinates(x, y)?;
        Ok(Some(if tag == b'M' {
            Event::Motion(x, y)
        } else {
            Event::Button(tag, x, y)
        }))
    }
}

fn coordinates(x: u16, y: u16) -> io::Result<()> {
    if x > 32767 || y > 32767 {
        return invalid("pointer outside preview");
    }
    Ok(())
}

fn key_name(usage: u8, mods: u8) -> io::Result<&'static str> {
    if mods > 7 || (usage == 76 && mods & 6 == 6) {
        return invalid("invalid preview key combination");
    }
    // Only physical keys produced by SetupWiz. F12 belongs to the viewer.
    let (first, names): (u8, &[&str]) = match usage {
        4..=29 => (
            4,
            &[
                "a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l", "m", "n", "o", "p",
                "q", "r", "s", "t", "u", "v", "w", "x", "y", "z",
            ],
        ),
        30..=39 => (30, &["1", "2", "3", "4", "5", "6", "7", "8", "9", "0"]),
        40..=49 => (
            40,
            &[
                "ret",
                "esc",
                "backspace",
                "tab",
                "spc",
                "minus",
                "equal",
                "bracket_left",
                "bracket_right",
                "backslash",
            ],
        ),
        51..=56 => (
            51,
            &[
                "semicolon",
                "apostrophe",
                "grave_accent",
                "comma",
                "dot",
                "slash",
            ],
        ),
        58..=68 => (
            58,
            &[
                "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", "f11",
            ],
        ),
        73..=82 => (
            73,
            &[
                "insert", "home", "pgup", "delete", "end", "pgdn", "right", "left", "down", "up",
            ],
        ),
        _ => return invalid("unknown preview key"),
    };
    Ok(names[usize::from(usage - first)])
}

pub(super) fn qmp(event: Event) -> io::Result<(Value, Option<Value>)> {
    let mut events = Vec::new();
    let mut release_button = None;
    match event {
        Event::Motion(x, y) | Event::Button(_, x, y) => {
            coordinates(x, y)?;
            for (axis, value) in [("x", x), ("y", y)] {
                events.push(json!({"type":"abs","data":{"axis":axis,"value":value}}));
            }
            if let Event::Button(tag, _, _) = event {
                let button = match tag {
                    b'L' => "left",
                    b'R' => "right",
                    b'U' => "wheel-up",
                    b'D' => "wheel-down",
                    _ => return invalid("unknown preview button"),
                };
                // QEMU syncs the tablet once per input-send-event command.
                // A down/up pair in one command can report only the up state.
                events.push(json!({"type":"btn","data":{"button":button,"down":true}}));
                release_button = Some(json!({"execute":"input-send-event","arguments":{"events":[
                    {"type":"btn","data":{"button":button,"down":false}}
                ]}}));
            }
        }
        Event::Key(usage, mods) => {
            let key = key_name(usage, mods)?;
            let keys = [(1, "shift"), (2, "ctrl"), (4, "alt")]
                .into_iter()
                .filter_map(|(bit, name)| (mods & bit != 0).then_some(name))
                .chain([key]);
            let press = keys.clone().map(|code| (code, true));
            let release = keys.rev().map(|code| (code, false));
            for (code, down) in press.chain(release) {
                events.push(
                    json!({"type":"key","data":{"down":down,"key":{"type":"qcode","data":code}}}),
                );
            }
        }
        _ => return invalid("preview control is not guest input"),
    }
    Ok((
        json!({"execute":"input-send-event","arguments":{"events":events}}),
        release_button,
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fragmented_and_coalesced_packets_preserve_payload_tags() {
        let mut decoder = Decoder::default();
        let mut seen = Vec::new();
        for chunk in [b"FaCMX".as_slice(), b"FCZK", &[43], &[0, b'Z', b'X']] {
            for &byte in chunk {
                if let Some(event) = decoder.push(byte).unwrap() {
                    seen.push(event);
                }
            }
        }
        assert_eq!(
            seen,
            [
                Event::WindowsAck,
                Event::IntelAck,
                Event::Engage,
                Event::Motion(0x4658, 0x5a43),
                Event::Key(43, 0),
                Event::Release,
                Event::Stop,
            ]
        );
    }

    #[test]
    fn invalid_packets_never_become_commands() {
        for packet in [
            b"H".as_slice(),
            b"text",
            &[b'K', 50, 0],
            &[b'K', 57, 0],
            &[b'K', 69, 0],
            &[b'K', 76, 6],
            &[b'K', 76, 7],
            &[b'K', 43, 8],
            &[b'K', 255, 0],
            &[b'M', 0, 128, 0, 0],
            &[b'L', 0, 0, 0, 128],
        ] {
            let mut decoder = Decoder::default();
            assert!(packet.iter().any(|&byte| decoder.push(byte).is_err()));
        }
        for event in [
            Event::Engage,
            Event::Release,
            Event::Stop,
            Event::WindowsAck,
            Event::IntelAck,
            Event::Button(b'H', 0, 0),
            Event::Motion(32768, 0),
            Event::Key(76, 6),
            Event::Key(69, 0),
        ] {
            assert!(qmp(event).is_err());
        }
    }

    #[test]
    fn motion_and_clicks_use_absolute_coordinates() {
        let (motion, up) = qmp(Event::Motion(0, 32767)).unwrap();
        assert!(up.is_none());
        assert_eq!(motion["execute"], "input-send-event");
        assert_eq!(
            motion["arguments"]["events"],
            json!([
                {"type":"abs","data":{"axis":"x","value":0}},
                {"type":"abs","data":{"axis":"y","value":32767}}
            ])
        );
        for (tag, name) in [
            (b'L', "left"),
            (b'R', "right"),
            (b'U', "wheel-up"),
            (b'D', "wheel-down"),
        ] {
            let mut decoder = Decoder::default();
            for byte in [tag, 0, 0, 255] {
                assert_eq!(decoder.push(byte).unwrap(), None);
            }
            let event = decoder.push(127).unwrap().unwrap();
            assert_eq!(event, Event::Button(tag, 0, 32767));
            let (input, up) = qmp(event).unwrap();
            let events = &input["arguments"]["events"];
            assert_eq!(events.as_array().unwrap().len(), 3);
            assert_eq!(events[0], motion["arguments"]["events"][0]);
            assert_eq!(events[1], motion["arguments"]["events"][1]);
            assert_eq!(
                events[2],
                json!({"type":"btn","data":{"button":name,"down":true}})
            );
            assert_eq!(
                up.unwrap(),
                json!({"execute":"input-send-event","arguments":{"events":[
                    {"type":"btn","data":{"button":name,"down":false}}
                ]}})
            );
        }
    }

    #[test]
    fn keys_release_in_reverse_order() {
        let (input, up) = qmp(Event::Key(68, 7)).unwrap();
        assert!(up.is_none());
        let events = input["arguments"]["events"].as_array().unwrap();
        let names = ["shift", "ctrl", "alt", "f11", "f11", "alt", "ctrl", "shift"];
        assert_eq!(events.len(), names.len());
        for (i, code) in names.into_iter().enumerate() {
            assert_eq!(
                events[i],
                json!({"type":"key","data":{"down":i < 4,"key":{"type":"qcode","data":code}}})
            );
        }
    }
}
