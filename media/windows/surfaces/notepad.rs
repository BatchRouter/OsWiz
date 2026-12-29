//! Disposable classic Notepad instances, never an existing window. Requires the
//! explicitly selected guest port. No filenames or user-supplied HWNDs.
#[path = "selected.rs"]
pub(super) mod selected;
use super::*;
use std::mem::{size_of, zeroed};
use std::sync::mpsc;
use std::time::{Duration, Instant};

#[repr(C)]
struct Startup {
    size: u32,
    reserved: *mut u16,
    desktop: *mut u16,
    title: *mut u16,
    geometry: [u32; 7],
    flags: u32,
    show: u16,
    reserved_len: u16,
    reserved_data: *mut u8,
    std_handles: [Handle; 3],
}

#[repr(C)]
struct Process {
    process: Handle,
    thread: Handle,
    pid: u32,
    tid: u32,
}

// System32 Notepad 10.0.26100.1 from the reviewed x64 Enterprise LTSC
// 2024 image. A different binary requires a separate review.
const PIN: &str = "f8f6599de9b8a27f4dbabd996b9d2a02a55640f87ee523338c43cfbe74cd9443";

#[link(name = "bcrypt")]
extern "system" {
    fn BCryptHash(
        algorithm: Handle,
        secret: *const u8,
        secret_size: u32,
        data: *const u8,
        size: u32,
        hash: *mut u8,
        hash_size: u32,
    ) -> i32;
}

fn digest(bytes: &[u8]) -> io::Result<String> {
    let mut hash = [0; 32];
    let status = unsafe {
        BCryptHash(
            0x41,
            null(),
            0,
            bytes.as_ptr(),
            bytes.len() as u32,
            hash.as_mut_ptr(),
            32,
        )
    };
    if status != 0 {
        return Err(io::Error::other("SHA-256 unavailable"));
    }
    Ok(hash.iter().map(|b| format!("{b:02x}")).collect())
}

fn allow_launch(hash: &str, status: i32, count: u32) -> bool {
    cfg!(target_arch = "x86_64") && hash == PIN && status == 0 && count == 0
}

#[link(name = "advapi32")]
extern "system" {
    fn RegOpenKeyExW(
        root: Handle,
        name: *const u16,
        reserved: u32,
        access: u32,
        result: *mut Handle,
    ) -> i32;
    fn RegCloseKey(key: Handle) -> i32;
}

fn mini_nt() -> bool {
    let mut key = 0;
    let name = wide(r"SYSTEM\CurrentControlSet\Control\MiniNT");
    unsafe {
        // HKEY_LOCAL_MACHINE. Read the marker only, never modify guest setup.
        if RegOpenKeyExW(
            0x80000002u32 as i32 as Handle,
            name.as_ptr(),
            0,
            1,
            &mut key,
        ) != 0
        {
            return false;
        }
        RegCloseKey(key);
        true
    }
}

fn allow_pe(hash: &str, path: &[u16], marker: bool) -> bool {
    cfg!(target_arch = "x86_64")
        && marker
        && hash == PIN
        && String::from_utf16_lossy(path).eq_ignore_ascii_case(r"X:\Windows\System32\notepad.exe")
}

fn verify(path: &[u16], winpe: bool) -> io::Result<std::fs::File> {
    use std::os::windows::{ffi::OsStringExt, fs::OpenOptionsExt};
    // Keep an open read-only share through CreateProcessW.
    let mut file = std::fs::OpenOptions::new()
        .read(true)
        .share_mode(1)
        .open(std::ffi::OsString::from_wide(path))?;
    if file.metadata()?.len() != 360448 {
        return Err(io::Error::other("unexpected LTSC Notepad size"));
    }
    let mut bytes = vec![0; 360448];
    file.read_exact(&mut bytes)?;
    let hash = digest(&bytes)?;
    if winpe {
        // Setup's RAM image has no installed Store catalog. This diagnostic
        // is opt-in and cannot be selected by a failed desktop package query.
        if !allow_pe(&hash, path, mini_nt()) {
            return Err(io::Error::other(
                "expected pinned Windows PE Notepad on X: and MiniNT",
            ));
        }
        return Ok(file);
    }
    let mut count = 0;
    let mut length = 0;
    let status = unsafe {
        GetPackagesByPackageFamily(
            wide("Microsoft.WindowsNotepad_8wekyb3d8bbwe").as_ptr(),
            &mut count,
            null_mut(),
            &mut length,
            null_mut(),
        )
    };
    if !allow_launch(&hash, status, count) {
        return Err(io::Error::other(
            "requires pinned x64 LTSC Notepad and no registered Store Notepad",
        ));
    }
    Ok(file)
}

#[link(name = "kernel32")]
extern "system" {
    fn GetPackagesByPackageFamily(
        family: *const u16,
        count: *mut u32,
        names: *mut *mut u16,
        length: *mut u32,
        buffer: *mut u16,
    ) -> i32;
    fn GetSystemDirectoryW(buf: *mut u16, len: u32) -> u32;
    fn CreateProcessW(
        app: *const u16,
        cmd: *mut u16,
        proc_attr: *mut u8,
        thread_attr: *mut u8,
        inherit: i32,
        flags: u32,
        env: *mut u8,
        cwd: *const u16,
        startup: *mut Startup,
        info: *mut Process,
    ) -> i32;
    fn CloseHandle(h: Handle) -> i32;
    fn TerminateProcess(h: Handle, status: u32) -> i32;
    fn WaitForSingleObject(h: Handle, ms: u32) -> u32;
}

#[link(name = "user32")]
extern "system" {
    fn CreateDesktopW(
        name: *const u16,
        device: *const u16,
        mode: *mut u8,
        flags: u32,
        access: u32,
        attr: *mut u8,
    ) -> Handle;
    fn CloseDesktop(h: Handle) -> i32;
    fn SetThreadDesktop(h: Handle) -> i32;
    fn WaitForInputIdle(process: Handle, ms: u32) -> u32;
    fn FindWindowExW(parent: Handle, after: Handle, class: *const u16, title: *const u16)
        -> Handle;
    fn GetDC(hwnd: Handle) -> Handle;
    fn ReleaseDC(hwnd: Handle, dc: Handle) -> i32;
    fn GetParent(hwnd: Handle) -> Handle;
    fn IsIconic(hwnd: Handle) -> i32;
    fn ClientToScreen(hwnd: Handle, point: *mut [i32; 2]) -> i32;
    fn GetSystemMetrics(index: i32) -> i32;
    fn GetWindow(hwnd: Handle, cmd: u32) -> Handle;
    fn GetForegroundWindow() -> Handle;
    fn SetForegroundWindow(hwnd: Handle) -> i32;
    fn RedrawWindow(hwnd: Handle, rect: *const i32, region: Handle, flags: u32) -> i32;
    fn IsWindowVisible(hwnd: Handle) -> i32;
    fn GetWindowThreadProcessId(hwnd: Handle, pid: *mut u32) -> u32;
    fn SendMessageTimeoutW(
        hwnd: Handle,
        msg: u32,
        wp: usize,
        lp: isize,
        flags: u32,
        timeout: u32,
        result: *mut usize,
    ) -> isize;
    fn PrintWindow(hwnd: Handle, dc: Handle, flags: u32) -> i32;
    fn GetClientRect(hwnd: Handle, rect: *mut [i32; 4]) -> i32;
    fn GetWindowRect(hwnd: Handle, rect: *mut [i32; 4]) -> i32;
    fn SetWindowPos(
        hwnd: Handle,
        after: Handle,
        x: i32,
        y: i32,
        width: i32,
        height: i32,
        flags: u32,
    ) -> i32;
}

struct Desktop(Handle);
impl Drop for Desktop {
    fn drop(&mut self) {
        unsafe {
            CloseDesktop(self.0);
        }
    }
}

impl Drop for Process {
    fn drop(&mut self) {
        // This instance is intentionally ephemeral. Never close another
        // process, prompt to save, or send messages after losing ownership.
        unsafe {
            if self.process != 0 {
                TerminateProcess(self.process, 0);
                WaitForSingleObject(self.process, 2000);
                CloseHandle(self.thread);
                CloseHandle(self.process);
            }
        }
    }
}

fn launch(desktop: Option<&mut [u16]>) -> io::Result<Process> {
    let mut system = vec![0u16; 32768];
    unsafe {
        let n = GetSystemDirectoryW(system.as_mut_ptr(), system.len() as u32) as usize;
        if n == 0 || n >= system.len() {
            return Err(io::Error::last_os_error());
        }
        let mut path = system[..n].to_vec();
        path.extend(wide(r"\notepad.exe"));
        let winpe = desktop.is_none();
        let _verified = verify(&path[..path.len() - 1], winpe)?;
        let mut startup: Startup = zeroed();
        startup.size = size_of::<Startup>() as u32;
        startup.desktop = desktop.map_or(null_mut(), |name| name.as_mut_ptr());
        startup.flags = 1; // STARTF_USESHOWWINDOW
        startup.show = if winpe { 1 } else { 4 };
        let mut info: Process = zeroed();
        if CreateProcessW(
            path.as_ptr(),
            null_mut(),
            null_mut(),
            null_mut(),
            0,
            0,
            null_mut(),
            system.as_ptr(),
            &mut startup,
            &mut info,
        ) == 0
        {
            return Err(io::Error::last_os_error());
        }
        Ok(info)
    }
}

fn owns(hwnd: Handle, pid: u32) -> bool {
    let mut owner = 0;
    hwnd != 0 && unsafe { GetWindowThreadProcessId(hwnd, &mut owner) } != 0 && owner == pid
}

fn find_edit(pid: u32) -> Option<Handle> {
    // Only the private app desktop or the explicit diskless Setup environment.
    unsafe {
        let mut parent = 0;
        for _ in 0..4 {
            parent = FindWindowExW(0, parent, wide("Notepad").as_ptr(), null());
            if parent == 0 {
                return None;
            }
            if owns(parent, pid) {
                break;
            }
        }
        if !owns(parent, pid) {
            return None;
        }
        let edit = FindWindowExW(parent, 0, wide("Edit").as_ptr(), null());
        (owns(edit, pid) && IsWindowVisible(edit) != 0).then_some(edit)
    }
}

fn message(hwnd: Handle, msg: u32, wp: usize) -> io::Result<usize> {
    send(hwnd, msg, wp, 1)
}
fn send(hwnd: Handle, msg: u32, wp: usize, lp: isize) -> io::Result<usize> {
    let mut result = 0;
    if unsafe { SendMessageTimeoutW(hwnd, msg, wp, lp, 0x23, 1500, &mut result) } == 0 {
        return Err(io::Error::other("Notepad message failed or timed out"));
    }
    Ok(result)
}

fn size_edit(hwnd: Handle, size: apps::Size) -> io::Result<()> {
    let mut client = [0; 4];
    let mut outer = [0; 4];
    unsafe {
        if GetClientRect(hwnd, &mut client) == 0 || GetWindowRect(hwnd, &mut outer) == 0 {
            return Err(io::Error::last_os_error());
        }
        let width = i32::from(size.width) + outer[2] - outer[0] - client[2];
        let height = i32::from(size.height) + outer[3] - outer[1] - client[3];
        // NOMOVE | NOZORDER | NOACTIVATE. Only resize the owned EDIT.
        if SetWindowPos(hwnd, 0, 0, 0, width, height, 0x16) == 0 {
            return Err(io::Error::last_os_error());
        }
    }
    Ok(())
}

fn stream(
    mut input: impl Read,
    mut output: impl Write,
    mut snapshot: impl FnMut(Option<u16>) -> io::Result<Vec<u8>>,
) -> io::Result<()> {
    let mut key = None;
    loop {
        let pixels = snapshot(key)?;
        if pixels.len() != SIZE {
            return Err(io::Error::other("wrong Notepad frame size"));
        }
        output.write_all(b"WZN1")?;
        for n in [1, W, H, 0] {
            output.write_all(&n.to_le_bytes())?;
        }
        output.write_all(&pixels)?;
        output.flush()?;
        let mut event = [0; 8];
        input.read_exact(&mut event)?;
        let [id, op, a, b] = [0, 2, 4, 6].map(|i| u16::from_le_bytes([event[i], event[i + 1]]));
        match (id, op, a, b) {
            (1, 1, 8 | 13 | 32..=126, 0) => key = Some(a),
            (1, 3, 0, 0) => return Ok(()),
            _ => return Err(io::Error::other("invalid Notepad event")),
        }
    }
}

struct Editor {
    process: Process,
    edit: Handle,
    winpe: bool,
    paired: bool,
    launcher_size: Option<apps::Size>,
}

impl Editor {
    fn open(desktop: Option<&mut [u16]>, slot: Option<i32>) -> io::Result<Self> {
        let winpe = desktop.is_none();
        let process = launch(desktop)?;
        let until = Instant::now() + Duration::from_secs(8);
        if !winpe {
            // Give startup layout a chance to finish within the existing
            // deadline. Idle alone does not establish a valid EDIT.
            unsafe { WaitForInputIdle(process.process, 750) };
        }
        let edit = loop {
            if unsafe { WaitForSingleObject(process.process, 0) } != 258 || Instant::now() >= until
            {
                return Err(io::Error::other(
                    "expected classic Notepad with its own EDIT control",
                ));
            }
            if let Some(hwnd) = find_edit(process.pid) {
                break hwnd;
            }
            std::thread::sleep(Duration::from_millis(50));
        };
        if message(edit, 0x000e, 0)? != 0 {
            return Err(io::Error::other("expected a blank document"));
        }
        if winpe {
            let parent = unsafe { GetParent(edit) };
            if !owns(parent, process.pid) {
                return Err(io::Error::other("expected an owned WinPE window"));
            }
            unsafe {
                let (x, w) = slot.map_or((40, 640), |i| (20 + 480 * i, 460));
                if SetWindowPos(parent, 0, x, 40, w, 360, 0x40) == 0 {
                    return Err(io::Error::last_os_error());
                }
                SetForegroundWindow(parent);
            }
            std::thread::sleep(Duration::from_millis(450));
        } else {
            // PrintWindow on LTSC can reject a child HWND across processes.
            // Keep the new, private parent small enough for a bounded print.
            let parent = unsafe { GetParent(edit) };
            if !owns(parent, process.pid)
                || unsafe { SetWindowPos(parent, 0, 0, 0, 640, 420, 0x16) } == 0
            {
                return Err(io::Error::other("expected a resizable private Notepad"));
            }
        }
        size_edit(edit, apps::FIXED)?;
        Ok(Self {
            process,
            edit,
            winpe,
            paired: slot.is_some(),
            launcher_size: None,
        })
    }
    fn guarded<T>(&self, action: impl FnOnce() -> io::Result<T>) -> io::Result<T> {
        let process = &self.process;
        let edit = self.edit;
        if unsafe { WaitForSingleObject(process.process, 0) } != 258 || !owns(edit, process.pid) {
            return Err(io::Error::other("Notepad exited"));
        }
        // PrintWindow and SetWindowPos are synchronous. If the private app
        // hangs, retire only this owned process while its handle is valid.
        std::thread::scope(|scope| {
            let (done, wait) = mpsc::channel::<()>();
            let handle = process.process;
            scope.spawn(move || {
                if wait.recv_timeout(Duration::from_secs(5)) == Err(mpsc::RecvTimeoutError::Timeout)
                {
                    unsafe {
                        TerminateProcess(handle, 1);
                    }
                }
            });
            let _guard = done;
            action()
        })
    }

    fn resize(&mut self, requested: apps::Size) -> io::Result<Option<Vec<u8>>> {
        let old = self
            .launcher_size
            .ok_or_else(|| io::Error::other("fixed editor"))?;
        let pixels = self.guarded(|| {
            if self.winpe || find_edit(self.process.pid) != Some(self.edit) {
                return Err(io::Error::other("lost launcher editor"));
            }
            resize_editor(self.edit, self.process.pid, old, requested)
        })?;
        if pixels.is_some() {
            self.launcher_size = Some(requested);
        }
        Ok(pixels)
    }

    fn capture(&self, event: Option<apps::Input>) -> io::Result<Vec<u8>> {
        self.guarded(|| {
            let process = &self.process;
            let edit = self.edit;
            if let Some(size) = self.launcher_size {
                if find_edit(process.pid) != Some(edit) ||
                    matches!(event, Some(apps::Input::Click(x,y)) if x >= size.width || y >= size.height) {
                    return Err(io::Error::other("invalid launcher editor target"));
                }
                ensure_launcher_client(edit, process.pid, size)?;
            }
            match event {
                Some(apps::Input::Key(ch)) => {
                    message(edit, 0x0102, ch.into())?;
                }
                Some(apps::Input::Click(x, y)) => {
                    let pos = (isize::from(y as i16) << 16) | isize::from(x as i16);
                    send(edit, 0x0201, 1, pos)?;
                    if !owns(edit, process.pid) {
                        return Err(io::Error::other("lost EDIT"));
                    }
                    send(edit, 0x0202, 0, pos)?;
                }
                None => {}
            }
            if let (Some(size), Some(_)) = (self.launcher_size, event) {
                // Input can itself trigger layout. Never resend the event.
                if find_edit(process.pid) != Some(edit) {
                    return Err(io::Error::other("lost launcher editor"));
                }
                ensure_launcher_client(edit, process.pid, size)?;
            }
            if self.winpe {
                render_dib(true, |dc| paint_pe(edit, dc, process.pid, self.paired))
            } else {
                print_editor(edit, process.pid, self.launcher_size)
            }
        })
    }
}

fn session(
    input: impl Read,
    mut output: impl Write,
    desktop: Option<&mut [u16]>,
) -> io::Result<()> {
    let editor = Editor::open(desktop, None)?;
    stream(input, &mut output, |key| {
        editor.capture(key.map(apps::Input::Key))
    })?;
    drop(editor);
    output.write_all(b"WZN1\x01\0\0\0\0\0\0\0")?;
    output.flush()
}

pub(super) fn pair(
    input: &std::fs::File,
    output: PortWriter<&std::fs::File>,
    winpe: bool,
) -> io::Result<()> {
    let run = move |mut desktop: Option<&mut [u16]>| {
        let first = Editor::open(desktop.as_deref_mut(), Some(0))?;
        let second = Editor::open(desktop, Some(1))?;
        apps::stream(
            input,
            output,
            vec![
                ("Notepad - Setup notes", first),
                ("Notepad - Driver notes", second),
            ],
            |editor, event| editor.capture(event),
        )
    };
    if winpe {
        run(None)
    } else {
        private_desktop(move |name| run(Some(name)))
    }
}

// Windows PE does not provide PrintWindow here. Reject minimized, off-screen
// and occluded clients before and after each read from the owned EDIT DC.
fn unobscured(edit: Handle, parent: Handle) -> bool {
    unsafe {
        let mut origin = [0i32; 2];
        if IsIconic(parent) != 0 || ClientToScreen(edit, &mut origin) == 0 {
            return false;
        }
        let [x, y] = origin;
        let (r, b) = (x + i32::from(W), y + i32::from(H));
        if x < 0 || y < 0 || r > GetSystemMetrics(0) || b > GetSystemMetrics(1) {
            return false;
        }
        let mut above = parent;
        for _ in 0..128 {
            above = GetWindow(above, 3); // GW_HWNDPREV
            if above == 0 {
                return true;
            }
            if IsWindowVisible(above) == 0 || IsIconic(above) != 0 {
                continue;
            }
            let mut rect = [0; 4];
            if GetWindowRect(above, &mut rect) == 0
                || (rect[0] < r && rect[2] > x && rect[1] < b && rect[3] > y)
            {
                return false;
            }
        }
        false
    }
}

#[link(name = "gdi32")]
extern "system" {
    fn BitBlt(
        dst: Handle,
        x: i32,
        y: i32,
        w: i32,
        h: i32,
        src: Handle,
        u: i32,
        v: i32,
        op: u32,
    ) -> i32;
}

fn check_client(edit: Handle, size: apps::Size) -> io::Result<()> {
    let mut rect = [0; 4];
    if unsafe { GetClientRect(edit, &mut rect) } == 0
        || rect != [0, 0, i32::from(size.width), i32::from(size.height)]
    {
        return Err(io::Error::other("unexpected EDIT dimensions"));
    }
    Ok(())
}

// A late parent WM_SIZE can undo size_edit after a successful keyframe.
// Both the actual and requested client must fit inside the same private
// parent. Allow one child-only correction and verify the resulting layout.
fn ensure_launcher_client(edit: Handle, pid: u32, size: apps::Size) -> io::Result<()> {
    let parent = unsafe { GetParent(edit) };
    let measure = || {
        let mut frame = [0; 4];
        let mut child = [0; 4];
        let mut origin = [0; 2];
        let mut point = [0; 2];
        if !owns(parent, pid)
            || !owns(edit, pid)
            || unsafe {
                GetParent(edit) != parent
                    || IsIconic(parent) != 0
                    || IsWindowVisible(edit) == 0
                    || GetClientRect(parent, &mut frame) == 0
                    || GetClientRect(edit, &mut child) == 0
                    || ClientToScreen(parent, &mut origin) == 0
                    || ClientToScreen(edit, &mut point) == 0
            }
            || !(1..=1280).contains(&frame[2])
            || !(1..=768).contains(&frame[3])
            || child[2] <= 0
            || child[3] <= 0
        {
            return Err(io::Error::other("invalid launcher editor geometry"));
        }
        let x = point[0].saturating_sub(origin[0]);
        let y = point[1].saturating_sub(origin[1]);
        if !(0..=frame[2] - child[2].max(size.width.into())).contains(&x)
            || !(0..=frame[3] - child[3].max(size.height.into())).contains(&y)
        {
            return Err(io::Error::other("clipped launcher editor"));
        }
        Ok(((frame, x, y), child))
    };
    let (layout, child) = measure()?;
    if child != [0, 0, size.width.into(), size.height.into()] {
        size_edit(edit, size)?;
        if measure()?.0 != layout {
            return Err(io::Error::other("launcher layout changed during repair"));
        }
    }
    check_client(edit, size)
}

fn resize_editor(
    edit: Handle,
    pid: u32,
    old: apps::Size,
    requested: apps::Size,
) -> io::Result<Option<Vec<u8>>> {
    apps::Size::editor(requested.width, requested.height)?;
    let parent = unsafe { GetParent(edit) };
    let validate = || {
        if !owns(parent, pid)
            || !owns(edit, pid)
            || unsafe {
                GetParent(edit) != parent || IsIconic(parent) != 0 || IsWindowVisible(edit) == 0
            }
        {
            return Err(io::Error::other("lost private editor"));
        }
        Ok(())
    };
    let snapshot = || {
        validate()?;
        let mut frame = [0; 4];
        let mut child = [0; 4];
        if unsafe { GetWindowRect(parent, &mut frame) == 0 || GetWindowRect(edit, &mut child) == 0 }
        {
            return Err(io::Error::last_os_error());
        }
        Ok((
            frame,
            child,
            message(edit, 0x00ce, 0)?,
            send(edit, 0x00b0, 0, 0)?,
        )) // first visible line and selection
    };
    check_client(edit, old)?;
    let before = snapshot()?;
    let apply = |w, h, size| {
        validate()?;
        // Reserve room for menu, scrollbars and status bar. NOSENDCHANGING
        // avoids default top-level tracking limits on small guest displays.
        // No move, activation or z-order changes. PrintWindow is offscreen.
        if unsafe { SetWindowPos(parent, 0, 0, 0, w, h, 0x416) } == 0 {
            return Err(io::Error::last_os_error());
        }
        validate()?;
        size_edit(edit, size)?;
        check_client(edit, size)
    };
    let attempt = || {
        if requested != old {
            apply(
                i32::from(requested.width) + 128,
                i32::from(requested.height) + 128,
                requested,
            )?;
        }
        print_editor(edit, pid, Some(requested))
    };
    match attempt() {
        Ok(pixels) => Ok(Some(pixels)),
        Err(_) => {
            let [x, y, r, b] = before.0;
            apply(r - x, b - y, old)?;
            if snapshot()? != before {
                return Err(io::Error::other("could not restore editor"));
            }
            // The launcher additionally compares the entire old frame before
            // reporting a recoverable refusal.
            Ok(None)
        }
    }
}

// Print the new Notepad's client only, on its private desktop. No screen
// pixels are read. Only the checked EDIT rectangle leaves the provider.
fn print_editor(edit: Handle, pid: u32, launcher_size: Option<apps::Size>) -> io::Result<Vec<u8>> {
    let area = launcher_size.unwrap_or(apps::FIXED);
    let parent = unsafe { GetParent(edit) };
    let geometry = || {
        let mut origin = [0; 2];
        let mut child = [0; 2];
        let mut rect = [0; 4];
        let mut bounds = [0; 4];
        if !owns(parent, pid)
            || !owns(edit, pid)
            || unsafe {
                GetParent(edit) != parent
                    || IsIconic(parent) != 0
                    || IsWindowVisible(edit) == 0
                    || GetClientRect(parent, &mut rect) == 0
                    || GetClientRect(edit, &mut bounds) == 0
                    || ClientToScreen(parent, &mut origin) == 0
                    || ClientToScreen(edit, &mut child) == 0
            }
            || bounds[2] < i32::from(area.width)
            || bounds[3] < i32::from(area.height)
        {
            return Err(io::Error::other("private Notepad client unavailable"));
        }
        let size = if launcher_size.is_some() {
            check_client(edit, area)?;
            // Only the private parent DIB needs room for non-editor chrome.
            if !(1..=1280).contains(&rect[2]) || !(1..=768).contains(&rect[3]) {
                return Err(io::Error::other("oversized launcher parent"));
            }
            apps::Size {
                width: rect[2] as u16,
                height: rect[3] as u16,
            }
        } else {
            apps::Size::checked(rect[2], rect[3])?
        };
        let x = child[0].saturating_sub(origin[0]);
        let y = child[1].saturating_sub(origin[1]);
        if !(0..=rect[2] - i32::from(area.width)).contains(&x)
            || !(0..=rect[3] - i32::from(area.height)).contains(&y)
        {
            return Err(io::Error::other("Notepad client outside parent"));
        }
        Ok((size, x as usize, y as usize))
    };
    let (size, x, y) = geometry()?;
    let bitmap = render_sized(size, true, |dc| {
        if unsafe { PrintWindow(parent, dc, 1) } == 0 || geometry()? != (size, x, y) {
            return Err(io::Error::other("private Notepad print failed"));
        }
        Ok(())
    })?;
    let mut result = Vec::with_capacity(area.bytes());
    for row in y..y + usize::from(area.height) {
        let start = 4 * (row * usize::from(size.width) + x);
        result.extend_from_slice(&bitmap[start..start + 4 * usize::from(area.width)]);
    }
    Ok(result)
}

fn paint_pe(edit: Handle, dc: Handle, pid: u32, paired: bool) -> io::Result<()> {
    // Only an owned, visible child EDIT on a diskless Windows setup guest.
    // Never use a desktop DC or fall back to another window.
    unsafe {
        let parent = GetParent(edit);
        let ready = || {
            owns(edit, pid)
                && owns(parent, pid)
                && IsWindowVisible(edit) != 0
                && if paired {
                    unobscured(edit, parent)
                } else {
                    GetForegroundWindow() == parent
                }
        };
        if !ready() || RedrawWindow(edit, null(), 0, 0x105) == 0 {
            return Err(io::Error::other("WinPE editor is not available"));
        }
        let mut size = [0; 4];
        if GetClientRect(edit, &mut size) == 0 || size[2] < i32::from(W) || size[3] < i32::from(H) {
            return Err(io::Error::other("WinPE editor too small"));
        }
        let src = GetDC(edit);
        if src == 0 {
            return Err(io::Error::last_os_error());
        }
        let ok = BitBlt(dc, 0, 0, W.into(), H.into(), src, 0, 0, 0x00cc0020);
        ReleaseDC(edit, src);
        if ok == 0 || !ready() {
            return Err(io::Error::other("WinPE client capture failed"));
        }
        Ok(())
    }
}

pub(super) fn publish(
    input: &std::fs::File,
    output: PortWriter<&std::fs::File>,
    winpe: bool,
) -> io::Result<()> {
    if winpe {
        return session(input, output, None);
    }
    private_desktop(|name| session(input, output, Some(name)))
}

fn private_desktop(action: impl FnOnce(&mut [u16]) -> io::Result<()> + Send) -> io::Result<()> {
    let mut name = wide(&format!(
        "OsWiz-Notepad-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos()
    ));
    let desktop = Desktop(unsafe {
        CreateDesktopW(name.as_ptr(), null(), null_mut(), 0, 0x01ff, null_mut())
    });
    if desktop.0 == 0 {
        return Err(io::Error::last_os_error());
    }
    // A worker thread can bind before it owns any windows, and exits before
    // CloseDesktop. Never switch the user's input desktop.
    std::thread::scope(|scope| {
        let handle = desktop.0;
        scope
            .spawn(move || {
                if unsafe { SetThreadDesktop(handle) } == 0 {
                    return Err(io::Error::last_os_error());
                }
                action(&mut name)
            })
            .join()
            .map_err(|_| io::Error::other("Notepad worker stopped"))?
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn supported_builds_and_layout() {
        assert_eq!(
            digest(b"abc").unwrap(),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
        assert!(allow_launch(PIN, 0, 0));
        assert!(!allow_launch(PIN, 122, 1));
        assert!(!allow_launch(PIN, 0, 1));
        assert!(!allow_launch(PIN, 5, 0));
        assert!(!allow_launch("other", 0, 0));
        let path: Vec<u16> = r"X:\windows\system32\notepad.exe".encode_utf16().collect();
        assert!(allow_pe(PIN, &path, true));
        assert!(!allow_pe(PIN, &path, false));
        assert!(!allow_pe("other", &path, true));
        let wrong: Vec<u16> = r"C:\windows\system32\notepad.exe".encode_utf16().collect();
        assert!(!allow_pe(PIN, &wrong, true));
        assert_eq!(size_of::<Startup>(), 104);
        assert_eq!(size_of::<Process>(), 24);
    }

    #[test]
    fn private_child_crop() {
        private_desktop(|_| {
            let parent = Window::new("STATIC", 0x10000000)?;
            let pid = std::process::id();
            let edit = Window(unsafe {
                CreateWindowExW(
                    0,
                    wide("EDIT").as_ptr(),
                    null(),
                    0x50000004,
                    12,
                    14,
                    W.into(),
                    H.into(),
                    parent.0,
                    0,
                    0,
                    null_mut(),
                )
            });
            assert!(owns(edit.0, pid));
            assert!(print_editor(edit.0, pid, None).is_err()); // clipped client
            assert_ne!(
                unsafe { SetWindowPos(parent.0, 0, 0, 0, 640, 420, 0x16) },
                0
            );
            assert!(print_editor(edit.0, 0, None).is_err());
            let blank = print_editor(edit.0, pid, None)?;
            assert_eq!(blank.len(), SIZE);
            message(edit.0, 0x0102, 65)?;
            assert!(print_editor(edit.0, pid, None)? != blank);
            Ok(())
        })
        .unwrap();
    }

    #[test]
    fn late_layout_after_keyframe_repairs_only_unclipped_owned_edit() {
        private_desktop(|_| {
            let parent = Window::new("STATIC", 0x10000000)?;
            let pid = std::process::id();
            assert_ne!(
                unsafe { SetWindowPos(parent.0, 0, 0, 0, 640, 420, 0x16) },
                0
            );
            let edit = Window(unsafe {
                CreateWindowExW(
                    0,
                    wide("EDIT").as_ptr(),
                    null(),
                    0x50001044,
                    12,
                    14,
                    W.into(),
                    H.into(),
                    parent.0,
                    0,
                    0,
                    null_mut(),
                )
            });
            let size = apps::FIXED;
            let blank = print_editor(edit.0, pid, Some(size))?;
            // Simulate the parent laying out the child again after launch.
            let drift = apps::Size::editor(520, 290)?;
            size_edit(edit.0, drift)?;
            assert!(print_editor(edit.0, pid, Some(size)).is_err());
            assert!(ensure_launcher_client(edit.0, 0, size).is_err());
            check_client(edit.0, drift)?;
            ensure_launcher_client(edit.0, pid, size)?;
            let pos = (10 << 16) | 10;
            send(edit.0, 0x0201, 1, pos)?;
            send(edit.0, 0x0202, 0, pos)?;
            message(edit.0, 0x0102, 65)?;
            size_edit(edit.0, drift)?;
            ensure_launcher_client(edit.0, pid, size)?;
            assert_eq!(message(edit.0, 0x000e, 0)?, 1);
            assert_ne!(print_editor(edit.0, pid, Some(size))?, blank);

            // Reject clipping even if shrinking the child would hide it.
            let clipped = apps::Size::editor(640, 290)?;
            size_edit(edit.0, clipped)?;
            assert!(ensure_launcher_client(edit.0, pid, size).is_err());
            check_client(edit.0, clipped)?;
            Ok(())
        })
        .unwrap();
    }

    #[test]
    fn clipped_resize_restores_private_child() {
        private_desktop(|_| {
            let parent = Window::new("STATIC", 0x10000000)?;
            let pid = std::process::id();
            assert_ne!(
                unsafe { SetWindowPos(parent.0, 0, 0, 0, 640, 420, 0x16) },
                0
            );
            // At x=200 the original crop fits 640, but the enlarged editor
            // exceeds its requested parent margin and must be rolled back.
            let edit = Window(unsafe {
                CreateWindowExW(
                    0,
                    wide("EDIT").as_ptr(),
                    wide("Before").as_ptr(),
                    0x50001044,
                    200,
                    14,
                    W.into(),
                    H.into(),
                    parent.0,
                    0,
                    0,
                    null_mut(),
                )
            });
            let before = print_editor(edit.0, pid, Some(apps::FIXED))?;
            let requested = apps::Size::editor(1152, 620)?;
            assert!(resize_editor(edit.0, pid, apps::FIXED, requested)?.is_none());
            assert!(print_editor(edit.0, pid, Some(apps::FIXED))? == before);
            message(edit.0, 0x0102, 65)?;
            assert!(print_editor(edit.0, pid, Some(apps::FIXED))? != before);
            Ok(())
        })
        .unwrap();
    }

    #[test]
    fn private_child_reflows_and_prints_past_original_edges() {
        private_desktop(|_| {
            let parent = Window::new("STATIC", 0x10000000)?;
            let pid = std::process::id();
            assert_ne!(
                unsafe { SetWindowPos(parent.0, 0, GetSystemMetrics(0) - 100, 0, 640, 420, 0x14) },
                0
            );
            let edit = Window(unsafe {
                CreateWindowExW(
                    0,
                    wide("EDIT").as_ptr(),
                    null(),
                    0x50001044,
                    12,
                    14,
                    W.into(),
                    H.into(),
                    parent.0,
                    0,
                    0,
                    null_mut(),
                )
            });
            let large = apps::Size::editor(1152, 640)?;
            assert!(resize_editor(edit.0, 0, apps::FIXED, large).is_err());
            let text = wide(&"MMMM ".repeat(18));
            edit.send(EM_REPLACESEL, 0, text.as_ptr() as isize);
            let lines = edit.send(0xba, 0, 0); // EM_GETLINECOUNT
            assert!(lines > 1);
            let pixels = resize_editor(edit.0, pid, apps::FIXED, large)?.unwrap();
            assert_eq!(pixels.len(), large.bytes());
            assert!(edit.send(0xba, 0, 0) < lines);
            let stride = usize::from(large.width) * 4;
            assert!(pixels
                .chunks_exact(stride)
                .any(|row| row[usize::from(W) * 4..]
                    .chunks_exact(4)
                    .any(|p| p[..3] != pixels[..3])));
            let extra = wide(&"\r\nMore".repeat(18));
            edit.send(EM_REPLACESEL, 0, extra.as_ptr() as isize);
            let next = print_editor(edit.0, pid, Some(large))?;
            let below = usize::from(H) * stride;
            assert!(next[below..] != pixels[below..]);
            let length = message(edit.0, 0xe, 0)?;
            let small = resize_editor(edit.0, pid, large, apps::FIXED)?.unwrap();
            assert_eq!(small.len(), SIZE);
            assert_eq!(message(edit.0, 0xe, 0)?, length);
            assert!(print_editor(edit.0, pid, Some(large)).is_err());
            Ok(())
        })
        .unwrap();
    }

    #[test]
    fn private_native_client() {
        // A synthetic control on the private desktop only. Never invoke Notepad or search
        // another application, even on a supported build.
        private_desktop(|_| {
            let edit = Window::new("EDIT", 0x10000000 | 0x0004 | 0x0040 | 0x1000)?;
            assert!(owns(edit.0, std::process::id()));
            assert!(!owns(edit.0, 0));
            size_edit(edit.0, apps::FIXED)?;
            let capture = || {
                render_dib(true, |dc| {
                    assert_ne!(
                        unsafe { PrintWindow(edit.0, dc, 1) },
                        0,
                        "{}",
                        io::Error::last_os_error()
                    );
                    Ok(())
                })
            };
            let initial = capture()?;
            message(edit.0, 0x0102, 65)?;
            assert_eq!(message(edit.0, 0x000e, 0)?, 1);
            assert!(capture()? != initial);
            message(edit.0, 0x0102, 8)?;
            assert_eq!(message(edit.0, 0x000e, 0)?, 0);
            Ok(())
        })
        .unwrap();
    }

    #[test]
    fn input_contract() {
        let mut keys = Vec::new();
        let mut out = Vec::new();
        stream(
            &[1, 0, 1, 0, 65, 0, 0, 0, 1, 0, 3, 0, 0, 0, 0, 0][..],
            &mut out,
            |key| {
                keys.push(key);
                Ok(vec![0; SIZE])
            },
        )
        .unwrap();
        assert_eq!(keys, [None, Some(65)]);
        assert_eq!(out.len(), 2 * (SIZE + 12));
        assert_eq!(&out[..12], b"WZN1\x01\0\x40\x01\xb0\0\0\0");
        for bad in [
            [2, 0, 3, 0, 0, 0, 0, 0],
            [1, 0, 1, 0, 27, 0, 0, 0],
            [1, 0, 2, 0, 0, 0, 0, 0],
        ] {
            let failed = stream(&bad[..], io::sink(), |key| {
                assert_eq!(key, None);
                Ok(vec![0; SIZE])
            });
            assert!(failed.is_err());
        }
    }
}
