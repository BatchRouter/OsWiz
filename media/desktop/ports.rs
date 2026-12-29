//! One private Linux virtio port per desktop channel. Each invocation serves one peer.
use std::fs::{self, File, OpenOptions};
use std::io::{self, ErrorKind, Read, Write};
use std::os::fd::AsRawFd;
use std::os::unix::fs::OpenOptionsExt;
use std::os::unix::net::{UnixListener, UnixStream};

const IN: i16 = 1;
const OUT: i16 = 4;
const CLOSED: i16 = 8 | 16 | 32; // POLLERR | POLLHUP | POLLNVAL
const O_NONBLOCK: i32 = 0o4000; // Linux x86-64

#[repr(C)]
struct PollFd {
    fd: i32,
    events: i16,
    revents: i16,
}

fn wait(a: &impl AsRawFd, ae: i16, b: &impl AsRawFd, be: i16) -> io::Result<(i16, i16)> {
    unsafe extern "C" {
        fn poll(fds: *mut PollFd, count: usize, timeout: i32) -> i32;
    }
    let mut fds = [
        PollFd {
            fd: a.as_raw_fd(),
            events: ae,
            revents: 0,
        },
        PollFd {
            fd: b.as_raw_fd(),
            events: be,
            revents: 0,
        },
    ];
    loop {
        // SAFETY: Linux pollfd layout and nfds_t, with both borrowed descriptors
        // live and the whole array writable for this synchronous call.
        if unsafe { poll(fds.as_mut_ptr(), fds.len(), -1) } >= 0 {
            return Ok((fds[0].revents, fds[1].revents));
        }
        let err = io::Error::last_os_error();
        if err.kind() != ErrorKind::Interrupted {
            return Err(err);
        }
    }
}

// One bounded buffer per direction. Stop reading while its destination is busy.
struct Pending {
    data: [u8; 65536],
    start: usize,
    end: usize,
}

impl Pending {
    fn new() -> Self {
        Self {
            data: [0; 65536],
            start: 0,
            end: 0,
        }
    }

    fn empty(&self) -> bool {
        self.start == self.end
    }

    fn pump(&mut self, src: &mut impl Read, dst: &mut impl Write, ready: i16) -> io::Result<bool> {
        if self.empty() {
            if ready & IN == 0 {
                return Ok(ready & CLOSED == 0);
            }
            self.start = 0;
            self.end = match src.read(&mut self.data) {
                Ok(0) => return Ok(false),
                Ok(n) => n,
                Err(e) if e.kind() == ErrorKind::WouldBlock => return Ok(ready & CLOSED == 0),
                Err(e) => return Err(e),
            };
        }
        match dst.write(&self.data[self.start..self.end]) {
            Ok(0) => return Ok(false),
            Ok(n) => self.start += n,
            Err(e) if e.kind() == ErrorKind::WouldBlock => return Ok(ready & CLOSED == 0),
            Err(e) => return Err(e),
        }
        Ok(true)
    }
}

fn relay(mut port: File, mut peer: UnixStream) -> io::Result<()> {
    peer.set_nonblocking(true)?;
    let (mut inbound, mut outbound) = (Pending::new(), Pending::new());
    loop {
        let (p, s) = wait(
            &port,
            (if inbound.empty() { IN } else { 0 }) | (if outbound.empty() { 0 } else { OUT }),
            &peer,
            (if outbound.empty() { IN } else { 0 }) | (if inbound.empty() { 0 } else { OUT }),
        )?;
        if !inbound.pump(&mut port, &mut peer, p)? || !outbound.pump(&mut peer, &mut port, s)? {
            return Ok(());
        }
    }
}

fn run(name: &str, id: u8) -> io::Result<()> {
    let device = format!("vport0p{id}");
    let actual = fs::read_to_string(format!("/sys/class/virtio-ports/{device}/name"))?;
    if actual.trim_end() != format!("org.oswiz.{name}") {
        return Err(io::Error::new(
            ErrorKind::InvalidData,
            "unexpected virtio port name",
        ));
    }
    let port = OpenOptions::new()
        .read(true)
        .write(true)
        .custom_flags(O_NONBLOCK)
        .open(format!("/dev/{device}"))?;
    let path = format!("/run/wiz/{name}.sock");
    if name == "display" {
        let peer = UnixStream::connect(path)?;
        println!("OW_DIRECT_PORT {name}");
        return relay(port, peer);
    }
    let listener = UnixListener::bind(&path)?;
    println!("OW_DIRECT_PORT {name}");
    // With no requested events poll still reports a host hangup before accept.
    let result = (|| {
        let (p, s) = wait(&port, 0, &listener, IN)?;
        if p & CLOSED != 0 || s & IN == 0 {
            return Ok(());
        }
        let (peer, _) = listener.accept()?;
        drop(listener);
        relay(port, peer)
    })();
    let _ = fs::remove_file(path);
    result
}

fn main() -> io::Result<()> {
    let mut args = std::env::args().skip(1);
    let name = args.next().unwrap_or_default();
    let id = match (name.as_str(), args.next()) {
        ("display", None) => 1,
        ("windows", None) => 2,
        ("surfaces", None) => 3,
        ("macos", None) => 4,
        ("video", None) => 5,
        _ => {
            return Err(io::Error::new(
                ErrorKind::InvalidInput,
                "expected one desktop channel",
            ));
        }
    };
    let result = run(&name, id);
    println!("OW_DIRECT_CLOSED {name}");
    match result {
        Err(e) if matches!(e.kind(), ErrorKind::BrokenPipe | ErrorKind::ConnectionReset) => Ok(()),
        other => other,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::fd::OwnedFd;
    use std::time::Duration;

    #[test]
    fn duplex_binary_and_host_eof() -> io::Result<()> {
        let (mut host, port) = UnixStream::pair()?;
        let (mut client, peer) = UnixStream::pair()?;
        port.set_nonblocking(true)?;
        let timeout = Some(Duration::from_secs(3));
        for stream in [&host, &client] {
            stream.set_read_timeout(timeout)?;
            stream.set_write_timeout(timeout)?;
        }
        let worker = std::thread::spawn(move || relay(File::from(OwnedFd::from(port)), peer));
        let frame: Vec<u8> = (0..=255).cycle().take(100_003).collect();
        let mut received = vec![0; frame.len()];
        host.write_all(&frame)?;
        client.read_exact(&mut received)?;
        assert_eq!(frame, received);
        client.write_all(b"\0\xff\r\n")?;
        host.read_exact(&mut received[..4])?;
        assert_eq!(&received[..4], b"\0\xff\r\n");
        drop(host);
        assert_eq!(client.read(&mut received)?, 0);
        worker.join().unwrap()
    }
}
