//! Host build helper using ShellWiz's actual wallpaper and cursor painters.
use shellwiz_pictures::{
    FIRST_ACCENT, Kind, Tint,
    pointer::{Colors, Form},
    render,
};
use std::{env, fs, path::PathBuf};
fn main() {
    let dir = PathBuf::from(env::args_os().nth(1).unwrap());
    for (name, kind, accent) in [
        ("silk", Kind::Silk, FIRST_ACCENT),
        ("lake", Kind::Lake, [141, 175, 255]),
        ("dunes", Kind::Dunes, [255, 148, 104]),
    ] {
        let rgb = render(
            kind,
            Tint {
                accent,
                light: false,
                contrast: false,
            },
            1152,
            720,
        );
        let mut pixels = Vec::with_capacity(1152 * 720 * 4);
        for c in rgb.as_chunks::<3>().0 {
            pixels.extend_from_slice(&[c[2], c[1], c[0], 0]);
        }
        fs::write(dir.join(name), pixels).unwrap();
    }
    let pointer = Form::Arrow.draw(
        24,
        Colors {
            body: [250; 3],
            edge: [12, 23, 36],
            accent: FIRST_ACCENT,
        },
        0,
    );
    assert_eq!(pointer.side, 32);
    fs::write(dir.join("arrow"), pointer.rgba).unwrap();
}
