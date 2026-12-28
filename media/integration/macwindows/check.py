"""Test synthetic Mac window records on a private Xvfb or Xtigervnc display."""
import argparse
import ctypes as c
import pathlib
import socket
import struct
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from check_surfaces import Close, I, P, U, clients, function, pixel, viewer, virtual_display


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


class Attributes(c.Structure):
    # XWindowAttributes from Xlib.h.
    _fields_ = [(name, I) for name in ("x", "y", "width", "height", "border", "depth")] + [
        ("visual", P), ("root", U), ("kind", I), ("bit_gravity", I), ("win_gravity", I),
        ("backing_store", I), ("planes", U), ("background", U), ("save_under", I),
        ("colormap", U), ("installed", I), ("map_state", I), ("all_events", c.c_long),
        ("your_events", c.c_long), ("do_not_propagate", c.c_long), ("override_redirect", I),
        ("screen", P)]


def efi(binary, d, path):
    root = function("XDefaultRootWindow", U, P)(d)
    with viewer(binary, path) as (proc, peer):
        frame = key(1, 1, a, red)
        peer.sendall(b"WZE1" + frame[4:])
        eventually(lambda: "Intel EFI · Read only" in clients(d, root))
        peer.sendall(record(2, 1, 2, a, (0, 0, 1, 1), green))
        # A local test console only carries pixels for the first display.
        peer.sendall(key(3, 2, b, blue)[:40])  # Rejected before reading the pixels.
        assert proc.wait(timeout=5) == 1
        assert peer.recv(1) == b""


def live(binary, d, path, decorated, buttons=False):
    root = function("XDefaultRootWindow", U, P)(d)
    sync = function("XSync", I, P, I)
    xtst = c.CDLL("libXtst.so.6")
    move = xtst.XTestFakeMotionEvent
    move.argtypes = [P, I, I, I, U]
    button = xtst.XTestFakeButtonEvent
    button.argtypes = [P, c.c_uint, I, U]

    def click(x, y, code=1):
        assert move(d, 0, x, y, 0)
        assert button(d, code, 1, 0) and button(d, code, 0, 0)
        sync(d, 0)

    def attributes(window):
        attr = Attributes()
        assert function("XGetWindowAttributes", I, P, U, P)(d, window, c.byref(attr))
        return attr

    def windows():
        # A close can destroy a child between XQueryTree and XFetchName.
        # Read the ID list in one server round trip while waiting for removal.
        children, count = c.POINTER(U)(), c.c_uint()
        assert function("XQueryTree", I, P, U, P, P, P, P)(
            d, root, c.byref(U()), c.byref(U()), c.byref(children), c.byref(count))
        try:
            return children[:count.value]
        finally:
            function("XFree", I, P)(children)

    def geometry(window):
        attr = attributes(window)
        return attr.x, attr.y, attr.width, attr.height

    def outer(x, y, w, h):
        return (x, y, max(w, 360), h + 52) if decorated else (x, y, w, h)

    def offset(w):
        return ((360 - w) // 2, 52) if decorated else (0, 0)

    def rgb(window, w, x=0, y=0):
        ox, oy = offset(w)
        return pixel(d, window, ox + x, oy + y).to_bytes(3, "little")

    def check_class(window, wid):
        names = (P * 2)()
        assert function("XGetClassHint", I, P, U, P)(d, window, names)
        try:
            assert c.string_at(names[0]) == f"oswiz-mac-{wid}".encode()
            assert c.string_at(names[1]) == b"OsWizMacWindow"
        finally:
            for name in names:
                function("XFree", I, P)(name)

    with viewer(binary, path) as (proc, peer):
        peer.sendall((b"WZB1" if buttons else b"WZM1") + first[4:13])
        peer.sendall(first[13:] + key(2, 20, b, blue))
        eventually(lambda: len(windows()) == 2 and all(attributes(w).map_state == 2 for w in windows()))
        names = clients(d, root)
        left, right = [names[f"Mac - PID 123 - Window {wid}" + (" - Buttons enabled" if buttons else "")]
                       for wid in (10, 20)]
        check_class(left, 10)
        check_class(right, 20)
        assert geometry(left) == outer(*a) and geometry(right) == outer(*b)
        eventually(lambda: rgb(left, 80) == red[:3] and rgb(right, 90) == blue[:3])
        if decorated:
            assert pixel(d, left, 5, 5) not in (0, 0xff0000)
            assert pixel(d, left, 139, 52) == pixel(d, left, 4, 4)  # frame margin
        patch = record(3, 10, 2, (70, 50, 80, 60), (5, 6, 3, 2), green)
        peer.sendall(patch[:-1])
        function("XClearArea", I, P, U, I, I, c.c_uint, c.c_uint, I)(d, left, *offset(80), 80, 60, 1)
        sync(d, 0)
        eventually(lambda: rgb(left, 80, 5, 6) == red[:3])
        peer.sendall(patch[-1:])
        eventually(lambda: rgb(left, 80, 7, 7) == green[:3])
        assert geometry(left) == outer(70, 50, 80, 60)
        assert rgb(left, 80, 8, 7) == red[:3] and rgb(right, 90, 7, 7) == blue[:3]
        peer.sendall(record(4, 20, 3, (400, -20, *b[2:])))
        eventually(lambda: geometry(right) == outer(400, 0, *b[2:]))
        peer.sendall(key(5, 20, (412, 60, 120, 90), green))
        eventually(lambda: geometry(right) == outer(412, 60, 120, 90))
        eventually(lambda: rgb(right, 120, 119, 89) == green[:3])
        assert rgb(left, 80, 5, 6) == green[:3] and rgb(left, 80) == red[:3]
        if buttons:
            for x, y, w, wid, revision in [(70, 50, 80, 10, 3), (412, 60, 120, 20, 5)]:
                ox, oy = offset(w)
                click(x + ox + 9, y + oy + 33, 3)
                click(x + ox + 9, y + oy + 33)
                data = peer.recv(20, socket.MSG_WAITALL)
                assert struct.unpack("<4sIIIHH", data) == (b"WZB1", 123, wid, revision, 9, 33)
        if decorated:
            # 2x client, centered with 60px margins. Only the client click may return.
            function("XResizeWindow", I, P, U, c.c_uint, c.c_uint)(d, right, 360, 232)
            sync(d, 0)
            eventually(lambda: pixel(d, right, 299, 231) == 0x00ff00)
            assert pixel(d, right, 300, 231) == pixel(d, right, 4, 4)
            click(412 + 80, 60 + 26)
            click(412 + 59, 60 + 90)
            click(412 + 299, 60 + 231)
            if buttons:
                data = peer.recv(20, socket.MSG_WAITALL)
                assert struct.unpack("<4sIIIHH", data) == (b"WZB1", 123, 20, 5, 119, 89)
            click(412 + 333, 60 + 26)
            eventually(lambda: attributes(right).map_state == 0)
            # Restore just the local viewer to exercise WM_DELETE as well.
            function("XMapWindow", I, P, U)(d, right)
            sync(d, 0)
            eventually(lambda: attributes(right).map_state == 2)
        peer.sendall(record(6, 10, 4, zero))
        eventually(lambda: windows() == [right])
        atom = function("XInternAtom", U, P, c.c_char_p, I)
        buf = c.create_string_buffer(24 * c.sizeof(U))
        event = Close.from_buffer(buf)
        event.type, event.window, event.display = 33, right, d
        event.atom, event.format = atom(d, b"WM_PROTOCOLS", 0), 32
        event.data[0] = atom(d, b"WM_DELETE_WINDOW", 0)
        assert function("XSendEvent", I, P, U, I, U, P)(d, right, 0, 0, buf)
        sync(d, 0)
        eventually(lambda: attributes(right).map_state == 0)
        peer.sendall(record(7, 20, 4, zero))
        eventually(lambda: not windows())
        peer.shutdown(socket.SHUT_WR)
        assert peer.recv(1) == b""  # No unexpected input sent back to macOS.
        assert proc.wait(3) == 0


def replay(binary, stream, expected):
    p = subprocess.run([binary, "-"], input=stream, capture_output=True, timeout=5)
    assert p.returncode == expected, (p.returncode, p.stdout, p.stderr)


def check(args, d, folder):
    binary = args.binary
    live(binary, d, folder / "mac.sock", args.wiz_header)
    live(binary, d, folder / "mac.sock", args.wiz_header, buttons=True)
    efi(binary, d, folder / "efi.sock")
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
    if args.fixture:
        replay(binary, args.fixture.read_bytes(), 0)
        print("Provider fixture replay passed")
    print(f"Two-window X11 checks passed, {len(bad)} invalid streams rejected")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--private-xvfb", action="store_true", help="Only for the isolated test.sh wrapper")
    mode.add_argument("--server", type=pathlib.Path, help="Start a private Xvfb or Xtigervnc")
    parser.add_argument("--wiz-header", action="store_true")
    parser.add_argument("binary", type=pathlib.Path)
    parser.add_argument("fixture", type=pathlib.Path, nargs="?")
    args = parser.parse_intermixed_args()
    zero = (0, 0, 0, 0)
    a, b = (20, 30, 80, 60), (480 if args.wiz_header else 300, 30, 90, 70)
    red, green, blue = (bytes.fromhex(c) for c in ("0000ffff", "00ff00ff", "ff0000ff"))
    first = key(1, 10, a, red)
    with tempfile.TemporaryDirectory() as tmp:
        folder = pathlib.Path(tmp)
        if args.server:
            with virtual_display(args.server, folder) as d:
                check(args, d, folder)
        else:
            d = function("XOpenDisplay", P, c.c_char_p)(None)
            assert d
            try:
                check(args, d, folder)
            finally:
                function("XCloseDisplay", I, P)(d)
