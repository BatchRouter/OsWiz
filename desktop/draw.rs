//! CPU rasterizer for a single BGRX user framebuffer. All drawing is clipped.
use super::syscall;
const W: i32 = 1152;
const H: i32 = 720;
const FONT: &[u8] = include_bytes!("assets/type.bin");
const ICONS: &[u8] = include_bytes!("assets/icons.bin");
const POINTER: &[u8] = include_bytes!(concat!(env!("OSWIZ_ASSETS"), "/arrow"));
const WALL: [&[u8]; 3] = [
    include_bytes!(concat!(env!("OSWIZ_ASSETS"), "/silk")),
    include_bytes!(concat!(env!("OSWIZ_ASSETS"), "/lake")),
    include_bytes!(concat!(env!("OSWIZ_ASSETS"), "/dunes")),
];

#[derive(Copy, Clone)]
pub struct Box2(pub i32, pub i32, pub i32, pub i32);
impl Box2 {
    pub fn contains(self, x: i32, y: i32) -> bool {
        x >= self.0 && y >= self.1 && x < self.0 + self.2 && y < self.1 + self.3
    }
    pub fn inset(self, n: i32) -> Self {
        Self(self.0 + n, self.1 + n, self.2 - n * 2, self.3 - n * 2)
    }
    fn clipped(self) -> Self {
        let x = self.0.clamp(0, W);
        let y = self.1.clamp(0, H);
        Self(
            x,
            y,
            (self.0 + self.2).clamp(x, W) - x,
            (self.1 + self.3).clamp(y, H) - y,
        )
    }
    fn present(self) {
        let Self(x, y, w, h) = self.clipped();
        if w > 0 && h > 0 {
            syscall(2, (x | (y << 16)) as u64, (w | (h << 16)) as u64);
        }
    }
}
fn mix(bg: u32, fg: u32, a: u32) -> u32 {
    let a = a + (a >> 7);
    let b = 256 - a;
    ((((bg & 0xff00ff) * b + (fg & 0xff00ff) * a) >> 8) & 0xff00ff)
        | ((((bg & 0xff00) * b + (fg & 0xff00) * a) >> 8) & 0xff00)
}
pub struct Canvas {
    pix: &'static mut [u32],
    offsets: [usize; 570],
    old: Box2,
}
impl Canvas {
    pub fn new() -> Self {
        let mut offsets = [0; 570];
        let mut i = 0;
        for v in &mut offsets {
            *v = i;
            i += 5 + FONT[i + 3] as usize * FONT[i + 4] as usize;
        }
        // SAFETY: this is the only Canvas. KernelWiz reserves this many writable
        // pixels from the fixed shadow address before transferring control.
        Self {
            pix: unsafe {
                core::slice::from_raw_parts_mut(0x0500_0000 as *mut u32, (W * H) as usize)
            },
            offsets,
            old: Box2(0, 0, 0, 0),
        }
    }
    pub fn background(&mut self, n: u8) {
        let data = WALL[n as usize];
        assert_eq!(data.len(), self.pix.len() * 4);
        // SAFETY: immutable wallpaper storage and the writable shadow are disjoint.
        unsafe {
            core::ptr::copy_nonoverlapping(data.as_ptr(), self.pix.as_mut_ptr().cast(), data.len());
        }
    }
    pub fn photo(&mut self, r: Box2, n: u8, banner: bool) {
        let data = WALL[n as usize];
        for y in 0..r.3 {
            for x in 0..r.2 {
                let (sx, sy) = if banner {
                    (31 + x * 5 / 3, 224 + y * 5 / 3)
                } else {
                    (x * W / r.2, y * H / r.3)
                };
                let i = ((sy * W + sx) * 4) as usize;
                let mut color = u32::from_le_bytes(data[i..i + 4].try_into().unwrap());
                if banner {
                    color = mix(color, 0x081933, (230 - x * 2 / 5).max(0) as u32);
                }
                self.dot(x + r.0, y + r.1, color, 255);
            }
        }
    }
    fn dot(&mut self, x: i32, y: i32, color: u32, a: u32) {
        if (0..W).contains(&x) && (0..H).contains(&y) {
            let p = &mut self.pix[(y * W + x) as usize];
            *p = if a == 255 { color } else { mix(*p, color, a) };
        }
    }
    pub fn rect(&mut self, r: Box2, color: u32) {
        self.tint(r, 0, color, 255)
    }
    pub fn round(&mut self, r: Box2, radius: i32, color: u32) {
        self.tint(r, radius, color, 255)
    }
    pub fn tint(&mut self, r: Box2, radius: i32, color: u32, alpha: u32) {
        let rad = radius.min(r.2 / 2).min(r.3 / 2);
        for y in r.1.max(0)..(r.1 + r.3).min(H) {
            let dy = (rad - (y - r.1).min(r.1 + r.3 - 1 - y)).max(0);
            let mut pad = 0;
            if dy > 0 {
                let d = 2 * dy - 1;
                while pad < rad {
                    let u = 2 * (rad - pad) - 1;
                    let dist = u * u + d * d - 4 * rad * rad;
                    if dist <= -4 * rad {
                        break;
                    }
                    if dist < 4 * rad {
                        let a = alpha * (4 * rad - dist) as u32 / (8 * rad) as u32;
                        self.dot(r.0 + pad, y, color, a);
                        self.dot(r.0 + r.2 - pad - 1, y, color, a);
                    }
                    pad += 1;
                }
            }
            let start = (r.0 + pad).max(0);
            let end = (r.0 + r.2 - pad).min(W);
            if start >= end {
                continue;
            }
            let row = &mut self.pix[(y * W + start) as usize..(y * W + end) as usize];
            if alpha == 255 {
                row.fill(color)
            } else {
                for p in row {
                    *p = mix(*p, color, alpha);
                }
            }
        }
    }
    pub fn panel(&mut self, r: Box2, bg: u32, edge: u32) {
        self.frame(r, bg, edge, 14);
    }
    pub fn frame(&mut self, r: Box2, bg: u32, edge: u32, corner: i32) {
        // Distance to the rounded interior, offset six pixels down.
        for y in r.1 - 12..r.1 + r.3 + 24 {
            let dy = (y - (r.1 + 20))
                .min(0)
                .abs()
                .max((y - (r.1 + r.3 - 9)).max(0));
            let pad = if dy == 0 { 0 } else { 14 };
            let left = r.0 + pad;
            let right = r.0 + r.2 - pad;
            let columns = if y >= r.1 + r.3 || y < r.1 {
                [r.0 - 18..r.0 + r.2 + 18, 0..0]
            } else {
                [r.0 - 18..left, right..r.0 + r.2 + 18]
            };
            for x in columns.into_iter().flatten() {
                let dx = (r.0 + 14 - x).max(x - (r.0 + r.2 - 15)).max(0);
                let d = (dx * dx + dy * dy) as u32;
                if d < 1024 {
                    let a = (1024 - d) * 115 / 1024;
                    self.dot(x, y, 0x020817, a);
                }
            }
        }
        self.round(r, corner, edge);
        self.round(r.inset(1), (corner - 1).max(0), bg);
    }
    fn rgba(&mut self, data: &[u8], x: i32, y: i32, size: i32) {
        for (i, p) in data.as_chunks::<4>().0.iter().enumerate() {
            if p[3] != 0 {
                self.dot(
                    x + i as i32 % size,
                    y + i as i32 / size,
                    (p[0] as u32) << 16 | (p[1] as u32) << 8 | p[2] as u32,
                    p[3] as u32,
                );
            }
        }
    }
    pub fn icon(&mut self, id: usize, x: i32, y: i32, size: i32) {
        let base = match size {
            20 => 0,
            28 => 400 * 12,
            _ => (400 + 784) * 12,
        };
        let len = (size * size) as usize * 4;
        let start = base * 4 + id * len;
        self.rgba(&ICONS[start..start + len], x, y, size);
    }
    fn glyph(&self, b: u8, style: usize) -> usize {
        self.offsets[style * 95 + (b.clamp(32, 126) - 32) as usize]
    }
    pub fn width(&self, t: &str, f: usize) -> i32 {
        t.bytes().map(|b| FONT[self.glyph(b, f)] as i32).sum()
    }
    pub fn text(&mut self, mut x: i32, y: i32, t: &str, f: usize, color: u32) {
        for b in t.bytes() {
            let i = self.glyph(b, f);
            let l = x + FONT[i + 1] as i8 as i32;
            let top = y + FONT[i + 2] as i8 as i32;
            let w = FONT[i + 3] as i32;
            for v in 0..FONT[i + 4] as i32 {
                for u in 0..w {
                    let alpha = FONT[i + 5 + (v * w + u) as usize];
                    if alpha != 0 {
                        self.dot(l + u, top + v, color, alpha as u32);
                    }
                }
            }
            x += FONT[i] as i32;
        }
    }
    pub fn center(&mut self, x: i32, y: i32, t: &str, f: usize, color: u32) {
        self.text(x - self.width(t, f) / 2, y, t, f, color)
    }
    // Guest input is ASCII. Scroll to the last visible line.
    pub fn lines(&mut self, r: Box2, text: &str, color: u32, caret: bool) {
        let mut starts = [0usize; 1026];
        let mut last = 0;
        let mut pos = 0;
        for (i, b) in text.bytes().enumerate() {
            let adv = FONT[self.glyph(b, 1)] as i32;
            if b == 10 || pos + adv > r.2 - 3 {
                last += 1;
                starts[last] = i + usize::from(b == 10);
                pos = 0;
            }
            if b != 10 {
                pos += adv;
            }
        }
        starts[last + 1] = text.len();
        for (row, i) in (last.saturating_sub((r.3 / 22 - 1) as usize)..=last).enumerate() {
            let line = text[starts[i]..starts[i + 1]].trim_end_matches('\n');
            let y = r.1 + row as i32 * 22;
            self.text(r.0, y, line, 1, color);
            if caret && i == last {
                self.rect(Box2(r.0 + self.width(line, 1) + 1, y, 2, 18), 0x38bde9);
            }
        }
    }
    pub fn show(&mut self, x: i32, y: i32, full: bool) {
        if !full {
            self.old.present();
        }
        let area = Box2(x - 6, y - 4, 32, 32).clipped();
        let mut scratch = [0u32; 1024];
        let w = area.2 as usize;
        for j in 0..area.3 as usize {
            let o = (area.1 as usize + j) * W as usize + area.0 as usize;
            scratch[j * w..(j + 1) * w].copy_from_slice(&self.pix[o..o + w]);
        }
        self.rgba(POINTER, x - 6, y - 4, 32);
        if full {
            Box2(0, 0, W, H).present()
        } else {
            area.present()
        }
        for j in 0..area.3 as usize {
            let o = (area.1 as usize + j) * W as usize + area.0 as usize;
            self.pix[o..o + w].copy_from_slice(&scratch[j * w..(j + 1) * w]);
        }
        self.old = area;
    }
}
