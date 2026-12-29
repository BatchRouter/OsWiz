//! Fixed guests. No file names, commands or machine options come from a peer.
use super::{
    capture::{Capture, MAX_FRAME},
    invalid,
    optical::Profile,
};
use serde_json::{Value, json};
use std::fs::{self, OpenOptions};
use std::io::{self, BufRead, BufReader, Read, Write};
use std::os::fd::OwnedFd;
use std::os::unix::fs::{DirBuilderExt, FileTypeExt, OpenOptionsExt, PermissionsExt, chown};
use std::os::unix::net::UnixStream;
use std::os::unix::process::CommandExt;
use std::path::Path;
use std::process::{Child, Command, ExitStatus, Stdio};
use std::thread;
use std::time::{Duration, Instant};

const ROOT: &str = "/opt/guestwiz";
const SETUP_BIOS: &str = "/opt/guestwiz/share/bios-256k.bin";
const PPM: &str = "frame.ppm";

#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Kind {
    Windows,
    Sierra,
    IntelEfi,
    IntelConsole,
    Apps,
    Deploy,
    FreshApps,
    SierraConsole,
}

impl Kind {
    fn home(self) -> &'static str {
        match self {
            Self::Deploy => "/run/guestwiz-deploy",
            Self::FreshApps => "/run/guestwiz-new-apps",
            Self::Windows | Self::Apps => "/run/guestwiz-win",
            Self::Sierra | Self::SierraConsole | Self::IntelEfi | Self::IntelConsole => {
                "/run/guestwiz-mac"
            }
        }
    }
    pub(super) fn uid(self) -> u32 {
        match self {
            Self::Windows | Self::Apps | Self::FreshApps => 1101,
            Self::Sierra | Self::SierraConsole | Self::IntelEfi | Self::IntelConsole => 1102,
            Self::Deploy => 1103,
        }
    }
    fn discs(self) -> &'static [(&'static str, &'static str)] {
        match self {
            Self::Windows => &[("vda", "ow-tiny11")],
            Self::Deploy => &[
                ("vda", "ow-new-ticket"),
                ("vdb", "ow-win-tools"),
                ("vdc", "ow-new-helper"),
                ("vdd", "ow-new-usb"),
            ],
            Self::FreshApps => &[("vdb", "ow-win-tools")],
            // Generic EFI never uses a host-provided drive or partition.
            Self::IntelEfi | Self::IntelConsole => &[],
            Self::Sierra => &[("vdb", "ow-sierra"), ("vdc", "ow-base")],
            Self::SierraConsole => &[("vdd", "ow-sierra"), ("vde", "ow-base")],
            Self::Apps => &[
                ("vda", "ow-win-preview"),
                ("vdb", "ow-win-tools"),
                ("vdc", "ow-win-vars"),
            ],
        }
    }

    fn use_kvm(self, ready: bool) -> bool {
        // Keep /dev/kvm with the Windows guest. Two simultaneous nested
        // KVM guests hit early instruction-fetch faults under WHPX.
        ready
            && !(self == Self::Deploy && cfg!(feature = "software-setup"))
            && matches!(
                self,
                Self::Apps | Self::Windows | Self::Deploy | Self::FreshApps
            )
    }

    fn devices(self, boot_disc: bool) -> &'static [(&'static str, &'static str)] {
        match (boot_disc, self) {
            (true, Self::Windows) => &[("loop0", "ow-tiny11")],
            (true, Self::IntelEfi | Self::IntelConsole) => &[("loop1", "ow-intel")],
            (true, Self::Deploy) => &[
                ("loop0", "ow-tiny11"),
                ("vdc", "ow-new-helper"),
                ("vdd", "ow-new-usb"),
            ],
            (true, Self::Sierra | Self::SierraConsole) => {
                &[("loop1", "ow-sierra"), ("loop2", "ow-base")]
            }
            _ => self.discs(),
        }
    }

    fn args(self, ready: bool, boot_disc: bool, paired_apps: bool) -> Vec<String> {
        let kvm = self.use_kvm(ready);
        let cpu = match self {
            Self::Sierra | Self::SierraConsole => "Penryn",
            Self::Windows | Self::Deploy | Self::IntelEfi | Self::IntelConsole => "max",
            Self::Apps | Self::FreshApps => "Nehalem",
        };
        let apps = matches!(self, Self::Apps | Self::FreshApps);
        let mut args = vec![
            "--inhibit-cache",
            "--library-path",
            "/opt/guestwiz/lib",
            "/opt/guestwiz/qemu",
            "-L",
            "/opt/guestwiz/share",
            "-no-user-config",
            "-nodefaults",
            "-no-reboot",
            "-nic",
            "none",
            "-display",
            "none",
            "-monitor",
            "none",
            "-qmp",
            "stdio",
            "-machine",
            "q35",
            "-accel",
            if kvm { "kvm" } else { "tcg,thread=multi" },
            "-cpu",
            if kvm { "host" } else { cpu },
            "-smp",
            if kvm
                && (self == Self::Deploy
                    || (boot_disc && self == Self::Windows)
                    || (paired_apps && self == Self::Apps))
            {
                "1"
            } else if kvm && self == Self::Windows {
                "4"
            } else {
                "2"
            },
            "-m",
            if self == Self::Deploy && kvm {
                // WinPE and the image it is writing both occupy Linux RAM.
                // Release the smaller setup VM before starting full Windows.
                "3072"
            } else if apps || self == Self::Deploy {
                "4096"
            } else {
                "2048"
            },
            "-device",
            "VGA",
            "-boot",
            if apps {
                "order=c,strict=on"
            } else if self == Self::Deploy {
                "strict=on"
            } else {
                "order=d,strict=on"
            },
            "-sandbox",
            "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny",
        ]
        .into_iter()
        .map(String::from)
        .collect::<Vec<_>>();
        if boot_disc && self == Self::Sierra {
            args.extend(
                [
                    "-chardev",
                    "ringbuf,id=sierra,size=1048576",
                    "-serial",
                    "chardev:sierra",
                ]
                .map(String::from),
            );
        } else {
            args.extend(["-serial", "none"].map(String::from));
        }
        if boot_disc && self == Self::Windows {
            args.extend(
                [
                    "-device",
                    "qemu-xhci,id=usb",
                    "-device",
                    "usb-tablet,bus=usb.0",
                ]
                .map(String::from),
            );
        }
        if self == Self::Deploy {
            // WinPE boots the DVD's BIOS entry. The helper explicitly
            // creates a GPT disk and installs UEFI boot files with BCDBoot.
            args.extend(
                [
                    "-bios",
                    SETUP_BIOS,
                    "-drive",
                    "if=none,id=dvd,format=raw,readonly=on,file=/dev/loop0",
                    "-device",
                    "ide-cd,bus=ide.2,drive=dvd,bootindex=1",
                    "-drive",
                    "if=none,id=tools,format=raw,readonly=on,file=/dev/vdc",
                    "-device",
                    "ide-cd,bus=ide.3,drive=tools",
                    "-device",
                    "virtio-serial-pci,id=wzfbus",
                    "-chardev",
                    "socket,id=progress,path=/run/guestwiz-deploy.sock",
                    "-device",
                    "virtserialport,bus=wzfbus.0,chardev=progress,name=org.oswiz.deploy.0",
                    "-device",
                    "qemu-xhci",
                    "-drive",
                    "if=none,id=settings,file=/dev/vdd,format=raw,snapshot=on",
                    "-device",
                    "usb-storage,drive=settings,removable=on",
                    "-drive",
                    super::deploy::DRIVE,
                    "-device",
                    "ide-hd,bus=ide.0,drive=test",
                ]
                .into_iter()
                .map(String::from),
            );
            return args;
        }
        args.extend(
            [
                "-drive",
                "if=pflash,unit=0,format=raw,readonly=on,file=/opt/guestwiz/code.fd",
                "-drive",
                "if=pflash,unit=1,format=raw,file=vars.fd",
            ]
            .into_iter()
            .map(String::from),
        );
        if apps {
            args.retain(|a| a != "-no-reboot");
            args.extend(
                [
                    "-drive",
                    if self == Self::FreshApps {
                        super::deploy::DRIVE
                    } else {
                        "if=none,id=test,format=raw,file=/dev/vda,snapshot=on"
                    },
                    "-device",
                    "ide-hd,bus=ide.0,drive=test",
                    "-device",
                    "qemu-xhci",
                    "-device",
                    "virtio-serial-pci,id=wzfbus",
                    "-chardev",
                    "socket,id=wzf,path=/run/guestwiz-provider.sock",
                    "-device",
                    "virtserialport,id=wizapps,bus=wzfbus.0,chardev=wzf,name=org.oswiz.windows.0",
                    "-device",
                    "usb-tablet",
                    "-drive",
                    "if=none,id=tools,format=raw,readonly=on,file=/dev/vdb",
                    "-device",
                    "ide-cd,bus=ide.2,drive=tools",
                ]
                .into_iter()
                .map(String::from),
            );
            return args;
        }
        if matches!(self, Self::Windows | Self::Sierra | Self::IntelEfi) {
            // Keep QMP alive until the supervisor can distinguish shutdown
            // from a lost control connection. No guest may reboot the preview.
            args.push("-no-shutdown".into());
        }
        if matches!(self, Self::Sierra | Self::SierraConsole) {
            // Sierra enumerated these emulated HID devices on ICH9 UHCI.
            // No host USB hardware or desktop input is forwarded.
            args.extend(
                [
                    "-device",
                    "ich9-usb-uhci1,id=uhci,addr=1d.0",
                    "-device",
                    "usb-kbd,bus=uhci.0,usb_version=1",
                    "-device",
                    "usb-tablet,bus=uhci.0,usb_version=1",
                ]
                .into_iter()
                .map(String::from),
            );
        }
        for (i, (dev, _)) in self.devices(boot_disc).iter().enumerate() {
            let raw = json!({"driver":"raw","node-name":dev,"read-only":true,
                "file":{"driver":"host_device","filename":format!("/dev/{dev}"),"read-only":true}});
            args.extend([
                "-blockdev".into(),
                raw.to_string(),
                "-device".into(),
                format!("ide-cd,bus=ide.{},drive={dev}", i + 2),
            ]);
        }
        args
    }
}

// The launcher may mark the read-only firmware device to request the
// companion console. No other device can select a DVD or change its path.
fn console_dvd(serial: &str) -> Option<bool> {
    match serial.trim_end() {
        "ow-vars-dvd0" => Some(false),
        "ow-vars-dvd1" => Some(true),
        _ => None,
    }
}

pub fn second_dvd() -> io::Result<bool> {
    console_dvd(&fs::read_to_string("/sys/block/vdc/serial")?)
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "missing Sierra DVD selection"))
}

fn approved(readonly: &str, serial: &str, expected: &str, sectors: &str) -> bool {
    readonly.trim_end() == "1"
        && ((serial.trim_end() == expected && expected != "ow-new-ticket")
            || (expected == "ow-new-ticket"
                && matches!(serial.trim_end(), "ow-new-dvd0" | "ow-new-dvd1"))
            || (expected == "ow-win-vars" && console_dvd(serial).is_some()))
        && sectors
            .trim_end()
            .parse::<u64>()
            .is_ok_and(|n| match expected {
                "ow-win-preview" => n == 1 << 27,
                "ow-new-ticket" => n == 8,
                "ow-new-usb" => n == 2880,
                "ow-new-helper" => n % 4 == 0 && (128..=131072).contains(&n),
                "ow-win-vars" => n == 1056,
                "ow-win-tools" => n % 4 == 0 && (128..=131072).contains(&n),
                _ => n % 4 == 0 && (128..=64 * 1024 * 1024).contains(&n),
            })
}

pub fn check_discs(kinds: &[Kind]) -> io::Result<()> {
    for kind in kinds {
        for (name, expected) in kind.discs() {
            let sys = Path::new("/sys/block").join(name);
            let dev = Path::new("/dev").join(name);
            if !fs::symlink_metadata(dev)?.file_type().is_block_device()
                || !approved(
                    &fs::read_to_string(sys.join("ro"))?,
                    &fs::read_to_string(sys.join("serial"))?,
                    expected,
                    &fs::read_to_string(sys.join("size"))?,
                )
            {
                return invalid("expected only the read-only OsWiz drives");
            }
        }
    }
    Ok(())
}

pub struct Machine {
    child: Child,
    qmp: BufReader<UnixStream>,
    kind: Kind,
    capture: Capture,
    kvm: bool,
}

// Only report the state of the guest end of the app channel. A connected
// QEMU socket by itself does not mean the Windows provider still owns it.
fn app_port_event(reply: &Value) -> Option<bool> {
    if reply["event"] == "VSERPORT_CHANGE" && reply["data"]["id"] == "wizapps" {
        return reply["data"]["open"].as_bool();
    }
    None
}

// QEMU may keep its process, monitor and last video frame alive after
// stopping every CPU. Only forward our fixed messages to the desktop.
#[derive(Debug)]
struct ExecutionStopped(&'static str);

impl std::fmt::Display for ExecutionStopped {
    fn fmt(&self, out: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        out.write_str(self.0)
    }
}

impl std::error::Error for ExecutionStopped {}

pub fn execution_message(error: &io::Error) -> Option<&'static str> {
    error
        .get_ref()?
        .downcast_ref::<ExecutionStopped>()
        .map(|e| e.0)
}

// A panic event can precede both the reply to a pending command and the
// final SHUTDOWN event. Never log the optional guest-supplied crash data.
fn terminal_panic(kind: Kind, event: &Value) -> Option<io::Error> {
    if event["event"] != "GUEST_PANICKED" {
        return None;
    }
    let action = match event["data"]["action"].as_str() {
        Some("pause") => "pause",
        Some("poweroff") => "poweroff",
        _ => return None,
    };
    println!("OW_LINUX_GUEST_PANIC {kind:?} {action}");
    let message = match kind {
        Kind::Windows | Kind::Deploy | Kind::Apps | Kind::FreshApps => {
            "Windows reported a crash and stopped."
        }
        Kind::Sierra | Kind::SierraConsole | Kind::IntelEfi | Kind::IntelConsole => {
            "The Intel guest reported a crash and stopped."
        }
    };
    Some(io::Error::other(ExecutionStopped(message)))
}

fn running(status: &Value, kvm: bool) -> io::Result<()> {
    let (code, message) = match status["status"].as_str() {
        Some("running") if status["running"] == true => return Ok(()),
        Some("internal-error") if kvm => (
            "internal-error",
            "The KVM virtual machine stopped after an internal error. Windows cannot continue.",
        ),
        Some("internal-error") => (
            "internal-error",
            "The Windows emulator stopped after an internal error.",
        ),
        Some("io-error") => (
            "io-error",
            "The Windows virtual machine stopped after a disk error.",
        ),
        Some("guest-panicked") => ("guest-panicked", "Windows reported a crash and stopped."),
        Some("paused") => ("paused", "The Windows virtual machine paused unexpectedly."),
        _ => return invalid("expected an active virtual machine"),
    };
    println!("OW_LINUX_EXECUTION_STOPPED {code} kvm={kvm}");
    Err(io::Error::other(ExecutionStopped(message)))
}

// The app provider can lose its stream at the same instant QEMU exits.
// Check the child's status even if the loop never reads the failure notice.
fn app_active(status: Option<ExitStatus>, allow_clean_exit: bool) -> io::Result<bool> {
    match status {
        None => Ok(true),
        Some(exit) if exit.success() && allow_clean_exit => Ok(false),
        Some(_) => invalid("Windows preview stopped unexpectedly"),
    }
}

// Match the exact node. Only the system disk counts toward installation progress.
fn drive_io(stats: &Value, name: &str) -> Option<(u64, u64)> {
    let disk = stats.as_array()?.iter().find(|d| d["device"] == name)?;
    let counts = &disk["stats"];
    Some((counts["rd_bytes"].as_u64()?, counts["wr_bytes"].as_u64()?))
}

fn preview_io(stats: &Value) -> Option<(u64, u64)> {
    drive_io(stats, "test")
}

// Only a verified optical projection may start a generic EFI guest.
fn projection_matches(kind: Kind, view: Option<(Profile, bool)>) -> bool {
    match view {
        None => !matches!(kind, Kind::Deploy | Kind::IntelEfi | Kind::IntelConsole),
        Some((Profile::Deploy, _)) => kind == Kind::Deploy,
        Some((Profile::Installers, generic)) => {
            kind == Kind::Windows
                || kind
                    == if generic {
                        Kind::IntelEfi
                    } else {
                        Kind::Sierra
                    }
        }
        Some((Profile::Recovery, generic)) => {
            kind == if generic {
                Kind::IntelConsole
            } else {
                Kind::SierraConsole
            }
        }
    }
}

fn intel_hid(kind: Kind, boot_disc: bool, enabled: bool) -> io::Result<&'static [&'static str]> {
    if !enabled {
        return Ok(&[]);
    }
    match (boot_disc, kind) {
        // Sierra already has its own legacy UHCI keyboard and tablet.
        (true, Kind::Sierra) => Ok(&[]),
        (true, Kind::IntelEfi) => Ok(&[
            "-device",
            "qemu-xhci,id=usb",
            "-device",
            "usb-kbd,bus=usb.0",
            "-device",
            "usb-tablet,bus=usb.0",
        ]),
        _ => invalid("Intel controls require a paired boot DVD"),
    }
}

impl Machine {
    pub fn accelerated(&self) -> bool {
        self.kvm
    }

    pub fn start(kind: Kind) -> io::Result<Self> {
        Self::start_with_media(kind, None)
    }

    pub fn start_with_media(kind: Kind, views: Option<&super::optical::Views>) -> io::Result<Self> {
        Self::start_paired(kind, views, false)
    }

    pub fn start_paired(
        kind: Kind,
        views: Option<&super::optical::Views>,
        intel_controls: bool,
    ) -> io::Result<Self> {
        let hid = intel_hid(kind, views.is_some(), intel_controls)?;
        if !projection_matches(kind, views.map(|m| (m.profile, m.generic_efi))) {
            return invalid("DVD projection does not match guest");
        }
        let uid = kind.uid();
        let kvm = kind.use_kvm(Path::new("/run/guestwiz-kvm.ready").is_file());
        if (kind == Kind::Deploy && views.is_none())
            || (kind == Kind::FreshApps && !kvm)
            || (kind == Kind::Deploy && !kvm && !cfg!(feature = "software-setup"))
        {
            return invalid("RAM deployment requires KVM and a verified DVD");
        }
        if kvm {
            if !fs::symlink_metadata("/dev/kvm")?
                .file_type()
                .is_char_device()
            {
                return invalid("missing KVM character device");
            }
            fs::set_permissions("/dev/kvm", fs::Permissions::from_mode(0o600))?;
            chown("/dev/kvm", Some(uid), Some(uid))?;
        }
        let dir = Path::new(kind.home());
        fs::DirBuilder::new().mode(0o700).create(dir)?;
        if kind == Kind::Deploy {
            let bios = fs::symlink_metadata(SETUP_BIOS)?;
            if !bios.is_file() || bios.len() != 256 << 10 || !bios.permissions().readonly() {
                return invalid("expected the read-only setup BIOS");
            }
            println!("OW_LINUX_SETUP_BIOS");
        } else {
            let vars = dir.join("vars.fd");
            if kind == Kind::Apps {
                let mut flash = fs::File::create_new(&vars)?;
                let mut source = fs::File::open("/dev/vdc")?.take(540673);
                if io::copy(&mut source, &mut flash)? != 540672 {
                    return invalid("unexpected preview firmware size");
                }
            } else {
                fs::copy(Path::new(ROOT).join("vars.fd"), &vars)?;
            }
            fs::set_permissions(&vars, fs::Permissions::from_mode(0o600))?;
            chown(&vars, Some(uid), Some(uid))?;
        }
        chown(dir, Some(uid), Some(uid))?;
        for (name, _) in kind.devices(views.is_some()) {
            if kind == Kind::Apps && *name == "vdc" {
                continue;
            }
            let dev = Path::new("/dev").join(name);
            fs::set_permissions(&dev, fs::Permissions::from_mode(0o400))?;
            chown(&dev, Some(uid), Some(uid))?;
        }
        let (control, peer) = UnixStream::pair()?;
        // Nested WinPE can pause QMP for longer than a display refresh
        // while it loads the boot image. Still bound the time per request.
        let timeout = if kind == Kind::Deploy { 60 } else { 8 };
        control.set_read_timeout(Some(Duration::from_secs(timeout)))?;
        control.set_write_timeout(Some(Duration::from_secs(2)))?;
        let local_recovery = kind == Kind::Apps && Path::new(super::SIERRA_START).exists();
        if local_recovery && kvm {
            println!("OW_LINUX_APP_PAIRED_CPUS 1");
        }
        // Nested WinPE failed after drawing Setup with four CPUs alongside
        // both Sierra Recovery and generic EFI media on the boot DVD.
        if kind == Kind::Windows && views.is_some() && kvm {
            println!("OW_LINUX_WINDOWS_PAIRED_CPUS 1");
        }
        let child = Command::new("/opt/guestwiz/loader")
            .args(kind.args(kvm, views.is_some(), local_recovery))
            .args(hid)
            .current_dir(dir)
            .env_clear()
            .env("QEMU_MODULE_DIR", "/opt/guestwiz/lib")
            .env("HOME", dir)
            .env("TMPDIR", dir)
            .uid(uid)
            .gid(uid)
            .stdin(Stdio::from(OwnedFd::from(peer.try_clone()?)))
            .stdout(Stdio::from(OwnedFd::from(peer)))
            .spawn()?;
        let mut vm = Machine {
            child,
            qmp: BufReader::new(control),
            kind,
            capture: Capture::default(),
            kvm,
        };
        if vm.read()?.get("QMP").is_none() {
            return invalid("missing QMP greeting");
        }
        vm.request(json!({"execute":"qmp_capabilities"}))?;
        let status = vm.request(json!({"execute":"query-status"}))?;
        if status["running"] != true {
            return invalid("guest is not running");
        }
        let accel = if kvm {
            let support = vm.request(json!({"execute":"query-kvm"}))?;
            if support["enabled"] != true || support["present"] != true {
                return invalid("Guest KVM acceleration was not confirmed");
            }
            "kvm"
        } else {
            "tcg"
        };
        println!(
            "OW_LINUX_GUEST_RUNNING {kind:?} pid={} accel={accel} uid={uid}",
            vm.child.id()
        );
        Ok(vm)
    }

    fn read(&mut self) -> io::Result<Value> {
        let mut line = Vec::new();
        (&mut self.qmp).take(65536).read_until(b'\n', &mut line)?;
        if !line.ends_with(b"\n") {
            return invalid("missing or oversized QMP response");
        }
        Ok(serde_json::from_slice(&line)?)
    }

    fn request(&mut self, req: Value) -> io::Result<Value> {
        writeln!(self.qmp.get_mut(), "{req}")?;
        for _ in 0..32 {
            let reply = self.read().inspect_err(|error| {
                println!(
                    "OW_LINUX_CONTROL_ERROR {:?} {} {:?}",
                    self.kind,
                    req["execute"],
                    error.kind()
                );
            })?;
            if let Some(value) = reply.get("return") {
                return Ok(value.clone());
            }
            if let Some(error) = terminal_panic(self.kind, &reply) {
                return Err(error);
            }
            if matches!(self.kind, Kind::Apps | Kind::FreshApps) {
                if let Some(open) = app_port_event(&reply) {
                    println!("OW_LINUX_APP_PORT open={open}");
                } else if reply["event"] == "RESET" {
                    println!("OW_LINUX_APP_RESET");
                }
            }
            if reply["event"] == "SHUTDOWN"
                && matches!(
                    self.kind,
                    Kind::Windows | Kind::Sierra | Kind::IntelEfi | Kind::Deploy
                )
            {
                let reason = match reply["data"]["reason"].as_str() {
                    Some("guest-reset") => "reset",
                    Some("guest-shutdown") => "shutdown",
                    Some("guest-panic") => "panic",
                    _ => "other",
                };
                println!("OW_LINUX_GUEST_SHUTDOWN {:?} {reason}", self.kind);
                return invalid("the installer guest shut down unexpectedly");
            }
            if reply.get("event").is_none() {
                return invalid("QMP command failed");
            }
        }
        invalid("too many asynchronous QMP events")
    }

    pub fn preview_input(
        &mut self,
        target: super::controls::Target,
        event: super::controls::Event,
    ) -> io::Result<()> {
        use super::controls::Target;
        if !matches!(
            (target, self.kind),
            (Target::Windows, Kind::Windows) | (Target::Intel, Kind::IntelEfi | Kind::Sierra)
        ) {
            return invalid("input target does not match preview");
        }
        let (input, release) = super::controls::qmp(event)?;
        self.request(input)?;
        if let Some(command) = release {
            self.request(command)?;
        }
        Ok(())
    }

    pub fn observe_sierra(
        &mut self,
        observer: &mut super::milestones::Observer,
    ) -> io::Result<(Vec<&'static str>, bool)> {
        if self.kind != Kind::Sierra {
            return invalid("serial observations require Sierra");
        }
        let body = self.request(json!({"execute":"ringbuf-read","arguments":{
            "device":"sierra","size":super::milestones::LIMIT,"format":"base64"
        }}))?;
        let Some(encoded) = body.as_str() else {
            return invalid("expected a serial chunk");
        };
        let chunk = super::milestones::decode(encoded)?;
        Ok((
            observer.feed(&chunk),
            chunk.len() == super::milestones::LIMIT,
        ))
    }

    pub(super) fn sierra_stats(&mut self) -> io::Result<(u32, Value, Value)> {
        if self.kind != Kind::Sierra {
            return invalid("Sierra statistics require the recovery preview");
        }
        let disks = self.request(json!({"execute":"query-blockstats"}))?;
        let cpus = self.request(json!({"execute":"query-cpus-fast"}))?;
        Ok((self.child.id(), disks, cpus))
    }

    pub fn boot_key(&mut self) -> io::Result<()> {
        if !matches!(self.kind, Kind::Windows | Kind::Deploy) {
            return invalid("only the Windows DVD has a boot key");
        }
        self.request(
            json!({"execute":"send-key","arguments":{"keys":[{"type":"qcode","data":"f9"}]}}),
        )?;
        Ok(())
    }

    pub fn preview_running(&mut self) -> io::Result<()> {
        if !self.alive()? || self.request(json!({"execute":"query-status"}))?["running"] != true {
            return invalid("optical guest stopped");
        }
        Ok(())
    }

    pub fn check_execution(&mut self) -> io::Result<()> {
        running(&self.request(json!({"execute":"query-status"}))?, self.kvm)
    }

    pub fn shutdown(&mut self) -> io::Result<()> {
        self.request(json!({"execute":"system_powerdown"}))?;
        Ok(())
    }

    pub fn progress(&mut self) -> io::Result<Option<(u64, u64)>> {
        let stats = self.request(json!({"execute":"query-blockstats"}))?;
        if self.kind == Kind::Deploy {
            for name in ["dvd", "tools", "settings"] {
                if let Some((bytes, _)) = drive_io(&stats, name) {
                    println!("OW_LINUX_INPUT_IO {name} read={bytes}");
                }
            }
        }
        Ok(preview_io(&stats))
    }

    pub fn reset_capture(&mut self) {
        self.capture.reset();
    }

    pub fn capture(&mut self) -> io::Result<Option<Vec<u8>>> {
        self.capture_raw()?.map(super::frame::encode).transpose()
    }

    pub fn capture_raw(&mut self) -> io::Result<Option<&[u8]>> {
        self.request(json!({"execute":"screendump","arguments":{"filename":PPM,"format":"ppm"}}))?;
        let path = Path::new(self.kind.home()).join(PPM);
        // Linux x86-64 O_NOFOLLOW | O_NONBLOCK. The VM's uid owns this directory.
        let f = OpenOptions::new()
            .read(true)
            .custom_flags(0o400000 | 0o4000)
            .open(&path)?;
        let info = f.metadata()?;
        if !info.is_file() || info.len() > MAX_FRAME {
            return invalid("invalid screendump");
        }
        fs::remove_file(path)?;
        self.capture.read(f, info.len())
    }

    pub fn alive(&mut self) -> io::Result<bool> {
        Ok(self.child.try_wait()?.is_none())
    }

    pub fn app_running(&mut self, allow_clean_exit: bool) -> io::Result<bool> {
        app_active(self.child.try_wait()?, allow_clean_exit)
    }

    pub fn clean_exit(&mut self) -> io::Result<bool> {
        match self.child.try_wait()? {
            Some(status) if status.success() => Ok(true),
            None => Ok(false),
            _ => invalid("deployment VM failed"),
        }
    }

    // A reset under -no-reboot can exit successfully. Read queued QMP events
    // for diagnostics if the deployment stream closed without READY.
    pub fn deployment_interrupted(&mut self) -> io::Error {
        if self
            .qmp
            .get_mut()
            .set_read_timeout(Some(Duration::from_millis(500)))
            .is_ok()
        {
            for _ in 0..16 {
                let Ok(event) = self.read() else { break };
                if let Some(error) = terminal_panic(self.kind, &event) {
                    return error;
                }
                if event["event"] == "SHUTDOWN" {
                    let reason = match event["data"]["reason"].as_str() {
                        Some("guest-reset") => "Windows Setup restarted during installation",
                        Some("guest-shutdown") => {
                            "Windows Setup shut down before installation finished"
                        }
                        Some("guest-panic") => "Windows Setup reported a crash",
                        _ => break,
                    };
                    println!("OW_LINUX_DEPLOY_INTERRUPTED {reason}");
                    return io::Error::other(ExecutionStopped(reason));
                }
            }
        }
        io::Error::other(ExecutionStopped(
            "The Windows Setup connection closed before installation finished",
        ))
    }
}

impl Drop for Machine {
    fn drop(&mut self) {
        let _ = self.qmp.get_mut().write_all(b"{\"execute\":\"quit\"}\n");
        let until = Instant::now() + Duration::from_secs(3);
        while Instant::now() < until && matches!(self.child.try_wait(), Ok(None)) {
            thread::sleep(Duration::from_millis(40));
        }
        if !matches!(self.child.try_wait(), Ok(Some(_))) {
            let _ = self.child.kill();
        }
        if let Ok(status) = self.child.wait() {
            println!("OW_LINUX_GUEST_STOPPED {:?} {status}", self.kind);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_a_named_guest_app_port_reports_transitions() {
        for open in [true, false] {
            let event = json!({"event":"VSERPORT_CHANGE","data":{"id":"wizapps","open":open}});
            assert_eq!(app_port_event(&event), Some(open));
        }
        for event in [
            json!({"event":"VSERPORT_CHANGE","data":{"id":"other","open":false}}),
            json!({"event":"VSERPORT_CHANGE","data":{"id":"wizapps","open":1}}),
            json!({"event":"SHUTDOWN","data":{"id":"wizapps","open":false}}),
            json!({}),
        ] {
            assert_eq!(app_port_event(&event), None);
        }
    }
    #[test]
    fn terminal_panic_reports_only_fixed_messages_and_respects_the_action() {
        for action in ["pause", "poweroff"] {
            let event = json!({"event":"GUEST_PANICKED","data":{
                "action":action,"info":{"type":"hyper-v","arg1":42,"arg2":"untrusted"}
            }});
            for kind in [Kind::Windows, Kind::Deploy, Kind::FreshApps, Kind::Apps] {
                let error = terminal_panic(kind, &event).unwrap();
                assert_eq!(
                    execution_message(&error),
                    Some("Windows reported a crash and stopped.")
                );
            }
            let error = terminal_panic(Kind::IntelEfi, &event).unwrap();
            assert_eq!(
                execution_message(&error),
                Some("The Intel guest reported a crash and stopped.")
            );
        }
        for event in [
            json!({"event":"GUEST_CRASHLOADED","data":{"action":"run"}}),
            json!({"event":"GUEST_PANICKED","data":{"action":"run"}}),
            json!({"event":"GUEST_PANICKED","data":{"action":"unknown"}}),
            json!({"event":"GUEST_PANICKED"}),
            json!({"event":"STOP","data":{"action":"pause"}}),
        ] {
            assert!(terminal_panic(Kind::Windows, &event).is_none());
        }
    }

    #[test]
    fn a_responsive_monitor_does_not_prove_the_cpus_are_running() {
        let fault = json!({"status":"internal-error","running":false});
        for kvm in [false, true] {
            running(&json!({"status":"running","running":true}), kvm).unwrap();
            let err = running(&fault, kvm).unwrap_err();
            assert_eq!(execution_message(&err).unwrap().contains("KVM"), kvm);
            for status in ["io-error", "paused", "guest-panicked"] {
                let err = running(&json!({"status":status,"running":false}), kvm).unwrap_err();
                assert!(execution_message(&err).is_some());
            }
            for status in [
                json!({"running":true}),
                json!({"status":"running","running":false}),
                json!({"status":"unknown input"}),
            ] {
                let err = running(&status, kvm).unwrap_err();
                assert_eq!(execution_message(&err), None);
            }
        }
    }
    #[test]
    fn app_vm_crashes_and_premature_exits_are_never_successful_shutdowns() {
        use std::os::unix::process::ExitStatusExt;
        for expected in [false, true] {
            assert!(app_active(None, expected).unwrap());
            for raw in [11, 11 | 128, 9, 1 << 8] {
                assert!(app_active(Some(ExitStatus::from_raw(raw)), expected).is_err());
            }
        }
        assert!(app_active(Some(ExitStatus::from_raw(0)), false).is_err());
        assert!(!app_active(Some(ExitStatus::from_raw(0)), true).unwrap());
    }

    #[test]
    fn kvm_is_for_windows_only_and_preserves_device_isolation() {
        for kind in [Kind::Windows, Kind::Apps, Kind::Sierra, Kind::SierraConsole] {
            let soft = kind.args(false, false, false);
            let mut accelerated = kind.args(true, false, false);
            assert_eq!(kind.args(false, false, true), soft);
            let mut paired = kind.args(true, false, true);
            if kind == Kind::Apps {
                let i = paired.iter().position(|v| v == "-smp").unwrap() + 1;
                assert_eq!(paired[i], "1");
                paired[i] = "2".into();
            }
            assert_eq!(paired, accelerated);
            if matches!(kind, Kind::Sierra | Kind::SierraConsole) {
                assert_eq!(accelerated, soft);
                assert!(soft.windows(2).any(|p| p == ["-cpu", "Penryn"]));
                continue;
            }
            let cpus = if kind == Kind::Windows { "4" } else { "2" };
            for (key, value) in [("-accel", "kvm"), ("-cpu", "host"), ("-smp", cpus)] {
                let i = accelerated.iter().position(|v| v == key).unwrap() + 1;
                assert_eq!(accelerated[i], value);
                accelerated[i] = soft[i].clone();
            }
            assert_eq!(accelerated, soft);
        }
    }

    #[test]
    fn kvm_windows_on_the_boot_dvd_uses_one_cpu_for_both_intel_profiles() {
        for generic in [true, false] {
            let view = Some((Profile::Installers, generic));
            assert!(projection_matches(Kind::Windows, view));
            let args = Kind::Windows.args(true, view.is_some(), false);
            assert!(args.windows(2).any(|p| p == ["-smp", "1"]));
            assert!(args.windows(2).any(|p| p == ["-accel", "kvm"]));
        }
        let soft = Kind::Windows.args(false, true, false);
        assert!(soft.windows(2).any(|p| p == ["-smp", "2"]));
    }

    #[test]
    fn preview_counters_are_only_for_the_temporary_system_disk() {
        let dvd = json!({"device":"tools","stats":{"rd_bytes":4096,"wr_bytes":0}});
        let os = json!({"device":"test","stats":{"rd_bytes":7968,"wr_bytes":1024}});
        assert_eq!(preview_io(&json!([dvd, os])), Some((7968, 1024)));
        assert_eq!(preview_io(&json!([dvd])), None);
        assert_eq!(
            preview_io(&json!([{"device":"test","stats":{"rd_bytes":0}}])),
            None
        );
        assert_eq!(
            preview_io(&json!([{"device":"test","stats":{"rd_bytes":-1,"wr_bytes":17}}])),
            None
        );
    }

    #[test]
    fn exact_optical_devices_only() {
        assert!(approved("1\n", "ow-base\n", "ow-base", "4096\n"));
        for (ro, name, size) in [
            ("0", "ow-base", "4096"),
            ("1", "other", "4096"),
            ("1", "ow-base", "4095"),
            ("1", "ow-base", "0"),
            ("1", "ow-base", "67108868"),
        ] {
            assert!(!approved(ro, name, "ow-base", size));
        }
    }
    #[test]
    fn console_dvd_marks_only_the_exact_read_only_firmware_device() {
        for (serial, second) in [("ow-vars-dvd0\n", false), ("ow-vars-dvd1", true)] {
            assert_eq!(console_dvd(serial), Some(second));
            assert!(approved("1", serial, "ow-win-vars", "1056"));
            assert!(!approved("0", serial, "ow-win-vars", "1056"));
            assert!(!approved("1", serial, "ow-win-vars", "1055"));
            assert!(!approved("1", serial, "ow-win-preview", "134217728"));
            assert!(!approved("1", serial, "ow-win-tools", "1056"));
        }
        assert_eq!(console_dvd("ow-win-vars"), None);
        assert!(!approved("1", "ow-vars-dvd2", "ow-win-vars", "1056"));
    }

    #[test]
    fn only_deployment_uses_the_bios_entry() {
        for kind in [
            Kind::Deploy,
            Kind::FreshApps,
            Kind::Apps,
            Kind::Windows,
            Kind::Sierra,
            Kind::SierraConsole,
        ] {
            let args = kind.args(true, true, false);
            let setup = kind == Kind::Deploy;
            assert_eq!(args.windows(2).any(|p| p == ["-bios", SETUP_BIOS]), setup);
            assert_eq!(
                args.iter().filter(|v| v.starts_with("if=pflash")).count(),
                if setup { 0 } else { 2 }
            );
            if setup && !cfg!(feature = "software-setup") {
                assert!(args.windows(2).any(|p| p == ["-cpu", "host"]));
                assert!(args.windows(2).any(|p| p == ["-smp", "1"]));
            }
        }
    }

    #[test]
    fn deployment_and_first_boot_disks_are_disjoint_from_any_prepared_disk() {
        assert_ne!(Kind::Deploy.uid(), Kind::FreshApps.uid());
        assert_ne!(Kind::Deploy.uid(), Kind::Sierra.uid());
        let expected = ["ow-new-dvd0", "ow-new-dvd1"];
        for id in expected {
            assert!(approved("1", id, "ow-new-ticket", "8"));
            assert!(!approved("0", id, "ow-new-ticket", "8"));
            assert!(!approved("1", id, "ow-new-ticket", "134217728"));
        }
        assert!(!approved("1", "ow-new-ticket", "ow-new-ticket", "8"));
        assert!(!approved("1", "ow-new-dvd2", "ow-new-ticket", "8"));
        assert!(approved("1", "ow-new-usb", "ow-new-usb", "2880"));
        assert!(!approved("1", "ow-new-usb", "ow-new-usb", "2881"));
        let setup = Kind::Deploy.args(true, true, false);
        let apps = Kind::FreshApps.args(true, false, false);
        let winpe = if cfg!(feature = "software-setup") {
            "tcg,thread=multi"
        } else {
            "kvm"
        };
        let setup_mib = if winpe == "kvm" { "3072" } else { "4096" };
        assert!(setup.windows(2).any(|p| p == ["-m", setup_mib]));
        assert!(apps.windows(2).any(|p| p == ["-m", "4096"]));
        for (args, accel) in [(&setup, winpe), (&apps, "kvm")] {
            assert!(args.windows(2).any(|p| p == ["-nic", "none"]));
            assert!(args.windows(2).any(|p| p == ["-accel", accel]));
            assert_eq!(
                args.iter()
                    .filter(|x| x.as_str() == super::super::deploy::DRIVE)
                    .count(),
                1
            );
            assert!(!args.join(" ").contains("/dev/vda"));
        }
        let setup = setup.join(" ");
        let apps = apps.join(" ");
        for word in [
            "org.oswiz.deploy.0",
            "/dev/loop0",
            "/dev/vdc",
            "/dev/vdd",
            "-no-reboot",
            "bootindex=1",
        ] {
            assert!(setup.contains(word));
            assert!(!apps.contains(word));
        }
        for word in ["org.oswiz.windows.0", "/dev/vdb", "order=c"] {
            assert!(apps.contains(word));
            assert!(!setup.contains(word));
        }
    }

    #[test]
    fn preview_never_opens_the_base_for_writes() {
        assert!(approved(
            "1",
            "ow-win-preview",
            "ow-win-preview",
            "134217728"
        ));
        assert!(!approved(
            "0",
            "ow-win-preview",
            "ow-win-preview",
            "134217728"
        ));
        assert!(!approved(
            "1",
            "ow-win-preview",
            "ow-win-preview",
            "134217727"
        ));
        assert!(!approved("1", "ow-win-vars", "ow-win-vars", "4096"));
        assert!(approved("1", "ow-win-vars", "ow-win-vars", "1056"));
        assert!(!approved("1", "ow-win-tools", "ow-win-tools", "134217728"));
        let args = Kind::Apps.args(false, false, false);
        let drives: Vec<_> = args
            .windows(2)
            .filter(|p| p[0] == "-drive")
            .map(|p| p[1].as_str())
            .collect();
        assert_eq!(drives.len(), 4);
        assert_eq!(
            drives[2],
            "if=none,id=test,format=raw,file=/dev/vda,snapshot=on"
        );
        assert_eq!(
            drives[3],
            "if=none,id=tools,format=raw,readonly=on,file=/dev/vdb"
        );
        assert!(args.windows(2).any(|p| p == ["-nic", "none"]));
        assert!(
            !args
                .iter()
                .any(|a| a.contains("/dev/vdc") || a.contains("hostfwd"))
        );
        assert_ne!(Kind::Apps.uid(), Kind::Sierra.uid());
    }

    #[test]
    fn only_a_paired_interactive_generic_disc_adds_xhci() {
        for kind in [
            Kind::Windows,
            Kind::Apps,
            Kind::FreshApps,
            Kind::Deploy,
            Kind::SierraConsole,
            Kind::IntelConsole,
        ] {
            assert!(intel_hid(kind, true, true).is_err());
        }
        for kind in [Kind::Sierra, Kind::IntelEfi] {
            assert!(intel_hid(kind, false, true).is_err());
            assert!(intel_hid(kind, true, false).unwrap().is_empty());
        }
        assert!(intel_hid(Kind::Sierra, true, true).unwrap().is_empty());
        let devices = intel_hid(Kind::IntelEfi, true, true).unwrap();
        assert_eq!(devices.len(), 6);
        for name in [
            "qemu-xhci,id=usb",
            "usb-kbd,bus=usb.0",
            "usb-tablet,bus=usb.0",
        ] {
            assert!(
                devices
                    .as_chunks::<2>()
                    .0
                    .iter()
                    .any(|p| p == &["-device", name])
            );
        }
    }

    #[test]
    fn legacy_virtual_usb_is_isolated_to_sierra() {
        for kind in [
            Kind::Sierra,
            Kind::SierraConsole,
            Kind::IntelEfi,
            Kind::IntelConsole,
            Kind::Windows,
            Kind::Deploy,
            Kind::Apps,
            Kind::FreshApps,
        ] {
            let args = kind.args(true, true, false);
            let legacy = matches!(kind, Kind::Sierra | Kind::SierraConsole);
            for name in [
                "ich9-usb-uhci1,id=uhci,addr=1d.0",
                "usb-kbd,bus=uhci.0,usb_version=1",
                "usb-tablet,bus=uhci.0,usb_version=1",
            ] {
                assert_eq!(args.windows(2).any(|p| p == ["-device", name]), legacy);
            }
            assert!(
                !args
                    .iter()
                    .any(|a| a.contains("usb-host") || a.contains("pcap="))
            );
        }
    }

    #[test]
    fn projected_views_exclude_the_dvd_and_the_other_guest() {
        for (kind, expected) in [
            (Kind::Windows, vec!["/dev/loop0"]),
            (Kind::Sierra, vec!["/dev/loop1", "/dev/loop2"]),
            (Kind::SierraConsole, vec!["/dev/loop1", "/dev/loop2"]),
            (Kind::IntelEfi, vec!["/dev/loop1"]),
            (Kind::IntelConsole, vec!["/dev/loop1"]),
        ] {
            let args = kind.args(true, true, false);
            assert_eq!(
                args.iter().any(|a| a == "-no-shutdown"),
                !matches!(kind, Kind::SierraConsole | Kind::IntelConsole)
            );
            assert!(args.iter().any(|a| a == "-no-reboot"));
            let mut names = Vec::new();
            for pair in args.windows(2).filter(|p| p[0] == "-blockdev") {
                let disk: Value = serde_json::from_str(&pair[1]).unwrap();
                assert_eq!(disk["read-only"], true);
                assert_eq!(disk["file"]["read-only"], true);
                names.push(disk["file"]["filename"].as_str().unwrap().to_owned());
            }
            assert_eq!(names, expected);
            assert!(
                !args
                    .iter()
                    .any(|a| a.contains("/dev/sr") || a.contains("/dev/vd"))
            );
        }
    }

    #[test]
    fn generic_efi_requires_a_matching_projection_and_leaves_kvm_to_windows() {
        for (kind, profile) in [
            (Kind::IntelEfi, Profile::Installers),
            (Kind::IntelConsole, Profile::Recovery),
        ] {
            assert!(!projection_matches(kind, None));
            for candidate in [Profile::Installers, Profile::Recovery, Profile::Deploy] {
                assert_eq!(
                    projection_matches(kind, Some((candidate, true))),
                    profile == candidate
                );
                assert!(!projection_matches(kind, Some((candidate, false))));
            }
            assert_eq!(kind.uid(), 1102);
            for ready in [true, false] {
                assert!(!kind.use_kvm(ready));
                assert_eq!(Kind::Windows.use_kvm(ready), ready);
                let args = kind.args(ready, true, false);
                for (name, value) in [
                    ("-nic", "none"),
                    ("-display", "none"),
                    ("-cpu", "max"),
                    ("-accel", "tcg,thread=multi"),
                ] {
                    assert!(args.windows(2).any(|p| p == [name, value]));
                }
                assert_eq!(args.iter().filter(|s| s.starts_with("ide-cd,")).count(), 1);
                assert!(
                    !args
                        .iter()
                        .any(|a| a.contains("ide-hd") || a.contains("virtserialport"))
                );
            }
        }
        for kind in [Kind::Sierra, Kind::SierraConsole] {
            assert!(!projection_matches(kind, Some((Profile::Installers, true))));
            assert!(!projection_matches(kind, Some((Profile::Recovery, true))));
        }
    }

    #[test]
    fn paired_devices_are_limited_to_their_own_disc_profiles() {
        for kind in [
            Kind::Windows,
            Kind::Sierra,
            Kind::SierraConsole,
            Kind::IntelEfi,
            Kind::IntelConsole,
            Kind::Apps,
            Kind::FreshApps,
            Kind::Deploy,
        ] {
            for dvd in [true, false] {
                let args = kind.args(false, dvd, false);
                let has = |s: &str| args.iter().any(|a| a == s);
                assert_eq!(has("usb-tablet,bus=usb.0"), dvd && kind == Kind::Windows);
                assert_eq!(has("chardev:sierra"), dvd && kind == Kind::Sierra);
                assert_eq!(
                    has("ringbuf,id=sierra,size=1048576"),
                    dvd && kind == Kind::Sierra
                );
            }
        }
    }

    #[test]
    fn guests_receive_only_their_own_optical_drives() {
        for kind in [Kind::Windows, Kind::Sierra, Kind::SierraConsole] {
            let args = kind.args(false, false, false);
            let option = |s: &str| args[args.iter().position(|v| v == s).unwrap() + 1].as_str();
            assert_eq!(option("-nic"), "none");
            assert_eq!(option("-display"), "none");
            assert_eq!(option("-accel"), "tcg,thread=multi");
            assert_ne!(kind.uid(), 0);
            let mut names = Vec::new();
            for pair in args.windows(2).filter(|p| p[0] == "-blockdev") {
                let disk: Value = serde_json::from_str(&pair[1]).unwrap();
                assert_eq!(disk["read-only"], true);
                assert_eq!(disk["file"]["read-only"], true);
                names.push(disk["file"]["filename"].as_str().unwrap().to_owned());
            }
            if kind == Kind::Windows {
                assert_eq!(names, ["/dev/vda"]);
            } else if kind == Kind::Sierra {
                assert_eq!(names, ["/dev/vdb", "/dev/vdc"]);
            } else {
                assert_eq!(names, ["/dev/vdd", "/dev/vde"]);
            }
        }
    }
}
