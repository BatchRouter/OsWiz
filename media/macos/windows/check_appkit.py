"""Verify the in-memory Mac sample stream without saving or printing pixels."""
import ctypes as c
from pathlib import Path
import queue
import socket
import subprocess
import sys

media = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(media / "windows"), str(media)]
import installed_apps
from integration.macwindows.bridge import BUTTON, HEADER, records


class Renderer:
    """Run the X11 viewer's C decoder and drawing operations on private buffers."""

    def __init__(self, path):
        self.lib = c.CDLL(str(Path(path).resolve(strict=True)))
        self.lib.fixture_reset.argtypes = []
        self.lib.fixture_reset.restype = None
        self.lib.fixture_frame.argtypes = [c.c_char_p, c.c_size_t, c.c_void_p, c.c_size_t]
        self.lib.fixture_matches.argtypes = [c.c_uint32, c.c_int, c.c_int, c.c_char_p, c.c_size_t]
        self.lib.fixture_press.argtypes = [c.c_uint32, c.c_int, c.c_int, c.c_void_p]
        self.lib.fixture_reset()

    def frame(self, data):
        marker = c.create_string_buffer(160)
        if self.lib.fixture_frame(data, len(data), marker, len(marker)):
            raise ValueError("Viewer rejected the Mac frame")
        return marker.value.decode("ascii")

    def check(self, wid, width, height, pixels):
        if not self.lib.fixture_matches(wid, width, height, pixels, len(pixels)):
            raise ValueError(f"Viewer image mismatch for window {wid}")

    def click(self, wid, x, y):
        packet = c.create_string_buffer(BUTTON.size)
        if self.lib.fixture_press(wid, x, y, packet):
            return None
        return packet.raw


class Receiver:
    """Pass the C viewer's verified receipts back to the application relay."""

    def __init__(self, process, stream):
        self.vm = process
        self.stream = stream
        self.receipts = queue.Queue()
        self.first = True

    def wait(self, predicate, seconds):
        if not predicate(self.receipts.get(timeout=min(8, seconds))):
            raise RuntimeError("The app relay expected a different frame")

    def read(self, length):
        data = self.stream.read(length)
        if self.first:
            if not data.startswith(b"WZB1"):
                raise ValueError("Missing selected-button negotiation")
            data = b"WZM1" + data[4:]
            self.first = False
        return data


def verify(stream, panel, viewer):
    expected = [(11, 1, 340, 170), (12, 1, 340, 170), (11, 2, 340, 170),
                (11, 4, 0, 0), (12, 1, 380, 190), (12, 4, 0, 0)]
    images = {}
    seen = 0
    for data, marker in records(stream):
        _, pid, wid, seq, _, _, width, height, x, y, dw, dh, op = HEADER.unpack_from(data)
        if pid != 71 or seq > len(expected) or expected[seq-1] != (wid, op, width, height):
            raise ValueError("Unexpected native Mac window update")
        receipt = viewer.frame(data)
        if receipt != marker:
            raise ValueError("C viewer and relay disagree on the frame")
        pixels = data[HEADER.size:]
        if op == 1 and len(set(pixels[::4])) < 3:
            raise ValueError("Empty AppKit window")
        if op == 2:
            initial = images[wid][2]
            updated = bytearray(initial)
            for row in range(dh):
                offset = ((y + row) * width + x) * 4
                updated[offset:offset + dw * 4] = pixels[row * dw * 4:(row + 1) * dw * 4]
            if updated == initial:
                raise ValueError("Button activation did not change the view")
            pixels = bytes(updated)
        images[wid] = width, height, pixels
        for window, image in images.items():
            viewer.check(window, *image)
        if seq == 2:
            if images[11] == images[12]:
                raise ValueError("Expected distinct AppKit views")
            # The first window remains at revision 1. Its visible counter
            # must receive exactly one click even with the other window open.
            click = viewer.click(11, 170, 125)
            if not click or BUTTON.unpack(click) != (b"WZB1", pid, 11, 1, 170, 125):
                raise ValueError("Wrong target or revision in viewer click")
            panel.sendall(click)
        if viewer.click(wid, width, 0) or viewer.click(wid, 0, height):
            raise ValueError("Viewer accepted a closed or out-of-bounds click")
        seen = seq
        stream.receipts.put(receipt)
    if seen != len(expected):
        raise ValueError("Incomplete AppKit test stream")
    print("Verified two AppKit views through the C viewer, a returned click, redraw, resize and closes.")


def run(executable, viewer):
    with subprocess.Popen([executable], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as app:
        try:
            relay, panel = socket.socketpair()
            with relay, panel, panel.makefile("rb") as source:
                panel.settimeout(20)
                desktop = Receiver(app, source)
                with installed_apps.mac_view(desktop, None, app.stdout, buttons=app.stdin, app_channel=relay):
                    verify(desktop, panel, viewer)
            if app.wait(timeout=5):
                raise RuntimeError("Offscreen counter failed")
        finally:
            if app.poll() is None:
                app.kill()


if __name__ == "__main__":
    renderer = Renderer(sys.argv[2])
    try:
        run(sys.argv[1], renderer)
    finally:
        renderer.lib.fixture_reset()
