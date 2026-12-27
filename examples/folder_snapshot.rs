//! Emit an independent, all-synthetic sample for fsck.fat and mtools.
use kernelwiz::folder::{SIZE, View};
use std::io::{self, Write};

fn main() -> io::Result<()> {
    let pattern: Vec<_> = (0..256)
        .map(|i| i as u8)
        .cycle()
        .take(1536)
        .chain(std::iter::once(b'!'))
        .collect();
    let mut folder = View::default();
    folder.add(b"Notes.txt", b"One folder in OsWiz.\n").unwrap();
    folder.add(b"Pattern.bin", &pattern).unwrap();
    let mut image = vec![0; SIZE];
    folder.render(&mut image).unwrap();
    io::stdout().lock().write_all(&image)
}
