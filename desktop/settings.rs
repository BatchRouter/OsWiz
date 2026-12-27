//! ShellWiz Settings on KernelWiz. The session owns pages, filtering and
//! values. This backend draws only controls the running guest can apply.
use super::ui::Theme;
use super::{App, Box2 as R, Canvas, Desk, Hit, Window, syscall};
use shellwiz_session::{PAGES, SettingsAction as A, SettingsPage as Page, Speed};

impl Desk {
    pub(super) fn setting(&mut self, action: A) {
        self.session.apply_setting(action);
    }

    pub(super) fn settings(&mut self, c: &mut Canvas, window: Window) {
        let t = self.theme();
        let p = self.session.preferences.clone();
        let x = window.x + (window.w - 832) / 2;
        let y = window.y + (window.h - 568) / 2;
        let mut view = PageView {
            desk: self,
            c,
            t,
            x: x + 232,
            y,
        };
        view.sidebar(x);
        let page = p.page;
        let card = |top: i32| R(x + 232, y + top, 578, 70);
        if p.searching {
            view.results();
            return;
        }
        let title = if page == Page::Home {
            "Home"
        } else {
            page.title()
        };
        view.c.text(x + 232, y + 65, title, 4, t.fg);
        let caption = match page {
            Page::Home => "Choose what to change in this lab session.",
            Page::Mouse => "Pointer and buttons",
            Page::Shortcuts => "Open a window with one key.",
            Page::Themes => "Choose a look for your desktop and all of its windows.",
            Page::Desktop => "Personalize the space behind your windows.",
            Page::Taskbar => "Start button, search and pinned apps",
            Page::Clock => "Choose how the taskbar displays UTC time.",
            Page::About => "ShellWiz on OsWiz",
        };
        view.c.text(x + 233, y + 98, caption, 1, t.sub);
        match page {
            Page::Home => view.home(),
            Page::Mouse => {
                let tablet = syscall(6, 0, 0) == 1;
                view.card(
                    card(136),
                    "Pointer speed",
                    if tablet {
                        "Your host controls tablet speed."
                    } else {
                        "Change how far the mouse moves."
                    },
                );
                if tablet {
                    view.badge(card(136), "Host controlled");
                } else {
                    view.choice(
                        card(136),
                        &[
                            ("Slow", A::Speed(Speed::Slow), p.speed == Speed::Slow),
                            ("Normal", A::Speed(Speed::Normal), p.speed == Speed::Normal),
                            ("Fast", A::Speed(Speed::Fast), p.speed == Speed::Fast),
                        ],
                    );
                }
                view.card(
                    card(216),
                    "Main button",
                    "Use this button to select and drag.",
                );
                view.choice(
                    card(216),
                    &[
                        ("Left", A::RightHand(false), !p.right_primary),
                        ("Right", A::RightHand(true), p.right_primary),
                    ],
                );
                view.switch(
                    card(296),
                    "Invert X",
                    "Reverse horizontal movement.",
                    p.invert_x,
                    A::InvertX,
                );
                view.switch(
                    card(376),
                    "Invert Y",
                    "Reverse vertical movement.",
                    p.invert_y,
                    A::InvertY,
                );
                view.button(R(x + 232, y + 464, 170, 38), "Reset pointer", A::ResetMouse);
                view.c.text(
                    x + 418,
                    y + 474,
                    "Press M, then R to reset with the keyboard.",
                    1,
                    t.sub,
                );
            }
            Page::Shortcuts => {
                view.switch(
                    card(136),
                    "Keyboard shortcuts",
                    "Use F1, F2 and F3 to open apps.",
                    p.hotkeys,
                    A::Hotkeys,
                );
                for (i, (key, label)) in [
                    ("Super", "Open Start"),
                    ("Alt + Tab", "Switch windows"),
                    ("Alt + F4", "Close the active window"),
                    ("F4", "Open Settings"),
                    ("/", "Find a setting"),
                    ("Esc", "Return to Home"),
                ]
                .into_iter()
                .enumerate()
                {
                    let top = y + 222 + i as i32 * 47;
                    view.c.text(x + 248, top + 9, label, 1, t.fg);
                    let r = R(x + 664, top, 132, 34);
                    view.c.round(r, 7, t.tile);
                    view.c.center(r.0 + 66, r.1 + 9, key, 2, t.blue);
                }
            }
            Page::Themes => {
                view.card(card(136), "Brightness", "Changes all session windows.");
                view.choice(
                    card(136),
                    &[
                        ("Dark", A::Dark(true), view.desk.session.dark),
                        ("Light", A::Dark(false), !view.desk.session.dark),
                    ],
                );
                let area = R(x + 232, y + 216, 578, 126);
                view.c.round(area, 10, t.tile);
                view.c
                    .text(area.0 + 16, area.1 + 14, "Accent color", 2, t.fg);
                let labels = [
                    "Sky", "Teal", "Mint", "Moss", "Gold", "Amber", "Coral", "Rose",
                ];
                for (i, label) in labels.into_iter().enumerate() {
                    let cell = R(area.0 + 10 + i as i32 * 70, area.1 + 40, 68, 76);
                    let active = p.palette == i as u8;
                    let over = view.hit(cell, A::Accent(i as u8));
                    if over || active {
                        view.c.round(cell, 7, t.hot);
                    }
                    let mut sample = p.clone();
                    sample.palette = i as u8;
                    let swatch = R(cell.0 + 18, cell.1 + 9, 32, 32);
                    let accent = sample.accent(view.desk.session.dark);
                    view.c.round(swatch, 16, accent);
                    if active {
                        view.c.round(swatch.inset(8), 8, t.bg);
                        view.c.round(swatch.inset(11), 5, accent);
                    }
                    view.c.center(
                        cell.0 + 34,
                        cell.1 + 49,
                        label,
                        0,
                        if active { t.fg } else { t.sub },
                    );
                }
                view.card(card(352), "Window corners", "Round the desktop frames.");
                view.choice(
                    card(352),
                    &[
                        ("Square", A::Corners(0), p.corners == 0),
                        ("Small", A::Corners(4), p.corners == 4),
                        ("Round", A::Corners(8), p.corners == 8),
                    ],
                );
                view.link(
                    card(432),
                    "Desktop",
                    "Change your background picture.",
                    Page::Desktop,
                );
            }
            Page::Desktop => {
                let bg = view.desk.session.wallpaper;
                let r = R(x + 232, y + 136, 578, 193);
                view.c.round(r, 10, t.tile);
                view.c.text(r.0 + 16, r.1 + 14, "Behind the icons", 2, t.fg);
                for (i, label) in ["Silk", "Lake", "Dunes"].into_iter().enumerate() {
                    let tile = R(r.0 + 16 + i as i32 * 185, r.1 + 47, 174, 103);
                    let selected = i as u8 == bg;
                    let over = view.hit(tile, A::Wallpaper(i as u8));
                    view.c.round(
                        tile,
                        7,
                        if selected {
                            t.blue
                        } else if over {
                            t.sub
                        } else {
                            t.line
                        },
                    );
                    view.c.photo(tile.inset(3), i as u8, false);
                    view.c.center(
                        tile.0 + 87,
                        tile.1 + 111,
                        label,
                        if selected { 2 } else { 1 },
                        if selected { t.blue } else { t.sub },
                    );
                }
                view.switch(
                    card(341),
                    "Desktop icons",
                    "Show app shortcuts on the desktop.",
                    p.desktop_icons,
                    A::Icons,
                );
                view.link(
                    card(421),
                    "Themes",
                    "Change colors and window corners.",
                    Page::Themes,
                );
            }
            Page::Taskbar => {
                view.card(card(136), "Alignment", "Position Start and pinned apps.");
                view.choice(
                    card(136),
                    &[
                        ("Center", A::Center(true), p.centered),
                        ("Left", A::Center(false), !p.centered),
                    ],
                );
                view.switch(
                    card(216),
                    "Taskbar search",
                    "Keep a search box next to Start.",
                    p.show_search,
                    A::SearchButton,
                );
                view.link(
                    card(296),
                    "Date & time",
                    "Set the clock and date on the taskbar.",
                    Page::Clock,
                );
                view.c.text(x + 232, y + 397, "Preview", 2, t.fg);
                let strip = R(x + 232, y + 434, 578, 52);
                view.c.round(strip, 10, t.tile);
                let mut left = strip.0
                    + if p.centered {
                        if p.show_search { 170 } else { 211 }
                    } else {
                        15
                    };
                view.c.icon(0, left, strip.1 + 12, 28);
                left += 38;
                if p.show_search {
                    view.c.round(R(left, strip.1 + 13, 84, 26), 13, t.hot);
                    view.c.icon(8, left + 8, strip.1 + 16, 20);
                    left += 97;
                }
                for id in [1, 3, 4, 5] {
                    view.c.icon(id, left, strip.1 + 12, 28);
                    left += 37;
                }
                view.c.text(strip.0 + 517, strip.1 + 17, "12:00", 2, t.fg);
            }
            Page::Clock => {
                view.card(card(136), "Time format", "Use a 12 or 24 hour clock.");
                view.choice(
                    card(136),
                    &[
                        ("12 hours", A::Twelve(true), p.use_12_hours),
                        ("24 hours", A::Twelve(false), !p.use_12_hours),
                    ],
                );
                view.switch(
                    card(216),
                    "Show date",
                    "Display the date below the time.",
                    p.show_date,
                    A::Date,
                );
                view.switch(
                    card(296),
                    "Show seconds",
                    "Update the taskbar clock each second.",
                    p.show_seconds,
                    A::Seconds,
                );
                view.c.text(x + 232, y + 403, "Time zone", 2, t.fg);
                view.c.text(
                    x + 232,
                    y + 435,
                    "Coordinated Universal Time (UTC)",
                    1,
                    t.sub,
                );
            }
            Page::About => {
                for (i, (key, value)) in [
                    ("Operating system", "OsWiz"),
                    ("Kernel", "KernelWiz 0.1.0"),
                    ("Desktop", "ShellWiz"),
                    ("Architecture", "x86-64"),
                    ("Display", "1152 x 720   /   32-bit"),
                    (
                        "Pointer",
                        if syscall(6, 0, 0) == 1 {
                            "VirtIO tablet"
                        } else {
                            "PS/2 mouse"
                        },
                    ),
                    ("Storage", "In memory for this session"),
                ]
                .into_iter()
                .enumerate()
                {
                    let r = R(x + 232, y + 136 + i as i32 * 51, 578, 44);
                    view.c.round(r, 7, t.tile);
                    view.c.text(r.0 + 16, r.1 + 13, key, 1, t.sub);
                    view.c.text(r.0 + 221, r.1 + 13, value, 2, t.fg);
                }
            }
        }
        view.c.rect(R(x + 232, y + 526, 578, 1), t.line);
        view.c.text(
            x + 233,
            y + 539,
            "Changes apply now and last until shutdown.",
            0,
            t.sub,
        );
    }
}

struct PageView<'a> {
    desk: &'a mut Desk,
    c: &'a mut Canvas,
    t: Theme,
    x: i32,
    y: i32,
}

impl PageView<'_> {
    fn hit(&mut self, r: R, a: A) -> bool {
        self.desk.bind(r, Hit::Settings(a))
    }

    fn sidebar(&mut self, left: i32) {
        let t = self.t;
        let y = self.y;
        self.c.rect(R(left + 213, y + 45, 1, 508), t.line);
        let search = R(left + 14, y + 60, 185, 38);
        let hot = self.hit(search, A::Search);
        let p = &self.desk.session.preferences;
        self.c.round(
            search,
            8,
            if p.searching {
                t.blue
            } else if hot {
                t.sub
            } else {
                t.line
            },
        );
        self.c.round(search.inset(1), 7, t.tile);
        self.c.icon(8, search.0 + 9, y + 69, 20);
        let query = p.query.as_str();
        let suffix = query
            .bytes()
            .enumerate()
            .find_map(|(i, _)| (self.c.width(&query[i..], 1) < 121).then_some(&query[i..]))
            .unwrap_or("");
        self.c.text(
            left + 51,
            y + 70,
            if query.is_empty() {
                "Find a setting"
            } else {
                suffix
            },
            1,
            if query.is_empty() { t.sub } else { t.fg },
        );
        if p.searching {
            self.c.rect(
                R(left + 53 + self.c.width(suffix, 1), y + 69, 1, 18),
                t.blue,
            );
        }
        let mut v = y + 109;
        let mut group = "";
        for page in PAGES {
            if page.group() != group {
                group = page.group();
                self.c.text(left + 25, v + 7, group, 0, t.sub);
                v += 27;
            }
            let r = R(left + 13, v, 187, 36);
            let current = !self.desk.session.preferences.searching
                && page == self.desk.session.preferences.page;
            let over = self.hit(r, A::Page(page));
            if current || over {
                self.c.round(r, 7, if current { t.hot } else { t.tile });
            }
            if current {
                self.c.round(R(r.0 + 4, v + 8, 3, 20), 1, t.blue);
            }
            self.c.text(
                left + 28,
                v + 9,
                page.title(),
                if current { 2 } else { 1 },
                if current { t.blue } else { t.fg },
            );
            v += 37;
        }
    }

    fn results(&mut self) {
        let t = self.t;
        self.c.text(self.x, self.y + 65, "Search results", 4, t.fg);
        let prefs = self.desk.session.preferences.clone();
        let query = prefs.query.as_str();
        let mut n = 0;
        for page in PAGES {
            if let Some(row) = page.find(query) {
                let r = R(self.x, self.y + 112 + n * 54, 578, 48);
                let hover = self.hit(r, A::Page(page));
                self.c
                    .round(r, 9, if hover || n == 0 { t.hot } else { t.tile });
                self.c.text(
                    r.0 + 16,
                    r.1 + 15,
                    page.title(),
                    2,
                    if n == 0 { t.blue } else { t.fg },
                );
                if row != page.title() {
                    self.c.text(r.0 + 209, r.1 + 15, row, 1, t.sub);
                }
                self.c.text(r.0 + 550, r.1 + 15, ">", 2, t.blue);
                n += 1;
            }
        }
        if n == 0 {
            self.c
                .text(self.x, self.y + 135, "No matching settings", 3, t.fg);
            self.c.text(
                self.x,
                self.y + 178,
                "Try mouse, wallpaper or time.",
                1,
                t.sub,
            );
        }
        self.button(
            R(self.x + 468, self.y + 58, 110, 34),
            "Clear search",
            A::ClearSearch,
        );
    }

    fn home(&mut self) {
        let t = self.t;
        let x = self.x;
        let y = self.y;
        let r = R(x, y + 136, 578, 94);
        let over = self.hit(r, A::Page(Page::About));
        self.c.round(r, 11, if over { t.hot } else { t.tile });
        self.c.icon(0, x + 18, y + 162, 40);
        self.c.text(x + 77, y + 155, "OsWiz", 3, t.fg);
        self.c.text(
            x + 77,
            y + 186,
            "KernelWiz  /  x86-64  /  1152 x 720",
            1,
            t.sub,
        );
        self.c.text(x + 454, y + 174, "About this PC  >", 2, t.blue);
        let choices = [
            (Page::Mouse, "Speed, buttons and direction", 11),
            (Page::Themes, "Brightness and accent color", 4),
            (Page::Desktop, "Wallpaper and app shortcuts", 11),
            (Page::Taskbar, "Start, search and alignment", 0),
            (Page::Clock, "Date and time format", 10),
            (Page::Shortcuts, "Keyboard shortcuts", 1),
        ];
        for (i, (page, caption, icon)) in choices.into_iter().enumerate() {
            let r = R(x + i as i32 % 2 * 295, y + 242 + i as i32 / 2 * 78, 283, 68);
            let hover = self.hit(r, A::Page(page));
            self.c.round(r, 9, if hover { t.hot } else { t.tile });
            self.c.icon(icon, r.0 + 14, r.1 + 12, 20);
            self.c.text(r.0 + 44, r.1 + 13, page.title(), 2, t.fg);
            self.c.text(r.0 + 15, r.1 + 38, caption, 1, t.sub);
            self.c.text(r.0 + 258, r.1 + 14, ">", 1, t.sub);
        }
        self.button(
            R(x, y + 476, 178, 36),
            "Open Applications",
            A::Open(App::Applications),
        );
        self.button(R(x + 410, y + 476, 168, 36), "Restore defaults", A::Reset);
    }

    fn button(&mut self, r: R, label: &str, action: A) {
        let t = self.t;
        let over = self.hit(r, action);
        self.c.round(r, 8, if over { t.hot } else { t.tile });
        self.c
            .center(r.0 + r.2 / 2, r.1 + (r.3 - 17) / 2, label, 2, t.blue);
    }

    fn card(&mut self, r: R, label: &str, detail: &str) {
        self.c.round(r, 10, self.t.tile);
        self.c.text(r.0 + 16, r.1 + 13, label, 2, self.t.fg);
        self.c.text(r.0 + 16, r.1 + 37, detail, 1, self.t.sub);
    }

    fn badge(&mut self, r: R, message: &str) {
        self.c.text(
            r.0 + r.2 - 18 - self.c.width(message, 2),
            r.1 + 26,
            message,
            2,
            self.t.sub,
        );
    }

    fn switch(&mut self, r: R, label: &str, detail: &str, on: bool, a: A) {
        let t = self.t;
        self.card(r, label, detail);
        let hot = self.hit(r, a);
        let track = R(r.0 + r.2 - 64, r.1 + 23, 48, 24);
        self.c.round(
            track,
            12,
            if on {
                t.blue
            } else if hot {
                t.sub
            } else {
                t.line
            },
        );
        self.c.round(
            R(track.0 + if on { 27 } else { 3 }, track.1 + 3, 18, 18),
            9,
            if on { t.bg } else { t.fg },
        );
        self.c.text(
            track.0 - 38,
            r.1 + 26,
            if on { "On" } else { "Off" },
            1,
            if on { t.blue } else { t.sub },
        );
    }

    fn choice(&mut self, r: R, choices: &[(&str, A, bool)]) {
        let t = self.t;
        let size = if choices.len() == 3 { 88 } else { 100 };
        let left = r.0 + r.2 - 16 - size * choices.len() as i32;
        for (i, &(name, action, selected)) in choices.iter().enumerate() {
            let slot = R(left + size * i as i32, r.1 + 17, size, 36);
            let hover = self.hit(slot, action);
            self.c.round(
                slot,
                7,
                if selected {
                    t.blue
                } else if hover {
                    t.hot
                } else {
                    t.bg
                },
            );
            self.c.center(
                slot.0 + size / 2,
                slot.1 + 9,
                name,
                2,
                if selected { t.bg } else { t.fg },
            );
        }
    }

    fn link(&mut self, r: R, label: &str, detail: &str, page: Page) {
        self.card(r, label, detail);
        let hot = self.hit(r, A::Page(page));
        self.c.text(
            r.0 + r.2 - 35,
            r.1 + 24,
            ">",
            3,
            if hot { self.t.fg } else { self.t.blue },
        );
    }
}
