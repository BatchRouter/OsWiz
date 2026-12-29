"""Shared validation for run-length packed BGR frames on both bridges."""


def marker_row(runs):
    """Validate the entire decoded size and expand only the sampled row."""
    if not runs or len(runs) % 4 or sum(runs[3::4]) + len(runs) // 4 != 960 * 540:
        raise ValueError("Invalid run lengths")
    row = bytearray()
    start, stop = 24 * 960, 25 * 960
    offset = 0
    for i in range(0, len(runs), 4):
        end = offset + runs[i + 3] + 1
        if end > start:
            row.extend(bytes([runs[i]]) * (min(end, stop) - max(offset, start)))
        if end >= stop:
            break
        offset = end
    return row
