use super::*;
use Box2 as R;
#[derive(Clone, Copy)]
struct Theme {
    bg: u32,
    fg: u32,
    sub: u32,
    tile: u32,
    line: u32,
    hot: u32,
    blue: u32,
}
const DARK: Theme = Theme {
    bg: 0x101d2d,
    fg: 0xf1f7ff,
    sub: 0xa1b6ca,
    tile: 0x1a2c40,
    line: 0x30465a,
    hot: 0x28455d,
    blue: 0x5adedf,
};
const LIGHT: Theme = Theme {
    bg: 0xf7fbff,
    fg: 0x142a43,
    sub: 0x49627a,
    tile: 0xe4eef8,
    line: 0xc2d5e5,
    hot: 0xc4e5f6,
    blue: 0x006a83,
};
impl Desk {
    fn theme(&self) -> Theme {
        if self.session.dark { DARK } else { LIGHT }
    }
    pub fn draw(&mut self, c: &mut Canvas) {
        self.len = 0;
        c.background(self.session.wallpaper);
        for (i, a) in [App::Terminal, App::Notes, App::Calculator, App::Settings]
            .into_iter()
            .enumerate()
        {
            let y = 22 + i as i32 * 92;
            if self.bind(R(12, y, 92, 84), Hit::Open(a)) {
                c.tint(R(12, y, 92, 84), 10, 0xffffff, 38);
            }
            c.icon(a.index(), 38, y + 7, 40);
            c.center(59, y + 55, a.title(), 2, 0x051022);
            c.center(58, y + 54, a.title(), 2, 0xffffff);
        }
        let mut order = [App::Welcome; 6];
        let mut n = 0;
        for a in self.session.visible() {
            order[n] = a;
            n += 1;
        }
        for &a in &order[..n] {
            self.window(c, a);
        }
        if self.session.start {
            self.bind(R(0, 0, 1152, 660), Hit::Desktop);
            self.launcher(c);
        }
        self.bar(c);
        let t = self.theme();
        if self.power {
            c.tint(R(0, 0, 1152, 720), 0, 0x020818, 162);
            let r = R(377, 263, 398, 194);
            c.panel(r, t.bg, t.line);
            self.bind(R(0, 0, 1152, 720), Hit::Cancel);
            c.text(404, 288, "Shut down OsWiz?", 4, t.fg);
            c.text(
                404,
                331,
                "This will close the VM and erase your notes.",
                1,
                t.sub,
            );
            for (x, label, h) in [
                (511, "Cancel", Hit::Cancel),
                (630, "Shut down", Hit::Confirm),
            ] {
                let r = R(x, 391, 110, 40);
                let over = self.bind(r, h);
                c.round(
                    r,
                    8,
                    if over {
                        t.hot
                    } else if x == 630 {
                        0xb43e50
                    } else {
                        t.tile
                    },
                );
                c.center(
                    x + 55,
                    403,
                    label,
                    2,
                    if x == 630 && !over { 0xffffff } else { t.fg },
                );
            }
        }
    }
    fn bar(&mut self, c: &mut Canvas) {
        let t = self.theme();
        c.tint(R(0, 660, 1152, 60), 0, t.bg, 247);
        c.rect(R(0, 660, 1152, 1), t.line);
        c.icon(6, 23, 680, 20);
        c.text(52, 682, "OsWiz", 2, t.fg);
        let start = R(312, 668, 46, 44);
        if self.bind(start, Hit::Start) || self.session.start {
            c.round(start, 9, t.hot);
        }
        for i in 0..4 {
            c.round(
                R(322 + i % 2 * 14, 677 + i / 2 * 14, 12, 12),
                3,
                [0x40cef2, 0x50e3ca, 0x378df8, 0x37b7ff][i as usize],
            );
        }
        let search = R(368, 672, 153, 36);
        let over = self.bind(search, Hit::Search);
        c.round(search, 18, if over { t.hot } else { t.tile });
        c.icon(8, 381, 680, 20);
        c.text(411, 682, "Search", 1, t.sub);
        for (i, a) in [
            App::Welcome,
            App::Terminal,
            App::Notes,
            App::Calculator,
            App::Settings,
            App::About,
        ]
        .into_iter()
        .enumerate()
        {
            let x = 535 + i as i32 * 51;
            let r = R(x, 668, 46, 44);
            let active = self.session.focused() == Some(a);
            if self.bind(r, Hit::Pin(a)) || active {
                c.round(r, 9, t.hot);
            }
            c.icon(a.index(), x + 9, 675, 28);
            if self.session.window(a).open {
                let w = if active { 20 } else { 7 };
                c.round(
                    R(x + 23 - w / 2, 708, w, 3),
                    1,
                    if active { t.blue } else { t.sub },
                );
            }
        }
        if self.bind(R(950, 671, 40, 40), Hit::Power) {
            c.round(R(950, 671, 40, 40), 9, t.hot);
        }
        c.icon(7, 960, 681, 20);
        c.center(1060, 670, self.clock.time().as_str(), 2, t.fg);
        c.center(1060, 692, self.clock.date().as_str(), 0, t.sub);
        let over = self.bind(R(1131, 660, 21, 60), Hit::Hide);
        c.rect(R(1135, 673, 2, 34), if over { t.blue } else { t.line });
    }
    fn launcher(&mut self, c: &mut Canvas) {
        let t = self.theme();
        let r = R(323, 257, 506, 391);
        c.panel(r, t.bg, t.line);
        self.bind(r, Hit::None);
        c.round(R(350, 282, 452, 42), 18, t.tile);
        c.icon(8, 364, 293, 20);
        let search = self.session.search.as_str();
        c.text(
            394,
            294,
            if search.is_empty() {
                "Search apps"
            } else {
                search
            },
            1,
            if search.is_empty() { t.sub } else { t.fg },
        );
        c.text(
            353,
            347,
            if search.is_empty() {
                "Pinned"
            } else {
                "Results"
            },
            2,
            t.fg,
        );
        let mut i = 0;
        for a in APPS {
            if self.session.matches(a) {
                let x = 350 + i % 3 * 153;
                let y = 378 + i / 3 * 95;
                let r = R(x, y, 145, 88);
                if self.bind(r, Hit::Open(a)) || self.session.selected == a.index() {
                    c.round(r, 9, t.hot);
                }
                c.icon(a.index(), x + 52, y + 10, 40);
                c.center(x + 72, y + 58, a.title(), 1, t.fg);
                i += 1;
            }
        }
        if i == 0 {
            c.center(576, 438, "No matching apps", 3, t.sub);
        }
        c.rect(R(324, 578, 504, 1), t.line);
        c.icon(9, 354, 598, 28);
        c.text(395, 604, "Local session", 2, t.fg);
        if self.bind(R(754, 590, 44, 44), Hit::Power) {
            c.round(R(754, 590, 44, 44), 9, t.hot);
        }
        c.icon(7, 766, 602, 20);
    }
    fn window(&mut self, c: &mut Canvas, a: App) {
        let t = self.theme();
        let w = self.session.window(a);
        let Window { x, y, w: b, h, .. } = w;
        let active = self.session.focused() == Some(a);
        let frame = R(x, y, b, h);
        self.bind(frame, Hit::Focus(a));
        if w.maximized {
            c.rect(frame, t.bg);
        } else {
            c.panel(frame, t.bg, if active { t.hot } else { t.line });
        }
        self.bind(R(x + 1, y + 1, b - 2, 44), Hit::Move(a));
        c.icon(a.index(), x + 16, y + 12, 20);
        c.text(
            x + 46,
            y + 14,
            a.title(),
            2,
            if active { t.fg } else { t.sub },
        );
        for (i, act) in [Hit::Min(a), Hit::Max(a), Hit::Close(a)]
            .into_iter()
            .enumerate()
        {
            let r = R(x + b - 133 + i as i32 * 42, y + 5, 40, 34);
            let over = self.bind(r, act);
            if over {
                c.round(r, 7, if i == 2 { 0xb7334b } else { t.hot });
            }
            let u = r.0 + 15;
            let v = y + 17;
            match i {
                0 => c.rect(R(u, v + 5, 11, 1), t.fg),
                1 => {
                    if w.maximized {
                        c.round(R(u + 2, v - 2, 10, 10), 2, t.fg);
                        c.round(R(u + 3, v - 1, 8, 8), 1, t.bg);
                    }
                    c.round(R(u, v, 10, 10), 2, t.fg);
                    c.round(R(u + 1, v + 1, 8, 8), 1, if over { t.hot } else { t.bg });
                }
                _ => {
                    for j in 0..10 {
                        let fg = if over { 0xffffff } else { t.fg };
                        c.rect(R(u + j, v + j, 2, 1), fg);
                        c.rect(R(u + 9 - j, v + j, 2, 1), fg);
                    }
                }
            }
        }
        c.rect(R(x + 1, y + 44, b - 2, 1), t.line);
        let mid = x + b / 2;
        match a {
            App::Welcome => {
                let x = mid - 292;
                let y = y + (h - 442) / 2;
                c.photo(R(x + 1, y + 45, 582, 163), 1, true);
                c.text(x + 30, y + 89, "Welcome to OsWiz", 5, 0xffffff);
                c.text(
                    x + 32,
                    y + 139,
                    "ShellWiz running on KernelWiz",
                    1,
                    0xe0f3ff,
                );
                c.text(x + 29, y + 230, "Quick launch", 3, t.fg);
                for (i, app) in [App::Terminal, App::Notes, App::Calculator, App::Settings]
                    .into_iter()
                    .enumerate()
                {
                    let u = x + 28 + i as i32 * 135;
                    let v = y + 268;
                    let r = R(u, v, 123, 97);
                    let over = self.bind(r, Hit::Open(app));
                    c.round(r, 11, if over { t.hot } else { t.tile });
                    c.icon(app.index(), u + 42, v + 13, 40);
                    c.center(u + 62, v + 64, app.title(), 2, t.fg);
                }
                c.rect(R(x + 28, y + 386, 528, 1), t.line);
                c.text(
                    x + 29,
                    y + 405,
                    "F2   Terminal       F3   Calculator       F4   Settings",
                    0,
                    t.sub,
                );
                let over = self.bind(R(x + 420, y + 391, 145, 42), Hit::Open(App::About));
                c.text(
                    x + 460,
                    y + 404,
                    "About OsWiz  >",
                    2,
                    if over { t.fg } else { t.blue },
                );
            }
            App::About => {
                let x = mid - 228;
                let y = y + (h - 340) / 2;
                c.icon(0, x + 27, y + 72, 40);
                c.text(x + 81, y + 74, "OsWiz", 5, t.fg);
                for (i, (k, value)) in [
                    ("Kernel", "KernelWiz 0.1.0   /   x86-64"),
                    ("Desktop", "ShellWiz   /   Ring 3"),
                    ("Machine", "QEMU   /   64 MiB"),
                    ("Display", "1152 x 720   /   32-bit"),
                    ("Storage", "Memory only"),
                ]
                .into_iter()
                .enumerate()
                {
                    let v = y + 137 + i as i32 * 37;
                    c.text(x + 30, v, k, 1, t.sub);
                    c.text(x + 153, v, value, 2, t.fg);
                }
            }
            App::Terminal => {
                c.round(R(x + 10, y + 55, b - 20, h - 65), 9, 0x07121e);
                c.lines(
                    R(x + 30, y + 76, b - 60, h - 170),
                    self.session.terminal.output.as_str(),
                    0xd3e7fb,
                    false,
                );
                c.text(x + 30, y + h - 74, "oswiz >", 2, 0x5ee2c0);
                c.lines(
                    R(x + 98, y + h - 74, b - 128, 54),
                    self.session.terminal.input.as_str(),
                    0xffffff,
                    active,
                );
            }
            App::Notes => {
                c.text(x + 24, y + 66, "Notes are kept until shutdown.", 1, t.sub);
                let r = R(x + b - 100, y + 57, 78, 35);
                let over = self.bind(r, Hit::EmptyNotes);
                c.round(r, 7, if over { t.hot } else { t.tile });
                c.center(r.0 + 39, y + 66, "Clear", 2, t.fg);
                c.round(R(x + 20, y + 107, b - 40, h - 127), 10, t.tile);
                c.lines(
                    R(x + 38, y + 125, b - 76, h - 160),
                    self.session.notes.as_str(),
                    t.fg,
                    active,
                );
            }
            App::Calculator => {
                let x = mid - 166;
                let y = y + (h - 480) / 2;
                let calc = &self.session.calculator;
                let res = calc.result.as_str();
                let eq = calc.expression.as_str();
                if !res.is_empty() {
                    c.text(x + 309 - c.width(eq, 0), y + 61, eq, 0, t.sub);
                }
                let text = if !res.is_empty() {
                    res
                } else if eq.is_empty() {
                    "0"
                } else {
                    eq
                };
                let f = if c.width(text, 5) < 286 {
                    5
                } else if c.width(text, 4) < 286 {
                    4
                } else {
                    1
                };
                c.text(x + 309 - c.width(text, f), y + 90, text, f, t.fg);
                for (i, &key) in b"C()/789*456-123+0.\x08=".iter().enumerate() {
                    let u = x + 17 + i as i32 % 4 * 76;
                    let v = y + 147 + i as i32 / 4 * 64;
                    let r = R(u, v, 70, 57);
                    let over = self.bind(r, Hit::Key(key));
                    c.round(
                        r,
                        8,
                        if over {
                            t.hot
                        } else if key == b'=' {
                            0x38d2d4
                        } else {
                            t.tile
                        },
                    );
                    let ch = [key];
                    let label = if key == 8 {
                        "Del"
                    } else {
                        core::str::from_utf8(&ch).unwrap()
                    };
                    c.center(
                        u + 35,
                        v + 18,
                        label,
                        3,
                        if key == b'=' && !over {
                            0x0b2637
                        } else if key.is_ascii_digit() {
                            t.fg
                        } else {
                            t.blue
                        },
                    );
                }
            }
            App::Settings => {
                let x = mid - 274;
                let y = y + (h - 410) / 2;
                c.text(x + 26, y + 68, "Appearance", 4, t.fg);
                c.text(x + 26, y + 122, "Color mode", 2, t.fg);
                for (i, label) in ["Light", "Dark"].into_iter().enumerate() {
                    let r = R(x + 303 + i as i32 * 112, y + 108, 106, 42);
                    let dark = i == 1;
                    let over = self.bind(r, Hit::Theme(dark));
                    c.round(
                        r,
                        9,
                        if dark == self.session.dark {
                            t.blue
                        } else if over {
                            t.hot
                        } else {
                            t.tile
                        },
                    );
                    c.center(
                        r.0 + 53,
                        y + 121,
                        label,
                        2,
                        if dark == self.session.dark {
                            t.bg
                        } else {
                            t.fg
                        },
                    );
                }
                c.text(x + 26, y + 180, "Desktop wallpaper", 2, t.fg);
                for (i, label) in ["Silk", "Lake", "Dunes"].into_iter().enumerate() {
                    let r = R(x + 25 + i as i32 * 170, y + 214, 158, 100);
                    let over = self.bind(r, Hit::Wallpaper(i as u8));
                    c.round(
                        r,
                        5,
                        if self.session.wallpaper == i as u8 {
                            t.blue
                        } else if over {
                            t.sub
                        } else {
                            t.line
                        },
                    );
                    c.photo(r.inset(4), i as u8, false);
                    c.center(r.0 + 79, y + 324, label, 1, t.fg);
                }
                c.text(
                    x + 26,
                    y + 368,
                    "Press 1, 2 or 3 for wallpaper. Space changes color mode.",
                    0,
                    t.sub,
                );
            }
        }
    }
}
