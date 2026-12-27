//! Optional Linux PID 1 preflight. Read only the two synthetic files, then
//! hand PID 1 to the same OsWiz init used by the normal Linux control.
use std::io::{self, Write};
use std::os::unix::process::CommandExt;
use std::process::{self, Command};

fn check(tool: &str, args: &[&str], expected: &[u8]) -> io::Result<()> {
    let output = Command::new(tool)
        .args(args)
        .env_clear()
        .gid(1000)
        .uid(1000)
        .output()?;
    if !output.status.success() || output.stdout != expected {
        return Err(io::Error::other(format!(
            "readback failed for {tool}: {}",
            String::from_utf8_lossy(&output.stderr)
        )));
    }
    Ok(())
}

unsafe extern "C" {
    fn mount(
        source: *const i8,
        target: *const i8,
        kind: *const i8,
        flags: u64,
        data: *const u8,
    ) -> i32;
    fn umount(target: *const i8) -> i32;
}

fn main() -> io::Result<()> {
    if process::id() != 1 || !std::path::Path::new("/etc/oswiz-lab").is_file() {
        return Err(io::Error::other("only for the diskless OsWiz lab"));
    }
    // SAFETY: fixed static C strings and no data pointer. Only PID 1 in the
    // private Linux guest needs procfs for the NTFS reader's mount checks.
    if unsafe {
        mount(
            c"proc".as_ptr(),
            c"/proc".as_ptr(),
            c"proc".as_ptr(),
            14,
            std::ptr::null(),
        )
    } != 0
    {
        return Err(io::Error::last_os_error());
    }
    check(
        "/bin/debugfs",
        &["-R", "cat /identity.txt", "/linux.raw"],
        b"OsWiz Linux private marker\n",
    )?;
    check(
        "/bin/ntfscat",
        &["/windows.raw", "/identity.txt"],
        b"OsWiz Windows private marker\n",
    )?;
    for (name, length) in [("Notes.txt", 21), ("Pattern.bin", 1537)] {
        let original = std::fs::read(format!("/shared/Projects/{name}"))?;
        if original.len() != length {
            return Err(io::Error::other("unexpected source length"));
        }
        check(
            "/bin/mtype",
            &["-i", "/project.fat", &format!("::/PROJECTS/{name}")],
            &original,
        )?;
    }
    println!("OSWIZ_FOLDER_OK notes=21 pattern=1537 reader=mtype");
    // SAFETY: fixed mount point created above. Normal init mounts its own procfs.
    if unsafe { umount(c"/proc".as_ptr()) } != 0 {
        return Err(io::Error::last_os_error());
    }
    println!("OSWIZ_STORAGE_OK ext4=linux ntfs=windows uid=1000");
    io::stdout().flush()?;
    Err(Command::new("/init").exec())
}
