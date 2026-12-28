//! Only the two locally named app shortcuts can submit a request to wiz-surfaces.
use std::io;
use std::os::unix::fs::{FileTypeExt, MetadataExt};
use std::os::unix::net::UnixDatagram;
use std::path::Path;
use std::process::Command;

const RUNTIME: &str = "/run/wiz";

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum App {
    Notepad,
    Characters,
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
        }
    }

    pub fn open(self) -> io::Result<()> {
        self.send_to(Path::new(RUNTIME))
    }

    fn send_to(self, folder: &Path) -> io::Result<()> {
        let socket = endpoint(folder)?;
        let channel = UnixDatagram::unbound()?;
        channel.set_nonblocking(true)?;
        let code = match self {
            Self::Notepad => b"1",
            Self::Characters => b"2",
        };
        channel.send_to(code, socket)?;
        Ok(())
    }
}

fn endpoint(folder: &Path) -> io::Result<std::path::PathBuf> {
    let path = folder.join("oswiz-launch.sock");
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

pub fn available() -> bool {
    endpoint(Path::new(RUNTIME)).is_ok()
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
    if app.open().is_ok() {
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
        for other in ["", "notepad.exe", "C:\\notepad", "notepad file", "cmd"] {
            assert_eq!(App::parse(other), None);
        }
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
}
