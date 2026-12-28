//! Collect changed pages before touching video memory. A page may straddle
//! two rows, and adjacent pages can share a row.
pub struct DirtyRows<const HEIGHT: usize>([bool; HEIGHT]);

impl<const HEIGHT: usize> DirtyRows<HEIGHT> {
    pub fn new() -> Self {
        Self([false; HEIGHT])
    }

    pub fn mark(&mut self, offset: usize, len: usize, stride: usize) {
        self.0[offset / stride..(offset + len).div_ceil(stride)].fill(true);
    }

    pub fn runs(&self) -> impl Iterator<Item = core::ops::Range<usize>> + '_ {
        let mut row = 0;
        self.0.chunk_by(|a, b| a == b).filter_map(move |chunk| {
            let start = row;
            row += chunk.len();
            chunk[0].then_some(start..row)
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn distant_updates_leave_middle_rows_alone() {
        let mut dirty = DirtyRows::<720>::new();
        assert!(dirty.runs().next().is_none());
        for i in [0, 1, 2, 809] {
            dirty.mark(i * 4096, 4096, 1152 * 4);
        }
        assert!(dirty.runs().eq([0..3, 719..720]));
    }

    #[test]
    fn page_boundary_and_full_frame() {
        let mut dirty = DirtyRows::<720>::new();
        dirty.mark(8 * 4096, 4096, 1152 * 4);
        assert!(dirty.runs().eq(core::iter::once(7..8)));
        for i in 0..810 {
            dirty.mark(i * 4096, 4096, 1152 * 4);
        }
        assert!(dirty.runs().eq(core::iter::once(0..720)));
    }
}
