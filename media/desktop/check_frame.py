"""Convert the private guest's 1152x720 PPM to a PNG without an image toolkit."""
from pathlib import Path
import struct
import sys
import zlib


def chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


def check_frame(data):
    width, height = 1152, 720
    header = b"P6\n1152 720\n255\n"
    if not data.startswith(header) or len(data) != len(header) + width * height * 3:
        raise ValueError("Invalid or incomplete root frame")
    pixels = data[len(header):]
    stride = width * 3
    for region in (pixels[stride * 150:stride * 570], pixels[-stride * 44:]):
        if len(set(region[2::3])) < 16:
            raise ValueError("No visible detail in desktop or taskbar area")
    rows = b"".join(b"\0" + pixels[i:i + stride] for i in range(0, len(pixels), stride))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


if __name__ == "__main__":
    png = check_frame(Path(sys.argv[1]).read_bytes())
    with Path(sys.argv[2]).open("xb") as target:
        target.write(png)
