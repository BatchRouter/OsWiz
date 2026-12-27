#![no_std]
#![no_main]
use core::{
    arch::{asm, global_asm},
    fmt::Write,
};
mod notes;
mod programs;
mod settings;
use shellwiz_session::{APPS, App, Session, SettingsAction, Text, Window};
mod draw;
mod ui;
use draw::{Box2, Canvas};

global_asm!(
    ".section .entry,\"ax\"",
    " .global _start",
    "_start:",
    "call desktop",
    "ud2"
);

fn syscall(n: u64, a: u64, b: u64) -> u64 {
    let v;
    // SAFETY: the KernelWiz guest ABI uses RAX, RDI and RSI and restores
    // all other registers apart from RCX and R11.
    unsafe {
        asm!("syscall",inlateout("rax") n=>v,in("rdi") a,in("rsi") b,lateout("rcx") _,lateout("r11") _);
    }
    v
}
fn exit(n: u64) -> ! {
    syscall(60, n, 0);
    loop {
        core::hint::spin_loop()
    }
}
#[panic_handler]
fn panic(_: &core::panic::PanicInfo<'_>) -> ! {
    exit(1)
}

#[derive(Default, Copy, Clone, PartialEq)]
struct Clock {
    hour: u8,
    minute: u8,
    second: u8,
    day: u8,
    month: u8,
    year: u16,
}
impl Clock {
    fn read() -> Self {
        let t = syscall(3, 0, 0);
        Self {
            second: t as u8,
            hour: (t >> 16) as u8,
            minute: (t >> 8) as u8,
            day: (t >> 24) as u8,
            month: (t >> 32) as u8,
            year: (t >> 40) as u16,
        }
    }
    fn time(self) -> Text<16> {
        let mut a = Text::new();
        let _ = write!(a, "{:02}:{:02}", self.hour, self.minute);
        a
    }
    fn date(self) -> Text<20> {
        let mut a = Text::new();
        let m = [
            "", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
        ]
        .get(self.month as usize)
        .unwrap_or(&"");
        let _ = write!(a, "{} {} {}", self.day, m, self.year);
        a
    }
}
#[derive(Clone, Copy, PartialEq)]
enum Hit {
    None,
    Open(App),
    Pin(App),
    Focus(App),
    Move(App),
    Min(App),
    Max(App),
    Close(App),
    Start,
    Search,
    Key(u8),
    Power,

    Settings(SettingsAction),
    Program(usize),
    Run,
    Desktop,
    Hide,
    Cancel,
    Confirm,
    Note(notes::Action),
}
struct Desk {
    session: Session,
    programs: programs::Programs,
    notebook: notes::Notebook,
    x: i32,
    y: i32,
    held: bool,
    right: bool,
    drag: Option<(App, i32, i32)>,
    clock: Clock,
    power: bool,
    hover: Hit,
    buttons: [(Box2, Hit); 512],
    len: usize,
}

impl Desk {
    fn hit(&self) -> Hit {
        self.buttons[..self.len]
            .iter()
            .rev()
            .find(|(r, _)| r.contains(self.x, self.y))
            .map(|(_, h)| *h)
            .unwrap_or(Hit::Desktop)
    }
    fn bind(&mut self, r: Box2, h: Hit) -> bool {
        if self.len == self.buttons.len() {
            return false;
        }
        self.buttons[self.len] = (r, h);
        self.len += 1;
        r.contains(self.x, self.y)
    }
    fn click(&mut self, h: Hit) {
        let s = &mut self.session;
        if self.power {
            if h == Hit::Confirm {
                exit(0)
            }
            self.power = false;
            return;
        }
        if s.start
            && !matches!(
                h,
                Hit::Start | Hit::Search | Hit::Power | Hit::Open(_) | Hit::Pin(_) | Hit::None
            )
        {
            s.dismiss_start();
            return;
        }
        if !matches!(h, Hit::Program(_)) {
            self.programs.clear_click();
        }
        match h {
            Hit::Open(a) | Hit::Focus(a) => s.open(a),
            Hit::Pin(a) => s.taskbar(a),
            Hit::Move(a) => {
                s.open(a);
                let w = s.window(a);
                if !w.maximized {
                    self.drag = Some((a, self.x - w.x, self.y - w.y));
                }
            }
            Hit::Min(a) => s.minimize(a),
            Hit::Max(a) => s.toggle_maximize(a),
            Hit::Close(a) => s.close(a),
            Hit::Start => s.toggle_start(),
            Hit::Search => s.start_search(),
            Hit::Key(b) => {
                s.open(App::Calculator);
                s.calculator.key(b);
            }
            Hit::Power => {
                s.dismiss_start();
                self.power = true;
            }
            Hit::Settings(a) => self.setting(a),
            Hit::Program(i) => {
                if s.window(App::Applications).visible()
                    && s.window(App::Applications).x <= self.x
                    && self.x < s.window(App::Applications).x + s.window(App::Applications).w
                    && self.y >= s.window(App::Applications).y
                    && self.y < s.window(App::Applications).y + s.window(App::Applications).h
                {
                    s.open(App::Applications);
                }
                self.program_click(i);
            }
            Hit::Run => {
                s.open(App::Applications);
                self.program_key(13);
            }
            Hit::Note(action) => {
                s.open(App::Notes);
                self.note_action(action);
            }
            Hit::Hide => {
                for a in APPS {
                    s.minimize(a);
                }
            }
            _ => {}
        }
    }
    fn key(&mut self, b: u8) {
        if self.power {
            if b == 13 {
                exit(0)
            }
            self.power = false;
            return;
        }
        let s = &mut self.session;
        if !s.start && b < 0x84 {
            match s.focused() {
                Some(App::Notes) => {
                    self.notebook.key(b);
                    return;
                }
                Some(App::Applications) => {
                    self.program_key(b);
                    return;
                }
                _ => {}
            }
        }
        if s.key(b) {
            let line = s.terminal.input.take();
            let cmd = line.as_str().trim();
            let out = &mut s.terminal.output;
            out.clear();
            if cmd != "clear" {
                let _ = writeln!(out, "> {cmd}\n");
            }
            match cmd {
                "help" | "" => {
                    let _ = write!(
                        out,
                        "status   date   apps   echo   clear   test   poweroff\nopen <app>   Start an app by name"
                    );
                }
                "status" | "uname" => {
                    let _ = write!(
                        out,
                        "OsWiz   /   KernelWiz 0.1.0   /   x86-64\nLab session   PID {}   Ring 3\n1152 x 720   32-bit display   64 MiB VM\n{} kernel calls since boot",
                        syscall(39, 0, 0),
                        syscall(4, 0, 0)
                    );
                }
                "date" | "time" => {
                    let _ = write!(
                        out,
                        "{}  {} UTC",
                        self.clock.date().as_str(),
                        self.clock.time().as_str()
                    );
                }
                "apps" => {
                    for a in APPS {
                        let _ = writeln!(out, "{}", a.title());
                    }
                }
                "test" => {
                    let _ = write!(
                        out,
                        "{}",
                        if syscall(9, 0, 0) == 1 {
                            "PASS   Shell isolation, exception recovery, watchdog"
                        } else {
                            "FAIL   Check kernel log"
                        }
                    );
                }
                "poweroff" => self.power = true,
                "clear" => {}
                _ if cmd.starts_with("echo ") => {
                    let _ = write!(out, "{}", &cmd[5..]);
                }
                _ if cmd.starts_with("open ") => {
                    if let Some(a) = APPS.into_iter().find(|a| {
                        a.title().eq_ignore_ascii_case(cmd[5..].trim())
                            || (*a == App::Notes && cmd[5..].trim().eq_ignore_ascii_case("notes"))
                    }) {
                        let _ = write!(out, "Opened {}", a.title());
                        s.open(a);
                    } else {
                        let _ = write!(out, "Unknown app. Type apps to see the list.");
                    }
                }
                _ => {
                    let _ = write!(out, "Unknown command. Type help to see the list.");
                }
            }
        }
    }
}

#[unsafe(no_mangle)]
extern "C" fn desktop() -> ! {
    let mut d = Desk {
        session: Session::new(),
        programs: programs::Programs::new(),
        notebook: notes::Notebook::new(),
        x: 905,
        y: 570,
        held: false,
        right: false,
        drag: None,
        clock: Clock::read(),
        power: false,
        hover: Hit::None,
        buttons: [(Box2(0, 0, 0, 0), Hit::None); 512],
        len: 0,
    };
    d.session
        .terminal
        .output
        .push_str("OsWiz terminal\nType help for commands or status for system details.");
    let mut c = Canvas::new();
    let mut ticks = 0;
    let mut dirty = true;
    loop {
        if dirty {
            d.draw(&mut c);
            d.hover = d.hit();
            c.show(d.x, d.y, true);
        }
        dirty = false;
        let (ox, oy) = (d.x, d.y);
        for i in 0..64 {
            let ev = syscall(1, u64::from(i == 0), 0);
            if ev == 0 {
                break;
            }
            if ev & 0x100 != 0 {
                d.key(ev as u8);
                dirty = true;
                break;
            }
            let raw_x = (ev >> 16) as i16 as i32;
            let raw_y = (ev >> 32) as i16 as i32;
            if ev & 0x400 != 0 {
                (d.x, d.y) = d.session.preferences.absolute(raw_x, raw_y);
            } else {
                let (dx, dy) = d.session.preferences.motion(raw_x, raw_y);
                d.x = (d.x + dx).clamp(0, 1151);
                d.y = (d.y + dy).clamp(0, 719);
            }
            let (held, right) = d.session.preferences.buttons(ev & 1 != 0, ev & 2 != 0);
            if held && !d.held {
                // A pointer-only update does not normally relayout text. Resolve
                // the caret from the latest X coordinate before dispatching it.
                if matches!(d.hit(), Hit::Note(notes::Action::Caret(_))) {
                    d.draw(&mut c);
                }
                d.click(d.hit());
                dirty = true;
            }
            if right && !d.right {
                d.session.toggle_start();
                dirty = true;
            }
            if let Some((a, x, y)) = d.drag {
                d.session.move_to(a, d.x - x, d.y - y);
                dirty = true;
            }
            if !held {
                d.drag = None;
            }
            (d.held, d.right) = d.session.preferences.buttons(ev & 1 != 0, ev & 2 != 0);
            if dirty && (held || right) {
                break;
            }
        }
        ticks += 1;
        if ticks >= 50 {
            ticks = 0;
            let now = Clock::read();
            if !d.session.preferences.show_seconds {
                d.clock.second = now.second;
            }
            dirty |= now != d.clock;
            d.clock = now;
        }
        if (ox, oy) != (d.x, d.y) {
            if d.hover != d.hit() {
                dirty = true;
            }
            if !dirty {
                c.show(d.x, d.y, false);
            }
        }
    }
}
