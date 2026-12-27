//! Single-use KernelWiz guests behind upstream TermWiz launch profiles.
//! Accept only the reviewed read-only files in this bundle, never an arbitrary path.
use std::{
    env, fs,
    io::{self, Write},
    path::Path,
    process::{Command, Stdio},
};

struct Program {
    id: &'static str,
    kind: &'static str,
    file: &'static str,
    title: &'static str,
}
const APPS: [Program; 3] = [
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
];

fn report<'a>(serial: &'a [u8], kind: &str, size: u64) -> Option<&'a str> {
    let output = std::str::from_utf8(serial).ok()?;
    let (meta, data) = output.split_once("MODULE_OUTPUT ")?;
    if !meta.contains(&format!("\r\nMODULE_START {kind} size={size} ring=3\r\n")) {
        return None;
    }
    let (length, data) = data.split_once("\r\n")?;
    let length: usize = length.parse().ok()?;
    if !(1..=2048).contains(&length) || data.get(length..)? != "\r\nMODULE_DONE 0x100\r\n" {
        return None;
    }
    let value = data.get(..length)?;
    value
        .bytes()
        .all(|b| matches!(b, b'\t' | b'\n' | 32..=126))
        .then_some(value)
}

fn boot(app: &Program) -> io::Result<String> {
    let root = env::current_exe()?
        .parent()
        .unwrap()
        .parent()
        .unwrap()
        .join("lib/kernelwiz");
    let size = fs::metadata(root.join(app.file))?.len();
    // Bound the wall time separately from the kernel's task watchdog.
    // No disk, network, display, clipboard, host console input or guest OS image.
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
            "64",
            "-smp",
            "1",
            "-accel",
            "tcg",
            "-cpu",
            "Nehalem",
            "-device",
            "isa-debug-exit,iobase=0xf4,iosize=4",
            "-kernel",
            "kernelwiz.bin",
            "-initrd",
            app.file,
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
    let app = APPS
        .iter()
        .find(|app| app.id == id)
        .ok_or_else(|| io::Error::other("Usage: runwiz linux | windows | mac"))?;
    let mut input = String::new();
    loop {
        println!(
            "\x1b[1;36m{}  /  {}  /  KernelWiz x86-64 (QEMU TCG)\x1b[0m",
            app.title, app.file
        );
        let result = boot(app);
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
                _ => {}
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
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
