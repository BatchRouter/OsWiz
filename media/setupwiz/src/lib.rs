//! ShellWiz app headers for the X11 viewer, without a second UI event loop.
mod raster;

use eframe::egui::{Context, Event, Pos2, RawInput, Rect, pos2, vec2};
use std::{
    cell::RefCell,
    ffi::{CStr, c_char},
    panic::catch_unwind,
    slice,
};
use wiz_ui::{
    Header, Product,
    header::{HEIGHT, WINDOW_MARGIN},
    window::CONTROLS_WIDTH,
};

const WIDTHS: std::ops::RangeInclusive<i32> = 360..=8192;
const _: () = assert!(HEIGHT == 52.0);

// DesignWiz window::controls uses three 38 x 32 buttons separated by two
// logical pixels. Keep the gaps draggable and use half-open pixel bounds.
#[unsafe(no_mangle)]
pub extern "C" fn wiz_header_hit(width: i32, x: i32, y: i32) -> i32 {
    const GAP: i32 = 2;
    const BUTTON: i32 = (CONTROLS_WIDTH as i32 - 2 * GAP) / 3;
    if !WIDTHS.contains(&width) {
        return 0;
    }
    let left = width - WINDOW_MARGIN as i32 - CONTROLS_WIDTH as i32;
    if !(10..42).contains(&y) || !(left..left + CONTROLS_WIDTH as i32).contains(&x) {
        return 0;
    }
    let offset = x - left;
    if offset % (BUTTON + GAP) < BUTTON {
        offset / (BUTTON + GAP) + 1
    } else {
        0
    }
}

struct Renderer {
    context: Context,
    raster: raster::Raster,
    width: usize,
}

impl Renderer {
    fn new() -> Self {
        let context = Context::default();
        wiz_ui::configure_product_local(&context, Product::ShellWiz);
        wiz_ui::motion::keep_still(&context);
        Self {
            context,
            raster: raster::Raster::default(),
            width: 0,
        }
    }

    fn draw(
        &mut self,
        pixels: &mut [u32],
        title: &str,
        focused: bool,
        maximized: bool,
        pointer: Event,
    ) {
        let width = pixels.len() / HEIGHT as usize;
        let mut input = RawInput {
            screen_rect: Some(Rect::from_min_size(Pos2::ZERO, vec2(width as f32, HEIGHT))),
            focused,
            ..Default::default()
        };
        let viewport = input.viewports.entry(input.viewport_id).or_default();
        viewport.maximized = Some(maximized);
        viewport.native_pixels_per_point = Some(1.0);
        let header = |ui: &mut eframe::egui::Ui| {
            Header::for_app(title, None)
                .window()
                .show_inside(ui, |_| {});
        };
        // egui hits widgets using the previous layout. Prime it after a
        // resize, keeping the initial font atlas for the visible pass.
        let mut output = if self.width != width {
            self.width = width;
            self.context.run_ui(input.clone(), header)
        } else {
            Default::default()
        };
        input.events.push(pointer);
        output.append(self.context.run_ui(input, header));
        let primitives = self
            .context
            .tessellate(output.shapes, output.pixels_per_point);
        let [r, g, b, _] = wiz_ui::palette(&self.context).bg.to_array();
        pixels.fill(u32::from_be_bytes([255, r, g, b]));
        self.raster.paint(
            width,
            HEIGHT as usize,
            &output.textures_delta,
            &primitives,
            pixels,
        );
    }
}

thread_local! {
    static RENDERER: RefCell<Renderer> = RefCell::new(Renderer::new());
}

/// Paint a 52-row BGRX header and return 0 for the bar, 1 for minimize,
/// 2 for maximize/restore, 3 for close, or -1 on error. The viewer owns
/// press/release and drag handling. DesignWiz paints pressed as hovered.
///
/// # Safety
/// Supply a writable, aligned buffer of width * 52 u32s and a separate
/// NUL-terminated UTF-8 title, both valid for the duration of this call.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn wiz_header_draw(
    pixels: *mut u32,
    width: i32,
    title: *const c_char,
    focused: i32,
    maximized: i32,
    pointer_x: i32,
    pointer_y: i32,
    _down: i32,
) -> i32 {
    if pixels.is_null() || !pixels.is_aligned() || title.is_null() || !WIDTHS.contains(&width) {
        return -1;
    }
    catch_unwind(|| {
        // SAFETY: the C caller supplies independent title and output buffers.
        let Ok(title) = unsafe { CStr::from_ptr(title) }.to_str() else {
            return -1;
        };
        let pixels = unsafe { slice::from_raw_parts_mut(pixels, width as usize * HEIGHT as usize) };
        let hit = wiz_header_hit(width, pointer_x, pointer_y);
        let pointer = if hit == 0 {
            Event::PointerMoved(pos2(-20.0, -20.0))
        } else {
            Event::PointerMoved(pos2(pointer_x as f32 + 0.5, pointer_y as f32 + 0.5))
        };
        RENDERER.with(|r| {
            r.borrow_mut()
                .draw(pixels, title, focused != 0, maximized != 0, pointer)
        });
        hit
    })
    .unwrap_or(-1)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn button_edges_and_gaps() {
        for (x, expected) in [
            (353, 0),
            (354, 1),
            (391, 1),
            (392, 0),
            (393, 0),
            (394, 2),
            (431, 2),
            (432, 0),
            (434, 3),
            (471, 3),
            (472, 0),
        ] {
            for y in [10, 41] {
                assert_eq!(wiz_header_hit(480, x, y), expected);
            }
            assert_eq!(wiz_header_hit(480, x, 9), 0);
            assert_eq!(wiz_header_hit(480, x, 42), 0);
        }
    }

    #[test]
    fn first_frame_hover_and_window_state() {
        let draw = |width: i32, focus, max, x, expected| {
            let mut pixels = vec![0; width as usize * 52];
            let hit = unsafe {
                wiz_header_draw(
                    pixels.as_mut_ptr(),
                    width,
                    c"Notepad".as_ptr(),
                    focus,
                    max,
                    x,
                    26,
                    0,
                )
            };
            assert_eq!(hit, expected);
            pixels
        };
        for w in [480, 640, 380] {
            let close = draw(w, 1, 0, w - 24, 3);
            assert_eq!(
                close[18 * w as usize + w as usize - 24] & 0xffffff,
                0xc8302c
            );
            let rest = draw(w, 1, 0, -1, 0);
            assert!(close != rest);
            assert!(rest != draw(w, 0, 0, -1, 0));
            assert!(rest != draw(w, 1, 1, -1, 0));
            assert!(rest == draw(w, 1, 0, -1, 0));
        }
    }
}
