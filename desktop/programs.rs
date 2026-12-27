//! Launch immutable applications from the guest image and present their stdout.
use super::*;
use Box2 as R;
const NAMES: [&str; 3] = ["Prime List", "Temperature", "Calendar"];
const PLATFORM: [&str; 3] = ["Linux", "Windows", "macOS"];
const FILES: [&str; 3] = ["linux.elf", "windows.exe", "macos.macho"];
const FORMATS: [&str; 3] = ["ELF64", "PE32+", "Mach-O"];
const ICON: [usize; 3] = [3, 1, 10];

pub struct Programs {
    selected: usize,
    last: Option<(usize, u64, i32, i32)>,
    output: Text<1024>,
    status: Text<60>,
}
impl Programs {
    pub fn new() -> Self {
        Self {
            selected: 0,
            last: None,
            output: Text::new(),
            status: Text::new(),
        }
    }
    pub fn clear_click(&mut self) {
        self.last = None;
    }
    fn select(&mut self, i: usize) {
        if i != self.selected {
            self.selected = i;
            self.output.clear();
            self.status.clear();
        }
    }
    fn run(&mut self) {
        let result = syscall(8, self.selected as u64, 0);
        self.last = None;
        self.output.clear();
        self.status.clear();
        if result == u64::MAX {
            self.status.push_str("Unsupported executable");
            return;
        }
        let code = result >> 32;
        let n = (result as u32 as usize).min(1024);
        // SAFETY: the kernel publishes a bounded result in the reserved desktop
        // response area. No other launch can occur during this synchronous copy.
        let bytes = unsafe { core::slice::from_raw_parts(0x0540_0000 as *const u8, n) };
        for &b in bytes {
            self.output.push(b);
        }
        if code >> 8 == 1 {
            let _ = write!(self.status, "Process exited with code {}", code & 255);
        } else {
            self.status.push_str(match code {
                0x400 => "Memory fault",
                0x401 => "CPU exception",
                0x402 => "Time limit reached",
                _ => "Process stopped",
            });
        }
    }
}
impl Desk {
    pub fn program_click(&mut self, i: usize) {
        let now = syscall(5, 0, 0);
        let repeat = self.programs.last.is_some_and(|(prev, time, x, y)| {
            prev == i
                && now.wrapping_sub(time) <= 50
                && x.abs_diff(self.x) <= 6
                && y.abs_diff(self.y) <= 6
        });
        self.programs.select(i);
        self.programs.last = Some((i, now, self.x, self.y));
        if repeat {
            self.session.open(App::Applications);
            self.programs.run();
        }
    }
    pub fn program_key(&mut self, b: u8) {
        let i = self.programs.selected;
        match b {
            0x80 | 0x82 => self.programs.select((i + 2) % 3),
            9 | 0x81 | 0x83 => self.programs.select((i + 1) % 3),
            13 => self.programs.run(),
            _ => {}
        }
    }
    pub fn shortcuts(&mut self, c: &mut Canvas) {
        for i in 0..3 {
            let y = 22 + i as i32 * 100;
            let r = R(1014, y, 130, 92);
            let hover = self.bind(r, Hit::Program(i));
            let selected = self
                .programs
                .last
                .is_some_and(|(p, _, x, _)| x >= 1014 && p == i);
            if hover || selected {
                c.tint(r, 10, 0x82e0ff, if selected { 84 } else { 38 });
            }
            c.icon(ICON[i], 1059, y + 7, 40);
            c.center(1080, y + 54, NAMES[i], 2, 0x020817);
            c.center(1079, y + 53, NAMES[i], 2, 0xffffff);
            c.center(1079, y + 72, PLATFORM[i], 0, 0xd1e8ff);
        }
    }
    pub fn programs(&mut self, c: &mut Canvas, w: Window) {
        let t = self.theme();
        let x = w.x;
        let y = w.y;
        let k = self.programs.selected;
        c.text(x + 22, y + 65, "Installed applications", 3, t.fg);
        for i in 0..3 {
            let r = R(x + 16, y + 106 + i as i32 * 83, 213, 74);
            let hover = self.bind(r, Hit::Program(i));
            c.round(
                r,
                10,
                if hover {
                    t.hot
                } else if k == i {
                    t.tile
                } else {
                    t.bg
                },
            );
            if k == i {
                c.round(R(r.0, r.1 + 15, 3, 44), 1, t.blue);
            }
            c.icon(ICON[i], x + 30, r.1 + 21, 28);
            c.text(x + 72, r.1 + 13, NAMES[i], 2, t.fg);
            let mut label = Text::<48>::new();
            let _ = write!(label, "{}   /   {}", PLATFORM[i], FORMATS[i]);
            c.text(x + 72, r.1 + 39, label.as_str(), 0, t.sub);
        }
        c.text(x + 22, y + w.h - 97, "Double-click to run", 1, t.sub);
        let button = R(x + 21, y + w.h - 66, 202, 44);
        let hot = self.bind(button, Hit::Run);
        c.round(button, 9, if hot { t.hot } else { t.blue });
        c.center(
            x + 122,
            button.1 + 13,
            "Run application",
            2,
            if hot { t.fg } else { t.bg },
        );
        c.rect(R(x + 246, y + 45, 1, w.h - 46), t.line);
        let mut info = Text::<64>::new();
        let _ = write!(
            info,
            "{}    /    {} bytes    /    x86-64",
            FILES[k],
            syscall(7, k as u64, 0)
        );
        c.text(x + 268, y + 68, info.as_str(), 1, t.sub);
        let area = R(x + 263, y + 106, w.w - 280, w.h - 169);
        c.round(area, 10, 0x08131f);
        if self.programs.status.is_empty() {
            c.center(
                area.0 + area.2 / 2,
                area.1 + area.3 / 2 - 15,
                "Output will appear here",
                1,
                0x9bafbf,
            );
        } else {
            for (row, line) in self.programs.output.as_str().lines().enumerate() {
                let row = row as i32;
                let col = row / (area.3 / 18 - 1);
                let line_y = row % (area.3 / 18 - 1);
                if col >= 2 {
                    break;
                }
                let xx = area.0 + 14 + col * (area.2 / 2);
                if line.bytes().any(|b| b.is_ascii_alphabetic()) && row <= 2 {
                    c.text(xx, area.1 + 11 + line_y * 18, line, 2, 0xd9edff);
                    continue;
                }
                for (j, b) in line.as_bytes().iter().enumerate() {
                    let letter = core::str::from_utf8(core::slice::from_ref(b)).unwrap();
                    c.text(
                        xx + j as i32 * 8,
                        area.1 + 11 + line_y * 18,
                        letter,
                        0,
                        0xd9edff,
                    );
                }
            }
            c.text(
                x + 268,
                y + w.h - 42,
                self.programs.status.as_str(),
                2,
                t.blue,
            );
        }
    }
}
