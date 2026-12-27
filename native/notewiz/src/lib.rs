//! NoteWiz's in-memory Markdown vault. The guest accepts printable ASCII and
//! line feeds, so an editor byte offset always falls on a character boundary.
#![no_std]
#![forbid(unsafe_code)]

use core::ops::Range;

pub const MAX_NOTES: usize = 8;
pub const MAX_TITLE: usize = 24;
pub const MAX_BODY: usize = 2048;

#[derive(Clone, Copy)]
struct Text<const N: usize> {
    bytes: [u8; N],
    len: usize,
}

impl<const N: usize> Text<N> {
    const EMPTY: Self = Self {
        bytes: [0; N],
        len: 0,
    };

    fn from(value: &str) -> Self {
        let mut text = Self::EMPTY;
        text.append(value);
        text
    }

    fn as_str(&self) -> &str {
        core::str::from_utf8(&self.bytes[..self.len]).expect("ASCII note")
    }

    // Only called with validated titles, seed text or slices of existing notes.
    fn append(&mut self, value: &str) {
        let end = self.len + value.len();
        self.bytes[self.len..end].copy_from_slice(value.as_bytes());
        self.len = end;
    }
}

struct Note {
    title: Text<MAX_TITLE>,
    body: Text<MAX_BODY>,
    cursor: usize,
}

impl Note {
    const EMPTY: Self = Self {
        title: Text::EMPTY,
        body: Text::EMPTY,
        cursor: 0,
    };

    fn new(title: &str, body: &str) -> Self {
        Self {
            title: Text::from(title),
            body: Text::from(body),
            cursor: body.len(),
        }
    }

    fn vertical(&mut self, up: bool, column: &mut Option<usize>) {
        let body = self.body.as_str();
        let start = body[..self.cursor].rfind('\n').map_or(0, |i| i + 1);
        // Keep the intended column while crossing short or empty lines.
        let x = *column.get_or_insert(self.cursor - start);
        if up {
            if let Some(end) = start.checked_sub(1) {
                let previous = body[..end].rfind('\n').map_or(0, |i| i + 1);
                self.cursor = (previous + x).min(end);
            }
        } else if let Some(offset) = body[self.cursor..].find('\n') {
            let next = self.cursor + offset + 1;
            let length = body[next..].find('\n').unwrap_or(body.len() - next);
            self.cursor = next + x.min(length);
        }
    }

    fn rewrite(&mut self, old: &str, new: &str) {
        let source = self.body.as_str();
        let mut result = Text::EMPTY;
        let mut copied = 0;
        let mut cursor = self.cursor;
        for span in targets(source, old) {
            result.append(&source[copied..span.start]);
            if self.cursor >= span.end {
                cursor = cursor - old.len() + new.len();
            } else if self.cursor > span.start {
                cursor = result.len + (self.cursor - span.start).min(new.len());
            }
            result.append(new);
            copied = span.end;
        }
        if copied != 0 {
            result.append(&source[copied..]);
            self.body = result;
            self.cursor = cursor;
        }
    }
}

// Return only the title ranges so a rename retains the user's bracket spacing.
fn targets<'a>(body: &'a str, title: &'a str) -> impl Iterator<Item = Range<usize>> {
    body.match_indices("[[").filter_map(move |(at, _)| {
        let rest = body[at + 2..].trim_start_matches(' ');
        let (name, after) = rest.split_at_checked(title.len())?;
        if !name.eq_ignore_ascii_case(title) || !after.trim_start_matches(' ').starts_with("]]") {
            return None;
        }
        let start = body.len() - rest.len();
        Some(start..start + name.len())
    })
}

fn valid_title(title: &str) -> Option<&str> {
    let title = title.trim_matches(' ');
    let valid = (1..=MAX_TITLE).contains(&title.len())
        && title
            .bytes()
            .all(|b| matches!(b, 32..=126) && !matches!(b, b'[' | b']'));
    valid.then_some(title)
}

/// An append-only list of notes. Indices stay valid across edits and renames.
pub struct Vault {
    notes: [Note; MAX_NOTES],
    len: usize,
    active: usize,
    column: Option<usize>,
}

impl Default for Vault {
    fn default() -> Self {
        Self::new()
    }
}

impl Vault {
    pub fn new() -> Self {
        let mut vault = Self {
            notes: [const { Note::EMPTY }; MAX_NOTES],
            len: 3,
            active: 0,
            column: None,
        };
        vault.notes[0] = Note::new(
            "Welcome",
            "# Welcome to NoteWiz\n\n\
             Start a note or edit this one.\n\
             Open [[Project ideas]] to plan your next build.\n\
             See [[Markdown guide]] for formatting tips.\n\n\
             This vault lives in RAM until shutdown.\n",
        );
        vault.notes[1] = Note::new(
            "Project ideas",
            "# Project ideas\n\n\
             - [ ] Sketch a workspace\n\
             - [ ] Make a reading list\n\
             - [ ] Link a new idea with double brackets\n\n\
             Back to [[Welcome]]\n",
        );
        vault.notes[2] = Note::new(
            "Markdown guide",
            "# Markdown guide\n\n\
             # Heading\n\
             - List item\n\
             - [ ] Task\n\
             **Bold** and *italic*\n\n\
             Write [[Welcome]] to link a note.\n\
             Backlinks show which notes point here.\n",
        );
        vault
    }

    pub fn len(&self) -> usize {
        self.len
    }

    pub fn is_empty(&self) -> bool {
        self.len == 0
    }

    pub fn active(&self) -> usize {
        self.active
    }

    fn note(&self, i: usize) -> Option<&Note> {
        self.notes[..self.len].get(i)
    }

    pub fn title(&self, i: usize) -> &str {
        self.note(i).map_or("", |n| n.title.as_str())
    }

    pub fn body(&self, i: usize) -> &str {
        self.note(i).map_or("", |n| n.body.as_str())
    }

    pub fn cursor(&self) -> usize {
        self.notes[self.active].cursor
    }

    pub fn set_cursor(&mut self, idx: usize) {
        let note = &mut self.notes[self.active];
        note.cursor = idx.min(note.body.len);
        self.column = None;
    }

    /// Restore the selected note's last cursor position.
    pub fn open(&mut self, i: usize) {
        if i < self.len {
            self.active = i;
            self.column = None;
        }
    }

    /// Edit the active Markdown source. Arrow codes follow KernelWiz's keyboard
    /// driver. At capacity, navigation and deletion continue to work.
    pub fn edit(&mut self, byte: u8) {
        let note = &mut self.notes[self.active];
        if matches!(byte, 0x82 | 0x83) {
            note.vertical(byte == 0x82, &mut self.column);
            return;
        }
        self.column = None;
        let pos = note.cursor;
        let body = &mut note.body;
        match byte {
            0x80 => note.cursor = pos.saturating_sub(1),
            0x81 => note.cursor = (pos + 1).min(body.len),
            8 if pos > 0 => {
                body.bytes.copy_within(pos..body.len, pos - 1);
                body.len -= 1;
                note.cursor -= 1;
            }
            127 if pos < body.len => {
                body.bytes.copy_within(pos + 1..body.len, pos);
                body.len -= 1;
            }
            10 | 13 | 32..=126 if body.len < MAX_BODY => {
                body.bytes.copy_within(pos..body.len, pos + 1);
                body.bytes[pos] = if byte == 13 { b'\n' } else { byte };
                body.len += 1;
                note.cursor += 1;
            }
            _ => {}
        }
    }

    fn find(&self, title: &str) -> Option<usize> {
        (0..self.len).find(|&i| self.title(i).eq_ignore_ascii_case(title))
    }

    /// Create an empty note. Reject duplicate or invalid names without
    /// changing focus or truncating input.
    pub fn create(&mut self, title: &str) -> bool {
        let Some(title) = valid_title(title) else {
            return false;
        };
        if self.len == MAX_NOTES || self.find(title).is_some() {
            return false;
        }
        self.notes[self.len] = Note::new(title, "");
        self.len += 1;
        self.open(self.len - 1);
        true
    }

    /// Follow the target between the brackets, creating it on first use.
    pub fn follow(&mut self, title: &str) -> bool {
        if let Some(i) = self.find(title.trim_matches(' ')) {
            self.open(i);
            true
        } else {
            self.create(title)
        }
    }

    /// Test a forward link. For backlinks, hold the destination fixed and
    /// enumerate the sources. Edits take effect without rebuilding an index.
    pub fn linked(&self, from: usize, to: usize) -> bool {
        from < self.len
            && to < self.len
            && targets(self.body(from), self.title(to)).next().is_some()
    }

    pub fn matches(&self, i: usize, query: &str) -> bool {
        let Some(note) = self.note(i) else {
            return false;
        };
        query.is_empty()
            || [note.title.as_str(), note.body.as_str()]
                .iter()
                .any(|text| {
                    text.as_bytes()
                        .windows(query.len())
                        .any(|part| part.eq_ignore_ascii_case(query.as_bytes()))
                })
    }

    /// Update all incoming links, including self-links, or leave every note
    /// untouched if even one rewritten body would exceed its capacity.
    pub fn rename(&mut self, title: &str) -> bool {
        let Some(title) = valid_title(title) else {
            return false;
        };
        if self.find(title).is_some_and(|i| i != self.active) {
            return false;
        }
        let old = self.notes[self.active].title;
        let old = old.as_str();
        let notes = &mut self.notes[..self.len];
        if let Some(extra) = title.len().checked_sub(old.len()) {
            for note in notes.iter() {
                let count = targets(note.body.as_str(), old).count();
                if note.body.len + count * extra > MAX_BODY {
                    return false;
                }
            }
        }
        for note in notes {
            note.rewrite(old, title);
        }
        self.notes[self.active].title = Text::from(title);
        self.column = None;
        true
    }
}
