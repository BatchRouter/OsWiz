"""Replay only the owned-panel test's private pipe through the view-only relay."""
from contextlib import redirect_stdout
import io
import socket
import subprocess
import sys

from check_appkit import HEADER, Receiver, Renderer, installed_apps, records


def verify(source, desktop, viewer):
    expected = [(11, 1, 2), (12, 1, 1), (11, 2, 0), (11, 4, None), (12, 4, None)]
    images = {}
    seen = 0
    for data, marker in records(source):
        _, pid, wid, seq, _, _, width, height, x, y, dw, dh, op = HEADER.unpack_from(data)
        if pid != 71 or seq > len(expected) or expected[seq-1][:2] != (wid, op):
            raise ValueError("Unexpected owned-panel sequence")
        receipt = viewer.frame(data)
        if receipt != marker:
            raise ValueError("Renderer receipt mismatch")
        if op == 4:
            images[wid] = (0, 0, b"")
        else:
            if (width, height) != (160, 96):
                raise ValueError("Incorrect captured size")
            pixels = data[HEADER.size:]
            if op == 2:
                updated = bytearray(images[wid][2])
                for row in range(dh):
                    offset = ((y + row) * width + x) * 4
                    updated[offset:offset + dw * 4] = pixels[row * dw * 4:(row + 1) * dw * 4]
                pixels = bytes(updated)
            # Compare dominant BGRA channels away from edges to tolerate color management.
            channel = expected[seq-1][2]
            for px, py in ((40, 30), (80, 48), (120, 66), (8, 8), (152, 88)):
                start = (py * width + px) * 4
                rgb = pixels[start:start+3]
                if px in (8, 152):
                    if max(rgb) > 40:
                        raise ValueError("Expected the dark panel border")
                elif rgb[channel] < 100 or any(rgb[channel] - rgb[i] < 60 for i in range(3) if i != channel):
                    raise ValueError("Incorrect live swatch color")
            images[wid] = (width, height, pixels)
        for window, image in images.items():
            viewer.check(window, *image)
        desktop.receipts.put(receipt)
        seen = seq
    if seen != len(expected):
        raise ValueError("Incomplete live capture")


def replay(data, viewer):
    relay, panel = socket.socketpair()
    with relay, panel, panel.makefile("rb") as source:
        panel.settimeout(15)
        desktop = Receiver(None, source)
        # Suppress the relay's interactive operator instructions in this unattended check.
        with redirect_stdout(io.StringIO()), installed_apps.mac_view(
                desktop, None, io.BytesIO(data), app_channel=relay):
            verify(source, desktop, viewer)


def run(executable, library):
    result = subprocess.run([executable, "--owned-panels"], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=25)
    if result.returncode == 77 and not result.stdout:
        print("OSWIZ_LIVE_CAPTURE=unverified")
        return
    if result.returncode:
        raise RuntimeError("Owned-panel capture failed")
    viewer = Renderer(library)
    try:
        replay(result.stdout, viewer)
    finally:
        viewer.lib.fixture_reset()
    print("OSWIZ_LIVE_CAPTURE=verified")


if __name__ == "__main__":
    run(*sys.argv[1:])
