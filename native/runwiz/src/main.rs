//! Single-use KernelWiz guests behind upstream TermWiz launch profiles.
//! Accept only the reviewed read-only files in this bundle, never an arbitrary path.
use std::{
    env, fs,
    io::{self, Read, Write},
    net::Shutdown,
    os::unix::net::UnixStream,
    path::Path,
    process::{Command, Stdio},
    time::Duration,
};

struct Program {
    id: &'static str,
    kind: &'static str,
    file: &'static str,
    title: &'static str,
}
const APPS: [Program; 5] = [
    Program {
        id: "hwz",
        kind: "Linux",
        file: "hwz.tar",
        title: "HashWiz CLI",
    },
    Program {
        id: "linux",
        kind: "Linux",
        file: "linux.elf",
        title: "Prime numbers",
    },
    Program {
        id: "windows",
        kind: "Windows",
        file: "windows.exe",
        title: "Temperature converter",
    },
    Program {
        id: "mac",
        kind: "Mac",
        file: "macos.macho",
        title: "Calendar",
    },
    Program {
        id: "busybox",
        kind: "Linux",
        file: "busybox",
        title: "Alpine BusyBox",
    },
];

/// The module command line is data for QEMU, never a host shell string.
/// Permit only numeric applet arguments, with small bounded outputs.
fn applet(input: &str) -> Option<String> {
    let parts: Vec<_> = input.split_ascii_whitespace().collect();
    let (name, args) = parts.split_first()?;
    let numbers: Vec<u32> = args
        .iter()
        .map(|arg| {
            if arg.len() > 9 || !arg.bytes().all(|b| b.is_ascii_digit()) {
                return None;
            }
            arg.parse().ok()
        })
        .collect::<Option<_>>()?;
    match (*name, numbers.as_slice()) {
        ("cal", [1..=12, 1..=9999]) | ("seq", [1..=200]) => (),
        ("factor", values) if (1..=8).contains(&values.len()) && !values.contains(&0) => (),
        _ => return None,
    }
    let mut command = name.to_string();
    for number in numbers {
        command.push_str(&format!(" {number}"));
    }
    Some(command)
}

fn report<'a>(serial: &'a [u8], kind: &str, size: u64) -> Option<&'a str> {
    let output = std::str::from_utf8(serial).ok()?;
    let (meta, data) = output.split_once("MODULE_OUTPUT ")?;
    if !meta.contains(&format!("\r\nMODULE_START {kind} size={size} ring=3\r\n")) {
        return None;
    }
    let (length, data) = data.split_once("\r\n")?;
    let length: usize = length.parse().ok()?;
    if !(1..=4096).contains(&length) || data.get(length..)? != "\r\nMODULE_DONE 0x100\r\n" {
        return None;
    }
    let value = data.get(..length)?;
    value
        .bytes()
        .all(|b| matches!(b, b'\t' | b'\n' | 32..=126))
        .then_some(value)
}

fn hardware(app: &Program, args: &str, size: u64) -> io::Result<String> {
    let mut pipe = UnixStream::connect("/output/whp.sock")?;
    pipe.set_read_timeout(Some(Duration::from_secs(16)))?;
    pipe.set_write_timeout(Some(Duration::from_secs(2)))?;
    writeln!(pipe, "{}{}", app.id, args)?;
    pipe.shutdown(Shutdown::Write)?;
    let mut data = Vec::new();
    pipe.take(16385).read_to_end(&mut data)?;
    if data.len() > 16384 {
        return Err(io::Error::other("WHP serial limit exceeded"));
    }
    report(&data, app.kind, size)
        .map(str::to_owned)
        .ok_or_else(|| io::Error::other("WHP guest did not return a complete report"))
}

fn boot(app: &Program, args: &str, whp: bool) -> io::Result<String> {
    let root = env::current_exe()?
        .parent()
        .unwrap()
        .parent()
        .unwrap()
        .join("lib/kernelwiz");
    let size = fs::metadata(root.join(app.file))?.len();
    if whp {
        return hardware(app, args, size);
    }
    // Bound the wall time separately from the kernel's task watchdog.
    // No disk, network, display, clipboard, host console input or guest OS image.
    let dynamic = app.id == "hwz" && size > 2 * 1024 * 1024;
    let response = Command::new("/usr/bin/timeout")
        .current_dir(&root)
        .env_clear()
        .env("LD_LIBRARY_PATH", root.join("lib"))
        .env("QEMU_MODULE_DIR", root.join("lib"))
        .args([
            "-k",
            "2",
            "15",
            "./qemu",
            "-L",
            "firmware",
            "-bios",
            "firmware/bios-256k.bin",
            "-no-user-config",
            "-nodefaults",
            "-no-reboot",
            "-display",
            "none",
            "-serial",
            "stdio",
            "-monitor",
            "none",
            "-nic",
            "none",
            "-m",
            if dynamic { "192" } else { "64" },
            "-smp",
            "1",
            "-accel",
            "tcg",
            "-cpu",
            if dynamic {
                "Nehalem,+rdrand"
            } else {
                "Nehalem"
            },
            "-device",
            "isa-debug-exit,iobase=0xf4,iosize=4",
            "-kernel",
            "kernelwiz.bin",
            "-initrd",
            &format!("{}{args}", app.file),
        ])
        .stdin(Stdio::null())
        .output()?;
    if response.status.code() != Some(33) {
        return Err(io::Error::other(format!(
            "KernelWiz stopped ({})\n{}\n{}",
            response.status,
            String::from_utf8_lossy(&response.stderr),
            String::from_utf8_lossy(&response.stdout)
        )));
    }
    report(&response.stdout, app.kind, size)
        .map(str::to_owned)
        .ok_or_else(|| io::Error::other("KernelWiz did not return a complete report"))
}

fn save(app: &Program, text: &str) -> io::Result<()> {
    let dir = Path::new("/home/wiz/Documents");
    let file = dir.join(format!("KernelWiz-{}.txt", app.id));
    fs::File::create_new(&file)?.write_all(text.as_bytes())?;
    println!("Saved {}", file.display());
    Ok(())
}

fn main() -> io::Result<()> {
    let id = env::args().nth(1).unwrap_or_default();
    if matches!(id.as_str(), "xeyes" | "xcalc") {
        let mut channel = UnixStream::connect(format!("/output/{id}.sock"))?;
        channel.write_all(&[1])?;
        let mut ack = [0];
        channel.read_exact(&mut ack)?;
        if ack != [1] {
            return Err(io::Error::other("KernelWiz display stopped"));
        }
        return Ok(());
    }
    let app = APPS
        .iter()
        .find(|app| app.id == id)
        .ok_or_else(|| io::Error::other("Usage: runwiz linux | windows | mac | busybox | hwz"))?;
    let whp = match env::var("OSWIZ_ACCEL").as_deref() {
        Ok("whp") => true,
        Ok("tcg") | Err(env::VarError::NotPresent) => false,
        _ => return Err(io::Error::other("Unknown guest CPU")),
    };
    let cpu = if whp { "WHP hardware" } else { "QEMU TCG" };
    let mut input = String::new();
    let mut args = if app.id == "busybox" {
        " cal 12 2026".to_owned()
    } else if app.id == "hwz" {
        " hash --jobs 1 message.txt empty.txt".to_owned()
    } else {
        String::new()
    };
    loop {
        println!(
            "\x1b[1;36m{}  /  {}  /  KernelWiz x86-64 ({cpu})\x1b[0m",
            app.title,
            format_args!("{}{args}", if app.id == "hwz" { "hwz" } else { app.file })
        );
        let result = boot(app, &args, whp);
        if app.id == "busybox" {
            println!("Try a command and press Enter. Examples  cal 1 2027   factor 65535   seq 10");
        } else if app.id == "hwz" {
            println!(
                "Read-only guest files. Type blake3 or sha256 for both samples, self for the executable."
            );
        }
        match &result {
            Ok(text) => print!("{text}"),
            Err(error) => println!("Launch failed. {error}"),
        }
        loop {
            print!("\n[R] Run again    [S] Save in Documents    [Q] Quit    > ");
            io::stdout().flush()?;
            input.clear();
            if io::stdin().read_line(&mut input)? == 0 {
                return Ok(());
            }
            match input.trim().to_ascii_lowercase().as_str() {
                "r" => break,
                "q" => return Ok(()),
                "s" => match &result {
                    Ok(text) => {
                        if let Err(e) = save(app, text) {
                            println!("Cannot save. {e}");
                        }
                    }
                    Err(_) => println!("No report to save."),
                },
                name if app.id == "hwz" => {
                    args = match name {
                        "blake3" => " hash --jobs 1 message.txt empty.txt",
                        "sha256" => " hash --jobs 1 --algorithm sha256 message.txt empty.txt",
                        "self" => " hash --jobs 1 --algorithm sha256 hwz",
                        _ => {
                            println!("Choose blake3, sha256 or self.");
                            continue;
                        }
                    }
                    .to_owned();
                    break;
                }
                _ if app.id == "busybox" => {
                    if let Some(command) = applet(&input) {
                        args = format!(" {command}");
                        break;
                    }
                    println!("Use cal MONTH YEAR, factor NUMBER or seq 1..200");
                }
                _ => {}
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bounded_applets_only() {
        assert_eq!(applet("cal 02 2027").as_deref(), Some("cal 2 2027"));
        assert_eq!(applet("factor 10 101").as_deref(), Some("factor 10 101"));
        for bad in [
            "seq 201",
            "seq -1",
            "cal 14 2027",
            "factor 0",
            "seq 2,abc",
            "sh",
            "factor $HOME",
            "seq 5;ls",
            "seq 2 2",
            "cal 0 0",
        ] {
            assert!(applet(bad).is_none());
        }
    }
    #[test]
    fn only_display_a_complete_successful_run() {
        let run = "\r\nMODULE_START Linux size=50 ring=3\r\nMODULE_OUTPUT 3\r\nok\n\r\nMODULE_DONE 0x100\r\n";
        assert_eq!(report(run.as_bytes(), "Linux", 50), Some("ok\n"));
        assert_eq!(report(run.as_bytes(), "Windows", 50), None);
        assert_eq!(report(run.as_bytes(), "Linux", 51), None);
        for bad in [
            run.replace("0x100", "0x401"),
            run.replace("ok", "\x1b["),
            run.replace("3\r\nok", "8\r\nok"),
            format!("{run}extra"),
        ] {
            assert!(report(bad.as_bytes(), "Linux", 50).is_none());
        }
    }
}
