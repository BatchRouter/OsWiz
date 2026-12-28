//! Piped Windows control fixture and opt-in guest publishers. No global input.
//! Build with rustc --edition 2021 host.rs on Windows.
mod apps;
mod notepad;
use std::io::{self, Read, Write};
use std::ptr::{null, null_mut};

const W: u16 = 320;
const H: u16 = 176;
const SIZE: usize = W as usize * H as usize * 4;
const WM_PRINTCLIENT: u32 = 0x318;
const WM_SETFONT: u32 = 0x30;
const EM_SETSEL: u32 = 0xb1;
const EM_REPLACESEL: u32 = 0xc2;
const EM_SCROLLCARET: u32 = 0xb7;
const LB_ADDSTRING: u32 = 0x180;
const LB_SETCURSEL: u32 = 0x186;
const LB_ITEMFROMPOINT: u32 = 0x1a9;
type Handle = isize;

#[link(name = "user32")]
extern "system" {
    fn CreateWindowExW(
        ex: u32,
        class: *const u16,
        title: *const u16,
        style: u32,
        x: i32,
        y: i32,
        w: i32,
        h: i32,
        parent: Handle,
        menu: Handle,
        instance: Handle,
        param: *mut u8,
    ) -> Handle;
    fn DestroyWindow(hwnd: Handle) -> i32;
    fn SendMessageW(hwnd: Handle, msg: u32, wp: usize, lp: isize) -> isize;
    fn GetSysColorBrush(index: i32) -> Handle;
    fn FillRect(dc: Handle, rect: *const [i32; 4], brush: Handle) -> i32;
}

#[repr(C)]
struct BitmapHeader {
    size: u32,
    width: i32,
    height: i32,
    planes: u16,
    depth: u16,
    compression: u32,
    bytes: u32,
    xppm: i32,
    yppm: i32,
    colors: u32,
    important: u32,
}

#[link(name = "gdi32")]
extern "system" {
    fn CreateCompatibleDC(dc: Handle) -> Handle;
    fn DeleteDC(dc: Handle) -> i32;
    fn CreateDIBSection(
        dc: Handle,
        info: *const BitmapHeader,
        usage: u32,
        pixels: *mut *mut u8,
        section: Handle,
        offset: u32,
    ) -> Handle;
    fn DeleteObject(obj: Handle) -> i32;
    fn SelectObject(dc: Handle, obj: Handle) -> Handle;
    fn GetStockObject(index: i32) -> Handle;
    fn GdiFlush() -> i32;
}

fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain([0]).collect()
}

struct Window(Handle);
impl Drop for Window {
    fn drop(&mut self) {
        unsafe {
            DestroyWindow(self.0);
        }
    }
}

impl Window {
    fn new(class: &str, style: u32) -> io::Result<Self> {
        // WS_POPUP, deliberately never WS_VISIBLE. No nonclient border.
        let hwnd = unsafe {
            CreateWindowExW(
                0,
                wide(class).as_ptr(),
                null(),
                0x80000000 | style,
                0,
                0,
                W.into(),
                H.into(),
                0,
                0,
                0,
                null_mut(),
            )
        };
        if hwnd == 0 {
            return Err(io::Error::last_os_error());
        }
        let win = Self(hwnd);
        win.send(WM_SETFONT, unsafe { GetStockObject(17) } as usize, 0); // DEFAULT_GUI_FONT
        Ok(win)
    }

    fn send(&self, msg: u32, wp: usize, lp: isize) -> isize {
        unsafe { SendMessageW(self.0, msg, wp, lp) }
    }

    fn append(&self, ch: u16) {
        // Only ASCII and CRLF, so each backspace removes one character or one CRLF.
        let length = self.send(0x000e, 0, 0); // WM_GETTEXTLENGTH
        let mut start = length;
        let mut replacement = [0u16; 3];
        match ch {
            8 if length == 0 => return,
            8 => {
                let mut text = vec![0u16; length as usize + 1];
                self.send(0x000d, text.len(), text.as_mut_ptr() as isize); // WM_GETTEXT
                start -= if text.ends_with(&[13, 10, 0]) { 2 } else { 1 };
            }
            13 => replacement = [13, 10, 0],
            _ => replacement[0] = ch,
        }
        self.send(EM_SETSEL, start as usize, length);
        self.send(EM_REPLACESEL, 0, replacement.as_ptr() as isize);
        self.send(EM_SCROLLCARET, 0, 0);
    }

    fn render(&self) -> io::Result<Vec<u8>> {
        render_dib(false, |dc| {
            self.send(WM_PRINTCLIENT, dc as usize, 0x04 | 0x08);
            Ok(())
        })
    }
}

fn render_dib(
    allow_blank: bool,
    paint: impl FnOnce(Handle) -> io::Result<()>,
) -> io::Result<Vec<u8>> {
    render_sized(apps::FIXED, allow_blank, paint)
}

fn render_sized(
    size: apps::Size,
    allow_blank: bool,
    paint: impl FnOnce(Handle) -> io::Result<()>,
) -> io::Result<Vec<u8>> {
    let header = BitmapHeader {
        size: 40,
        width: size.width.into(),
        height: -i32::from(size.height),
        planes: 1,
        depth: 32,
        compression: 0,
        bytes: size.bytes() as u32,
        xppm: 0,
        yppm: 0,
        colors: 0,
        important: 0,
    };
    // One private, top-down BI_RGB DIB for this response. Flush GDI before CPU reads.
    unsafe {
        let dc = CreateCompatibleDC(0);
        if dc == 0 {
            return Err(io::Error::last_os_error());
        }
        let mut raw = null_mut();
        let bmp = CreateDIBSection(dc, &header, 0, &mut raw, 0, 0);
        let result = (|| {
            if bmp == 0 || raw.is_null() || SelectObject(dc, bmp) == 0 {
                return Err(io::Error::last_os_error());
            }
            // Hidden controls can paint only the text rows with WM_PRINTCLIENT.
            // Start with the same COLOR_WINDOW canvas that Windows uses.
            let bounds = [0, 0, i32::from(size.width), i32::from(size.height)];
            if FillRect(dc, &bounds, GetSysColorBrush(5)) == 0 {
                return Err(io::Error::other("background fill failed"));
            }
            paint(dc)?;
            if GdiFlush() == 0 {
                return Err(io::Error::other("GDI flush failed"));
            }
            let bytes = std::slice::from_raw_parts(raw, size.bytes()).to_vec();
            if !allow_blank
                && bytes
                    .as_chunks::<4>()
                    .0
                    .iter()
                    .all(|p| p[..3] == bytes[..3])
            {
                return Err(io::Error::other("blank native control"));
            }
            Ok(bytes)
        })();
        DeleteDC(dc);
        if bmp != 0 {
            DeleteObject(bmp);
        }
        result
    }
}

fn frame(out: &mut impl Write, id: u16, window: &Option<Window>) -> io::Result<()> {
    let (width, height, data) = match window {
        Some(w) => (W, H, w.render()?),
        None => (0, 0, Vec::new()),
    };
    out.write_all(b"WZF1")?;
    for n in [id, width, height, 0] {
        out.write_all(&n.to_le_bytes())?;
    }
    out.write_all(&data)?;
    out.flush()
}

fn main() -> io::Result<()> {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    if args.is_empty() {
        return run(io::stdin().lock(), io::stdout().lock());
    }
    let selections = if args[0] == "--guest-selected" {
        Some(notepad::selected::parse(&args[1..])?)
    } else {
        None
    };
    if selections.is_none()
        && (args.len() != 1
            || ![
                "--guest-port",
                "--guest-notepad",
                "--guest-pe-notepad",
                "--guest-pe-windows",
                "--guest-notepads",
                "--guest-launcher",
            ]
            .iter()
            .any(|arg| args[0] == *arg))
    {
        return Err(io::Error::other(
            "usage: oswiz-controls [--guest-port | --guest-notepad | --guest-pe-notepad | --guest-pe-windows | --guest-notepads | --guest-selected APP ... | --guest-launcher]",
        ));
    }
    // A named virtserialport in a disposable Windows guest. No COM fallback,
    // TCP listener, arbitrary path or creation of a missing device.
    use std::os::windows::fs::OpenOptionsExt;
    let port = std::fs::OpenOptions::new()
        .read(true)
        .write(true)
        .share_mode(0)
        .open(r"\\.\org.oswiz.windows.0")?;
    if args[0] == "--guest-launcher" {
        return notepad::selected::launcher(&port, PortWriter(&port));
    }
    if let Some(selected) = selections {
        return notepad::selected::publish(&port, PortWriter(&port), selected);
    }
    if args[0] == "--guest-pe-windows" || args[0] == "--guest-notepads" {
        return notepad::pair(&port, PortWriter(&port), args[0] == "--guest-pe-windows");
    }
    if args[0] != "--guest-port" {
        return notepad::publish(&port, PortWriter(&port), args[0] == "--guest-pe-notepad");
    }
    run(&port, PortWriter(&port))
}

// Keep each synchronous device write within one page. Unlike stdout, a
// device handle does not need FlushFileBuffers at every frame boundary.
struct PortWriter<W>(W);
impl<W: Write> Write for PortWriter<W> {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        self.0.write(&data[..data.len().min(4096)])
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

#[cfg(test)]
mod host_tests;

fn run(mut input: impl Read, mut output: impl Write) -> io::Result<()> {
    let edit = Window::new("EDIT", 0x0004 | 0x0040 | 0x1000)?; // MULTILINE, AUTOVSCROLL, WANTRETURN
    edit.send(
        EM_REPLACESEL,
        0,
        wide("Native Windows edit\r\nType here: ").as_ptr() as isize,
    );
    let list = Window::new("LISTBOX", 0x0100)?; // LBS_NOINTEGRALHEIGHT
    for item in [
        "Mercury", "Venus", "Earth", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune",
    ] {
        if list.send(LB_ADDSTRING, 0, wide(item).as_ptr() as isize) < 0 {
            return Err(io::Error::other("list initialization failed"));
        }
    }
    list.send(LB_SETCURSEL, 0, 0);
    let mut windows = [Some(edit), Some(list)];
    frame(&mut output, 1, &windows[0])?;
    frame(&mut output, 2, &windows[1])?;
    while windows.iter().any(Option::is_some) {
        let mut event = [0u8; 8];
        if input.read(&mut event[..1])? == 0 {
            break;
        }
        input.read_exact(&mut event[1..])?;
        let [id, op, a, b] = [0, 2, 4, 6].map(|i| u16::from_le_bytes([event[i], event[i + 1]]));
        let Some(slot) = windows.get_mut(id.wrapping_sub(1) as usize) else {
            continue;
        };
        let Some(window) = slot else { continue };
        match (id, op, a, b) {
            (1, 1, 8 | 13 | 32..=126, 0) => window.append(a),
            (2, 2, x, y) if x < W && y < H => {
                let item = window.send(
                    LB_ITEMFROMPOINT,
                    0,
                    (isize::from(y as i16) << 16) | isize::from(x as i16),
                );
                if item >> 16 == 0 {
                    window.send(LB_SETCURSEL, item as usize, 0);
                }
            }
            (_, 3, 0, 0) => *slot = None,
            _ => continue,
        }
        frame(&mut output, id, slot)?;
    }
    Ok(())
}
