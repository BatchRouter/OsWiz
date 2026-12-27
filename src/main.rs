use std::ffi::CStr;
use std::fs;
use std::io::{self, Write};
use std::os::unix::process::CommandExt;
use std::process::{self, Command};
use std::ptr;

const USER: u32 = 1000;
const WINE: &str = "/usr/lib/wine/wine64";

fn main() -> io::Result<()> {
    if std::env::args_os().nth(1).as_deref() == Some("native".as_ref()) {
        // SAFETY: geteuid has no preconditions.
        if unsafe { libc::geteuid() } != USER {
            return Err(io::Error::other("expected an unprivileged user"));
        }
        println!("OSWIZ_ELF_OK uid={USER}");
        return Ok(());
    }
    if process::id() != 1 || !std::path::Path::new("/etc/oswiz-lab").is_file() {
        return Err(io::Error::other("only run as PID 1 in the OsWiz lab image"));
    }
    for (name, path) in [
        (c"proc", c"/proc"),
        (c"sysfs", c"/sys"),
        (c"devtmpfs", c"/dev"),
    ] {
        mount(name, path)?;
    }
    let args = fs::read_to_string("/proc/cmdline")?;
    let mode = boot_mode(&args)?;
    println!("OsWiz 0.0.1  /  x86-64 Linux  /  RAM only");
    status()?;
    let result = run(mode);
    if let Err(e) = result {
        eprintln!("OSWIZ_FAIL {e}");
    } else {
        println!("OSWIZ_DONE");
    }
    io::stdout().flush()?;
    // SAFETY: this path is restricted to our explicitly marked lab boot.
    unsafe { libc::reboot(libc::RB_POWER_OFF) };
    Err(io::Error::last_os_error())
}

#[derive(Debug, PartialEq)]
enum Mode {
    Console,
    Smoke,
    Windows,
}

fn boot_mode(args: &str) -> io::Result<Mode> {
    let mut modes = args
        .split_ascii_whitespace()
        .filter_map(|s| s.strip_prefix("oswiz.mode="));
    match (modes.next(), modes.next()) {
        (Some("console"), None) => Ok(Mode::Console),
        (Some("smoke"), None) => Ok(Mode::Smoke),
        (Some("windows"), None) => Ok(Mode::Windows),
        _ => Err(io::Error::other("missing, duplicate or invalid lab mode")),
    }
}

fn mount(name: &CStr, path: &CStr) -> io::Result<()> {
    // SAFETY: static, NUL-terminated arguments. These filesystems require no data.
    let rc = unsafe {
        libc::mount(
            name.as_ptr(),
            path.as_ptr(),
            name.as_ptr(),
            libc::MS_NOSUID,
            ptr::null(),
        )
    };
    if rc != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

fn status() -> io::Result<()> {
    let kernel = fs::read_to_string("/proc/sys/kernel/osrelease")?;
    let uptime = fs::read_to_string("/proc/uptime")?;
    println!(
        "kernel={} uptime_s={}",
        kernel.trim(),
        uptime.split_whitespace().next().unwrap_or("?")
    );
    for line in fs::read_to_string("/proc/meminfo")?.lines() {
        if line.starts_with("MemTotal:") || line.starts_with("MemAvailable:") {
            println!("{line}");
        }
    }
    Ok(())
}

fn check(windows: bool) -> io::Result<()> {
    let (binary, arg, marker, code) = if windows {
        (WINE, "/event.exe", "OSWIZ_PE_EVENT_OK", 37)
    } else {
        ("/init", "native", "OSWIZ_ELF_OK uid=1000", 0)
    };
    let mut cmd = Command::new(binary);
    cmd.arg(arg)
        .env_clear()
        .env("HOME", "/home/lab")
        .env("PATH", "/usr/bin")
        .env("WINEPREFIX", "/home/lab/.wine")
        .env("WINEDEBUG", "-all")
        .env("WINEDLLOVERRIDES", "winemenubuilder.exe,mscoree,mshtml=")
        .stderr(process::Stdio::inherit())
        .current_dir("/home/lab")
        .gid(USER)
        .uid(USER);
    let output = cmd.output()?;
    if !matches_result(&output.stdout, output.status.code(), marker, code) {
        return Err(io::Error::other(format!(
            "{binary} unexpected result {}",
            output.status
        )));
    }
    println!("{marker} exit={code}");
    Ok(())
}

fn matches_result(stdout: &[u8], code: Option<i32>, marker: &str, expected: i32) -> bool {
    code == Some(expected)
        && (stdout
            .strip_suffix(b"\r\n")
            .or_else(|| stdout.strip_suffix(b"\n"))
            == Some(marker.as_bytes()))
}

fn run(mode: Mode) -> io::Result<()> {
    check(false)?;
    println!("OSWIZ_READY");
    match mode {
        Mode::Smoke => return Ok(()),
        Mode::Windows => return check(true),
        Mode::Console => {}
    }
    println!("Commands: status, native, poweroff");
    loop {
        print!("oswiz> ");
        io::stdout().flush()?;
        let mut line = String::new();
        if io::stdin().read_line(&mut line)? == 0 {
            break;
        }
        match line.trim() {
            "status" => status()?,
            "native" => check(false)?,
            "poweroff" => break,
            _ => println!("Commands: status, native, poweroff"),
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn exact_mode_only() {
        assert_eq!(
            boot_mode("quiet oswiz.mode=windows\n").unwrap(),
            Mode::Windows
        );
        assert_eq!(boot_mode("oswiz.mode=smoke").unwrap(), Mode::Smoke);
        assert_eq!(boot_mode("oswiz.mode=console").unwrap(), Mode::Console);
        for bad in [
            "",
            "noswiz.mode=windows",
            "oswiz.mode=",
            "oswiz.mode=smoke oswiz.mode=console",
        ] {
            assert!(boot_mode(bad).is_err());
        }
    }
    #[test]
    fn require_exact_output_and_exit() {
        assert!(matches_result(b"OK\r\n", Some(37), "OK", 37));
        assert!(matches_result(b"OK\n", Some(37), "OK", 37));
        assert!(!matches_result(b"OK\n", Some(0), "OK", 37));
        assert!(!matches_result(b"OK\n", None, "OK", 37));
        assert!(!matches_result(b"NOT OK\n", Some(37), "OK", 37));
        assert!(!matches_result(b"OK\nOK\n", Some(37), "OK", 37));
    }
}
