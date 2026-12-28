//! One pixel per point, opaque XRGB target, linear filtering of egui's sRGBA atlas.
use eframe::egui::{
    ClippedPrimitive, ColorImage, ImageData, Pos2, Rect, TextureId, TexturesDelta,
    epaint::{Primitive, Vertex},
};
use std::{collections::HashMap, sync::Arc};

#[derive(Default)]
pub(crate) struct Raster {
    textures: HashMap<TextureId, Arc<ColorImage>>,
}

impl Raster {
    pub(crate) fn paint(
        &mut self,
        width: usize,
        height: usize,
        delta: &TexturesDelta,
        primitives: &[ClippedPrimitive],
        out: &mut [u32],
    ) {
        assert_eq!(out.len(), width * height);
        for (id, change) in &delta.set {
            let ImageData::Color(image) = &change.image;
            if let Some([x, y]) = change.pos {
                let atlas = Arc::make_mut(self.textures.get_mut(id).expect("missing atlas"));
                for (i, row) in image.pixels.chunks_exact(image.width()).enumerate() {
                    let start = (y + i) * atlas.width() + x;
                    atlas.pixels[start..start + row.len()].copy_from_slice(row);
                }
            } else {
                self.textures.insert(*id, image.clone());
            }
        }
        let screen = Rect::from_min_max(Pos2::ZERO, Pos2::new(width as f32, height as f32));
        for job in primitives {
            let Primitive::Mesh(mesh) = &job.primitive else {
                continue;
            };
            let clip = screen.intersect(job.clip_rect);
            let image = &self.textures[&mesh.texture_id];
            for &[i, j, k] in mesh.indices.as_chunks::<3>().0 {
                let vertices = [i, j, k].map(|index| mesh.vertices[index as usize]);
                triangle(vertices, clip, image, width, out);
            }
        }
        for id in &delta.free {
            self.textures.remove(id);
        }
    }
}

fn sample(image: &ColorImage, uv: Pos2) -> [f32; 4] {
    fn axis(u: f32, size: usize) -> (usize, usize, f32) {
        let p = (u * size as f32 - 0.5).clamp(0.0, (size - 1) as f32);
        (p as usize, (p as usize + 1).min(size - 1), p.fract())
    }
    let (x, xx, fx) = axis(uv.x, image.width());
    let (y, yy, fy) = axis(uv.y, image.height());
    let row = |j| {
        let a = image[(x, j)].to_array();
        let b = image[(xx, j)].to_array();
        [0, 1, 2, 3].map(|i| a[i] as f32 * (1.0 - fx) + b[i] as f32 * fx)
    };
    let (top, bottom) = (row(y), row(yy));
    [0, 1, 2, 3].map(|i| top[i] * (1.0 - fy) + bottom[i] * fy)
}

fn triangle(mut v: [Vertex; 3], clip: Rect, image: &ColorImage, stride: usize, out: &mut [u32]) {
    // Fixed-point edge tests and a top-left fill rule shade shared pixels exactly once.
    let mut p = v.map(|v| {
        (
            (v.pos.x * 256.).round() as i64,
            (v.pos.y * 256.).round() as i64,
        )
    });
    let edge = |(x, y): (i64, i64), (u, v): (i64, i64), (a, b): (i64, i64)| {
        (u - x) * (b - y) - (v - y) * (a - x)
    };
    let area = edge(p[0], p[1], p[2]);
    if area == 0 {
        return;
    }
    if area < 0 {
        p.swap(1, 2);
        v.swap(1, 2);
    }
    let inv_area = 1.0 / area.abs() as f32;
    let edges = [(p[1], p[2]), (p[2], p[0]), (p[0], p[1])];
    let bias = edges.map(|((x, y), (u, v))| i64::from(v > y || (v == y && u < x)));
    let bounds = clip.intersect(Rect::from_points(&v.map(|a| a.pos)));
    let [a, b, c] = v;
    let flat = a.uv == b.uv && b.uv == c.uv;
    let texel = flat.then(|| sample(image, a.uv));
    let solid =
        a.color == b.color && b.color == c.color && a.color.a() == 255 && texel == Some([255.; 4]);
    let first = |edge: f32| (edge - 0.5).ceil() as usize;
    for y in first(bounds.min.y)..first(bounds.max.y) {
        for x in first(bounds.min.x)..first(bounds.max.x) {
            let center = (x as i64 * 256 + 128, y as i64 * 256 + 128);
            let e = edges.map(|(u, v)| edge(u, v, center));
            if e[0] < bias[0] || e[1] < bias[1] || e[2] < bias[2] {
                continue;
            }
            let dst = &mut out[y * stride + x];
            if solid {
                *dst = u32::from_be_bytes([255, a.color.r(), a.color.g(), a.color.b()]);
                continue;
            }
            let [wa, wb, wc] = e.map(|n| n as f32 * inv_area);
            let tex = texel
                .unwrap_or_else(|| sample(image, a.uv + (b.uv - a.uv) * wb + (c.uv - a.uv) * wc));
            let rgba = [0, 1, 2, 3].map(|i| {
                let tint = a.color[i] as f32 * wa + b.color[i] as f32 * wb + c.color[i] as f32 * wc;
                tint * tex[i] / 255.
            });
            let channel = |i: usize, shift: u32| {
                let bg = ((*dst >> shift) & 255) as f32;
                (rgba[i] + bg * (1.0 - rgba[3] / 255.)).round().min(255.) as u32
            };
            *dst = 0xff000000 | channel(0, 16) << 16 | channel(1, 8) << 8 | channel(2, 0);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use eframe::egui::{Color32, Mesh, TextureOptions, epaint::ImageDelta, pos2};

    #[test]
    fn clipped_translucent_quad_blends_shared_edge_once() {
        let mut mesh = Mesh::default();
        let rect = Rect::from_min_max(pos2(0.5, 0.5), pos2(3.5, 3.5));
        mesh.add_colored_rect(rect, Color32::from_rgba_premultiplied(128, 0, 0, 128));
        mesh.indices.swap(0, 1);
        let job = ClippedPrimitive {
            clip_rect: Rect::from_min_max(Pos2::ZERO, pos2(2., 4.)),
            primitive: Primitive::Mesh(mesh),
        };
        let mut delta = TexturesDelta::default();
        let white = ColorImage::filled([1, 1], Color32::WHITE);
        delta.set.push((
            TextureId::default(),
            ImageDelta::full(white, TextureOptions::LINEAR),
        ));
        let mut out = [0xff0000ff; 16];
        Raster::default().paint(4, 4, &delta, &[job], &mut out);
        for (i, pixel) in out.into_iter().enumerate() {
            assert_eq!(
                pixel,
                if i % 4 < 2 && i / 4 < 3 {
                    0xff80007f
                } else {
                    0xff0000ff
                }
            );
        }
    }

    #[test]
    fn atlas_patch_is_filtered_before_free() {
        let mut raster = Raster::default();
        let id = TextureId::Managed(0);
        let mut delta = TexturesDelta::default();
        let clear = ColorImage::filled([2, 2], Color32::TRANSPARENT);
        delta
            .set
            .push((id, ImageDelta::full(clear, TextureOptions::LINEAR)));
        raster.paint(0, 0, &delta, &[], &mut []);
        let white = ColorImage::filled([1, 1], Color32::WHITE);
        delta.set[0].1 = ImageDelta::partial([1, 1], white, TextureOptions::LINEAR);
        delta.free.push(id);
        let mut mesh = Mesh::default();
        let unit = Rect::from_min_max(Pos2::ZERO, pos2(1., 1.));
        mesh.add_rect_with_uv(unit, unit, Color32::WHITE);
        let job = ClippedPrimitive {
            clip_rect: unit,
            primitive: Primitive::Mesh(mesh),
        };
        let mut out = [0xff000000];
        raster.paint(1, 1, &delta, &[job], &mut out);
        assert_eq!(out, [0xff404040]);
        assert!(raster.textures.is_empty());
    }
}
