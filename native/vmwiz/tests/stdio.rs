//! Exercise the real Windows GUI-subsystem executable without opening a window.
use std::{
    io::Write,
    process::{Command, Stdio},
    time::{Duration, Instant},
};

#[test]
fn stdio_handshake_is_binary_and_truncated_streams_exit_quietly() {
    for mode in ["--fast-stdio", "--handoff-stdio"] {
        test_pipe(mode);
    }
}

fn test_pipe(mode: &str) {
    let banner = b"RFB 003.008\n";
    for (input, response) in [
        (&b""[..], &b""[..]),
        (b"RFB 003.003\n", b""),
        (banner, banner),
        (b"RFB 003.008\n\x01\x01", b"RFB 003.008\n\x01"),
        (b"RFB 003.008\n\x01\x01\0\0\0\0", b"RFB 003.008\n\x01\x01"),
    ] {
        let mut child = Command::new(env!("CARGO_BIN_EXE_vmwiz"))
            .arg(mode)
            .current_dir(std::env::temp_dir())
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        child.stdin.take().unwrap().write_all(input).unwrap();
        let start = Instant::now();
        while child.try_wait().unwrap().is_none() {
            if start.elapsed() > Duration::from_secs(5) {
                let _ = child.kill();
                let _ = child.wait();
                panic!("viewer did not exit on EOF");
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        let output = child.wait_with_output().unwrap();
        assert_eq!(output.status.code(), Some(1));
        assert_eq!(output.stdout, response);
        assert!(output.stderr.is_empty());
    }
}
