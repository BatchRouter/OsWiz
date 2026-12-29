use eframe::egui;
use serde_json::Value;
use std::io::{self, BufRead, Read, Write};
use std::os::unix::net::UnixStream;
use std::sync::mpsc::{self, Receiver};
use std::thread;

pub enum Event {
    AppsReady,
    AppWait(bool, String),
    Frame(egui::ColorImage),
    AppleFrame(egui::ColorImage),
    Apple(Mac),
    CheckTab,
    Stage(i64, String, Option<(u8, u8)>),
    PreviewStopped(Disc),
    End(bool),
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Disc {
    Windows,
    Sierra,
}

pub struct Runner {
    pub rx: Receiver<Event>,
    pub input: Option<UnixStream>,
}

fn read_event(stream: &mut impl Read) -> Option<Event> {
    let mut buffer = [0; 5];
    stream.read_exact(&mut buffer).ok()?;
    let len = u32::from_le_bytes(buffer[1..].try_into().ok()?) as usize;
    if len > 8 << 20 {
        return None;
    }
    let mut payload = vec![0; len];
    stream.read_exact(&mut payload).ok()?;
    match buffer[0] {
        b'S' if len <= 512 => {
            let value: Value = serde_json::from_slice(&payload).ok()?;
            let n = value.get("step")?.as_i64()?;
            if !(-1..=4).contains(&n) {
                return None;
            }
            if let Some(waiting) = value.get("app_wait") {
                if n != 4 || value.get("install").is_some() || value.get("stopped").is_some() {
                    return None;
                }
                return Some(Event::AppWait(
                    waiting.as_bool()?,
                    value["message"].as_str()?.to_owned(),
                ));
            }
            if let Some(stopped) = value.get("stopped") {
                if n != -1 || value.get("install").is_some() {
                    return None;
                }
                return Some(Event::PreviewStopped(match stopped.as_str()? {
                    "windows" => Disc::Windows,
                    "sierra" => Disc::Sierra,
                    _ => return None,
                }));
            }
            let install = match value.get("install") {
                None => None,
                Some(Value::Array(pair)) if n == 3 && pair.len() == 2 => {
                    let (current, total) = (pair[0].as_u64()?, pair[1].as_u64()?);
                    if current == 0 || current > total || total > 64 {
                        return None;
                    }
                    Some((current as u8, total as u8))
                }
                _ => return None,
            };
            Some(Event::Stage(
                n,
                value["message"].as_str()?.to_owned(),
                install,
            ))
        }
        b'E' if len == 0 => Some(Event::End(true)),
        b'W' if len == 0 => Some(Event::AppsReady),
        b'T' if len == 0 => Some(Event::CheckTab),
        b'M' if len <= 512 => parse_mac(std::str::from_utf8(&payload).ok()?).map(Event::Apple),
        b'P' | b'A' => {
            let apple = buffer[0] == b'A';
            let mut reader =
                image::ImageReader::with_format(io::Cursor::new(payload), image::ImageFormat::Png);
            let mut limits = image::Limits::default();
            limits.max_image_width = Some(if apple { 960 } else { 4096 });
            limits.max_image_height = Some(if apple { 640 } else { 3072 });
            limits.max_alloc = Some(100 << 20);
            reader.limits(limits);
            let pixels = reader.decode().ok()?.into_rgba8();
            let size = [pixels.width() as usize, pixels.height() as usize];
            let image = egui::ColorImage::from_rgba_unmultiplied(size, &pixels);
            Some(if apple {
                Event::AppleFrame(image)
            } else {
                Event::Frame(image)
            })
        }
        _ => None,
    }
}

// The guest-side socket is provided by KernelWiz or the private WSL2 preview.
// A standalone CD still opens the installer and can continue into ShellWiz.
pub fn connect() -> Option<(UnixStream, u8)> {
    let mut pipe = UnixStream::connect("/run/wiz/windows.sock").ok()?;
    pipe.set_read_timeout(Some(std::time::Duration::from_secs(30)))
        .ok()?;
    let mut greeting = [0u8; 5];
    pipe.read_exact(&mut greeting).ok()?;
    // Extended profiles are exact values, never freely combinable capabilities.
    if &greeting[..4] != b"OWS1"
        || !matches!(greeting[4], 0..=127 | 130 | 146 | 156 | 157 | 159 | 178)
    {
        return None;
    }
    pipe.set_read_timeout(None).ok()?;
    Some((pipe, greeting[4]))
}

pub fn launch(ctx: egui::Context, config: &Value, mut input: UnixStream) -> io::Result<Runner> {
    let mut stream = input.try_clone()?;
    writeln!(input, "{config}")?;
    let (tx, rx) = mpsc::sync_channel(3);
    thread::spawn(move || {
        while let Some(event) = read_event(&mut stream) {
            let ack = match event {
                Event::Frame(_) => Some(b'F'),
                Event::AppleFrame(_) => Some(b'a'),
                _ => None,
            };
            let end = matches!(event, Event::End(_));
            if tx.send(event).is_err() {
                return;
            }
            if let Some(byte) = ack
                && stream.write_all(&[byte]).is_err()
            {
                break;
            }
            ctx.request_repaint();
            if end {
                return;
            }
        }
        let _ = tx.send(Event::End(false));
        ctx.request_repaint();
    });
    Ok(Runner {
        rx,
        input: Some(input),
    })
}

impl Drop for Runner {
    fn drop(&mut self) {
        if let Some(mut input) = self.input.take() {
            let _ = input.write_all(b"X");
        }
    }
}

#[derive(Clone, Debug, PartialEq)]
pub struct Mac {
    pub fraction: f32,
    pub status: &'static str,
    pub restoring: bool,
}

fn parse_mac(line: &str) -> Option<Mac> {
    let event: Value = serde_json::from_str(line.strip_prefix("OSWIZ_MAC_EVENT ")?).ok()?;
    let fraction = event.get("progress")?.as_f64()?;
    if !(0.0..=1.0).contains(&fraction) {
        return None;
    }
    let status = match event["stage"].as_str()? {
        "installing" => "Restoring macOS on the Mac",
        "installed" => "Restore complete",
        "setup" => "Finish Setup Assistant on the Mac",
        "running" => "Mac VM running",
        "failed" => "Restore failed on the Mac",
        "stopped" => "Mac VM stopped",
        "disconnected" => "Mac connection closed",
        _ => return None,
    };
    Some(Mac {
        restoring: event["stage"] == "installing",
        fraction: fraction as f32,
        status,
    })
}

// Opt-in local event log supplied by the Mac operator. Ignore partial records,
// arbitrary log text and remote messages. No shell command or guest data here.
pub fn mac_status() -> Option<Mac> {
    let file = std::fs::File::open(std::env::var_os("OSWIZ_MAC_EVENTS")?).ok()?;
    if !file.metadata().ok()?.is_file() {
        return None;
    }
    let mut content = io::BufReader::new(file);
    use std::io::Seek;
    if content.get_ref().metadata().ok()?.len() > 32768 {
        content.seek(io::SeekFrom::End(-32768)).ok()?;
        content.skip_until(b'\n').ok()?;
    }
    let mut buf = Vec::new();
    content.take(32768).read_to_end(&mut buf).ok()?;
    let lines = std::str::from_utf8(&buf).ok()?;
    lines[..lines.rfind('\n')?]
        .lines()
        .rev()
        .take(128)
        .find_map(parse_mac)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn app_delays_are_only_valid_on_the_running_session() {
        let decode = |body: &str| {
            let mut wire = vec![b'S'];
            wire.extend((body.len() as u32).to_le_bytes());
            wire.extend_from_slice(body.as_bytes());
            read_event(&mut wire.as_slice())
        };
        assert!(matches!(
            decode(r#"{"step":4,"app_wait":true,"message":"Delayed"}"#),
            Some(Event::AppWait(true, _))
        ));
        for data in [
            r#"{"step":4,"app_wait":1,"message":"Delayed"}"#,
            r#"{"step":3,"app_wait":true,"message":"Delayed"}"#,
            r#"{"step":4,"app_wait":false,"message":"Ready","install":[2,8]}"#,
            r#"{"step":4,"app_wait":true,"message":"Delayed","stopped":"windows"}"#,
        ] {
            assert!(decode(data).is_none());
        }
    }

    #[test]
    fn deployment_progress_is_bounded_and_optional() {
        let stage = |fields: &str| {
            let body = format!(r#"{{"step":3,"message":"Applying"{fields}}}"#);
            let mut buf = vec![b'S'];
            buf.extend((body.len() as u32).to_le_bytes());
            buf.extend(body.as_bytes());
            read_event(&mut buf.as_slice())
        };
        assert!(matches!(stage(""), Some(Event::Stage(3, _, None))));
        assert!(matches!(
            stage(r#","install":[4,10]"#),
            Some(Event::Stage(3, _, Some((4, 10))))
        ));
        for pair in ["[0,10]", "[4,3]", "[1,65]", "null", "[1,2,3]"] {
            assert!(stage(&format!(r#","install":{pair}"#)).is_none());
        }
    }
    #[test]
    fn mac_rejects_bad_data() {
        assert!(parse_mac("hello").is_none());
        assert!(parse_mac(r#"OSWIZ_MAC_EVENT {"stage":"running","progress":2}"#).is_none());
        assert!(parse_mac(r#"OSWIZ_MAC_EVENT {"stage":"unknown","progress":0.5}"#).is_none());
        let s = parse_mac(r#"OSWIZ_MAC_EVENT {"stage":"setup","progress":1,"message":"ignored"}"#)
            .unwrap();
        assert_eq!(s.fraction, 1.0);
        assert!(s.status.contains("Setup Assistant"));
    }
    #[test]
    fn preview_stop_is_scoped_to_one_disc() {
        let decode = |step: i64, name: &str| {
            let body =
                serde_json::json!({"step":step,"stopped":name,"message":"ignored"}).to_string();
            let mut wire = vec![b'S'];
            wire.extend((body.len() as u32).to_le_bytes());
            wire.extend_from_slice(body.as_bytes());
            read_event(&mut wire.as_slice())
        };
        assert!(matches!(
            decode(-1, "windows"),
            Some(Event::PreviewStopped(Disc::Windows))
        ));
        assert!(matches!(
            decode(-1, "sierra"),
            Some(Event::PreviewStopped(Disc::Sierra))
        ));
        assert!(decode(3, "sierra").is_none());
        assert!(decode(-1, "other").is_none());
    }

    #[test]
    fn event_bounds() {
        assert!(matches!(
            read_event(&mut &b"W\0\0\0\0"[..]),
            Some(Event::AppsReady)
        ));
        for s in [
            &b"W\x01\0\0\0X"[..],
            &b"P\xff\xff\xff\xff"[..],
            b"Z\x00\x00\x00\x00",
            b"S\x01\x00\x00\x00{",
        ] {
            assert!(read_event(&mut s.to_owned().as_slice()).is_none());
        }
    }
}
