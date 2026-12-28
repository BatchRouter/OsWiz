//! Guest-provided XFixes cursor. Coordinates and pixels are clipped before
//! the monitor uses them. The background always remains cursor-free.
pub const WIDTH: usize = 1152;
pub const HEIGHT: usize = 720;
pub const MAX_SIDE: usize = 64;
pub const MAX_PIXELS: usize = MAX_SIDE * MAX_SIDE;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Shape {
    width: usize,
    height: usize,
    hot_x: i32,
    hot_y: i32,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Area {
    pub x: usize,
    pub y: usize,
    pub w: usize,
    pub h: usize,
    start: usize,
    stride: usize,
}

impl Shape {
    pub fn parse(header: &[u8]) -> Option<Self> {
        let [w, h, x, y] = <[u8; 4]>::try_from(header.get(..4)?).ok()?;
        if usize::from(w.max(h)) > MAX_SIDE || x >= w || y >= h {
            return None;
        }
        Some(Self {
            width: w.into(),
            height: h.into(),
            hot_x: x.into(),
            hot_y: y.into(),
        })
    }

    pub fn pixels(self) -> usize {
        self.width * self.height
    }

    pub fn clip(self, x: i32, y: i32) -> Option<Area> {
        if !(0..WIDTH as i32).contains(&x) || !(0..HEIGHT as i32).contains(&y) {
            return None;
        }
        let left = x - self.hot_x;
        let top = y - self.hot_y;
        let sx = (-left).max(0) as usize;
        let sy = (-top).max(0) as usize;
        let x = left.max(0) as usize;
        let y = top.max(0) as usize;
        Some(Area {
            x,
            y,
            w: (self.width - sx).min(WIDTH - x),
            h: (self.height - sy).min(HEIGHT - y),
            start: sy * self.width + sx,
            stride: self.width,
        })
    }
}

impl Area {
    /// XFixes returns premultiplied ARGB. Only write visible pixels.
    pub fn paint(self, pixels: &[u32], background: &[u32], mut put: impl FnMut(usize, u32)) {
        for row in 0..self.h {
            let from = self.start + row * self.stride;
            let to = (self.y + row) * WIDTH + self.x;
            for dx in 0..self.w {
                let src = pixels[from + dx];
                let alpha = src >> 24;
                if alpha == 0 {
                    continue;
                }
                let index = to + dx;
                let mut color = src & 0x00ff_ffff;
                if alpha != 255 {
                    let dst = background[index];
                    color = 0;
                    for shift in [0, 8, 16] {
                        let fg = (src >> shift) & 255;
                        let bg = (dst >> shift) & 255;
                        color |= (fg + (bg * (255 - alpha) + 127) / 255).min(255) << shift;
                    }
                }
                put(index, color);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_invalid_packets_and_positions() {
        for bytes in [
            [0, 1, 0, 0],
            [1, 0, 0, 0],
            [65, 1, 0, 0],
            [1, 65, 0, 0],
            [2, 2, 2, 0],
            [1, 2, 0, 2],
        ] {
            assert!(Shape::parse(&bytes).is_none());
        }
        assert!(Shape::parse(&[1, 2, 0]).is_none());
        let shape = Shape::parse(&[64, 64, 63, 63]).unwrap();
        assert_eq!(shape.pixels(), MAX_PIXELS);
        assert!(shape.clip(-1, 0).is_none());
        assert!(shape.clip(WIDTH as i32, 0).is_none());
        assert!(shape.clip(0, HEIGHT as i32).is_none());
    }

    #[test]
    fn clipping_keeps_source_stride_and_destination_bounds() {
        for x in [0, 1, 576, 1150, 1151] {
            for y in [0, 1, 360, 718, 719] {
                for hot in [0, 1, 32, 63] {
                    let shape = Shape::parse(&[64, 64, hot, hot]).unwrap();
                    let a = shape.clip(x, y).unwrap();
                    assert!(a.w > 0 && a.h > 0 && a.x + a.w <= WIDTH && a.y + a.h <= HEIGHT);
                    assert!(a.start + (a.h - 1) * a.stride + a.w <= MAX_PIXELS);
                    assert_eq!(
                        a.start + (y as usize - a.y) * a.stride + (x as usize - a.x),
                        usize::from(hot) * 65
                    );
                }
            }
        }
    }

    #[test]
    fn alpha_compositing_leaves_the_shadow_unchanged() {
        let a = Shape::parse(&[4, 1, 1, 0]).unwrap().clip(0, 0).unwrap();
        let mut out = [0x0000ffu32; 3];
        let src = [0xffffffff, 0, 0x80800000, 0xff884422];
        a.paint(&src, &[0x0000ff; 3], |i, c| out[i] = c);
        assert_eq!(out, [0x0000ff, 0x80007f, 0x884422]);
    }
}
