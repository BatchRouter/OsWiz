"""Verify actual ShellWiz pixels and interactive Settings in a diskless WHP guest."""
import argparse
from pathlib import Path
import struct
import sys
import time

from guest_windows import click, connect, snapshot

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from kernel_preview import preview


def wait_frame(sock, path, check):
    for _ in range(24):
        frame = snapshot(sock, path)
        if check(frame):
            print(path.name, "passed", flush=True)
            return
    raise RuntimeError(f"Unexpected frame for {path.name}")


def rgb(frame, x, y):
    offset = 4 * (y * 1440 + x)
    return tuple(reversed(frame[offset:offset+3]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="fresh private capture directory")
    folder = parser.parse_args().out
    folder.mkdir(mode=0o700)
    with preview() as (sock, vm, totals):
        sock.settimeout(8)
        connect(sock)
        sock.sendall(struct.pack("!BBHi", 2, 0, 1, 0))
        # Verify the original four-pane Start icon and the preview's blue wallpaper.
        wait_frame(sock, folder / "shell.bgra", lambda p: (
            rgb(p, 613, 815)[2] > 200 and rgb(p, 613, 815)[0] < 160
            and rgb(p, 627, 828)[1] > 190 and rgb(p, 627, 828)[0] < 140
            and rgb(p, 1050, 460)[2] > rgb(p, 1050, 460)[0] + 45))
        click(sock, 1369, 70)
        # Settings draws its own top-level window. Check both the highlighted
        # Home navigation item and the colored taskbar and network tiles.
        wait_frame(sock, folder / "settings.bgra", lambda p: (
            rgb(p, 360, 208)[2] > 100 and rgb(p, 360, 208)[2] < 145
            and rgb(p, 482, 205)[2] > 200 and rgb(p, 498, 221)[1] > 155
            and rgb(p, 490, 310)[1] > 115))
        # Close only Settings and return to the same desktop.
        click(sock, 1193, 102)
        wait_frame(sock, folder / "returned.bgra", lambda p: (
            rgb(p, 482, 205)[2] < 155 and rgb(p, 498, 221)[1] < 120))
        # Close the preview through the visible window manager button.
        time.sleep(1)
        click(sock, 1391, 34)
        if vm.wait(timeout=15) != 33 or totals[0] < 3*1360*802*4 or not totals[1]:
            raise RuntimeError(f"Unexpected VM result {vm.returncode}, X11 totals {totals}")
        print("ShellWiz preview, Settings, return and WHP exit verified", totals)


if __name__ == "__main__":
    main()
