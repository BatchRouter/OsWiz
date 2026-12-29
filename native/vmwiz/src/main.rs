#![windows_subsystem = "windows"]
//! VMWiz. A single native window on a private display pipe. No global
//! keyboard hooks or pointer warping. Input is local to the client area.
mod rfb;
use std::{
    fs::File,
    io::{self, BufReader, Read, Write},
    os::windows::io::{AsHandle, AsRawHandle},
    os::windows::process::CommandExt,
    process::{Command, Stdio},
    ptr::{null, null_mut},
    sync::{
        Mutex, OnceLock,
        mpsc::{self, Sender},
    },
    thread,
};
use windows_sys::{
    Win32::{
        Foundation::*,
        Graphics::Gdi::*,
        Storage::FileSystem::{FILE_TYPE_PIPE, GetFileType},
        System::LibraryLoader::GetModuleHandleW,
        UI::{
            Input::KeyboardAndMouse::{ReleaseCapture, SetCapture},
            WindowsAndMessaging::*,
        },
    },
    core::w,
};

struct Display {
    pixels: Mutex<Vec<u8>>,
    dims: rfb::Size,
    damage: Mutex<Option<rfb::Damage>>,
    drag: Mutex<Option<(i32, i32)>>,
    wheel: Mutex<rfb::Wheel>,
    tx: Sender<Vec<u8>>,
    shell: bool,
}
static DISPLAY: OnceLock<Display> = OnceLock::new();
const REDRAW: u32 = WM_APP + 1;

fn keysym(vk: usize) -> Option<u32> {
    Some(match vk {
        0x41..=0x5a => vk as u32 + 32,
        0x30..=0x39 | 32 => vk as u32,
        0x60..=0x69 => vk as u32 - 0x60 + 48,
        0x70..=0x7b => 0xffbe + vk as u32 - 0x70,
        8 => 0xff08,
        9 => 0xff09,
        13 => 0xff0d,
        16 => 0xffe1,
        17 => 0xffe3,
        18 => 0xffe9,
        20 => 0xffe5,
        27 => 0xff1b,
        33 => 0xff55,
        34 => 0xff56,
        35 => 0xff57,
        36 => 0xff50,
        37 => 0xff51,
        38 => 0xff52,
        39 => 0xff53,
        40 => 0xff54,
        45 => 0xff63,
        46 => 0xffff,
        186 => 59,
        187 => 61,
        188 => 44,
        189 => 45,
        190 | 110 => 46,
        191 | 111 => 47,
        192 => 96,
        219 => 91,
        220 => 92,
        221 => 93,
        222 => 39,
        106 => 42,
        107 => 43,
        109 => 45,
        _ => return None,
    })
}
fn key(d: &Display, sym: u32, down: bool) {
    let mut v = vec![4, down as u8, 0, 0];
    v.extend(sym.to_be_bytes());
    let _ = d.tx.send(v);
}
fn pointer(d: &Display, wnd: HWND, x: i32, y: i32, buttons: u8) {
    let mut r = RECT::default();
    // SAFETY: hwnd is a live client window during this callback.
    unsafe {
        GetClientRect(wnd, &mut r);
    }
    if r.right == 0 || r.bottom == 0 {
        return;
    }
    let view = rfb::View::fit(d.dims, r.right, r.bottom);
    if !view.contains(x, y)
        && (buttons & 24 != 0 || (buttons != 0 && d.drag.lock().unwrap().is_none()))
    {
        return;
    }
    let (px, py) = view.pointer(d.dims, x, y);
    let mut msg = vec![5, buttons];
    msg.extend(px.to_be_bytes());
    msg.extend(py.to_be_bytes());
    let _ = d.tx.send(msg);
}
unsafe extern "system" fn window_proc(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    // SAFETY: Win32 supplies a live HWND and message-specific values. The shared
    // display is initialized before CreateWindow and lives for the process.
    unsafe {
        let d = DISPLAY.get().unwrap();
        match msg {
            WM_SETCURSOR if lp as u16 == HTCLIENT as u16 => {
                SetCursor(if d.shell {
                    LoadCursorW(null_mut(), IDC_ARROW)
                } else {
                    null_mut()
                });
                1
            }
            WM_LBUTTONDOWN | WM_LBUTTONUP | WM_RBUTTONDOWN | WM_RBUTTONUP | WM_MOUSEMOVE
            | WM_MBUTTONDOWN | WM_MBUTTONUP => {
                let (x, y) = (lp as i16 as i32, (lp >> 16) as i16 as i32);
                let mut area = RECT::default();
                GetClientRect(hwnd, &mut area);
                let view = rfb::View::fit(d.dims, area.right, area.bottom);
                if (!view.contains(x, y) || (msg == WM_MOUSEMOVE && rfb::buttons(wp) != 0))
                    && d.drag.lock().unwrap().is_none()
                {
                    return 0;
                }
                if matches!(msg, WM_LBUTTONDOWN | WM_RBUTTONDOWN | WM_MBUTTONDOWN) {
                    SetCapture(hwnd);
                }
                let mask = rfb::buttons(wp);
                *d.drag.lock().unwrap() = (mask != 0).then_some((x, y));
                pointer(d, hwnd, x, y, mask);
                if matches!(msg, WM_LBUTTONUP | WM_RBUTTONUP | WM_MBUTTONUP) && mask == 0 {
                    ReleaseCapture();
                }
                0
            }
            WM_MOUSEWHEEL => {
                let mut p = POINT {
                    x: lp as i16 as i32,
                    y: (lp >> 16) as i16 as i32,
                };
                ScreenToClient(hwnd, &mut p);
                let steps = d.wheel.lock().unwrap().steps((wp >> 16) as i16);
                let buttons = rfb::buttons(wp);
                for _ in 0..steps.unsigned_abs() {
                    pointer(d, hwnd, p.x, p.y, buttons | if steps > 0 { 8 } else { 16 });
                    pointer(d, hwnd, p.x, p.y, buttons);
                }
                0
            }
            WM_CAPTURECHANGED | WM_KILLFOCUS => {
                let drag = d.drag.lock().unwrap().take();
                if let Some((x, y)) = drag {
                    pointer(d, hwnd, x, y, 0);
                }
                if msg == WM_CAPTURECHANGED {
                    return 0;
                }
                *d.wheel.lock().unwrap() = rfb::Wheel::default();
                for sym in [0xffe1, 0xffe3, 0xffe9] {
                    key(d, sym, false);
                }
                0
            }
            WM_KEYDOWN | WM_KEYUP | WM_SYSKEYDOWN | WM_SYSKEYUP => {
                if let Some(sym) = keysym(wp) {
                    key(d, sym, matches!(msg, WM_KEYDOWN | WM_SYSKEYDOWN));
                }
                0
            }
            REDRAW => {
                let pending = d.damage.lock().unwrap().take();
                if let Some(region) = pending {
                    let mut area = RECT::default();
                    GetClientRect(hwnd, &mut area);
                    if area.right > 0 && area.bottom > 0 {
                        let view = rfb::View::fit(d.dims, area.right, area.bottom);
                        let rfb::Damage(x, y, right, bottom) =
                            region.client(d.dims, (view.width as usize, view.height as usize));
                        let dirty = RECT {
                            left: view.left + x as i32,
                            top: view.top + y as i32,
                            right: view.left + right as i32,
                            bottom: view.top + bottom as i32,
                        };
                        InvalidateRect(hwnd, &dirty, 0);
                    }
                }
                0
            }
            WM_PAINT => {
                let mut paint = PAINTSTRUCT::default();
                let dc = BeginPaint(hwnd, &mut paint);
                let mut r = RECT::default();
                GetClientRect(hwnd, &mut r);
                let (w, h) = (d.dims.0 as i32, d.dims.1 as i32);
                let info = BITMAPINFO {
                    bmiHeader: BITMAPINFOHEADER {
                        biSize: size_of::<BITMAPINFOHEADER>() as u32,
                        biWidth: w,
                        biHeight: -h,
                        biPlanes: 1,
                        biBitCount: 32,
                        biCompression: BI_RGB,
                        ..Default::default()
                    },
                    ..Default::default()
                };
                let view = rfb::View::fit(d.dims, r.right, r.bottom);
                if view.width != r.right || view.height != r.bottom {
                    let brush = GetStockObject(BLACK_BRUSH);
                    for bar in [
                        RECT {
                            right: r.right,
                            bottom: view.top,
                            ..Default::default()
                        },
                        RECT {
                            right: r.right,
                            top: view.top + view.height,
                            bottom: r.bottom,
                            ..Default::default()
                        },
                        RECT {
                            right: view.left,
                            bottom: r.bottom,
                            ..Default::default()
                        },
                        RECT {
                            left: view.left + view.width,
                            right: r.right,
                            bottom: r.bottom,
                            ..Default::default()
                        },
                    ] {
                        FillRect(dc, &bar, brush);
                    }
                }
                let pixels = d.pixels.lock().unwrap();
                StretchDIBits(
                    dc,
                    view.left,
                    view.top,
                    view.width,
                    view.height,
                    0,
                    0,
                    w,
                    h,
                    pixels.as_ptr().cast(),
                    &info,
                    DIB_RGB_COLORS,
                    SRCCOPY,
                );
                drop(pixels);
                EndPaint(hwnd, &paint);
                0
            }
            WM_DESTROY => {
                PostQuitMessage(0);
                0
            }
            _ => DefWindowProcW(hwnd, msg, wp, lp),
        }
    }
}
fn run() -> io::Result<()> {
    let mut args = std::env::args().skip(1);
    let profile = match (args.next().as_deref(), args.next()) {
        (None | Some("--shellwiz"), None) => "shellwiz",
        (Some("--shellwiz-gpu"), None) => "shellwiz-gpu",
        (Some("--shellwiz-whp"), None) => "shellwiz-whp",
        (Some("--kernelwiz-session"), None) => "kernelwiz-session",
        (Some("--kernelwiz-shell"), None) => "kernelwiz-shell",
        (Some("--kernelwiz"), None) => "kernelwiz",
        _ => {
            return Err(io::Error::other(
                "Usage: vmwiz [--shellwiz | --shellwiz-gpu | --shellwiz-whp | --kernelwiz-session | --kernelwiz-shell | --kernelwiz]",
            ));
        }
    };
    let root = std::env::current_dir()?;
    if !root.join("scripts/viewer.py").is_file() {
        return Err(io::Error::other("Start VMWiz in the OsWiz checkout."));
    }
    let mut child = Command::new("wsl.exe")
        .args(["-d", "Ubuntu-24.04", "--cd"])
        .arg(root)
        .args(["--", "bash", "out/gui/bridge.sh", profile])
        .creation_flags(0x08000000)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()?;
    let result = view(
        profile,
        child.stdout.take().unwrap(),
        child.stdin.take().unwrap(),
    );
    if result.is_ok() {
        let _ = child.wait();
    }
    result
}

// Duplicate inherited pipes as unbuffered files before any stdio use. In
// particular, the line buffering of stdout would delay binary input events.
fn pipe(stream: impl AsHandle + AsRawHandle) -> io::Result<File> {
    // SAFETY: GetFileType accepts any handle, including absent stdio handles.
    if unsafe { GetFileType(stream.as_raw_handle()) } != FILE_TYPE_PIPE {
        return Err(io::Error::other("Expected inherited display pipes"));
    }
    Ok(stream.as_handle().try_clone_to_owned()?.into())
}

fn fast_stdio(profile: &str) -> io::Result<()> {
    let reader = BufReader::with_capacity(64 * 1024, pipe(io::stdin())?);
    view(profile, reader, pipe(io::stdout())?)
}

fn view(
    profile: &str,
    mut reader: impl Read + Send + 'static,
    mut writer: impl Write + Send + 'static,
) -> io::Result<()> {
    let shell = profile != "kernelwiz";
    let fast = matches!(profile, "fast-stdio" | "handoff-stdio");
    let dims = rfb::handshake(&mut reader, &mut writer).map_err(|error| {
        if profile == "shellwiz-whp" {
            io::Error::other(format!(
                "WHP or D3D12 startup failed. Try --shellwiz-gpu for QEMU, or --shellwiz for software rendering. {error}"
            ))
        } else if profile == "shellwiz-gpu" {
            io::Error::other(format!(
                "GPU session failed. Try --shellwiz for software rendering. {error}"
            ))
        } else {
            error
        }
    })?;
    let (tx, rx) = mpsc::channel::<Vec<u8>>();
    DISPLAY
        .set(Display {
            pixels: Mutex::new(vec![0; dims.0 * dims.1 * 4]),
            dims,
            damage: Mutex::new(None),
            drag: Mutex::new(None),
            wheel: Mutex::default(),
            tx,
            shell,
        })
        .ok()
        .unwrap();
    let d = DISPLAY.get().unwrap();
    // SAFETY: the module and static window class last for the process. The
    // receiving message loop runs on this thread until WM_DESTROY.
    unsafe {
        SetProcessDPIAware();
        let instance = GetModuleHandleW(null());
        let class = w!("VMWizLocalDisplay");
        let wc = WNDCLASSW {
            lpfnWndProc: Some(window_proc),
            hInstance: instance,
            lpszClassName: class,
            style: CS_VREDRAW | CS_HREDRAW,
            ..Default::default()
        };
        if RegisterClassW(&wc) == 0 {
            return Err(io::Error::last_os_error());
        }
        let title = if profile == "handoff-stdio" {
            w!("OsWiz  |  ShellWiz  |  KernelWiz handoff  |  WHPX")
        } else if fast {
            w!("OsWiz  |  ShellWiz  |  GPU preview")
        } else if profile == "kernelwiz-session" {
            w!("OsWiz  |  ShellWiz session on KernelWiz  |  WHP  |  Softpipe  |  X11 via WSL 2")
        } else if profile == "kernelwiz-shell" {
            w!("OsWiz  |  ShellWiz preview on KernelWiz  |  WHP  |  Softpipe  |  X11 via WSL 2")
        } else if profile == "shellwiz-whp" {
            w!("OsWiz  |  ShellWiz on Linux (WSL 2)  |  D3D12  |  KernelWiz guests on WHP")
        } else if profile == "shellwiz-gpu" {
            w!("OsWiz  |  ShellWiz on Linux (WSL 2)  |  D3D12  |  VMWiz")
        } else if shell {
            w!("OsWiz  |  ShellWiz on Linux (WSL 2)  |  VMWiz")
        } else {
            w!("KernelWiz lab  |  OsWiz  |  VMWiz")
        };
        let mut work = RECT {
            right: GetSystemMetrics(SM_CXSCREEN),
            bottom: GetSystemMetrics(SM_CYSCREEN),
            ..Default::default()
        };
        SystemParametersInfoW(SPI_GETWORKAREA, 0, (&raw mut work).cast(), 0);
        let mut frame = RECT::default();
        AdjustWindowRect(&mut frame, WS_OVERLAPPEDWINDOW, 0);
        let (fw, fh) = (frame.right - frame.left, frame.bottom - frame.top);
        let (aw, ah) = (work.right - work.left, work.bottom - work.top);
        let view = rfb::View::fit(
            dims,
            (aw - fw).min(dims.0 as i32),
            (ah - fh).min(dims.1 as i32),
        );
        let (width, height) = (view.width + fw, view.height + fh);
        let hwnd = CreateWindowExW(
            0,
            class,
            title,
            WS_OVERLAPPEDWINDOW | WS_VISIBLE,
            work.left + (aw - width) / 2,
            work.top + (ah - height) / 2,
            width,
            height,
            null_mut(),
            null_mut(),
            instance,
            null(),
        );
        if hwnd.is_null() {
            return Err(io::Error::last_os_error());
        }
        let id = hwnd as usize;
        thread::spawn(move || {
            for msg in rx {
                if msg.is_empty() {
                    break;
                }
                if writer.write_all(&msg).is_err() {
                    if fast {
                        PostMessageW(id as HWND, WM_CLOSE, 0, 0);
                    }
                    break;
                }
            }
        });
        thread::spawn(move || {
            let _ = rfb::stream(&mut reader, &d.pixels, &d.tx, dims, |rect| {
                let mut pending = d.damage.lock().unwrap();
                if let Some(old) = *pending {
                    *pending = Some(old.include(rect));
                } else {
                    *pending = Some(rect);
                    if PostMessageW(id as HWND, REDRAW, 0, 0) == 0 {
                        *pending = None;
                    }
                }
            });
            PostMessageW(id as HWND, WM_CLOSE, 0, 0);
        });
        let mut msg = MSG::default();
        while GetMessageW(&mut msg, null_mut(), 0, 0) > 0 {
            DispatchMessageW(&msg);
        }
    }
    let _ = d.tx.send(Vec::new());
    Ok(())
}
fn main() {
    let argument = std::env::args_os().nth(1);
    if let Some(profile @ ("fast-stdio" | "handoff-stdio")) = argument
        .as_deref()
        .and_then(|s| s.to_str())
        .and_then(|s| s.strip_prefix("--"))
    {
        // Headless launcher owns diagnostics. EOF and rejected handshakes
        // must never leave a modal dialog waiting for a click.
        if std::env::args_os().len() != 2 || fast_stdio(profile).is_err() {
            std::process::exit(1);
        }
        return;
    }
    if let Err(e) = run() {
        let message: Vec<u16> = format!("Unable to open the guest display. {e}\0")
            .encode_utf16()
            .collect();
        // SAFETY: message is a NUL-terminated UTF-16 string for this call.
        unsafe {
            MessageBoxW(null_mut(), message.as_ptr(), w!("VMWiz"), MB_ICONERROR);
        }
    }
}
