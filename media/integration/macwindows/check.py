"""Run with test.sh in a private Xvfb. No macOS or application data required."""
import pathlib
import socket
import struct
import subprocess
import sys
import tempfile
import time

from Xlib import X, display, protocol
from Xlib.ext import xtest


def record(seq, wid, op, box, damage=(0, 0, 0, 0), pixel=b"", pid=123):
    head = struct.pack("<4sIIIiiHHHHHHI", b"WZM1", pid, wid, seq, *box, *damage, op)
    return head + pixel * (damage[2] * damage[3])


def key(seq, wid, box, pixel):
    return record(seq, wid, 1, box, (0, 0, *box[2:]), pixel)


def eventually(check):
    end = time.monotonic() + 3
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.01)
    raise AssertionError(f"condition at line {check.__code__.co_firstlineno} timed out")


def rgb(win, x=0, y=0):
    return win.get_image(x, y, 1, 1, X.ZPixmap, 0xffffff).data[:3]


def geometry(win):
    g = win.get_geometry()
    return g.x, g.y, g.width, g.height


def live(binary, buttons=False):
    d = display.Display()
    root = d.screen().root

    def windows():
        return root.query_tree().children

    with tempfile.TemporaryDirectory() as tmp, socket.socket(socket.AF_UNIX) as server:
        path = str(pathlib.Path(tmp) / "mac.sock")
        server.bind(path)
        server.listen(1)
        server.settimeout(4)
        proc = subprocess.Popen([binary, path])
        try:
            peer, _ = server.accept()
            with peer:
                peer.settimeout(3)
                peer.sendall((b"WZB1" if buttons else b"WZM1") + first[4:13])
                peer.sendall(first[13:] + key(2, 20, b, blue))
                eventually(lambda: len(windows()) == 2 and
                           all(w.get_attributes().map_state == X.IsViewable for w in windows()))
                by_name = {w.get_wm_class()[0]: w for w in windows()}
                left, right = by_name["oswiz-mac-10"], by_name["oswiz-mac-20"]
                assert left.get_wm_name() == "Mac - PID 123 - Window 10" + (" - Buttons enabled" if buttons else "")
                assert left.get_wm_class()[1] == "OsWizMacWindow"
                assert geometry(left) == a and geometry(right) == b
                eventually(lambda: rgb(left) == red[:3] and rgb(right) == blue[:3])
                patch = record(3, 10, 2, (70, 50, 80, 60), (5, 6, 3, 2), green)
                peer.sendall(patch[:-1])
                left.clear_area(0, 0, 80, 60, exposures=True)
                d.sync()
                eventually(lambda: rgb(left, 5, 6) == red[:3])
                peer.sendall(patch[-1:])
                eventually(lambda: rgb(left, 7, 7) == green[:3])
                assert geometry(left) == (70, 50, 80, 60)
                assert rgb(left, 8, 7) == red[:3] and rgb(right, 7, 7) == blue[:3]
                peer.sendall(record(4, 20, 3, (400, -20, *b[2:])))
                eventually(lambda: geometry(right) == (400, 0, *b[2:]))
                peer.sendall(key(5, 20, (412, 60, 120, 90), green))
                eventually(lambda: geometry(right) == (412, 60, 120, 90))
                eventually(lambda: rgb(right, 119, 89) == green[:3])
                assert rgb(left, 5, 6) == green[:3] and rgb(left) == red[:3]
                if buttons:
                    # The test wrapper supplies its own isolated Xvfb.
                    for x, y, wid, revision in [(70, 50, 10, 3), (412, 60, 20, 5)]:
                        xtest.fake_input(d, X.MotionNotify, x=x + 9, y=y + 33)
                        xtest.fake_input(d, X.ButtonPress, 3)
                        xtest.fake_input(d, X.ButtonRelease, 3)
                        xtest.fake_input(d, X.ButtonPress, 1)
                        xtest.fake_input(d, X.ButtonRelease, 1)
                        d.sync()
                        data = peer.recv(20, socket.MSG_WAITALL)
                        assert struct.unpack("<4sIIIHH", data) == (b"WZB1", 123, wid, revision, 9, 33)
                peer.sendall(record(6, 10, 4, zero))
                eventually(lambda: windows() == [right])
                right.send_event(protocol.event.ClientMessage(
                    window=right, client_type=d.intern_atom("WM_PROTOCOLS"),
                    data=(32, [d.intern_atom("WM_DELETE_WINDOW"), 0, 0, 0, 0])))
                d.flush()
                eventually(lambda: right.get_attributes().map_state == X.IsUnmapped)
                peer.sendall(record(7, 20, 4, zero))
                eventually(lambda: not windows())
                peer.shutdown(socket.SHUT_WR)
                assert peer.recv(1) == b""  # No input sent back to macOS.
            assert proc.wait(3) == 0
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            d.close()


def replay(binary, stream, expected):
    p = subprocess.run([binary, "-"], input=stream, capture_output=True, timeout=5)
    assert p.returncode == expected, (p.returncode, p.stdout, p.stderr)


if __name__ == "__main__":
    if sys.argv[1] != "--private-xvfb":
        raise SystemExit("Run through test.sh on a private Xvfb")
    binary = sys.argv[2]
    zero = (0, 0, 0, 0)
    a, b = (20, 30, 80, 60), (300, 30, 90, 70)
    red, green, blue = (bytes.fromhex(c) for c in ("0000ffff", "00ff00ff", "ff0000ff"))
    first = key(1, 10, a, red)
    live(binary)
    live(binary, buttons=True)
    replay(binary, first, 0)
    bad = [
        b"", first[:12], first[:-1], b"bad!" + first[4:], key(1, 0, a, red),
        record(1, 10, 1, (0, 0, 2049, 20), (0, 0, 2049, 20)),
        record(1, 10, 1, a, (1, 0, 79, 60), red),
        record(1, 10, 3, a), first + record(2, 10, 3, b),
        first + record(2, 10, 2, a, (79, 59, 2, 2), green),
        first + record(2, 10, 2, a), first + record(2, 10, 3, a, pid=124),
        first + record(3, 10, 3, a), first + record(2, 10, 4, a),
        first + record(2, 10, 4, zero) + key(3, 10, a, red),
        b"".join(key(i, i, a, red) for i in range(1, 6)),
    ]
    for data in bad:
        replay(binary, data, 1)
    if len(sys.argv) > 3:
        replay(binary, pathlib.Path(sys.argv[3]).read_bytes(), 0)
        print("Provider fixture replay passed")
    print(f"Two-window X11 checks passed, {len(bad)} invalid streams rejected")
