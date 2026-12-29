"""Verify the in-memory Mac sample stream without saving or printing pixels."""
from pathlib import Path
import queue
import socket
import subprocess
import sys

media = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(media / "windows"), str(media)]
import installed_apps
from integration.macwindows.bridge import BUTTON, HEADER, records


class Receiver:
    """Stand in for the Linux renderer's receipt log on the Mac test machine."""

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


def verify(stream, panel):
    expected = [(11, 1, 340, 170), (12, 1, 340, 170), (11, 2, 340, 170),
                (11, 4, 0, 0), (12, 1, 380, 190), (12, 4, 0, 0)]
    initial = None
    seen = 0
    for data, marker in records(stream):
        _, pid, wid, seq, _, _, width, height, x, y, dw, dh, op = HEADER.unpack_from(data)
        if pid != 71 or seq > len(expected) or expected[seq-1] != (wid, op, width, height):
            raise ValueError("Unexpected native Mac window update")
        pixels = data[HEADER.size:]
        if op == 1 and len(set(pixels[::4])) < 3:
            raise ValueError("Empty AppKit window")
        if seq == 1:
            initial = pixels
        elif seq == 2:
            # The first window remains at revision 1. Its visible counter
            # must receive exactly one click even with the other window open.
            click = BUTTON.pack(b"WZB1", pid, 11, 1, 170, 125)
            panel.sendall(click)
        elif seq == 3:
            before = b"".join(initial[(row * width + x)*4:(row * width + x + dw)*4]
                              for row in range(y, y + dh))
            if pixels == before:
                raise ValueError("Button activation did not change the view")
        seen = seq
        stream.receipts.put(marker)
    if seen != len(expected):
        raise ValueError("Incomplete AppKit test stream")
    print("Verified two AppKit views, a relayed button click, a redraw, a resize and two closes.")


def run(executable):
    with subprocess.Popen([executable], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as app:
        try:
            relay, panel = socket.socketpair()
            with relay, panel, panel.makefile("rb") as source:
                panel.settimeout(20)
                desktop = Receiver(app, source)
                with installed_apps.mac_view(desktop, None, app.stdout, buttons=app.stdin, app_channel=relay):
                    verify(desktop, panel)
            if app.wait(timeout=5):
                raise RuntimeError("Offscreen counter failed")
        finally:
            if app.poll() is None:
                app.kill()


if __name__ == "__main__":
    run(sys.argv[1])
