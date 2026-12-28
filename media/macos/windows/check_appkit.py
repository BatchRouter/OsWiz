"""Verify the in-memory Mac sample stream without saving or printing pixels."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from integration.macwindows.bridge import HEADER, records


def verify(stream):
    expected = [(11, 1, 340, 170), (12, 1, 340, 170), (11, 2, 340, 170),
                (11, 4, 0, 0), (12, 1, 380, 190), (12, 4, 0, 0)]
    initial = None
    seen = 0
    for data, _ in records(stream):
        _, pid, wid, seq, _, _, width, height, x, y, dw, dh, op = HEADER.unpack_from(data)
        if pid != 71 or seq > len(expected) or expected[seq-1] != (wid, op, width, height):
            raise ValueError("Unexpected native Mac window update")
        pixels = data[HEADER.size:]
        if op == 1 and len(set(pixels[::4])) < 3:
            raise ValueError("Empty AppKit window")
        if seq == 1:
            initial = pixels
        elif seq == 3:
            before = b"".join(initial[(row * width + x)*4:(row * width + x + dw)*4]
                              for row in range(y, y + dh))
            if pixels == before:
                raise ValueError("Button activation did not change the view")
        seen = seq
    if seen != len(expected):
        raise ValueError("Incomplete AppKit test stream")
    print("Verified two AppKit views, a button redraw, a resize and two independent closes.")


if __name__ == "__main__":
    verify(sys.stdin.buffer)
