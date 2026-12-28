//! Display transport for the single-vCPU, trusted desktop lab. A virtual
//! port carries a low user address, never an L1 physical address.
use super::*;
use crate::devices::{self, Event};
use kernelwiz::cursor::{HEIGHT as H, MAX_PIXELS, Shape, WIDTH as W};
mod rows;
const PAGE: usize = 4096;
const MASK: u64 = 0x000f_ffff_ffff_f000;

pub(super) struct Screen {
    shadow: &'static mut [u32],
    pointer_pixels: &'static mut [u32],
    shape: Option<Shape>,
    x: i32,
    y: i32,
    frames: u64,
    input_seen: bool,
    consoles: [Option<console::Console>; 3],
}

// Linux is suspended on its OUT instruction throughout this copy. Accept
// only present user mappings from four-level, nested guest page tables.
pub(super) fn translate(ram: &[u8], cr3: u64, va: usize, write: bool) -> Option<usize> {
    let mut next = cr3 & MASK;
    for shift in [39, 30, 21, 12] {
        let p = next as usize + (((va >> shift) & 511) * 8);
        let e = u64::from_le_bytes(ram.get(p..p + 8)?.try_into().ok()?);
        if e & 5 != 5 || (write && e & 2 == 0) {
            return None;
        }
        next = e & MASK;
        if shift == 12 || (shift != 39 && e & 128 != 0) {
            let low = (1 << shift) - 1;
            return Some((next as usize & !low) | (va & low));
        }
    }
    None
}

impl Screen {
    pub(super) fn start() -> Option<Self> {
        if !devices::init() {
            return None;
        }
        line!(
            "KW_DISPLAY 1152x720 tablet={} rtc={:?} {:?}",
            devices::absolute_pointer(),
            devices::date(),
            devices::clock()
        );
        const _: () = assert!((W * H + MAX_PIXELS) * 4 <= 4 * M);
        // SAFETY: the screen and pointer buffers occupy disjoint parts of
        // 400..404 MiB, separate from control pages, module and Linux RAM.
        let buffers = unsafe {
            slice::from_raw_parts_mut(((2048 + 400) * M) as *mut u32, W * H + MAX_PIXELS)
        };
        buffers.fill(0);
        let (shadow, pointer_pixels) = buffers.split_at_mut(W * H);
        Some(Self {
            shadow,
            pointer_pixels,
            shape: None,
            x: 576,
            y: 360,
            frames: 0,
            input_seen: false,
            consoles: [
                console::Channel::Windows,
                console::Channel::Mac,
                console::Channel::Surfaces,
            ]
            .map(console::Console::find),
        })
    }

    fn frame(&mut self, ram: &[u8], cr3: u64, va: usize) -> Option<()> {
        if va < PAGE || !va.is_multiple_of(PAGE) || va + W * H * 4 > 1 << 31 {
            return None;
        }
        // SAFETY: all u32 bit patterns are valid. No other access to
        // shadow occurs during the copy. A frame spans exactly 810 pages.
        let bytes =
            unsafe { slice::from_raw_parts_mut(self.shadow.as_mut_ptr().cast::<u8>(), W * H * 4) };
        let mut dirty = rows::DirtyRows::<H>::new();
        for (i, dst) in bytes.as_chunks_mut::<PAGE>().0.iter_mut().enumerate() {
            let p = translate(ram, cr3, va + i * PAGE, false)?;
            let src = ram.get(p..p + PAGE)?;
            if self.frames == 0 || src != dst {
                dst.copy_from_slice(src);
                dirty.mark(i * PAGE, PAGE, 4 * W);
            }
        }
        let cursor = self.shape.and_then(|s| s.clip(self.x, self.y));
        let mut repaint = false;
        for rows in dirty.runs() {
            devices::present(self.shadow, 0, rows.start, W, rows.len());
            repaint |= cursor.is_some_and(|a| a.y < rows.end && a.y + a.h > rows.start);
        }
        if repaint {
            self.draw_cursor();
        }
        self.frames += 1;
        if self.frames == 1 {
            line!("KW_DISPLAY_FRAME bytes={}", W * H * 4);
        }
        Some(())
    }

    fn erase_cursor(&self) {
        if let Some(area) = self.shape.and_then(|s| s.clip(self.x, self.y)) {
            devices::present(self.shadow, area.x, area.y, area.w, area.h);
        }
    }

    fn draw_cursor(&self) {
        if let Some(area) = self.shape.and_then(|s| s.clip(self.x, self.y)) {
            devices::cursor(area, self.pointer_pixels, self.shadow);
        }
    }

    fn cursor(&mut self, ram: &[u8], cr3: u64, va: usize) -> Option<()> {
        if self.frames == 0
            || !va.is_multiple_of(PAGE)
            || va < PAGE
            || va + 4 + 4 * MAX_PIXELS > 1 << 31
        {
            return None;
        }
        let p = translate(ram, cr3, va, false)?;
        let shape = Shape::parse(ram.get(p..p + 4)?)?;
        // Read the complete sprite before changing the display. The slot is
        // stopped. Every word lies inside a separately checked user page.
        let mut phys = p;
        for (i, pixel) in self.pointer_pixels[..shape.pixels()].iter_mut().enumerate() {
            let at = (i + 1) * 4;
            if at.is_multiple_of(PAGE) {
                phys = translate(ram, cr3, va + at, false)?;
            }
            let k = phys + at % PAGE;
            *pixel = u32::from_le_bytes(ram.get(k..k + 4)?.try_into().ok()?);
        }
        if self.shape.is_none() {
            line!("KW_DISPLAY_CURSOR source=XFixes");
        }
        self.erase_cursor();
        self.shape = Some(shape);
        self.draw_cursor();
        Some(())
    }

    fn pointer(&mut self, x: i32, y: i32, l: bool, r: bool) -> u32 {
        let x = x.clamp(0, W as i32 - 1);
        let y = y.clamp(0, H as i32 - 1);
        if (x, y) != (self.x, self.y) {
            self.erase_cursor();
            self.x = x;
            self.y = y;
            self.draw_cursor();
        }
        0x80000000
            | self.x as u32
            | ((self.y as u32) << 12)
            | ((l as u32) << 24)
            | ((r as u32) << 25)
    }

    pub(super) fn io(&mut self, c: &mut [u8], ram: &mut [u8], port: usize, read: bool) -> bool {
        let result = match (port, read) {
            // Only a new client requesting KWZ2 opts in. Existing guests
            // continue to supply frames with their cursor already included.
            (0x5740, true) if get(c, RAX) as u32 == 0x4b575a32 => 0x4b575a32,
            (0x5740, true) => 0x4b575a31,
            (0x574c, false) => {
                return self
                    .cursor(ram, get(c, 0x550), get(c, RAX) as u32 as usize)
                    .is_some();
            }
            (0x5744, false) => {
                return self
                    .frame(ram, get(c, 0x550), get(c, RAX) as u32 as usize)
                    .is_some();
            }
            (0x5750 | 0x5760 | 0x5770, true) => self.consoles[(port - 0x5750) >> 4]
                .as_ref()
                .map_or(0, |channel| channel.profile),
            (0x5754 | 0x5758 | 0x5764 | 0x5768 | 0x5774 | 0x5778, false) => {
                let Some(cons) = self.consoles[(port - 0x5750) >> 4].as_mut() else {
                    return false;
                };
                return cons
                    .transfer(
                        ram,
                        get(c, 0x550),
                        get(c, RAX) as u32 as usize,
                        port & 15 == 8,
                    )
                    .is_some();
            }
            (0x5748, true) => {
                let event = devices::poll();
                if event.is_some() && !self.input_seen {
                    line!("KW_DISPLAY_INPUT");
                    self.input_seen = true;
                }
                match event {
                    None => 0,
                    Some(Event::Key(k)) => 0x40000000 | u32::from(k),
                    Some(Event::Mouse {
                        dx,
                        dy,
                        left,
                        right,
                    }) => self.pointer(self.x + dx, self.y + dy, left, right),
                    Some(Event::Absolute { x, y, left, right }) => self.pointer(x, y, left, right),
                }
            }
            _ => return false,
        };
        qword(c, RAX, u64::from(result));
        true
    }
}
