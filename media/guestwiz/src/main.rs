//! Single-use SetupWiz service inside the Linux initramfs.
mod apps;
mod capture;
mod controls;
mod deploy;
mod frame;
mod machine;
mod milestones;
mod optical;
mod pressure;

use controls::{Action, Mode, Target};
use machine::{Kind, Machine};
use serde_json::json;
use std::fs;
use std::io::{self, Read, Write};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::{UnixDatagram, UnixListener, UnixStream};
use std::time::{Duration, Instant};

fn invalid<T>(message: &'static str) -> io::Result<T> {
    Err(io::Error::new(io::ErrorKind::InvalidData, message))
}

fn packet(stream: &mut impl Write, tag: u8, body: &[u8]) -> io::Result<()> {
    if body.len() > 8 << 20 {
        return invalid("frame too large");
    }
    stream.write_all(&[tag])?;
    stream.write_all(&(body.len() as u32).to_le_bytes())?;
    stream.write_all(body)
}

fn stage(stream: &mut impl Write, step: i32, message: &str) -> io::Result<()> {
    packet(
        stream,
        b'S',
        json!({"step":step,"message":message})
            .to_string()
            .as_bytes(),
    )
}

const PREVIEW: &[u8] = b"{\"mode\":\"preview\"}\n";
fn authorize(stream: &mut (impl Read + Write), mode: Mode) -> io::Result<()> {
    stream.write_all(match mode {
        Mode::View => b"OWS1\x82",
        Mode::Windows => b"OWS1\x92",
        Mode::Both => b"OWS1\xb2",
    })?;
    let mut request = [0; PREVIEW.len()];
    stream.read_exact(&mut request)?;
    if request != PREVIEW {
        return invalid("expected a diskless preview request");
    }
    Ok(())
}

#[derive(Default)]
struct Channel {
    pending: Option<Instant>,
    seen: bool,
}
impl Channel {
    fn send(&mut self, vm: &mut Machine, panel: &mut UnixStream, tag: u8) -> io::Result<()> {
        let frame = self.frame(vm)?;
        self.deliver(panel, tag, frame)
    }

    fn frame(&self, vm: &mut Machine) -> io::Result<Option<Vec<u8>>> {
        if let Some(sent) = self.pending {
            if sent.elapsed() > Duration::from_secs(15) {
                return invalid("display did not acknowledge a frame");
            }
            return Ok(None);
        }
        vm.capture()
    }

    fn deliver(
        &mut self,
        panel: &mut impl Write,
        tag: u8,
        frame: Option<Vec<u8>>,
    ) -> io::Result<()> {
        if let Some(png) = frame {
            packet(panel, tag, &png)?;
            self.pending = Some(Instant::now());
        }
        Ok(())
    }
    fn ack(&mut self) -> io::Result<()> {
        if self.pending.take().is_none() {
            return invalid("unexpected display acknowledgement");
        }
        self.seen = true;
        Ok(())
    }
}

// A failure on one private QMP connection must not close the other display.
// The panel transport is shared, so errors writing to it still end the pair.
fn preview_tick(
    panel: &mut impl Write,
    guest: &mut Option<Machine>,
    view: &mut Channel,
    kind: Kind,
    boot_key: bool,
) -> io::Result<()> {
    let Some(vm) = guest.as_mut() else {
        return Ok(());
    };
    let frame = vm.preview_running().and_then(|()| {
        if boot_key {
            vm.boot_key()?;
        }
        view.frame(vm)
    });
    match frame {
        Ok(frame) => view.deliver(
            panel,
            if kind == Kind::Windows { b'P' } else { b'A' },
            frame,
        ),
        Err(error) => {
            println!("OW_LINUX_PREVIEW_LOST {kind:?} {:?}", error.kind());
            drop(guest.take());
            stopped(panel, kind)
        }
    }
}

fn stopped(panel: &mut impl Write, kind: Kind) -> io::Result<()> {
    let (name, message) = match kind {
        Kind::Windows => (
            "windows",
            "The Windows preview stopped. The Intel EFI preview is separate.",
        ),
        Kind::Sierra => (
            "sierra",
            "The Sierra preview stopped. The Windows preview is separate.",
        ),
        // The wire identifier predates support for arbitrary EFI media.
        Kind::IntelEfi => (
            "sierra",
            "The Intel EFI preview stopped. The Windows preview is separate.",
        ),
        _ => return invalid("unexpected optical guest"),
    };
    packet(
        panel,
        b'S',
        json!({"step":-1,"stopped":name,"message":message})
            .to_string()
            .as_bytes(),
    )
}

fn marker_message(label: &str) -> &'static str {
    match label {
        "efi_exit_event" => {
            "Sierra loader reported ExitBootServices. Check the Intel EFI screen for later boot messages."
        }
        "loader_cache_error" => "Sierra loader reported a kernel cache error.",
        "darwin_16" => "Sierra reported the Darwin 16 kernel banner.",
        "vm_pages" => "Sierra initialized virtual memory.",
        "root_wait" => "Sierra is waiting for its startup volume. It can retry.",
        "disk_selected" => "Sierra selected a startup disk. Waiting for the filesystem to mount.",
        "root_device_error" => "Sierra could not prepare the startup disk.",
        "root_mount_error" => "Sierra reported a failed mount attempt. It can retry.",
        "base_system_mount" => "Sierra reported mounting OS X Base System.",
        "launchd" => "Sierra reported launchd activity.",
        "uhci" => "Sierra reported USB controller initialization.",
        "hid" => "Sierra reported an input driver attaching.",
        "display_client" => "Sierra reported a framebuffer connection attempt.",
        "display_shared" => "Sierra reported a shared display client. Check the Intel EFI screen.",
        "console_update" => "Sierra reported an update to its console session.",
        "init_exit" => "Sierra reported that its first user process exited.",
        "busy_first" => "Sierra reported a device wait timeout. Checking for later progress.",
        "busy_extended_ok" => "Sierra reported that an extended device wait succeeded.",
        "busy_second" => "Sierra reported a second device wait timeout.",
        "dsmos_wait" => "Sierra reported waiting for DSMOS.",
        "dsmos_arrival" => "Sierra reported DSMOS arrival.",
        _ => "Sierra reported boot activity.",
    }
}

fn preview(panel: &mut UnixStream, boot_disc: bool, mode: Mode) -> io::Result<()> {
    stage(panel, 1, "OsWiz Linux is checking the read-only drives")?;
    let views = if boot_disc {
        panel.set_nonblocking(true)?;
        let result = optical::Views::open(optical::Profile::Installers, false, |percent| {
            match panel.read(&mut [0]) {
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => {}
                Err(e) => return Err(e),
                _ => return Err(io::Error::from(io::ErrorKind::Interrupted)),
            }
            if percent % 5 == 0 {
                stage(
                    panel,
                    1,
                    &format!("Verifying both installers on the OsWiz DVD  {percent}%"),
                )?;
            }
            Ok(())
        });
        panel.set_nonblocking(false)?;
        match result {
            Err(e) if e.kind() == io::ErrorKind::Interrupted => return Ok(()),
            other => Some(other?),
        }
    } else {
        machine::check_discs(&[Kind::Windows, Kind::Sierra])?;
        None
    };
    let intel = if views.as_ref().is_some_and(|v| v.generic_efi) {
        println!("OW_LINUX_GENERIC_EFI installers");
        stage(panel, 2, "Starting the Intel EFI disc inside OsWiz")?;
        Kind::IntelEfi
    } else {
        stage(panel, 2, "Starting Sierra recovery inside OsWiz")?;
        Kind::Sierra
    };
    let sierra_start = Instant::now();
    let mut mac = Some(Machine::start_paired(
        intel,
        views.as_ref(),
        mode == Mode::Both,
    )?);
    let mut observer = (boot_disc && intel == Kind::Sierra).then(milestones::Observer::default);
    let mut monitor = observer
        .as_ref()
        .map(|_| pressure::Monitor::start(sierra_start));
    stage(panel, 3, "Starting Tiny11 inside OsWiz")?;
    let mut windows = Some(Machine::start_with_media(Kind::Windows, views.as_ref())?);
    let accelerated = windows.as_ref().is_some_and(Machine::accelerated);
    let start = Instant::now();
    let mut capture_at = start;
    let mut intel_at = start;
    let mut observe_at = start;
    let mut pending_labels = Vec::new();
    let mut input = controls::Router::default();
    let mut manual = false;
    let mut key_at = start + Duration::from_secs(1);
    let mut ready = false;
    let (mut win_view, mut mac_view) = (Channel::default(), Channel::default());
    panel.set_read_timeout(Some(Duration::from_millis(100)))?;
    loop {
        let mut data = [0; 128];
        match panel.read(&mut data) {
            Ok(0) => return Ok(()),
            Ok(n) => {
                for &byte in &data[..n] {
                    let action = input.push(byte, mode, |target| match target {
                        Target::Windows => windows.as_ref().map(|_| win_view.seen),
                        Target::Intel => mac.as_ref().map(|_| mac_view.seen),
                    })?;
                    match action {
                        None => {}
                        Some(Action::Stop) => return Ok(()),
                        Some(Action::Ack(Target::Windows)) => win_view.ack()?,
                        Some(Action::Ack(Target::Intel)) => mac_view.ack()?,
                        Some(Action::Open(Target::Windows)) => {
                            manual = true;
                            capture_at = Instant::now();
                        }
                        Some(Action::Open(Target::Intel)) => intel_at = Instant::now(),
                        Some(Action::Input(target, event)) => {
                            let (guest, kind) = match target {
                                Target::Windows => (&mut windows, Kind::Windows),
                                Target::Intel => (&mut mac, intel),
                            };
                            if let Some(vm) = guest.as_mut() {
                                if let Err(error) = vm.preview_input(target, event) {
                                    println!("OW_LINUX_PREVIEW_LOST {kind:?} {:?}", error.kind());
                                    drop(guest.take());
                                    input.close(target);
                                    stopped(panel, kind)?;
                                } else if target == Target::Intel {
                                    input.accepted(event);
                                }
                            }
                        }
                    }
                }
            }
            Err(e)
                if matches!(
                    e.kind(),
                    io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut
                ) => {}
            Err(e) => return Err(e),
        }
        if !ready && win_view.seen && mac_view.seen && windows.is_some() && mac.is_some() {
            stage(
                panel,
                4,
                if accelerated && intel == Kind::IntelEfi {
                    "Both displays connected. Windows uses KVM. Intel EFI uses software emulation."
                } else if accelerated && intel == Kind::Sierra {
                    "Both displays connected. Windows uses KVM. Sierra uses software emulation."
                } else {
                    "Both displays connected. Linux manages both guests in this read-only test."
                },
            )?;
            println!("OW_LINUX_DUAL_VIDEO");
            ready = true;
        }
        let now = Instant::now();
        if now >= capture_at {
            let key = !manual && now >= key_at && start.elapsed() <= Duration::from_secs(20);
            if key {
                key_at = now + Duration::from_secs(1);
            }
            preview_tick(panel, &mut windows, &mut win_view, Kind::Windows, key)?;
            if windows.is_none() {
                input.close(Target::Windows);
            }
            capture_at = now
                + Duration::from_millis(if input.focused(Target::Windows) {
                    150
                } else {
                    1000
                });
        }
        if now >= intel_at {
            preview_tick(panel, &mut mac, &mut mac_view, intel, false)?;
            if mac.is_none() {
                input.close(Target::Intel);
            }
            intel_at = now
                + Duration::from_millis(if input.focused(Target::Intel) {
                    150
                } else {
                    1000
                });
        }
        // Bound each drain so that input and both displays still get a turn.
        if now >= observe_at
            && let (Some(vm), Some(trace)) = (mac.as_mut(), observer.as_mut())
        {
            for _ in 0..4 {
                let Ok((labels, full)) = vm.observe_sierra(trace) else {
                    println!("OW_LINUX_SIERRA_OBSERVATION_UNAVAILABLE");
                    observer = None;
                    break;
                };
                observe_at = now + Duration::from_millis(if full { 100 } else { 1000 });
                for label in labels {
                    println!("OW_LINUX_SIERRA_MARKER {label}");
                    println!(
                        "OW_LINUX_SIERRA_TIME {label} age_ms={}",
                        sierra_start.elapsed().as_millis()
                    );
                    pending_labels.push(label);
                }
                if let Some(stats) = monitor.as_mut()
                    && stats.poll(vm, full).is_err()
                {
                    println!("OW_LINUX_SIERRA_METRICS_UNAVAILABLE");
                    monitor = None;
                }
                if !full {
                    break;
                }
            }
        }
        if ready && windows.is_some() && mac.is_some() {
            for label in pending_labels.drain(..) {
                stage(panel, 4, marker_message(label))?;
            }
        }
        if windows.is_none() && mac.is_none() {
            stage(
                panel,
                -1,
                "Both previews stopped. Return to ShellWiz to end this test.",
            )?;
            return Ok(());
        }
    }
}

// Only the two prepared-guest managers share this socket. Let Windows finish
// its initial disk and CPU burst before reading the DVD and starting TCG.
const SIERRA_START: &str = "/run/guestwiz-sierra.start";

fn release_sierra(event: u8) {
    // The console is optional and may already have reached its deadline.
    if std::path::Path::new(SIERRA_START).exists() {
        let _ = UnixDatagram::unbound().and_then(|socket| {
            socket.set_nonblocking(true)?;
            socket.send_to(&[event], SIERRA_START)
        });
    }
}

fn wait_for_windows(socket: &UnixDatagram, timeout: Duration) -> io::Result<&'static str> {
    socket.set_read_timeout(Some(timeout))?;
    let mut event = [0; 2];
    match socket.recv(&mut event) {
        Ok(1) if event[0] == b'R' => Ok("linked"),
        Ok(1) if event[0] == b'E' => Ok("ended"),
        Ok(_) => invalid("invalid guest start signal"),
        Err(e)
            if matches!(
                e.kind(),
                io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut
            ) =>
        {
            Ok("deadline")
        }
        Err(e) => Err(e),
    }
}

fn recovery_console(dvd: bool) -> io::Result<()> {
    let second = if dvd {
        machine::check_discs(&[Kind::Apps])?;
        Some(machine::second_dvd()?)
    } else {
        machine::check_discs(&[Kind::Apps, Kind::SierraConsole])?;
        None
    };
    let gate = if std::path::Path::new("/run/guestwiz-kvm.ready").is_file() {
        let socket = UnixDatagram::bind(SIERRA_START)?;
        fs::set_permissions(SIERRA_START, fs::Permissions::from_mode(0o600))?;
        Some(socket)
    } else {
        None
    };
    let path = "/run/wiz/macos.sock";
    let listener = UnixListener::bind(path)?;
    if let Some(second) = second {
        println!("OW_LINUX_SIERRA_DVD sr{}", u8::from(second));
    }
    println!("OW_LINUX_SIERRA_READY");
    let (mut viewer, _) = listener.accept()?;
    drop(listener);
    fs::remove_file(path)?;
    viewer.set_write_timeout(Some(Duration::from_secs(8)))?;
    if let Some(socket) = gate {
        println!("OW_LINUX_SIERRA_WAIT");
        let reason = wait_for_windows(&socket, Duration::from_secs(180));
        fs::remove_file(SIERRA_START)?;
        println!("OW_LINUX_SIERRA_START {}", reason?);
    }
    let media = if let Some(second) = second {
        // Verify after accepting the viewer so Windows and ShellWiz do not
        // wait on a complete recovery DVD read before they can start.
        Some(optical::Views::open(
            optical::Profile::Recovery,
            second,
            |percent| {
                if percent % 25 == 0 {
                    println!("OW_LINUX_SIERRA_CHECK {percent}");
                }
                Ok(())
            },
        )?)
    } else {
        None
    };
    let kind = if media.as_ref().is_some_and(|v| v.generic_efi) {
        println!("OW_LINUX_GENERIC_EFI console");
        Kind::IntelConsole
    } else {
        Kind::SierraConsole
    };
    let mut vm = Machine::start_with_media(kind, media.as_ref())?;
    let mut output = frame::Console::default();
    while vm.alive()? {
        if let Some(frame) = vm.capture_raw()? {
            output.write(&mut viewer, frame)?;
        }
        std::thread::sleep(Duration::from_millis(750));
    }
    Ok(())
}

fn main() -> io::Result<()> {
    if !fs::read_to_string("/proc/cmdline")?
        .split_whitespace()
        .any(|a| a == "oswiz.mode=handoff")
        || !std::path::Path::new("/etc/kw-desktop").is_file()
    {
        return invalid("requires the OsWiz handoff desktop");
    }
    let profile = std::env::args().nth(1);
    let fresh = profile.as_deref() == Some("fresh-apps");
    let boot_disc = match profile.as_deref() {
        Some("sierra-console") => return recovery_console(false),
        Some("sierra-dvd") => return recovery_console(true),
        Some("boot-disc") => true,
        Some("fresh-apps") | None => false,
        _ => return invalid("unexpected GuestWiz profile"),
    };
    let socket = "/run/wiz/windows.sock";
    let apps = fresh
        || (!boot_disc
            && fs::read_to_string("/sys/block/vda/serial")?.trim_end() == "ow-win-preview");
    let surfaces = if apps {
        if fresh {
            deploy::check()?;
            println!("OW_LINUX_FRESH_READY");
        } else {
            machine::check_discs(&[Kind::Apps])?;
        }
        Some(UnixListener::bind("/run/wiz/surfaces.sock")?)
    } else {
        None
    };
    let listener = UnixListener::bind(socket)?;
    if boot_disc {
        println!("OW_LINUX_DVD_READY");
    }
    println!("OW_LINUX_MANAGER_READY");
    let (mut panel, _) = listener.accept()?;
    drop(listener);
    fs::remove_file(socket)?;
    panel.set_write_timeout(Some(Duration::from_secs(5)))?;
    panel.set_read_timeout(Some(Duration::from_secs(30)))?;
    let result = if let Some(surfaces) = surfaces {
        apps::run(&mut panel, surfaces, fresh)
    } else {
        let mode = Mode::select(
            boot_disc,
            std::path::Path::new("/etc/kw-preview-controls").is_file(),
            std::path::Path::new("/etc/kw-intel-controls").is_file(),
        );
        authorize(&mut panel, mode)?;
        println!("OW_LINUX_PREVIEW_REQUEST");
        preview(&mut panel, boot_disc, mode)
    };
    if apps && !fresh {
        release_sierra(b'E');
    }
    if let Err(e) = &result {
        println!("OW_LINUX_SESSION_ERROR {:?}", e.kind());
        let _ = stage(
            &mut panel,
            -1,
            if let Some(message) = machine::execution_message(e) {
                message
            } else if fresh {
                "The temporary Windows install stopped. Close the VM to discard it."
            } else if apps {
                "The Windows preview stopped unexpectedly. Your prepared disk is unchanged. Reopen OsWiz to try again."
            } else {
                "OsWiz stopped the preview. Check the Linux guest log."
            },
        );
    }
    let _ = packet(&mut panel, b'E', &[]);
    println!("OW_LINUX_PREVIEW_ENDED");
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn recovery_waits_for_link_or_exit_with_a_finite_deadline() {
        let (sender, gate) = UnixDatagram::pair().unwrap();
        let wait = || wait_for_windows(&gate, Duration::from_millis(20));
        sender.send(b"R").unwrap();
        assert_eq!(wait().unwrap(), "linked");
        sender.send(b"E").unwrap();
        assert_eq!(wait().unwrap(), "ended");
        for invalid in [&b"RX"[..], b"?", b""] {
            sender.send(invalid).unwrap();
            assert_eq!(wait().unwrap_err().kind(), io::ErrorKind::InvalidData);
        }
        assert_eq!(wait().unwrap(), "deadline");
    }

    #[test]
    fn only_a_preview_can_start() {
        for (mode, expected) in [
            (Mode::View, b"OWS1\x82"),
            (Mode::Windows, b"OWS1\x92"),
            (Mode::Both, b"OWS1\xb2"),
        ] {
            for data in [
                PREVIEW,
                b"{\"mode\":\"resume\"}\n",
                b"{\"mode\":\"install\"}\n",
                b"\n",
            ] {
                let (mut client, mut server) = UnixStream::pair().unwrap();
                client.write_all(data).unwrap();
                client.shutdown(std::net::Shutdown::Write).unwrap();
                assert_eq!(authorize(&mut server, mode).is_ok(), data == PREVIEW);
                let mut hello = [0; 5];
                client.read_exact(&mut hello).unwrap();
                assert_eq!(&hello, expected);
            }
        }
    }
    #[test]
    fn guest_exit_is_a_bounded_stage_notice_not_a_session_end() {
        for (kind, name) in [
            (Kind::Windows, "windows"),
            (Kind::Sierra, "sierra"),
            (Kind::IntelEfi, "sierra"),
        ] {
            let mut buf = Vec::new();
            stopped(&mut buf, kind).unwrap();
            assert_eq!(buf[0], b'S');
            assert_eq!(
                u32::from_le_bytes(buf[1..5].try_into().unwrap()) as usize,
                buf.len() - 5
            );
            assert!(buf.len() <= 517);
            let notice: serde_json::Value = serde_json::from_slice(&buf[5..]).unwrap();
            assert_eq!(notice["step"], -1);
            assert_eq!(notice["stopped"], name);
        }
        assert!(stopped(&mut Vec::new(), Kind::Apps).is_err());
    }
    #[test]
    fn independent_acknowledgements() {
        let mut channel = Channel::default();
        assert!(channel.ack().is_err());
        channel.pending = Some(Instant::now());
        channel.ack().unwrap();
        assert!(channel.seen);
        assert!(channel.ack().is_err());
    }
    #[test]
    fn panel_wire_format() {
        let mut v = vec![];
        packet(&mut v, b'A', b"test").unwrap();
        assert_eq!(&v, b"A\x04\0\0\0test");
        assert!(packet(&mut v, b'P', &vec![0; (8 << 20) + 1]).is_err());
    }
}
