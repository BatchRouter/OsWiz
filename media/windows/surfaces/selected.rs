//! Opt-in installed-guest programs. Only launcher mode accepts numeric
//! app aliases over the wire. Executable identity stays guest-local.
use super::*;
use std::ffi::OsString;
use std::mem::ManuallyDrop;
use std::os::windows::{ffi::OsStringExt, fs::OpenOptionsExt};

#[derive(Debug, PartialEq, Clone, Copy)]
pub(crate) enum Selection {
    CharacterMap,
    About,
    Editor,
}

fn usage() -> io::Error {
    io::Error::other("select distinct guest apps: charmap, winver or notepad")
}

pub(crate) fn parse(args: &[OsString]) -> io::Result<Vec<Selection>> {
    if !(1..=3).contains(&args.len()) {
        return Err(usage());
    }
    let mut selected = Vec::new();
    for arg in args {
        let app = match arg.to_str() {
            Some("charmap") => Selection::CharacterMap,
            Some("winver") => Selection::About,
            Some("notepad") => Selection::Editor,
            _ => return Err(usage()),
        };
        if selected.contains(&app) {
            return Err(usage());
        }
        selected.push(app);
    }
    Ok(selected)
}

#[repr(C)]
#[derive(Clone, Copy)]
struct Point {
    x: i32,
    y: i32,
}

#[link(name = "user32")]
extern "system" {
    fn WaitForInputIdle(process: Handle, ms: u32) -> u32;
    fn ChildWindowFromPointEx(parent: Handle, point: Point, flags: u32) -> Handle;
    fn ScreenToClient(window: Handle, point: *mut Point) -> i32;
    fn GetClassNameW(window: Handle, name: *mut u16, len: i32) -> i32;
    fn IsChild(parent: Handle, child: Handle) -> i32;
    fn IsWindowEnabled(window: Handle) -> i32;
    fn GetThreadDesktop(tid: u32) -> Handle;
    fn PostMessageW(window: Handle, message: u32, wp: usize, lp: isize) -> i32;
}

#[link(name = "kernel32")]
extern "system" {
    fn GetCurrentThreadId() -> u32;
}

// These applications have no document to discard. Request ordinary WM_CLOSE
// and release the owned handles even if a dialog refuses to close. In
// particular never apply the disposable editor's TerminateProcess policy.
struct Dialog {
    process: Handle,
    client: Client,
    interactive: bool,
}

impl Drop for Dialog {
    fn drop(&mut self) {
        unsafe {
            if WaitForSingleObject(self.process, 0) == 258 && self.client.owned() {
                PostMessageW(self.client.window, 0x0010, 0, 0);
                if WaitForSingleObject(self.process, 1500) == 258 {
                    eprintln!("Guest utility did not close. Shut down the disposable guest when finished.");
                }
            }
            CloseHandle(self.process);
        }
    }
}

fn pinned_executable(path: &[u16], expected: u64, pin: &str) -> io::Result<std::fs::File> {
    let path = OsString::from_wide(path);
    let mut file = std::fs::OpenOptions::new()
        .read(true)
        .share_mode(1)
        .open(path)?;
    let len = file.metadata()?.len();
    if len != expected || !(1..=16 << 20).contains(&len) {
        return Err(io::Error::other("unexpected guest utility size"));
    }
    let mut bytes = vec![0; len as usize];
    file.read_exact(&mut bytes)?;
    if digest(&bytes)? != pin {
        return Err(io::Error::other("guest utility SHA-256 mismatch"));
    }
    Ok(file)
}

impl Dialog {
    fn launch(desktop: &mut [u16], selection: Selection) -> io::Result<Self> {
        // System32 from the reviewed Enterprise LTSC 2024 x64 evaluation install.esd.
        let (file, len, pin) = match selection {
            Selection::CharacterMap => (
                r"\charmap.exe",
                274432,
                "7e36122b493b6a3902ef9a335221c2c38b7cc514be617fd1e6ac02ee5f2b54fb",
            ),
            Selection::About => (
                r"\winver.exe",
                32768,
                "53de1af89065816ccfad467e8fde2c2ed9dd5092c57af3b1b878c20e7d424001",
            ),
            _ => return Err(usage()),
        };
        let mut system = vec![0u16; 32768];
        let n = unsafe { GetSystemDirectoryW(system.as_mut_ptr(), system.len() as u32) } as usize;
        if n == 0 || n >= system.len() {
            return Err(io::Error::last_os_error());
        }
        let mut path = system[..n].to_vec();
        path.extend(wide(file));
        let _verified = pinned_executable(&path[..path.len() - 1], len, pin)?;
        let mut startup: Startup = unsafe { zeroed() };
        startup.size = size_of::<Startup>() as u32;
        startup.desktop = desktop.as_mut_ptr();
        startup.flags = 1;
        startup.show = 4;
        // PROCESS_INFORMATION shares the ABI used by the editor. Transfer
        // only its handles, never invoke that type's destructive destructor.
        let mut info = ManuallyDrop::new(unsafe { zeroed::<Process>() });
        if unsafe {
            CreateProcessW(
                path.as_ptr(),
                null_mut(),
                null_mut(),
                null_mut(),
                0,
                0,
                null_mut(),
                system.as_ptr(),
                &mut startup,
                &mut *info,
            )
        } == 0
        {
            return Err(io::Error::last_os_error());
        }
        unsafe {
            CloseHandle(info.thread);
        }
        let mut app = Self {
            process: info.process,
            client: Client {
                pid: info.pid,
                window: 0,
                target: 0,
            },
            interactive: selection == Selection::CharacterMap,
        };
        unsafe {
            WaitForInputIdle(app.process, 5000);
        }
        let deadline = Instant::now() + Duration::from_secs(3);
        while Instant::now() < deadline && unsafe { WaitForSingleObject(app.process, 0) } == 258 {
            if let Some(window) = find_client(info.pid) {
                app.client.window = window;
                app.client.size()?;
                return Ok(app);
            }
            std::thread::sleep(Duration::from_millis(50));
        }
        Err(io::Error::other(
            "expected a fresh utility with its own visible client",
        ))
    }

    fn capture(&mut self, size: apps::Size, event: Option<apps::Input>) -> io::Result<Vec<u8>> {
        if unsafe { WaitForSingleObject(self.process, 0) } != 258 || self.client.size()? != size {
            return Err(io::Error::other("guest utility exited or changed size"));
        }
        if let Some(input) = event.filter(|_| self.interactive) {
            self.client.input(input)?;
        }
        // PrintWindow can block in the utility. Give the worker its own
        // deadline without killing the application or switching desktops.
        let client = self.client;
        let desktop = unsafe { GetThreadDesktop(GetCurrentThreadId()) };
        let (done, wait) = mpsc::sync_channel(1);
        std::thread::spawn(move || {
            let result = if desktop != 0 && unsafe { SetThreadDesktop(desktop) } != 0 {
                client.print(size)
            } else {
                Err(io::Error::last_os_error())
            };
            let _ = done.send(result);
        });
        wait.recv_timeout(Duration::from_secs(5))
            .map_err(|_| io::Error::other("guest print timed out"))?
    }
}

fn find_client(pid: u32) -> Option<Handle> {
    // This is invoked only on the newly created desktop. Do not follow a
    // launcher to an existing instance or choose a window by title.
    let mut window = 0;
    for _ in 0..64 {
        unsafe {
            window = FindWindowExW(0, window, null(), null());
            if window == 0 {
                break;
            }
            if !owns(window, pid) || IsWindowVisible(window) == 0 {
                continue;
            }
            let owner = GetWindow(window, 4); // GW_OWNER, allow an invisible same-process owner
            if owner == 0 || (owns(owner, pid) && IsWindowVisible(owner) == 0) {
                return Some(window);
            }
        }
    }
    None
}

#[derive(Clone, Copy)]
struct Client {
    pid: u32,
    window: Handle,
    target: Handle,
}

fn lost() -> io::Error {
    io::Error::other("guest utility client unavailable")
}

impl Client {
    fn owned(&self) -> bool {
        owns(self.window, self.pid)
    }

    fn size(&self) -> io::Result<apps::Size> {
        let mut area = [0; 4];
        if !self.owned()
            || unsafe {
                IsWindowVisible(self.window) == 0
                    || IsIconic(self.window) != 0
                    || IsWindowEnabled(self.window) == 0
                    || GetClientRect(self.window, &mut area) == 0
            }
        {
            return Err(lost());
        }
        apps::Size::checked(area[2], area[3])
    }

    fn print(&self, size: apps::Size) -> io::Result<Vec<u8>> {
        if self.size()? != size {
            return Err(lost());
        }
        render_sized(size, false, |dc| {
            if unsafe { PrintWindow(self.window, dc, 1) } == 0 || self.size()? != size {
                return Err(lost());
            }
            Ok(())
        })
    }

    fn child(&self, hwnd: Handle) -> bool {
        self.owned()
            && owns(hwnd, self.pid)
            && unsafe {
                IsChild(self.window, hwnd) != 0
                    && IsWindowVisible(hwnd) != 0
                    && IsWindowEnabled(hwnd) != 0
            }
    }

    fn input(&mut self, input: apps::Input) -> io::Result<()> {
        let size = self.size()?;
        match input {
            apps::Input::Key(ch) => {
                if self.child(self.target) && text_control(&class(self.target)?) {
                    message(self.target, 0x0102, ch.into())?;
                }
            }
            apps::Input::Click(x, y) => {
                if x >= size.width || y >= size.height {
                    return Err(lost());
                }
                self.target = 0;
                let mut point = Point {
                    x: x.into(),
                    y: y.into(),
                };
                // Skip invisible, disabled and transparent children. No
                // desktop hit testing, popup interaction or global input.
                let hwnd = unsafe { ChildWindowFromPointEx(self.window, point, 7) };
                if !self.child(hwnd) {
                    return Ok(());
                }
                let name = class(hwnd)?;
                if text_control(&name) {
                    self.target = hwnd;
                } else if !matches!(
                    name.as_str(),
                    "chargridwclass" | "gridwndclass" | "listwndclass" | "listbox"
                ) {
                    return Ok(());
                }
                let mut screen = [point.x, point.y];
                if unsafe { ClientToScreen(self.window, &mut screen) } == 0 {
                    return Err(lost());
                }
                point = Point {
                    x: screen[0],
                    y: screen[1],
                };
                let mut area = [0; 4];
                if unsafe {
                    ScreenToClient(hwnd, &mut point) == 0 || GetClientRect(hwnd, &mut area) == 0
                } || !(0..area[2]).contains(&point.x)
                    || !(0..area[3]).contains(&point.y)
                {
                    return Ok(());
                }
                let pos = ((point.y as isize) << 16) | point.x as isize;
                for (msg, buttons) in [(0x0201, 1), (0x0202, 0)] {
                    if !self.child(hwnd) {
                        return Err(lost());
                    }
                    send(hwnd, msg, buttons, pos)?;
                }
            }
        }
        Ok(())
    }
}

fn class(hwnd: Handle) -> io::Result<String> {
    let mut buffer = [0; 128];
    let len = unsafe { GetClassNameW(hwnd, buffer.as_mut_ptr(), buffer.len() as i32) };
    if len <= 0 {
        return Err(lost());
    }
    Ok(String::from_utf16_lossy(&buffer[..len as usize]).to_ascii_lowercase())
}

fn text_control(name: &str) -> bool {
    matches!(name, "edit" | "richedit20w" | "richedit50w")
}

enum App {
    Utility(Dialog, apps::Size),
    Note(Editor),
}

impl App {
    fn open(
        desktop: &mut [u16],
        selection: Selection,
        slot: i32,
    ) -> io::Result<(apps::Size, Self)> {
        if selection == Selection::Editor {
            // Each launch owns a new process and blank, unsaved document.
            Ok((
                apps::FIXED,
                Self::Note(Editor::open(Some(desktop), Some(slot))?),
            ))
        } else {
            let utility = Dialog::launch(desktop, selection)?;
            let size = utility.client.size()?;
            Ok((size, Self::Utility(utility, size)))
        }
    }

    fn capture(&mut self, event: Option<apps::Input>) -> io::Result<Vec<u8>> {
        match self {
            Self::Note(editor) => editor.capture(event),
            Self::Utility(dialog, size) => dialog.capture(*size, event),
        }
    }
}

fn installed_desktop(action: impl FnOnce(&mut [u16]) -> io::Result<()> + Send) -> io::Result<()> {
    if !cfg!(target_arch = "x86_64") || mini_nt() {
        return Err(io::Error::other(
            "selected apps require an installed Windows x64 guest",
        ));
    }
    private_desktop(action)
}

fn launcher_selection(id: u16, alias: u16) -> io::Result<(Selection, String)> {
    match alias {
        1 => Ok((Selection::Editor, format!("Notepad - Temporary {id}"))),
        2 => Ok((Selection::CharacterMap, "Character Map".to_owned())),
        #[cfg(oswiz_lab_about)]
        3 => Ok((Selection::About, "About Windows".to_owned())),
        _ => Err(usage()),
    }
}

pub(crate) fn launcher(
    input: &std::fs::File,
    output: PortWriter<&std::fs::File>,
) -> io::Result<()> {
    installed_desktop(move |desktop| {
        apps::launcher(
            input,
            output,
            |id, alias| {
                let (selection, label) = launcher_selection(id, alias)?;
                let (size, mut app) = App::open(desktop, selection, i32::from(id - 1))?;
                if let App::Note(editor) = &mut app {
                    editor.launcher_size = Some(size);
                }
                Ok((label, size, app))
            },
            App::capture,
            |app, size| match app {
                App::Note(editor) => editor.resize(size),
                App::Utility(..) => Err(usage()),
            },
        )
    })
}

pub(crate) fn publish(
    input: &std::fs::File,
    output: PortWriter<&std::fs::File>,
    selected: Vec<Selection>,
) -> io::Result<()> {
    installed_desktop(move |desktop| {
        let mut slots = Vec::new();
        for selection in selected {
            let label = match selection {
                Selection::CharacterMap => "Character Map",
                Selection::About => "About Windows",
                Selection::Editor => "Notepad - Temporary",
            };
            let (size, app) = App::open(desktop, selection, 0)?;
            slots.push((label, size, app));
        }
        apps::stream_sized(input, output, slots, App::capture)
    })
}

#[cfg(test)]
pub(crate) fn synthetic_controls(input: &[u8], output: &mut Vec<u8>) -> io::Result<()> {
    private_desktop(|_| crate::run(input, output))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::windows::ffi::OsStrExt;

    #[test]
    fn launcher_allowlist() {
        assert_eq!(launcher_selection(4, 1).unwrap().0, Selection::Editor);
        assert_eq!(launcher_selection(1, 2).unwrap().0, Selection::CharacterMap);
        if cfg!(oswiz_lab_about) {
            assert_eq!(
                launcher_selection(2, 3).unwrap(),
                (Selection::About, "About Windows".into())
            );
        } else {
            assert!(launcher_selection(2, 3).is_err());
        }
        for alias in [0, 4, u16::MAX] {
            assert!(launcher_selection(1, alias).is_err());
        }
    }

    #[test]
    fn local_aliases_only() {
        let aliases = |args: &[&str]| parse(&args.iter().map(OsString::from).collect::<Vec<_>>());
        assert_eq!(
            aliases(&["winver", "notepad", "charmap"]).unwrap(),
            [Selection::About, Selection::Editor, Selection::CharacterMap]
        );
        for bad in [
            &[][..],
            &["charmap", "charmap"],
            &["calc"],
            &["winver.exe"],
            &[r"C:\Windows\System32\charmap.exe"],
            &["charmap=hash"],
            &["notepad", "file.txt"],
            &["--guest-port"],
            &["--pid", "123"],
        ] {
            assert!(aliases(bad).is_err());
        }
    }

    #[test]
    fn executable_size_and_content_required() {
        let path = std::env::temp_dir().join(format!("oswiz-test-pin-{}", std::process::id()));
        let mut fixture = std::fs::File::create_new(&path).unwrap();
        fixture.write_all(b"private test data").unwrap();
        drop(fixture);
        let name: Vec<_> = path.as_os_str().encode_wide().collect();
        let hash = digest(b"private test data").unwrap();
        assert!(pinned_executable(&name, 17, &hash).is_ok());
        assert!(pinned_executable(&name, 18, &hash).is_err());
        assert!(pinned_executable(&name, 17, PIN).is_err());
        std::fs::remove_file(path).unwrap();
    }

    #[test]
    fn private_window_and_owned_child_input() {
        private_desktop(|_| {
            // All controls exist only on the synthetic, non-input desktop.
            // No utility executable, guest port or personal window involved.
            let parent = Window::new("STATIC", 0x10000000)?;
            let child = |class: &str, x: i32| {
                let hwnd = unsafe {
                    CreateWindowExW(
                        0,
                        wide(class).as_ptr(),
                        wide("Test").as_ptr(),
                        0x50000000,
                        x,
                        12,
                        100,
                        40,
                        parent.0,
                        0,
                        0,
                        null_mut(),
                    )
                };
                assert_ne!(hwnd, 0);
                Window(hwnd)
            };
            let edit = child("EDIT", 10);
            let button = child("BUTTON", 150);
            let mut client = Client {
                pid: std::process::id(),
                window: parent.0,
                target: 0,
            };
            assert_eq!(find_client(client.pid), Some(parent.0));
            assert_eq!(find_client(0), None);
            assert!(Client { pid: 0, ..client }.size().is_err());
            assert!(client.child(edit.0));
            assert!(!client.child(parent.0));
            let size = client.size()?;
            let first = client.print(size)?;
            assert_eq!(first.len(), size.bytes());
            client.input(apps::Input::Click(24, 21))?;
            assert_eq!(client.target, edit.0);
            client.input(apps::Input::Key(65))?;
            assert_eq!(message(edit.0, 0x000e, 0)?, 5);
            assert!(client.print(size)? != first);
            client.input(apps::Input::Click(175, 21))?;
            assert_eq!(client.target, 0);
            client.input(apps::Input::Key(66))?;
            assert_eq!(message(edit.0, 0x000e, 0)?, 5);
            assert_eq!(message(button.0, 0x000e, 0)?, 4);
            assert!(client.input(apps::Input::Click(W, 5)).is_err());
            assert!(client.print(apps::Size::checked(1, 1)?).is_err());
            Ok(())
        })
        .unwrap();
    }
}
