//! Run with rustc --edition 2024 -O bench_capture.rs -o <private-output> on Linux.
//! Measures only the file read and comparison. No VM, display or guest data.
#[path = "src/capture.rs"]
mod capture;

use capture::{Capture, MAX_FRAME};
use std::fs::{File, OpenOptions, remove_file};
use std::io::{Read, Seek, Write};
use std::os::unix::fs::OpenOptionsExt;
use std::time::Instant;

fn sample(data: &[u8]) -> File {
    let path = format!("/dev/shm/oswiz-ppm-{}", std::process::id());
    let mut file = OpenOptions::new()
        .read(true)
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&path)
        .unwrap();
    remove_file(path).unwrap();
    file.write_all(data).unwrap();
    file
}

fn reference(reader: &mut File, last: &mut Vec<u8>) -> bool {
    let mut next = Vec::new();
    reader.take(MAX_FRAME + 1).read_to_end(&mut next).unwrap();
    if *last == next {
        return false;
    }
    *last = next;
    true
}

fn measure(w: usize, h: usize, name: &str, position: Option<usize>) {
    let header = format!("P6\n{w} {h}\n255\n").into_bytes();
    let mut a = header.clone();
    a.resize(header.len() + 3 * w * h, 41);
    let mut b = a.clone();
    if let Some(at) = position {
        b[header.len() + at] = 77;
    }
    let frames = [a, b];
    let mut files = frames.each_ref().map(|pixels| sample(pixels));
    let mut previous = Vec::new();
    let mut current = Capture::default();
    current.reset();
    let mut samples = [Vec::new(), Vec::new()];
    for i in 0..112 {
        let n = i % 2;
        let expected = frames[n].as_slice();
        let file = &mut files[n];
        for j in 0..2 {
            // Alternating pairs reverse ordering without tying order to the image.
            let lane = (j + i / 2) % 2;
            file.rewind().unwrap();
            let start = Instant::now();
            let result = if lane == 0 {
                reference(file, &mut previous).then_some(previous.as_slice())
            } else {
                current.read(&mut *file, expected.len() as u64).unwrap()
            };
            let elapsed = start.elapsed().as_nanos();
            assert_eq!(result, (position.is_some() || i == 0).then_some(expected));
            if i >= 12 {
                samples[lane].push(elapsed);
            }
        }
    }
    print!("{w}x{h} {name}");
    for (lane, times) in samples.iter_mut().enumerate() {
        times.sort_unstable();
        print!(
            " {}_us p50={} p95={}",
            ["baseline", "reuse"][lane],
            times[49] / 1000,
            times[94] / 1000
        );
    }
    println!();
}

fn main() {
    for (w, h) in [(1024, 768), (1920, 1080)] {
        measure(w, h, "idle", None);
        measure(w, h, "first", Some(0));
        measure(w, h, "last", Some(w * h * 3 - 1));
    }
}
