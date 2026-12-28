//! Two desktop shortcuts and one live-only panel action for wiz-surfaces.
use std::io;
use std::os::unix::fs::{FileTypeExt, MetadataExt, PermissionsExt};
use std::os::unix::net::UnixDatagram;
use std::path::{Path, PathBuf};
use std::process::Command;

const RUNTIME: &str = "/run/wiz";
const LIVE: &str = "oswiz-launch.sock";
const LIVE3: &str = "oswiz-launch3.sock";
const WAKE: &str = "oswiz-wake.sock";

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Provider {
    Legacy,
    Wzl3,
}

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum App {
    Notepad,
    Characters,
    About,
}

impl App {
    fn parse(name: &str) -> Option<Self> {
        match name {
            "notepad" => Some(Self::Notepad),
            "charmap" => Some(Self::Characters),
            _ => None,
        }
    }

    pub fn name(self) -> &'static str {
        match self {
            Self::Notepad => "Notepad",
            Self::Characters => "Character Map",
            Self::About => "About Windows",
        }
    }

    pub fn open(self) -> io::Result<()> {
        self.send_to(Path::new(RUNTIME))
    }

    fn send_to(self, folder: &Path) -> io::Result<()> {
        let channel = connect(folder, LIVE3).or_else(|error| {
            if self == Self::About {
                Err(error)
            } else {
                connect(folder, LIVE)
            }
        })?;
        self.send(channel)
    }

    fn wake(self, folder: &Path) -> io::Result<()> {
        if self == Self::About {
            return Err(io::Error::other("About Windows requires a live connection"));
        }
        self.send(connect(folder, WAKE)?)
    }

    fn send(self, channel: UnixDatagram) -> io::Result<()> {
        let code = match self {
            Self::Notepad => b"1",
            Self::Characters => b"2",
            Self::About => b"3",
        };
        channel.send(code)?;
        Ok(())
    }
}

fn endpoint(folder: &Path, name: &str) -> io::Result<PathBuf> {
    let path = folder.join(name);
    let dir = folder.symlink_metadata()?;
    let socket = path.symlink_metadata()?;
    if dir.is_dir()
        && dir.mode() & 0o7777 == 0o700
        && socket.file_type().is_socket()
        && socket.uid() == dir.uid()
        && socket.mode() & 0o777 == 0o600
    {
        Ok(path)
    } else {
        Err(io::Error::other("Invalid local Windows app endpoint"))
    }
}

// A stale socket file can survive a crash. Connect without sending a probe.
fn connect(folder: &Path, name: &str) -> io::Result<UnixDatagram> {
    let path = endpoint(folder, name)?;
    let channel = UnixDatagram::unbound()?;
    channel.set_nonblocking(true)?;
    channel.connect(path)?;
    Ok(channel)
}

fn provider_in(folder: &Path) -> Option<Provider> {
    if connect(folder, LIVE3).is_ok() {
        Some(Provider::Wzl3)
    } else {
        connect(folder, LIVE).ok().map(|_| Provider::Legacy)
    }
}

pub fn provider() -> Option<Provider> {
    provider_in(Path::new(RUNTIME))
}

// ShellWiz search and the panel share a single pending app. A separate
// endpoint avoids mistaking a waiting desktop for a live Windows provider.
pub struct Wake {
    socket: UnixDatagram,
    path: PathBuf,
}

impl Wake {
    pub fn listen() -> io::Result<Self> {
        Self::bind(Path::new(RUNTIME))
    }

    fn bind(folder: &Path) -> io::Result<Self> {
        let dir = folder.symlink_metadata()?;
        if !dir.is_dir() || dir.mode() & 0o7777 != 0o700 {
            return Err(io::Error::other("Expected a private launcher directory"));
        }
        let path = folder.join(WAKE);
        let socket = UnixDatagram::bind(&path)?;
        let service = Self { socket, path };
        std::fs::set_permissions(&service.path, std::fs::Permissions::from_mode(0o600))?;
        endpoint(folder, WAKE)?;
        service.socket.set_nonblocking(true)?;
        Ok(service)
    }

    pub fn pending(&self) -> Option<App> {
        let mut last = None;
        // Bound each poll. A two-byte buffer also rejects longer datagrams.
        for _ in 0..16 {
            let mut data = [0; 2];
            match self.socket.recv(&mut data) {
                Ok(1) if data[0] == b'1' => last = Some(App::Notepad),
                Ok(1) if data[0] == b'2' => last = Some(App::Characters),
                Ok(_) => continue,
                Err(_) => break,
            }
        }
        last
    }
}

impl Drop for Wake {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.path);
    }
}

// Desktop entries use the same local-only request as the panel. Never attach a
// second SetupWiz instance to the active Windows session control stream.
pub fn shortcut() -> Option<i32> {
    let mut args = std::env::args_os().skip(1);
    let flag = args.next()?;
    if flag != "--open" {
        return Some(2);
    }
    let Some(app) = args
        .next()
        .and_then(|s| s.to_str().and_then(App::parse))
        .filter(|_| args.next().is_none())
    else {
        return Some(2);
    };
    if app.open().is_ok() || app.wake(Path::new(RUNTIME)).is_ok() {
        return Some(0);
    }
    let _ = Command::new("/usr/bin/xmessage")
        .args([
            "-center", "-title", "Windows apps", "-buttons", "OK",
            "Open Windows apps in ShellWiz and wait for the connection.\nFor a saved VM, follow the sign-in instructions there.",
        ])
        .status();
    Some(1)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::os::unix::fs::{PermissionsExt, symlink};

    #[test]
    fn only_installed_aliases() {
        assert_eq!(App::parse("notepad"), Some(App::Notepad));
        assert_eq!(App::parse("charmap"), Some(App::Characters));
        for other in [
            "",
            "notepad.exe",
            "C:\\notepad",
            "notepad file",
            "cmd",
            "about",
            "winver",
            "3",
        ] {
            assert_eq!(App::parse(other), None);
        }
    }

    #[test]
    fn wake_aliases_never_look_like_a_live_provider() {
        let folder = std::env::temp_dir().join(format!("oswiz-wake-{}", std::process::id()));
        fs::create_dir(&folder).unwrap();
        fs::set_permissions(&folder, fs::Permissions::from_mode(0o755)).unwrap();
        assert!(Wake::bind(&folder).is_err());
        fs::set_permissions(&folder, fs::Permissions::from_mode(0o700)).unwrap();
        let wake = Wake::bind(&folder).unwrap();
        assert!(Wake::bind(&folder).is_err());
        assert!(App::Notepad.send_to(&folder).is_err());
        let peer = UnixDatagram::unbound().unwrap();
        for bytes in [b"".as_slice(), b"1x", b"2command", b"3"] {
            peer.send_to(bytes, folder.join(WAKE)).unwrap();
        }
        assert_eq!(wake.pending(), None);
        assert_eq!(provider_in(&folder), None);
        assert!(App::About.wake(&folder).is_err());
        App::Notepad.wake(&folder).unwrap();
        App::Characters.wake(&folder).unwrap();
        assert_eq!(wake.pending(), Some(App::Characters));
        assert_eq!(wake.pending(), None);
        drop(wake);
        assert!(!folder.join(WAKE).exists());
        fs::remove_dir(&folder).unwrap();
    }

    #[test]
    fn sends_one_byte_on_private_socket_only() {
        let folder = std::env::temp_dir().join(format!("oswiz-launch-{}", std::process::id()));
        fs::create_dir(&folder).unwrap();
        fs::set_permissions(&folder, fs::Permissions::from_mode(0o700)).unwrap();
        let path = folder.join("oswiz-launch.sock");
        let sock = UnixDatagram::bind(&path).unwrap();
        sock.set_nonblocking(true).unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
        assert_eq!(provider_in(&folder), Some(Provider::Legacy));
        assert!(App::About.send_to(&folder).is_err());
        for (app, code) in [(App::Notepad, b'1'), (App::Characters, b'2')] {
            app.send_to(&folder).unwrap();
            let mut buf = [0; 8];
            assert_eq!(sock.recv(&mut buf).unwrap(), 1);
            assert_eq!(buf[0], code);
        }
        fs::set_permissions(&path, fs::Permissions::from_mode(0o660)).unwrap();
        assert!(App::Notepad.send_to(&folder).is_err());
        let target = folder.join("other");
        fs::rename(&path, &target).unwrap();
        fs::set_permissions(&target, fs::Permissions::from_mode(0o600)).unwrap();
        symlink(&target, &path).unwrap();
        assert!(App::Notepad.send_to(&folder).is_err());
        drop(sock);
        fs::remove_file(path).unwrap();
        fs::remove_file(target).unwrap();
        fs::remove_dir(folder).unwrap();
    }

    #[test]
    fn about_requires_a_live_private_wzl3_socket() {
        let folder = std::env::temp_dir().join(format!("oswiz-launch3-{}", std::process::id()));
        fs::create_dir(&folder).unwrap();
        fs::set_permissions(&folder, fs::Permissions::from_mode(0o700)).unwrap();
        let path = folder.join(LIVE3);
        let sock = UnixDatagram::bind(&path).unwrap();
        sock.set_nonblocking(true).unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o660)).unwrap();
        assert_eq!(provider_in(&folder), None);
        assert!(App::About.send_to(&folder).is_err());
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
        assert_eq!(provider_in(&folder), Some(Provider::Wzl3));
        for (app, code) in [
            (App::Notepad, b'1'),
            (App::Characters, b'2'),
            (App::About, b'3'),
        ] {
            app.send_to(&folder).unwrap();
            let mut buf = [0; 8];
            assert_eq!(sock.recv(&mut buf).unwrap(), 1);
            assert_eq!(buf[0], code);
        }
        drop(sock);
        assert_eq!(provider_in(&folder), None);
        let legacy = UnixDatagram::bind(folder.join(LIVE)).unwrap();
        fs::set_permissions(folder.join(LIVE), fs::Permissions::from_mode(0o600)).unwrap();
        legacy.set_nonblocking(true).unwrap();
        assert_eq!(provider_in(&folder), Some(Provider::Legacy));
        assert!(App::About.send_to(&folder).is_err());
        App::Characters.send_to(&folder).unwrap();
        let mut buf = [0; 8];
        assert_eq!(legacy.recv(&mut buf).unwrap(), 1);
        assert_eq!(buf[0], b'2');
        drop(legacy);
        fs::remove_file(folder.join(LIVE)).unwrap();
        fs::remove_file(path).unwrap();
        fs::remove_dir(folder).unwrap();
    }
}
