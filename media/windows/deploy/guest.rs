//! Single-use deployment helper for a fresh OsWiz lab VM, run only inside WinPE.
//! No target arguments. The guest must see its named port, tools, DVD and
//! per-boot disk marker before it can even launch DiskPart.
use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Write};
use std::os::windows::io::AsRawHandle;
use std::path::{Path, PathBuf};
use std::process::Command;

const BYTES: u64 = 64 << 30;
const ROOT: &str = r"X:\Windows\System32";

fn reject(s: &str) -> io::Error {
    io::Error::other(s)
}
fn matches_disk(first: &[u8], length: u64, ticket: &[u8]) -> bool {
    length == BYTES
        && first.len() == 4096
        && ticket.len() == 32
        && ticket.iter().all(u8::is_ascii_hexdigit)
        && &first[..32] == ticket
        && first[32..].iter().all(|v| *v == 0)
}

#[link(name = "kernel32")]
extern "system" {
    fn DeviceIoControl(
        handle: *mut std::ffi::c_void,
        code: u32,
        input: *mut u8,
        len: u32,
        result: *mut u64,
        size: u32,
        got: *mut u32,
        overlapped: *mut u8,
    ) -> i32;
}

fn verify(tools: &Path) -> io::Result<()> {
    let ticket = fs::read(tools.join("ONCE.ID"))?;
    let mut disk = File::open(r"\\.\PhysicalDrive0")?;
    let mut size = 0;
    let mut got = 0;
    // IOCTL_DISK_GET_LENGTH_INFO. Never open a physical device for writing.
    let ok = unsafe {
        DeviceIoControl(
            disk.as_raw_handle(),
            0x7405c,
            std::ptr::null_mut(),
            0,
            &mut size,
            8,
            &mut got,
            std::ptr::null_mut(),
        )
    };
    if ok == 0 || got != 8 {
        return Err(reject("Cannot verify target size"));
    }
    let mut first = [0; 4096];
    disk.read_exact(&mut first)?;
    if !matches_disk(&first, size, &ticket) {
        return Err(reject("Unexpected VM disk or marker"));
    }
    for path in [r"S:\", r"W:\", r"R:\"] {
        if Path::new(path).exists() {
            return Err(reject("Drive letter is already in use"));
        }
    }
    Ok(())
}

fn execute(exe: &str, args: &[&str]) -> io::Result<()> {
    let status = Command::new(Path::new(ROOT).join(exe))
        .args(args)
        .status()?;
    if !status.success() {
        return Err(reject(&format!("{exe} returned {status}")));
    }
    Ok(())
}

fn stage(wire: &mut File, label: &str) -> io::Result<()> {
    println!("OsWiz {label}");
    writeln!(wire, "{label}")
}

fn deploy(tools: &Path, wire: &mut File) -> io::Result<()> {
    let images: Vec<_> = (b'D'..=b'H')
        .map(|l| PathBuf::from(format!(r"{}:\sources\install.esd", l as char)))
        .filter(|p| p.is_file())
        .collect();
    if images.len() != 1 {
        return Err(reject("Expected one Tiny11 DVD"));
    }
    let image = format!("/ImageFile:{}", images[0].display());
    let layout = tools.join("LAYOUT.TXT");
    let driver = format!("/Driver:{}", tools.join("VIOSER.INF").display());
    stage(wire, "CHECK")?;
    verify(tools)?;
    stage(wire, "PARTITION")?;
    execute(
        "diskpart.exe",
        &["/s", layout.to_str().ok_or_else(|| reject("layout path"))?],
    )?;
    fs::create_dir(r"W:\Work")?;
    stage(wire, "APPLY")?;
    execute(
        "dism.exe",
        &[
            "/Apply-Image",
            &image,
            "/Index:1",
            r"/ApplyDir:W:\",
            r"/ScratchDir:W:\Work",
            "/Compact",
            "/CheckIntegrity",
        ],
    )?;
    if !Path::new(r"W:\Windows\System32\winload.efi").is_file() {
        return Err(reject("Missing Windows loader"));
    }
    stage(wire, "DRIVER")?;
    execute(
        "dism.exe",
        &[
            r"/Image:W:\",
            r"/ScratchDir:W:\Work",
            "/Add-Driver",
            &driver,
        ],
    )?;
    stage(wire, "PROFILE")?;
    fs::create_dir_all(r"W:\Windows\Panther")?;
    let profile = fs::read(tools.join("PROFILE.XML"))?;
    let mut answer = OpenOptions::new()
        .create_new(true)
        .write(true)
        .open(r"W:\Windows\Panther\unattend.xml")?;
    answer.write_all(&profile)?;
    answer.sync_all()?;
    drop(answer);
    stage(wire, "BOOT")?;
    execute("bcdboot.exe", &[r"W:\Windows", "/s", "S:", "/f", "UEFI"])?;
    for item in [r"S:\EFI\Boot\bootx64.efi", r"S:\EFI\Microsoft\Boot\BCD"] {
        if !Path::new(item).is_file() {
            return Err(reject("Missing EFI boot files"));
        }
    }
    stage(wire, "RECOVERY")?;
    fs::create_dir_all(r"R:\Recovery\WindowsRE")?;
    fs::copy(
        r"W:\Windows\System32\Recovery\Winre.wim",
        r"R:\Recovery\WindowsRE\Winre.wim",
    )?;
    execute(
        r"W:\Windows\System32\reagentc.exe",
        &[
            "/Setreimage",
            "/Path",
            r"R:\Recovery\WindowsRE",
            "/Target",
            r"W:\Windows",
        ],
    )?;
    stage(wire, "READY")
}

fn main() -> io::Result<()> {
    if std::env::args_os().count() != 1
        || !std::env::var("SystemRoot")
            .unwrap_or_default()
            .eq_ignore_ascii_case(r"X:\Windows")
        || !Path::new(ROOT).join("wpeutil.exe").is_file()
    {
        return Err(reject("Requires Windows PE on X:"));
    }
    let exe = std::env::current_exe()?;
    let tools = exe
        .parent()
        .ok_or_else(|| reject("Missing deployment disc"))?;
    let mut wire = OpenOptions::new()
        .read(true)
        .write(true)
        .open(r"\\.\org.oswiz.deploy.0")?;
    if let Err(error) = deploy(tools, &mut wire) {
        println!("OsWiz deployment stopped. {error}");
        let _ = stage(&mut wire, "FAILED");
        std::thread::sleep(std::time::Duration::from_secs(12));
    }
    drop(wire);
    execute("wpeutil.exe", &["Shutdown"])
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_a_fresh_matching_disk_is_eligible() {
        let mut first = [0; 4096];
        let ticket = [b'f'; 32];
        assert!(!matches_disk(&first, BYTES, &ticket));
        first[..32].copy_from_slice(&ticket);
        assert!(matches_disk(&first, BYTES, &ticket));
        assert!(!matches_disk(&first, BYTES - 1, &ticket));
        assert!(!matches_disk(&first, BYTES, &[b'd'; 32]));
        assert!(!matches_disk(&first, BYTES, &[]));
        first[512] = 1;
        assert!(!matches_disk(&first, BYTES, &ticket));
    }
}
