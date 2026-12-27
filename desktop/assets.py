"""Rebuild checked-in font and icon atlases from a reviewed DesignWiz checkout."""
import io
from pathlib import Path
import struct
import subprocess
import sys
import resvg_py
from PIL import Image, ImageFont, ImageDraw

DESIGN = "caf6d042cacaea306defe92f23442946f3fd1f82"
out = Path(__file__).parent / "assets"
out.mkdir(exist_ok=True)

def source(path):
    return subprocess.check_output(["git", "-C", sys.argv[1], "show", f"{DESIGN}:{path}"])

glyphs = bytearray()
for size, weight in [(12, 550), (14, 470), (14, 650), (17, 620), (22, 660), (32, 690)]:
    font = ImageFont.truetype(io.BytesIO(source("fonts/wiz-inter.ttf")), size)
    font.set_variation_by_axes([weight])
    for c in range(32, 127):
        char = chr(c)
        box = Image.new("L", (40, 44))
        ImageDraw.Draw(box).text((3, 5 + size), char, anchor="ls", fill=255, font=font)
        left, top, right, bottom = box.getbbox() or (3, 5, 3, 5)
        glyphs.extend(struct.pack("<BbbBB", round(font.getlength(char)), left-3, top-5, right-left, bottom-top))
        glyphs.extend(box.crop((left, top, right, bottom)).tobytes())
(out / "type.bin").write_bytes(glyphs)

art = bytearray()
for size in [20, 28, 40]:
    for name in ("shellwiz", "terminal", "info", "calculator", "settings", "notepad",
                 "chip", "power", "search", "user-accounts", "calendar", "monitor"):
        png = resvg_py.svg_to_bytes(svg_string=source(f"icons/svg/{name}.svg").decode(), width=size, height=size)
        im = Image.open(io.BytesIO(png)).convert("RGBA")
        assert im.size == (size, size)
        art.extend(im.tobytes())
(out / "icons.bin").write_bytes(art)
for name in ["fonts/Inter-LICENSE.txt", "LICENSE", "NOTICE"]:
    (out / Path(name).name).write_bytes(source(name))
