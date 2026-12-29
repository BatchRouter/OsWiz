//! Windows side of the isolated VLC proof. No peer-supplied path, PID or key.
#![windows_subsystem = "windows"]
use std::ffi::c_void;
use std::fs::{File, OpenOptions};
use std::io::{self, Read, Write};
use std::os::windows::fs::OpenOptionsExt;
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};
use std::{fs, ptr, thread};

type Handle = *mut c_void;
unsafe extern "C" {
    fn vlc_stage() -> i32;
    fn vlc_frame(pid: u32, buffer: *mut u8, target: *mut Handle) -> i32;
    fn vlc_toggle(pid: u32, target: Handle) -> i32;
}
#[link(name = "user32")]
unsafe extern "system" {
    fn SetProcessDPIAware() -> i32;
}

fn invalid() -> io::Error {
    io::Error::other("invalid sample session")
}

fn header(magic: &[u8; 4], seq: u32, w: u16, h: u16) -> [u8; 12] {
    let mut bytes = [0; 12];
    bytes[..4].copy_from_slice(magic);
    bytes[4..8].copy_from_slice(&seq.to_le_bytes());
    bytes[8..10].copy_from_slice(&w.to_le_bytes());
    bytes[10..].copy_from_slice(&h.to_le_bytes());
    bytes
}

fn control(port: &mut File) -> io::Result<[u8; 4]> {
    let mut buf = [0; 4];
    port.read_exact(&mut buf)?;
    Ok(buf)
}

// Pack each run of 1..=256 pixels as B, G, R, repeat-minus-one. This
// preserves the sample exactly and never sends the unused byte from GDI.
fn encode(pixels: &[u8], out: &mut Vec<u8>) {
    out.clear();
    for pixel in pixels.as_chunks::<4>().0 {
        let n = out.len();
        if n > 0 && out[n - 1] < 255 && out[n - 4..n - 1] == pixel[..3] {
            out[n - 1] += 1;
        } else {
            out.extend_from_slice(&[pixel[0], pixel[1], pixel[2], 0]);
        }
    }
}

fn stream(port: &mut File, log: &mut File, child: &mut Child) -> io::Result<u32> {
    let mut pixels = vec![0u8; 960 * 540 * 4];
    let mut runs = Vec::with_capacity(pixels.len());
    let mut count = 0;
    let start = Instant::now();
    let mut last = start;
    let mut retries = 0u32;
    while child.try_wait()?.is_none() {
        if start.elapsed() >= Duration::from_secs(125) {
            return Err(invalid());
        }
        let mut target = ptr::null_mut();
        // SAFETY: the C side writes exactly one 960x540 top-down BGRX image
        // and returns a handle for this process only. Neither pointer escapes.
        match unsafe { vlc_frame(child.id(), pixels.as_mut_ptr(), &mut target) } {
            0 => {
                retries += 1;
                if count == 0 && retries.is_multiple_of(200) {
                    writeln!(log, "OW_VIDEO_WAIT {}", unsafe { vlc_stage() })?;
                }
                thread::sleep(Duration::from_millis(20));
                continue;
            }
            1 => {}
            _ => return Err(invalid()),
        }
        if count == 0 {
            writeln!(log, "OW_VIDEO_OWNED")?;
        }
        count += 1;
        encode(&pixels, &mut runs);
        port.write_all(&header(b"WZVR", count, 960, 540))?;
        port.write_all(&(runs.len() as u32).to_le_bytes())?;
        // Bound the scatter/gather request and amortize synchronous exits.
        for part in runs.chunks(32 * 1024) {
            port.write_all(part)?;
        }
        match &control(port)? {
            b"NEXT" => {}
            b"PAUS" => {
                // SAFETY: verified again against our child before posting Space.
                let ok = unsafe { vlc_toggle(child.id(), target) };
                writeln!(log, "OW_VIDEO_TOGGLE {ok}")?;
            }
            b"STOP" => return Ok(0),
            _ => return Err(invalid()),
        }
        thread::sleep(Duration::from_millis(16).saturating_sub(last.elapsed()));
        last = Instant::now();
    }
    if !child.wait()?.success() || count == 0 {
        return Err(invalid());
    }
    port.write_all(&header(b"WZVE", count + 1, 0, 0))?;
    Ok(count)
}

fn run(log: &mut File) -> io::Result<()> {
    writeln!(log, "OW_VIDEO_BOOT")?;
    // SAFETY: called before any window access. A manifest can also set this.
    unsafe { SetProcessDPIAware() };
    // Same exact vioserial name and exclusive access as the classic provider.
    // The host gives this dedicated preview one port and waits for WVR1.
    let until = Instant::now() + Duration::from_secs(10);
    let mut port = loop {
        match OpenOptions::new()
            .read(true)
            .write(true)
            .share_mode(0)
            .open(r"\\.\org.oswiz.windows.0")
        {
            Ok(port) => break port,
            Err(_) if Instant::now() < until => thread::sleep(Duration::from_millis(250)),
            Err(e) => {
                writeln!(log, "OW_VIDEO_NO_PORT")?;
                return Err(e);
            }
        }
    };
    port.write_all(b"WVR1")?;
    writeln!(log, "OW_VIDEO_READY")?;
    if &control(&mut port)? != b"PLAY" {
        return Err(invalid());
    }
    let root = std::env::temp_dir().join("OsWizVideo");
    fs::create_dir(&root)?;
    let result = root.join("stats");
    let trace = root.join("player.log");
    let mut child = Command::new(r"E:\vlc.exe")
        .current_dir(&root)
        .env("OSWIZ_VLC_RESULT", &result)
        .args([
            "--ignore-config",
            "--fullscreen",
            "--no-qt-fs-controller",
            "--vout=wingdi",
            "--no-qt-privacy-ask",
            "--no-one-instance",
            "--stats",
            "--extraintf=luaintf",
            "--lua-intf=owprobe",
            "--no-play-and-exit",
            "--no-play-and-pause",
            "--no-repeat",
            "--no-loop",
            "--no-video-title-show",
            "--no-audio",
            "--no-metadata-network-access",
            "--avcodec-hw=none",
            "--codec=avcodec",
            "--file-logging",
            "-vvv",
        ])
        .arg(format!("--logfile={}", trace.display()))
        .arg(r"E:\video.mp4")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()?;
    writeln!(log, "OW_VIDEO_STARTED")?;
    let outcome = stream(&mut port, log, &mut child);
    if child.try_wait()?.is_none() {
        let _ = child.kill();
        child.wait()?;
    }
    let count = outcome?;
    if count == 0 {
        writeln!(log, "OW_VIDEO_CLOSED")?;
        return Ok(());
    }
    let stats = fs::read_to_string(result)?;
    let trace = fs::read_to_string(trace)?;
    let line = stats.lines().last().ok_or_else(invalid)?;
    if !line.starts_with("DONE decoded=")
        || line.len() > 128
        || !line
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b" =_".contains(&c))
        || !trace.contains("EOF reached")
        || !trace.contains("using video decoder module \"avcodec\"")
        || !trace.contains("using vout display module \"wingdi\"")
    {
        return Err(invalid());
    }
    writeln!(log, "{line}")?;
    writeln!(log, "OW_VIDEO_COMPLETE {count}")
}

fn main() -> io::Result<()> {
    if std::env::args_os().skip(1).ne(["--guest-sample"])
        || !std::env::current_exe()?
            .as_os_str()
            .eq_ignore_ascii_case(Path::new(r"E:\OWVIDEO.EXE").as_os_str())
    {
        return Err(invalid());
    }
    let mut log = OpenOptions::new().write(true).open(r"\\.\COM1")?;
    let result = run(&mut log);
    if result.is_err() {
        let _ = writeln!(log, "OW_VIDEO_FAILED");
    }
    result
}

#[test]
fn lossless_bgr_bounded_runs() {
    let mut pixels = [1, 2, 3, 0].repeat(257);
    pixels[7] = 77;
    pixels.extend([2, 3, 4, 99]);
    let mut out = vec![42];
    encode(&pixels, &mut out);
    assert_eq!(out, [1, 2, 3, 255, 1, 2, 3, 0, 2, 3, 4, 0]);
    encode(&[8, 7, 6, 1, 7, 6, 5, 1], &mut out);
    assert_eq!(out, [8, 7, 6, 0, 7, 6, 5, 0]);
}
