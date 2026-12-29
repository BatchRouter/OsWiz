"""Round-trip one fixed, revision-bound click through the owned-panel test's private pipes."""
from contextlib import redirect_stdout
import io
import socket
import subprocess
import sys
import threading

from check_appkit import BUTTON, HEADER, Receiver, Renderer, installed_apps, records


def verify(desktop, panel, viewer):
    expected = [(11, 1, 2), (12, 1, 1), (11, 2, 0), (11, 4, None), (12, 4, None)]
    images = {}
    seen = 0
    for data, marker in records(desktop):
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
        if seq == 2:
            # Only the first window at its displayed revision may change.
            click = viewer.click(11, 80, 48)
            if not click or BUTTON.unpack(click) != (b"WZB1", 71, 11, 1, 80, 48):
                raise ValueError("Unexpected owned-panel click")
            panel.sendall(click)
        desktop.receipts.put(receipt)
        seen = seq
    if seen != len(expected):
        raise ValueError("Incomplete live capture")


def exercise(app, viewer):
    relay, panel = socket.socketpair()
    with relay, panel, panel.makefile("rb") as source:
        panel.settimeout(15)
        desktop = Receiver(app, source)
        # Suppress the relay's interactive operator instructions in this unattended check.
        with redirect_stdout(io.StringIO()), installed_apps.mac_view(
                desktop, None, app.stdout, buttons=app.stdin, app_channel=relay):
            verify(desktop, panel, viewer)


def run(executable, library):
    viewer = Renderer(library)
    with subprocess.Popen([executable, "--owned-panels"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as app:
        deadline = threading.Timer(25, app.kill)
        deadline.start()
        try:
            if not app.stdout.peek(1):
                if app.wait(timeout=5) == 77:
                    print("OSWIZ_LIVE_CAPTURE=unverified")
                    return
                raise RuntimeError("No owned-panel frames")
            exercise(app, viewer)
            if app.wait(timeout=5):
                raise RuntimeError("Owned-panel capture failed")
        finally:
            deadline.cancel()
            if app.poll() is None:
                app.kill()
            viewer.lib.fixture_reset()
    print("OSWIZ_OWNED_CLICK=verified")
    print("OSWIZ_LIVE_CAPTURE=verified")


if __name__ == "__main__":
    run(*sys.argv[1:])
