//! A single prepared offline preview. Both ends of the app link are inside Linux.
use super::{Kind, Machine, invalid, packet, stage};
use std::io::{self, Read, Write};
use std::os::unix::fs::{PermissionsExt, chown};
use std::os::unix::net::{UnixListener, UnixStream};
use std::sync::mpsc::{self, Sender};
use std::time::{Duration, Instant};
use std::{fs, thread};

const RESUME: &[u8] = b"{\"mode\":\"resume\"}\n";
const PROVIDER: &str = "/run/guestwiz-provider.sock";

fn request(panel: &mut (impl Read + Write)) -> io::Result<()> {
    panel.write_all(b"OWS1\x9f")?;
    let mut line = [0; RESUME.len()];
    panel.read_exact(&mut line)?;
    if line != RESUME {
        return invalid("expected an offline app resume request");
    }
    Ok(())
}

enum Notice {
    Linked,
    Waiting(Instant),
    Replied,
    Opened,
    Failed,
}

// Each transport request has one reply. A quiet desktop with no outstanding
// request is healthy, regardless of how long the user leaves it idle.
#[derive(Default)]
struct ResponseWatch {
    pending: Option<Instant>,
    warned: bool,
}

impl ResponseWatch {
    fn update(&mut self, now: Instant) -> Option<bool> {
        let stalled = self
            .pending
            .is_some_and(|start| now.saturating_duration_since(start) >= Duration::from_secs(20));
        if self.warned == stalled {
            return None;
        }
        self.warned = stalled;
        Some(stalled)
    }
}

fn app_wait(panel: &mut impl Write, waiting: bool) -> io::Result<()> {
    let message = if waiting {
        "Windows has not replied for 20 seconds. Wait for a response or shut down Windows."
    } else {
        "Windows is responding again."
    };
    packet(
        panel,
        b'S',
        serde_json::json!({
            "step": 4, "message": message, "app_wait": waiting,
        })
        .to_string()
        .as_bytes(),
    )
}

fn words(bytes: &[u8]) -> [u16; 4] {
    std::array::from_fn(|i| u16::from_le_bytes([bytes[2 * i], bytes[2 * i + 1]]))
}

fn send_body(
    windows: &mut impl Read,
    linux: &mut impl Write,
    header: &[u8],
    w: u16,
    h: u16,
) -> io::Result<()> {
    let mut pixels = vec![0; 4 * w as usize * h as usize];
    windows.read_exact(&mut pixels)?;
    linux.write_all(header)?;
    linux.write_all(&pixels)
}

#[derive(Clone, Copy, Default)]
struct Window {
    width: u16,
    height: u16,
    resize: bool,
    readonly: bool,
}

fn exchange(mut windows: UnixStream, mut linux: UnixStream, tx: &Sender<Notice>) -> io::Result<()> {
    let mut header = [0; 12];
    windows.read_exact(&mut header)?;
    let (resize, about) = match &header {
        b"WZL1\0\0\x03\0\0\0\0\0" => (false, false),
        b"WZL2\0\0\x03\0\x01\0\0\0" => (true, false),
        b"WZL3\0\0\x07\0\x01\0\0\0" => (true, true),
        _ => return invalid("unexpected Windows launcher"),
    };
    linux.write_all(&header)?;
    println!("OW_LINUX_APP_LINKED");
    let _ = tx.send(Notice::Linked);
    let mut slots = [Window::default(); 4];
    loop {
        let mut event = [0; 8];
        linux.read_exact(&mut event)?;
        let [id, op, a, b] = words(&event);
        if !(1..=4).contains(&id) {
            return invalid("invalid app slot");
        }
        let slot = &mut slots[id as usize - 1];
        let valid = if slot.width == 0 {
            op == 4 && (a == 1 || a == 2 || (a == 3 && about)) && b == 0
        } else {
            match op {
                1 => !slot.readonly && matches!(a, 8 | 13 | 32..=126) && b == 0,
                2 => !slot.readonly && a < slot.width && b < slot.height,
                3 => a == 0 && b == 0,
                5 => slot.resize && (320..=1152).contains(&a) && (176..=640).contains(&b),
                _ => false,
            }
        };
        if !valid {
            return invalid("unexpected Windows app request");
        }
        let _ = tx.send(Notice::Waiting(Instant::now()));
        windows.write_all(&event)?;
        windows.read_exact(&mut header)?;
        let [reply, w, h, flags] = words(&header[4..]);
        if &header[..4] != b"WZA1" || reply != id {
            return invalid("unexpected Windows app response");
        }
        match (op, flags) {
            (4, 0x104)
                if (1..=960).contains(&w)
                    && (1..=640).contains(&h)
                    && (!resize || a != 1 || (w, h) == (320, 176)) =>
            {
                let mut label = [0; 48];
                windows.read_exact(&mut label)?;
                let n = label.iter().position(|c| *c == 0).unwrap_or(label.len());
                if n == 0
                    || !label[..n].iter().all(|c| (32..=126).contains(c))
                    || label[n..].iter().any(|c| *c != 0)
                {
                    return invalid("bad app title");
                }
                linux.write_all(&header)?;
                send_body(&mut windows, &mut linux, &label, w, h)?;
                *slot = Window {
                    width: w,
                    height: h,
                    resize: resize && a == 1,
                    readonly: a == 3,
                };
                let _ = tx.send(Notice::Opened);
            }
            (4, 0x404) if (w, h) == (0, 0) => linux.write_all(&header)?,
            (3, 0x304) if (w, h) == (0, 0) => {
                *slot = Window::default();
                linux.write_all(&header)?;
            }
            (5, 0x504) if (w, h) == (a, b) => {
                send_body(&mut windows, &mut linux, &header, w, h)?;
                (slot.width, slot.height) = (w, h);
            }
            (5, 0x604) if (w, h) == (slot.width, slot.height) => linux.write_all(&header)?,
            (1 | 2, 0x204) if (w, h) == (slot.width, slot.height) => {
                let mut rect = [0; 8];
                windows.read_exact(&mut rect)?;
                let [x, y, r, s] = words(&rect);
                if rect != [0; 8]
                    && (r == 0
                        || s == 0
                        || u32::from(x) + u32::from(r) > w.into()
                        || u32::from(y) + u32::from(s) > h.into())
                {
                    return invalid("invalid Windows update");
                }
                linux.write_all(&header)?;
                send_body(&mut windows, &mut linux, &rect, r, s)?;
            }
            _ => return invalid("unexpected window frame"),
        }
        let _ = tx.send(Notice::Replied);
    }
}

pub fn run(panel: &mut UnixStream, surfaces: UnixListener, fresh: bool) -> io::Result<()> {
    request(panel)?;
    stage(panel, 1, "ShellWiz started inside OsWiz")?;
    // The local renderer is started just before SetupWiz.
    surfaces.set_nonblocking(true)?;
    let until = Instant::now() + Duration::from_secs(10);
    let linux = loop {
        match surfaces.accept() {
            Ok((peer, _)) => break peer,
            Err(e) if e.kind() == io::ErrorKind::WouldBlock && Instant::now() < until => {
                thread::sleep(Duration::from_millis(50))
            }
            Err(e) => return Err(e),
        }
    };
    drop(surfaces);
    fs::remove_file("/run/wiz/surfaces.sock")?;
    let mut display = super::deploy::Display::default();
    // Keep the new disk alive until the apps VM has fully stopped.
    let _scratch = if fresh {
        match super::deploy::install(panel, &mut display) {
            Ok(disk) => Some(disk),
            Err(e) if e.kind() == io::ErrorKind::Interrupted => return Ok(()),
            Err(e) => return Err(e),
        }
    } else {
        stage(
            panel,
            2,
            "Using a temporary copy of the offline Windows disk",
        )?;
        None
    };
    let listener = UnixListener::bind(PROVIDER)?;
    fs::set_permissions(PROVIDER, fs::Permissions::from_mode(0o600))?;
    let uid = Kind::Apps.uid();
    chown(PROVIDER, Some(uid), Some(uid))?;
    let mut vm = Machine::start(if fresh { Kind::FreshApps } else { Kind::Apps })?;
    listener.set_nonblocking(true)?;
    let (windows, _) = listener.accept()?;
    drop(listener);
    fs::remove_file(PROVIDER)?;
    stage(
        panel,
        3,
        if vm.accelerated() {
            "Booting Windows with KVM hardware acceleration inside Linux"
        } else {
            "Booting Windows with software CPU emulation inside Linux"
        },
    )?;
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        if let Err(e) = exchange(windows, linux, &tx) {
            println!("OW_LINUX_APP_LINK_ENDED {e}");
            let _ = tx.send(Notice::Failed);
        }
    });
    panel.set_read_timeout(Some(Duration::from_millis(150)))?;
    let mut first = true;
    let mut stopping = false;
    let mut linked = false;
    let mut watch = display.watch;
    let mut video = display.video;
    let mut capture = Instant::now();
    let mut last = Instant::now();
    let mut health_at = last + Duration::from_secs(3);
    let link_deadline = last + Duration::from_secs(30 * 60);
    let mut watch_reply = ResponseWatch::default();
    while vm.app_running(linked || stopping)? {
        for notice in rx.try_iter() {
            match notice {
                Notice::Waiting(start) => watch_reply.pending = Some(start),
                Notice::Replied => watch_reply.pending = None,
                Notice::Linked => {
                    linked = true;
                    stage(panel, 4, "Windows is ready in ShellWiz")?;
                }
                Notice::Opened if first => {
                    packet(panel, b'W', &[])?;
                    first = false;
                }
                Notice::Failed if !stopping => return invalid("Windows app stream stopped"),
                _ => {}
            }
        }
        if linked
            && !stopping
            && let Some(waiting) = watch_reply.update(Instant::now())
        {
            println!("OW_LINUX_APP_WAIT {waiting}");
            app_wait(panel, waiting)?;
        }
        if !linked && !stopping && Instant::now() >= link_deadline {
            println!("OW_LINUX_APP_LINK_TIMEOUT");
            stage(
                panel,
                3,
                "Windows did not connect to ShellWiz within 30 minutes",
            )?;
            return Err(io::ErrorKind::TimedOut.into());
        }
        if fresh && !linked && !stopping && Instant::now() >= health_at {
            vm.check_execution()?;
            health_at = Instant::now() + Duration::from_secs(3);
        }
        if !linked && !stopping && last.elapsed() > Duration::from_secs(30) {
            if let Some((read, written)) = vm.progress()? {
                println!("OW_LINUX_APP_IO read={read} written={written}");
                let message = format!(
                    "Windows disk since startup   {} MiB read   {} MiB written to RAM",
                    read >> 20,
                    written >> 20
                );
                stage(panel, 3, &message)?;
            }
            last = Instant::now();
        }
        if watch && !linked && !stopping && Instant::now() >= capture {
            video.send(&mut vm, panel, b'P')?;
            capture = Instant::now() + Duration::from_secs(2);
        }
        let mut cmd = [0; 1];
        match panel.read(&mut cmd) {
            Ok(0) => break,
            Ok(_) if cmd[0] == b'X' => break,
            Ok(_) if cmd[0] == b'V' => {
                watch = true;
                vm.reset_capture();
                capture = Instant::now();
            }
            Ok(_) if cmd[0] == b'v' => watch = false,
            Ok(_) if cmd[0] == b'F' => video.ack()?,
            Ok(_) if cmd[0] == b'H' => {
                if !stopping {
                    vm.shutdown()?;
                    stopping = true;
                    println!("OW_LINUX_APP_SHUTDOWN");
                    stage(panel, 4, "Shutting down the temporary Windows session")?;
                }
            }
            Ok(_) => return invalid("unexpected app panel command"),
            Err(e)
                if matches!(
                    e.kind(),
                    io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut
                ) => {}
            Err(e) => return Err(e),
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn a_stalled_request_warns_once_and_can_recover() {
        let now = Instant::now();
        let mut watch = ResponseWatch::default();
        assert_eq!(watch.update(now + Duration::from_secs(1000)), None);
        watch.pending = Some(now);
        assert_eq!(watch.update(now + Duration::from_secs(19)), None);
        assert_eq!(watch.update(now + Duration::from_secs(20)), Some(true));
        assert_eq!(watch.update(now + Duration::from_secs(40)), None);
        watch.pending = None;
        assert_eq!(watch.update(now + Duration::from_secs(41)), Some(false));
        assert_eq!(watch.update(now + Duration::from_secs(42)), None);
        for waiting in [true, false] {
            let mut data = Vec::new();
            app_wait(&mut data, waiting).unwrap();
            assert_eq!(data[0], b'S');
            let event: serde_json::Value = serde_json::from_slice(&data[5..]).unwrap();
            assert_eq!(event["step"], 4);
            assert_eq!(event["app_wait"], waiting);
        }
    }
    const GREETING: &[u8; 12] = b"WZL3\0\0\x07\0\x01\0\0\0";

    #[test]
    fn only_a_resume_request_opens_the_prepared_session() {
        for line in [
            RESUME,
            b"{\"mode\":\"install\"}\n",
            b"{\"mode\":\"preview\"}\n",
            b"",
        ] {
            let (mut client, mut server) = UnixStream::pair().unwrap();
            client.write_all(line).unwrap();
            client.shutdown(std::net::Shutdown::Write).unwrap();
            assert_eq!(request(&mut server).is_ok(), line == RESUME);
            let mut hello = [0; 5];
            client.read_exact(&mut hello).unwrap();
            assert_eq!(&hello, b"OWS1\x9f");
        }
    }

    // Both endpoints are private in-memory socket pairs. No VM or UI.
    fn relay(test: impl FnOnce(&mut UnixStream, &mut UnixStream)) {
        let (mut win, provider) = UnixStream::pair().unwrap();
        let (mut desktop, viewer) = UnixStream::pair().unwrap();
        for s in [&win, &desktop, &provider, &viewer] {
            s.set_read_timeout(Some(Duration::from_secs(3))).unwrap();
            s.set_write_timeout(Some(Duration::from_secs(3))).unwrap();
        }
        let (tx, rx) = mpsc::channel();
        let worker = thread::spawn(move || exchange(provider, viewer, &tx));
        win.write_all(GREETING).unwrap();
        let mut hello = [0; 12];
        desktop.read_exact(&mut hello).unwrap();
        assert_eq!(&hello, GREETING);
        assert!(matches!(rx.recv().unwrap(), Notice::Linked));
        test(&mut win, &mut desktop);
        assert_eq!(
            worker.join().unwrap().unwrap_err().kind(),
            io::ErrorKind::InvalidData
        );
    }

    fn roundtrip(win: &mut UnixStream, desktop: &mut UnixStream, event: [u8; 8], reply: &[u8]) {
        desktop.write_all(&event).unwrap();
        let mut seen = [0; 8];
        win.read_exact(&mut seen).unwrap();
        assert_eq!(event, seen);
        win.write_all(reply).unwrap();
        let mut got = vec![0; reply.len()];
        desktop.read_exact(&mut got).unwrap();
        assert_eq!(reply, got);
    }

    #[test]
    fn editor_patch_resize_close_and_slot_reuse() {
        relay(|win, linux| {
            let mut frame = b"WZA1\x01\0\x40\x01\xb0\0\x04\x01Notepad".to_vec();
            frame.resize(12 + 48 + 320 * 176 * 4, 0);
            roundtrip(win, linux, [1, 0, 4, 0, 1, 0, 0, 0], &frame);
            roundtrip(
                win,
                linux,
                [1, 0, 1, 0, 65, 0, 0, 0],
                b"WZA1\x01\0\x40\x01\xb0\0\x04\x02\0\0\0\0\x01\0\x01\0ABCD",
            );
            let mut resize = b"WZA1\x01\0\x41\x01\xb0\0\x04\x05".to_vec();
            resize.resize(12 + 321 * 176 * 4, 255);
            roundtrip(win, linux, [1, 0, 5, 0, 65, 1, 176, 0], &resize);
            roundtrip(
                win,
                linux,
                [1, 0, 3, 0, 0, 0, 0, 0],
                b"WZA1\x01\0\0\0\0\0\x04\x03",
            );
            let mut about = b"WZA1\x01\0\x01\0\x01\0\x04\x01About".to_vec();
            about.resize(12 + 48 + 4, 0);
            roundtrip(win, linux, [1, 0, 4, 0, 3, 0, 0, 0], &about);
            linux.write_all(&[1, 0, 1, 0, 65, 0, 0, 0]).unwrap();
        })
    }
    #[test]
    fn rejects_bad_launch_or_unbounded_reply() {
        for event in [
            [0, 0, 4, 0, 1, 0, 0, 0],
            [1, 0, 4, 0, 7, 0, 0, 0],
            [2, 0, 1, 0, 65, 0, 0, 0],
        ] {
            relay(|_, linux| linux.write_all(&event).unwrap());
        }
        relay(|win, linux| {
            linux.write_all(&[1, 0, 4, 0, 1, 0, 0, 0]).unwrap();
            let mut event = [0; 8];
            win.read_exact(&mut event).unwrap();
            win.write_all(b"WZA1\x01\0\xff\xff\xff\xff\x04\x01")
                .unwrap();
        });
    }
}
