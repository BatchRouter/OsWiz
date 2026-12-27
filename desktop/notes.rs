//! ShellWiz view for the NoteWiz Markdown vault.
use super::*;
use Box2 as R;
use notewiz::Vault;
#[derive(Clone, Copy, PartialEq)]
pub enum Action {
    New,
    Rename,
    Search,
    Open(usize),
    Link(usize, usize),
    Edit,
    Read,
    Graph,
    Caret(usize),
    Check(usize),
    Scroll(bool),
}
pub struct Notebook {
    vault: Vault,
    mode: Action,
    input: Text<24>,
    message: &'static str,
    scroll: usize,
}
impl Notebook {
    pub fn new() -> Self {
        Self {
            vault: Vault::new(),
            mode: Action::Read,
            input: Text::new(),
            message: "",
            scroll: 0,
        }
    }
    fn switch(&mut self, mode: Action) {
        self.mode = mode;
        self.input.clear();
        self.message = "";
        self.scroll = 0;
    }
    pub fn key(&mut self, b: u8) {
        use Action::*;
        if b == 27 {
            self.switch(Read);
            return;
        }
        match self.mode {
            New | Rename | Search => {
                self.message = "";
                match b {
                    8 | 127 => {
                        self.input.pop();
                    }
                    13 => {
                        let name = self.input.as_str().trim();
                        let ok = match self.mode {
                            New => self.vault.create(name),
                            Rename => self.vault.rename(name),
                            _ => {
                                let entry =
                                    (0..self.vault.len()).find(|&i| self.vault.matches(i, name));
                                if let Some(i) = entry {
                                    self.vault.open(i);
                                }
                                entry.is_some()
                            }
                        };
                        if ok {
                            self.switch(if self.mode == Search { Read } else { Edit });
                        } else {
                            self.message = if self.mode == Search {
                                "No matches"
                            } else {
                                "Choose a unique title or check the vault limit"
                            };
                        }
                    }
                    32..=126 => {
                        self.input.push(b);
                    }
                    _ => {}
                }
            }
            Read if b == 0x82 || b == 0x83 => {
                self.scroll = if b == 0x82 {
                    self.scroll.saturating_sub(1)
                } else {
                    self.scroll + 1
                }
            }
            Read | Edit => {
                self.mode = Edit;
                self.vault.edit(b);
            }
            _ => {}
        }
    }
}
fn short(c: &Canvas, text: &str, max: i32, style: usize) -> Text<48> {
    let mut out = Text::new();
    if c.width(text, style) <= max {
        out.push_str(text);
    } else {
        for b in text.bytes() {
            if c.width(out.as_str(), style) > max - 22 {
                break;
            }
            out.push(b);
        }
        out.push_str("...");
    }
    out
}
impl Desk {
    pub fn note_action(&mut self, a: Action) {
        use Action::*;
        let n = &mut self.notebook;
        match a {
            Open(i) => {
                n.vault.open(i);
                n.switch(Read);
            }
            Check(pos) => {
                let old = n.vault.cursor();
                let done = n.vault.body(n.vault.active()).as_bytes().get(pos) == Some(&b'x');
                n.vault.set_cursor(pos);
                n.vault.edit(127);
                n.vault.edit(if done { b' ' } else { b'x' });
                n.vault.set_cursor(old);
            }
            Caret(pos) => {
                n.mode = Edit;
                n.vault.set_cursor(pos);
            }
            Link(i, j) => {
                let mut title = Text::<24>::new();
                if let Some(target) = n.vault.body(n.vault.active()).get(i..j)
                    && title.push_str(target.trim())
                    && n.vault.follow(title.as_str())
                {
                    n.switch(Read);
                } else {
                    n.message = "Cannot open link. Check its title or the vault limit."
                }
            }
            Rename => {
                n.switch(Rename);
                n.input.push_str(n.vault.title(n.vault.active()));
            }
            Scroll(down) => {
                n.scroll = if down {
                    n.scroll + 6
                } else {
                    n.scroll.saturating_sub(6)
                }
            }
            _ => n.switch(a),
        }
    }
    fn note_button(&mut self, c: &mut Canvas, r: Box2, label: &str, action: Action, chosen: bool) {
        let t = self.theme();
        let over = self.bind(r, Hit::Note(action));
        c.round(
            r,
            7,
            if over {
                t.hot
            } else if chosen {
                t.blue
            } else {
                t.tile
            },
        );
        c.center(
            r.0 + r.2 / 2,
            r.1 + (r.3 - 15) / 2,
            label,
            0,
            if chosen && !over { t.bg } else { t.fg },
        );
    }
    pub fn notes(&mut self, c: &mut Canvas, w: Window, active: bool) {
        use Action::*;
        let t = self.theme();
        let x = w.x;
        let y = w.y;
        let k = self.notebook.vault.active();
        let mode = self.notebook.mode;
        let count = self.notebook.vault.len();
        let left = x + 209;
        let right = x + w.w - 195;
        c.rect(R(x + 190, y + 45, 1, w.h - 63), t.line);
        c.text(x + 18, y + 66, "My vault", 3, t.fg);
        self.note_button(c, R(x + 14, y + 105, 78, 33), "+ New", New, mode == New);
        self.note_button(
            c,
            R(x + 98, y + 105, 78, 33),
            "Search",
            Search,
            mode == Search,
        );
        let mut v = y + 161;
        for i in 0..count {
            if mode == Search && !self.notebook.vault.matches(i, self.notebook.input.as_str()) {
                continue;
            }
            let r = R(x + 10, v, 170, 35);
            let over = self.bind(r, Hit::Note(Open(i)));
            if k == i || over {
                c.round(r, 6, if over { t.hot } else { t.tile });
            }
            if i == k {
                c.round(R(x + 10, v + 6, 3, 23), 1, t.blue);
            }
            let title = short(c, self.notebook.vault.title(i), 144, 1);
            c.text(
                x + 22,
                v + 9,
                title.as_str(),
                1,
                if k == i { t.blue } else { t.fg },
            );
            v += 39;
        }
        self.note_button(
            c,
            R(x + 14, y + w.h - 66, 162, 36),
            "Graph view",
            Graph,
            mode == Graph,
        );
        let title = short(c, self.notebook.vault.title(k), right - left - 218, 3);
        c.text(left, y + 66, title.as_str(), 3, t.fg);
        for (i, (a, name)) in [(Rename, "Rename"), (Edit, "Edit"), (Read, "Read")]
            .into_iter()
            .enumerate()
        {
            self.note_button(
                c,
                R(right - 210 + i as i32 * 68, y + 59, 63, 33),
                name,
                a,
                mode == a,
            );
        }
        let mut stats = Text::<80>::new();
        let _ = write!(
            stats,
            "{} words     {} / 8 notes     Memory only",
            self.notebook.vault.body(k).split_ascii_whitespace().count(),
            count
        );
        c.text(
            left,
            y + w.h - 34,
            if self.notebook.message.is_empty() {
                stats.as_str()
            } else {
                self.notebook.message
            },
            0,
            t.sub,
        );
        if mode == Graph {
            self.graph(c, w);
            return;
        }
        c.rect(R(right, y + 45, 1, w.h - 63), t.line);
        c.text(right + 16, y + 69, "Backlinks", 2, t.fg);
        let mut at = y + 105;
        for i in 0..count {
            if i == k || !self.notebook.vault.linked(i, k) {
                continue;
            }
            let title = short(c, self.notebook.vault.title(i), 143, 0);
            self.note_button(
                c,
                R(right + 15, at, 163, 31),
                title.as_str(),
                Open(i),
                false,
            );
            at += 36;
        }
        if at == y + 105 {
            c.text(right + 16, at, "No incoming links", 0, t.sub);
        }
        c.text(right + 16, y + w.h - 115, "Link another note", 2, t.fg);
        c.text(
            right + 16,
            y + w.h - 86,
            "Type [[Title]] in Edit.",
            0,
            t.sub,
        );
        c.text(
            right + 16,
            y + w.h - 64,
            "Click the link in Read.",
            0,
            t.sub,
        );
        if matches!(mode, Search | New | Rename) {
            c.text(
                left,
                y + 132,
                match mode {
                    Search => "Search titles and notes",
                    New => "New Markdown note",
                    _ => "Rename this note",
                },
                3,
                t.fg,
            );
            c.round(R(left, y + 174, right - left - 20, 44), 8, t.tile);
            let input = self.notebook.input.as_str();
            c.text(left + 12, y + 187, input, 1, t.fg);
            c.rect(R(left + 14 + c.width(input, 1), y + 186, 2, 20), t.blue);
            c.text(
                left,
                y + 236,
                "Enter to confirm     Esc to cancel",
                0,
                t.sub,
            );
            return;
        }
        let area = R(left, y + 117, right - left - 20, w.h - 184);
        self.document(c, area, active, mode == Edit);
        if mode == Read {
            self.note_button(
                c,
                R(right - 152, y + w.h - 44, 60, 28),
                "Up",
                Scroll(false),
                false,
            );
            self.note_button(
                c,
                R(right - 85, y + w.h - 44, 64, 28),
                "Down",
                Scroll(true),
                false,
            );
        }
    }
    fn document(&mut self, c: &mut Canvas, r: Box2, active: bool, edit: bool) {
        use Action::*;
        let t = self.theme();
        let mut buf = Text::<2048>::new();
        let vault = &self.notebook.vault;
        buf.push_str(vault.body(vault.active()));
        let text = buf.as_str();
        let cursor = vault.cursor();
        let mut starts = [0usize; 2050];
        let mut last = 0;
        let mut pos = 0;
        for (i, b) in text.bytes().enumerate() {
            let advance = c.width(&text[i..i + 1], 1);
            if b == 10 || pos + advance > r.2 - 15 {
                last += 1;
                starts[last] = i + usize::from(b == 10);
                pos = 0;
            }
            if b != 10 {
                pos += advance;
            }
        }
        starts[last + 1] = text.len();
        let visible = (r.3 / 24) as usize;
        let row = starts[..=last].partition_point(|p| *p <= cursor) - 1;
        let mut first = self.notebook.scroll.min((last + 1).saturating_sub(visible));
        if edit {
            first = first.min(row).max((row + 1).saturating_sub(visible));
        }
        self.notebook.scroll = first;
        self.bind(r, Hit::Note(Caret(text.len())));
        for i in first..(first + visible).min(last + 1) {
            let start = starts[i];
            let line = text[start..starts[i + 1]].trim_end_matches('\n');
            let y = r.1 + (i - first) as i32 * 24;
            if edit {
                let mut target = 0;
                for j in 0..line.len() {
                    if self.x - r.0 >= c.width(&line[..j + 1], 1) - 3 {
                        target = j + 1;
                    }
                }
                self.bind(R(r.0, y - 3, r.2, 24), Hit::Note(Caret(start + target)));
                c.text(r.0, y, line, 1, t.fg);
                if active && row == i {
                    c.rect(
                        R(
                            r.0 + c.width(&line[..(cursor - start).min(line.len())], 1),
                            y,
                            2,
                            19,
                        ),
                        t.blue,
                    );
                }
            } else {
                let mut x = r.0;
                let mut rest = line;
                if let Some(header) = line.strip_prefix("# ").or_else(|| line.strip_prefix("## ")) {
                    c.text(
                        x,
                        y,
                        header,
                        if c.width(header, 3) < r.2 { 3 } else { 2 },
                        t.fg,
                    );
                    continue;
                }
                if let Some(item) = line.strip_prefix("- ") {
                    if item.starts_with("[ ] ") || item.starts_with("[x] ") {
                        let done = item.starts_with("[x]");
                        let hot = self.bind(R(x - 2, y - 2, 20, 20), Hit::Note(Check(start + 3)));
                        c.round(R(x, y + 1, 15, 15), 4, t.blue);
                        if !done {
                            c.round(R(x + 1, y + 2, 13, 13), 3, if hot { t.hot } else { t.bg });
                        } else {
                            c.center(x + 7, y, "x", 0, t.bg);
                        }
                        rest = &item[4..];
                        x += 23;
                    } else {
                        rest = item;
                        c.round(R(x + 3, y + 7, 5, 5), 2, t.blue);
                        x += 16;
                    }
                }
                while let Some((before, tail)) = rest.split_once("[[") {
                    let Some((title, after)) = tail.split_once("]]") else {
                        break;
                    };
                    c.text(x, y, before, 1, t.fg);
                    x += c.width(before, 1);
                    let at = start + line.len() - tail.len();
                    let width = c.width(title, 1);
                    if self.bind(
                        R(x, y - 2, width, 22),
                        Hit::Note(Link(at, at + title.len())),
                    ) {
                        c.rect(R(x, y + 18, width, 1), t.blue);
                    }
                    c.text(x, y, title, 1, t.blue);
                    x += width;
                    rest = after;
                }
                c.text(x, y, rest, 1, t.fg);
            }
        }
    }
    fn graph(&mut self, c: &mut Canvas, w: Window) {
        let t = self.theme();
        let center = (w.x + (w.w + 190) / 2, w.y + w.h / 2 + 32);
        let offsets: [(i32, i32); 8] = [
            (0, -153),
            (190, -108),
            (232, 0),
            (190, 108),
            (0, 153),
            (-190, 108),
            (-232, 0),
            (-190, -108),
        ];
        let point = |i: usize| {
            let (a, b) = offsets[i * 8 / self.notebook.vault.len()];
            (center.0 + a, center.1 + b)
        };
        let mut points = [(0, 0); 8];
        for (i, p) in points
            .iter_mut()
            .enumerate()
            .take(self.notebook.vault.len())
        {
            *p = point(i);
        }
        for i in 0..self.notebook.vault.len() {
            let (x, y) = points[i];
            for (j, &(x2, y2)) in points.iter().enumerate().take(i) {
                if self.notebook.vault.linked(i, j) || self.notebook.vault.linked(j, i) {
                    let steps = (x2 - x).abs().max((y2 - y).abs());
                    for k in 0..steps {
                        c.rect(
                            R(x + (x2 - x) * k / steps, y + (y2 - y) * k / steps, 2, 2),
                            t.line,
                        );
                    }
                }
            }
        }
        for (i, &(x, y)) in points.iter().enumerate().take(self.notebook.vault.len()) {
            let label = short(c, self.notebook.vault.title(i), 132, 0);
            self.note_button(
                c,
                R(x - 74, y - 18, 148, 36),
                label.as_str(),
                Action::Open(i),
                i == self.notebook.vault.active(),
            );
        }
    }
}
