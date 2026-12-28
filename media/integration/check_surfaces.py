"""Exercise a compiled surfaces.c on a fresh cookie-protected virtual X display."""
import argparse
from contextlib import contextmanager
import ctypes as c
import os
from pathlib import Path
import select
import socket
import stat
import struct
import subprocess
import tempfile

HEADER = struct.Struct("<4sHHHH")
EVENT = struct.Struct("<HHHH")
X = c.CDLL("libX11.so.6")
P, U, I = c.c_void_p, c.c_ulong, c.c_int


def function(name, result, *args):
    f = getattr(X, name)
    f.restype, f.argtypes = result, args
    return f


class Common(c.Structure):
    _fields_ = [("type", I), ("serial", U), ("send", I), ("display", P), ("window", U)]


class Input(Common):
    _fields_ = [("root", U), ("subwindow", U), ("time", U), ("x", I), ("y", I),
                ("rx", I), ("ry", I), ("state", I), ("code", I), ("same", I)]


class Close(Common):
    _fields_ = [("atom", U), ("format", I), ("data", c.c_long * 5)]


@contextmanager
def virtual_display(server, folder):
    if server.name not in ("Xvfb", "Xtigervnc"):
        raise ValueError("Expected Xvfb or Xtigervnc")
    auth = folder / "cookie"
    # Xauthority FamilyWild for this one private cookie, generated before
    # -displayfd allocates an unused display number.
    auth.write_bytes(b"\xff\xff" + b"".join(struct.pack(">H", len(v)) + v for v in
                     (b"", b"", b"MIT-MAGIC-COOKIE-1", os.urandom(16))))
    os.environ.pop("DISPLAY", None)
    os.environ["XAUTHORITY"] = str(auth)
    r, w = os.pipe()
    cmd = [server, "-displayfd", str(w), "-auth", auth, "-nolisten", "tcp", "-noreset"]
    if server.name == "Xvfb":
        cmd += ["-screen", "0", "1152x720x24"]
    else:
        cmd += ["-geometry", "1152x720", "-depth", "24", "-rfbport", "-1",
                "-localhost", "-noclipboard", "-fp", "built-ins"]
    with subprocess.Popen(cmd, pass_fds=(w,)) as proc:
        os.close(w)
        try:
            if not select.select([r], [], [], 10)[0]:
                raise TimeoutError("Virtual display did not start")
            number = os.read(r, 32).strip()
            if not number.isdigit() or proc.poll() is not None:
                raise RuntimeError("Virtual display failed")
            os.environ["DISPLAY"] = ":" + number.decode()
            d = function("XOpenDisplay", P, c.c_char_p)(None)
            assert d
            try:
                yield d
            finally:
                function("XCloseDisplay", I, P)(d)
        finally:
            os.close(r)
            proc.terminate()


@contextmanager
def viewer(binary, path):
    with socket.socket(socket.AF_UNIX) as server:
        server.settimeout(5)
        server.bind(str(path))
        server.listen(1)
        with subprocess.Popen([binary, path], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              bufsize=0, env=dict(os.environ, XDG_RUNTIME_DIR=str(path.parent))) as child:
            try:
                peer, _ = server.accept()
                with peer:
                    peer.settimeout(5)
                    yield child, peer
            finally:
                if child.poll() is None:
                    child.kill()
                path.unlink()


def checksum(data):
    n = 2166136261
    for byte in data:
        n = ((n ^ byte) * 16777619) & 0xffffffff
    return f"{n:08x}"


def report(proc, line):
    assert select.select([proc.stdout], [], [], 5)[0], line
    actual = proc.stdout.readline().decode().strip()
    assert actual == line, (actual, line)


def clients(d, root):
    children = c.POINTER(U)()
    count = c.c_uint()
    query = function("XQueryTree", I, P, U, P, P, P, P)
    assert query(d, root, c.byref(U()), c.byref(U()), c.byref(children), c.byref(count))
    result = {}
    release = function("XFree", I, P)
    for child in children[:count.value]:
        name = c.c_char_p()
        if function("XFetchName", I, P, U, P)(d, child, c.byref(name)):
            result[name.value.decode()] = child
            release(name)
    release(children)
    return result


def event(d, root, window, peer, ident, op):
    if op == 3:
        atom = function("XInternAtom", U, P, c.c_char_p, I)
        e = Close()
        e.type, e.atom, e.format = 33, atom(d, b"WM_PROTOCOLS", 0), 32
        e.data[0] = atom(d, b"WM_DELETE_WINDOW", 0)
        a = b = mask = 0
    else:
        e = Input()
        e.root, e.same = root, 1
        if op == 2:
            e.type, e.code, e.x, e.y = 4, 1, 4, 3
            a, b, mask = e.x, e.y, 4
        else:
            e.type, e.code = 2, function("XKeysymToKeycode", I, P, U)(d, ord("a"))
            a, b, mask = ord("a"), 0, 1
    e.window, e.display = window, d
    buf = c.create_string_buffer(24 * c.sizeof(U))
    c.memmove(buf, c.byref(e), c.sizeof(e))
    assert function("XSendEvent", I, P, U, I, U, P)(d, window, 0, mask, buf)
    function("XSync", I, P, I)(d, 0)
    assert peer.recv(8, socket.MSG_WAITALL) == EVENT.pack(ident, op, a, b)


def pixel(d, window, x, y):
    image = function("XGetImage", P, P, U, I, I, c.c_uint, c.c_uint, U, I)(
        d, window, x, y, 1, 1, 0xffffff, 2)  # ZPixmap
    assert image
    try:
        return function("XGetPixel", U, P, I, I)(image, 0, 0) & 0xffffff
    finally:
        function("XDestroyImage", I, P)(image)


def check_launch(binary, path, d):
    root = function("XDefaultRootWindow", U, P)(d)
    address = path.parent / "oswiz-launch.sock"
    greeting = HEADER.pack(b"WZL1", 0, 3, 0, 0)
    failed = HEADER.pack(b"WZA1", 1, 0, 0, 0x404)
    for bad in (HEADER.pack(b"WZL1", 0, 1, 0, 0), HEADER.pack(b"WZL1", 1, 3, 0, 0),
                greeting + greeting, greeting + failed):
        with viewer(binary, path) as (proc, link):
            link.sendall(bad)
            assert proc.wait(5) == 1
            assert not address.exists()
    # Fail closed on a shared directory or occupied launcher path.
    path.parent.chmod(0o750)
    try:
        with viewer(binary, path) as (proc, link):
            link.sendall(greeting)
            assert proc.wait(5) == 1
            assert not address.exists()
    finally:
        path.parent.chmod(0o700)
    address.write_bytes(b"occupied")
    with viewer(binary, path) as (proc, link):
        link.sendall(greeting)
        assert proc.wait(5) == 1
        assert address.read_bytes() == b"occupied"
    address.unlink()

    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:
        sender.settimeout(5)

        def launch(i, alias):
            sender.sendto(str(alias).encode(), str(address))
            assert link.recv(8, socket.MSG_WAITALL) == EVENT.pack(i, 4, alias, 0)

        def frame(i, image):
            x, y = (80 if i % 2 else 620), (80 if i <= 2 else 376)
            report(proc, f"KWL_SURFACE_FRAME id={i} x={x} y={y} width=8 height=8 checksum={checksum(image)}")

        def opened(i, title):
            image = bytes([i]) * 256
            packet = HEADER.pack(b"WZA1", i, 8, 8, 0x104) + title.encode().ljust(48, b"\0") + image
            link.sendall(packet[:33])
            link.sendall(packet[33:])
            frame(i, image)
            window = clients(d, root)[title + " (Windows)"]
            assert pixel(d, window, 0, 0) == i * 0x010101
            return window

        def closed(i):
            link.sendall(HEADER.pack(b"WZA1", i, 0, 0, 0x304))
            report(proc, f"KWL_SURFACE_CLOSED id={i}")

        with viewer(binary, path) as (proc, link):
            link.sendall(greeting[:7])
            assert not address.exists()
            link.sendall(greeting[7:])
            report(proc, "KWL_LAUNCHER_READY")
            assert not clients(d, root)
            info = address.lstat()
            assert stat.S_ISSOCK(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
            for bad in (b"", b"0", b"3", b"1\0", b"2 /path", b"\x01"):
                sender.sendto(bad, str(address))
            assert not select.select([link], [], [], 0.1)[0]
            launch(1, 1)
            launch(2, 2)
            launch(3, 1)
            launch(4, 2)
            sender.sendto(b"1", str(address))
            assert not select.select([link], [], [], 0.1)[0]
            link.sendall(failed)
            report(proc, "KWL_LAUNCH_FAILED id=1")
            win = {i: opened(i, f"Test {i}") for i in (2, 3, 4)}
            event(d, root, win[2], link, 2, 1)
            launch(1, 2)
            event(d, root, win[3], link, 3, 2)
            event(d, root, win[4], link, 4, 3)
            link.sendall(HEADER.pack(b"WZA1", 2, 8, 8, 0x204) + bytes(8))
            frame(2, bytes([2]) * 256)
            win[1] = opened(1, "Character Map")
            link.sendall(HEADER.pack(b"WZA1", 3, 8, 8, 0x204) + EVENT.pack(0, 0, 1, 1) + bytes(4))
            frame(3, bytes(4) + bytes([3]) * 252)
            closed(4)
            for i in (1, 3, 2):
                event(d, root, win[i], link, i, 3)
                closed(i)
            assert not clients(d, root)
            launch(1, 1)
            new = opened(1, "Notepad")
            assert new != win[1]
            event(d, root, new, link, 1, 3)
            closed(1)
            link.shutdown(socket.SHUT_WR)
            assert proc.wait(5) == 1  # provider disconnected
            assert not address.exists()

        for bad in (HEADER.pack(b"WZA1", 2, 0, 0, 0x404), HEADER.pack(b"WZA1", 1, 1, 0, 0x404),
                    HEADER.pack(b"WZA1", 1, 8, 8, 0x101), HEADER.pack(b"WZA1", 1, 8, 8, 0x204),
                    HEADER.pack(b"WZA1", 1, 0, 0, 0x304), HEADER.pack(b"WZA1", 1, 961, 8, 0x104)):
            with viewer(binary, path) as (proc, link):
                link.sendall(greeting)
                report(proc, "KWL_LAUNCHER_READY")
                launch(1, 1)
                launch(2, 2)
                link.sendall(bad)
                assert proc.wait(5) == 1
                assert not address.exists()


def check(binary, path, d):
    root = function("XDefaultRootWindow", U, P)(d)
    with viewer(binary, path) as (proc, link):
        images = {1: bytearray(320 * 176 * 4), 2: bytearray(320 * 176 * 4)}
        def frame(i):
            report(proc, f"KWL_SURFACE_FRAME id={i} x={196 if i == 1 else 636} y=252 "
                         f"width=320 height=176 checksum={checksum(images[i])}")
        for i in images:
            packet = HEADER.pack(b"WZA1", i, 320, 176, 0x102) + f"Test {i}".encode().ljust(48, b"\0") + images[i]
            for a, b in ((0, 7), (7, 33), (33, 100), (100, None)):
                link.sendall(packet[a:b])
            frame(i)
        names = clients(d, root)
        windows = {i: names[f"Test {i} (Windows)"] for i in images}
        for i in (2, 1):
            event(d, root, windows[i], link, i, 1)
            event(d, root, windows[i], link, i, 2)
            # Mark the server-side window without changing the viewer's backing
            # image or generating Expose. Full-window blits erase this marker.
            marker = 0x13579b
            function("XSetWindowBackground", I, P, U, U)(d, windows[i], marker)
            clear = function("XClearArea", I, P, U, I, I, c.c_uint, c.c_uint, I)
            clear(d, windows[i], 317, 174, 3, 2, 0)
            assert pixel(d, windows[i], 317, 174) == marker
            patch = HEADER.pack(b"WZA1", i, 320, 176, 0x202)
            link.sendall(patch + EVENT.pack(318, 174, 2, 2) + bytes([i]) * 16)
            for y in (174, 175):
                start = (y * 320 + 318) * 4
                images[i][start:start+8] = bytes([i]) * 8
            frame(i)
            assert pixel(d, windows[i], 317, 174) == marker
            assert pixel(d, windows[i], 318, 174) == i * 0x010101
            assert pixel(d, windows[i], 319, 175) == i * 0x010101
            clear(d, windows[i], 319, 175, 1, 1, 0)
            assert pixel(d, windows[i], 319, 175) == marker
            link.sendall(patch + bytes(8))
            frame(i)
            assert pixel(d, windows[i], 319, 175) == marker
            event(d, root, windows[i], link, i, 3)
            link.sendall(HEADER.pack(b"WZA1", i, 0, 0, 0x302))
            report(proc, f"KWL_SURFACE_CLOSED id={i}")
        assert proc.wait(5) == 0
    for magic, titles in ((b"WZF1", ["Windows - Edit", "Windows - List"]),
                          (b"WZN1", ["Notepad (Windows VM) - Temporary"])):
        with viewer(binary, path) as (proc, link):
            for i, title in enumerate(titles, 1):
                images[i] = bytearray(320 * 176 * 4)
                link.sendall(HEADER.pack(magic, i, 320, 176, 0) + images[i])
                frame(i)
            names = clients(d, root)
            for i, title in enumerate(titles, 1):
                event(d, root, names[title], link, i, i)
                images[i][0] = 77
                link.sendall(HEADER.pack(magic, i, 320, 176, 0) + images[i])
                frame(i)
                event(d, root, names[title], link, i, 3)
                link.sendall(HEADER.pack(magic, i, 0, 0, 0))
                report(proc, f"KWL_SURFACE_CLOSED id={i}")
            assert proc.wait(5) == 0

    with viewer(binary, path) as (proc, link):
        for i, (w, h, x, y) in enumerate(((1, 1, 80, 80), (441, 73, 620, 80),
                                         (95, 231, 80, 376), (960, 640, 176, 16)), 1):
            image = bytes(w*h*4)
            link.sendall(HEADER.pack(b"WZA1", i, w, h, 0x104) + f"Test {i}".encode().ljust(48, b"\0") + image)
            report(proc, f"KWL_SURFACE_FRAME id={i} x={x} y={y} width={w} height={h} checksum={checksum(image)}")
        names = clients(d, root)
        for i in (3, 1, 4, 2):
            event(d, root, names[f"Test {i} (Windows)"], link, i, 3)
            link.sendall(HEADER.pack(b"WZA1", i, 0, 0, 0x304))
            report(proc, f"KWL_SURFACE_CLOSED id={i}")
        assert proc.wait(5) == 0

    key = HEADER.pack(b"WZA1", 1, 8, 8, 0x101)
    full = key + b"App".ljust(48, b"\0") + bytes(256)
    for bad in (HEADER.pack(b"WZA1", 1, 961, 8, 0x101), HEADER.pack(b"WZA1", 2, 8, 8, 0x102),
                key + bytes(48), key + b"a\0b".ljust(48, b"\0"), full + key,
                full + HEADER.pack(b"WZA1", 1, 8, 8, 0x201),
                full + HEADER.pack(b"WZN1", 1, 320, 176, 0)):
        with viewer(binary, path) as (proc, link):
            link.sendall(bad)
            assert proc.wait(5) == 1
            assert b"KWL_SURFACE_ERROR" in proc.stderr.read()
    for rect in ((0, 0, 9, 8), (0, 1, 1, 8), (0, 0, 0, 1), (1, 0, 0, 0)):
        with viewer(binary, path) as (proc, link):
            link.sendall(full)
            report(proc, f"KWL_SURFACE_FRAME id=1 x=196 y=252 width=8 height=8 checksum={checksum(bytes(256))}")
            event(d, root, clients(d, root)["App (Windows)"], link, 1, 1)
            link.sendall(HEADER.pack(b"WZA1", 1, 8, 8, 0x201) + EVENT.pack(*rect))
            assert proc.wait(5) == 1
            assert b"KWL_SURFACE_ERROR" in proc.stderr.read()
    check_launch(binary, path, d)
    print("Verified WZF1, WZN1, WZA1 and WZL1 through four windows, patches, input, close order and invalid streams.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("viewer", type=Path)
    parser.add_argument("server", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, virtual_display(args.server, Path(tmp)) as display:
        check(args.viewer, Path(tmp) / "wire", display)
