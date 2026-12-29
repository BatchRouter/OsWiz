//! Read one bounded, already unlinked QEMU dump. Keep the last complete
//! image and one small comparison buffer per guest.
use std::io::{self, Read};

pub(super) const MAX_FRAME: u64 = 4096 * 3072 * 3 + 128;
const CHUNK: usize = 128 * 1024;

#[derive(Default)]
pub(super) struct Capture {
    last: Vec<u8>,
    scratch: Vec<u8>,
}

impl Capture {
    pub fn reset(&mut self) {
        self.last.clear();
    }

    pub fn read(&mut self, mut source: impl Read, len: u64) -> io::Result<Option<&[u8]>> {
        // An interrupted replacement must never become the comparison baseline.
        let mut frame = std::mem::take(&mut self.last);
        if !(1..=MAX_FRAME).contains(&len) {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "invalid screendump size",
            ));
        }
        let len = len as usize;
        let mut changed = frame.len() != len;
        if changed {
            if frame.capacity() < len {
                frame = Vec::with_capacity(len);
            }
            frame.resize(len, 0);
            source.read_exact(&mut frame)?;
        } else {
            self.scratch.resize(CHUNK.min(len), 0);
            for (i, old) in frame.chunks_mut(CHUNK).enumerate() {
                let part = &mut self.scratch[..old.len()];
                source.read_exact(part)?;
                if part != old {
                    old.copy_from_slice(part);
                    let rest = i * CHUNK + old.len();
                    source.read_exact(&mut frame[rest..])?;
                    changed = true;
                    break;
                }
            }
        }
        // Reject growth since fstat, including a matching prefix with an extra byte.
        match source.read_exact(&mut [0]) {
            Err(e) if e.kind() == io::ErrorKind::UnexpectedEof => {}
            Err(e) => return Err(e),
            Ok(()) => {
                return Err(io::Error::new(
                    io::ErrorKind::InvalidData,
                    "screendump grew",
                ));
            }
        }
        self.last = frame;
        Ok(changed.then_some(&self.last))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn updates_match_whole_frames_across_chunks_and_resets() {
        let mut capture = Capture::default();
        let mut data = vec![3; 2 * CHUNK + 5];
        let len = data.len() as u64;
        assert_eq!(capture.read(&data[..], len).unwrap(), Some(&data[..]));
        let base = capture.last.as_ptr();
        assert_eq!(capture.read(&data[..], len).unwrap(), None);
        let scratch = capture.scratch.as_ptr();
        for pos in [0, CHUNK - 1, CHUNK, CHUNK + 1, 2 * CHUNK + 4] {
            data[pos] ^= 0xff;
            assert_eq!(capture.read(&data[..], len).unwrap(), Some(&data[..]));
            assert_eq!(capture.read(&data[..], len).unwrap(), None);
            assert_eq!(capture.last.as_ptr(), base);
            assert_eq!(capture.scratch.as_ptr(), scratch);
        }
        capture.reset();
        assert_eq!(capture.read(&data[..], len).unwrap(), Some(&data[..]));
        assert_eq!(capture.read(&data[..9], 9).unwrap(), Some(&data[..9]));
        assert_eq!(capture.read(&data[..9], 9).unwrap(), None);
        assert_eq!(capture.read(&data[..], len).unwrap(), Some(&data[..]));
    }

    #[test]
    fn changed_and_unchanged_dumps_require_exact_length() {
        let mut capture = Capture::default();
        let data = vec![1; CHUNK + 1];
        let len = data.len() as u64;
        for first in [1, 2] {
            assert!(capture.read(&data[..], len).unwrap().is_some());
            let mut bad = data.clone();
            bad[0] = first;
            assert!(capture.read(&bad[..CHUNK], len).is_err());
            assert!(capture.read(&data[..], len).unwrap().is_some());
            bad.push(0);
            assert!(capture.read(&bad[..], len).is_err());
            assert!(capture.last.is_empty());
        }
        for size in [0, MAX_FRAME + 1, u64::MAX] {
            assert_eq!(
                capture.read(io::empty(), size).unwrap_err().kind(),
                io::ErrorKind::InvalidData
            );
        }
    }
}
