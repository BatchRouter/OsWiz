"""Verify the owned-panel lifecycle independently on an isolated Linux display."""
from contextlib import redirect_stdout
import ctypes as c
import io
from pathlib import Path
import select
import socket
import subprocess
import sys
import tempfile
import time

from check import Attributes, I, P, U, clients, function, pixel, viewer, virtual_display

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "macos/windows"))
from check_appkit import HEADER, Receiver, installed_apps, records


class Fragmented(socket.socket):
    """Split every header and withhold the last byte of each record."""
    def sendall(self, data):
        super().sendall(data[:13])
        time.sleep(.005)
        super().sendall(data[13:-1])
        time.sleep(.005)
        super().sendall(data[-1:])


def inspect_windows(d, expected, identities):
    root = function("XDefaultRootWindow", U, P)(d)
    children, count = c.POINTER(U)(), c.c_uint()
    if not function("XQueryTree", I, P, U, P, P, P, P)(
            d, root, c.byref(U()), c.byref(U()), c.byref(children), c.byref(count)):
        raise RuntimeError("Cannot enumerate the test display")
    function("XFree", I, P)(children)
    # Count before fetching any titles. A pending close can retire a window
    # until that count falls. The relay waits for our receipt between events.
    if count.value != len(expected):
        return False
    names = clients(d, root)
    if len(names) != len(expected):
        return False
    for wid, color in expected.items():
        window = names.get(f"Mac - PID 71 - Window {wid}")
        if window is None:
            return False
        if identities.setdefault(wid, window) != window:
            raise ValueError("A surviving window was replaced")
        attr = Attributes()
        if not function("XGetWindowAttributes", I, P, U, P)(d, window, c.byref(attr)):
            raise ValueError("Missing window attributes")
        if (attr.map_state, attr.x, attr.y, attr.width, attr.height) != (2, (wid-11)*184, 0, 160, 96):
            return False
        cls = (P * 2)()
        if not function("XGetClassHint", I, P, U, P)(d, window, cls):
            return False
        try:
            if (c.string_at(cls[0]), c.string_at(cls[1])) != (f"oswiz-mac-{wid}".encode(), b"OsWizMacWindow"):
                raise ValueError("Unexpected Mac window class")
        finally:
            for name in cls:
                function("XFree", I, P)(name)
        for x, y in ((8, 8), (19, 16), (20, 16), (80, 48), (139, 79), (140, 79), (152, 88)):
            value = color if 20 <= x < 140 and 16 <= y < 80 else 0
            if pixel(d, window, x, y) != value:
                return False
    return True


def exercise(binary, d, path, data):
    events = [(11, 1, 0xff0000), (12, 1, 0x00ff00), (11, 2, 0x0000ff), (11, 4, None), (12, 4, None)]
    frames = list(records(io.BytesIO(data)))
    if len(frames) != len(events):
        raise ValueError("Expected five panel events")
    identities, expected = {}, {}
    with viewer(binary, path) as (proc, peer):
        desktop = Receiver(proc, None)
        with Fragmented(fileno=peer.detach()) as channel, redirect_stdout(io.StringIO()), installed_apps.mac_view(
                desktop, None, io.BytesIO(data), app_channel=channel):
            for (record, receipt), (wid, op, color) in zip(frames, events):
                fields = HEADER.unpack_from(record)
                if (fields[1], fields[2], fields[-1]) != (71, wid, op):
                    raise ValueError("Unexpected panel event")
                if not select.select([proc.stdout], [], [], 5)[0] or proc.stdout.readline(161) != (receipt + "\n").encode():
                    raise RuntimeError("Missing or incorrect viewer receipt")
                if color is None:
                    del expected[wid]
                else:
                    expected[wid] = color
                deadline = time.monotonic() + 2
                while not inspect_windows(d, expected, identities):
                    if time.monotonic() >= deadline:
                        raise RuntimeError("Panel display did not converge")
                    time.sleep(.01)
                if proc.poll() is not None:
                    raise RuntimeError("Viewer exited before acknowledgement")
                desktop.receipts.put(receipt)
            if proc.wait(timeout=5) or proc.stdout.read(1) or len(set(identities.values())) != 2:
                raise RuntimeError("Unexpected viewer completion")


def main(binary, emitter, server):
    data = subprocess.run([emitter, "--synthetic-panels"], stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, check=True, timeout=10).stdout
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        with virtual_display(server, folder) as d:
            exercise(binary, d, folder / "test.sock", data)


if __name__ == "__main__":
    try:
        main(*map(Path, sys.argv[1:]))
    except Exception:
        sys.exit("OSWIZ_X11_PANELS=failed")
    print("OSWIZ_X11_PANELS=verified windows=2 events=5")
