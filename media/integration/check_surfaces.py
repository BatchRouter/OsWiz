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
import time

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
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                # This display belongs to the test. Some Xvfb builds can
                # stay in the event loop after the last client disconnects.
                proc.kill()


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


def event(d, root, window, peer, ident, op, offset=(0, 0), *, ignored=False):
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
            e.x += offset[0]
            e.y += offset[1]
        else:
            e.type, e.code = 2, function("XKeysymToKeycode", I, P, U)(d, ord("a"))
            a, b, mask = ord("a"), 0, 1
    e.window, e.display = window, d
    buf = c.create_string_buffer(24 * c.sizeof(U))
    c.memmove(buf, c.byref(e), c.sizeof(e))
    assert function("XSendEvent", I, P, U, I, U, P)(d, window, 0, mask, buf)
    function("XSync", I, P, I)(d, 0)
    if ignored:
        assert not select.select([peer], [], [], 0.1)[0]
        return
    assert peer.recv(8, socket.MSG_WAITALL) == EVENT.pack(ident, op, a, b)


def pixel(d, window, x, y):
    image = function("XGetImage", P, P, U, I, I, c.c_uint, c.c_uint, U, I)(
        d, window, x, y, 1, 1, 0xffffff, 2)  # ZPixmap
    assert image
    try:
        return function("XGetPixel", U, P, I, I)(image, 0, 0) & 0xffffff
    finally:
        function("XDestroyImage", I, P)(image)


def check_launch(binary, path, d, decorated):
    ox, oy = (176, 52) if decorated else (0, 0)  # 8px centered in a 360px window
    root = function("XDefaultRootWindow", U, P)(d)
    address = path.parent / "oswiz-launch.sock"
    lab_address = path.parent / "oswiz-launch3.sock"
    greeting = HEADER.pack(b"WZL1", 0, 3, 0, 0)
    lab = HEADER.pack(b"WZL3", 0, 7, 1, 0)
    failed = HEADER.pack(b"WZA1", 1, 0, 0, 0x404)
    for bad in (HEADER.pack(b"WZL1", 0, 1, 0, 0), HEADER.pack(b"WZL1", 1, 3, 0, 0),
                HEADER.pack(b"WZL2", 0, 3, 0, 0), HEADER.pack(b"WZL2", 0, 3, 1, 1),
                HEADER.pack(b"WZL2", 0, 3, 2, 0), HEADER.pack(b"WZL1", 0, 3, 1, 0),
                HEADER.pack(b"WZL3", 0, 3, 1, 0), HEADER.pack(b"WZL3", 1, 7, 1, 0),
                HEADER.pack(b"WZL3", 0, 7, 0, 0), HEADER.pack(b"WZL3", 0, 7, 1, 1),
                HEADER.pack(b"WZL2", 0, 7, 1, 0), HEADER.pack(b"WZL4", 0, 7, 1, 0),
                greeting + greeting, greeting + failed, lab + lab, lab + greeting, greeting + lab):
        with viewer(binary, path) as (proc, link):
            link.sendall(bad)
            assert proc.wait(5) == 1
            assert not address.exists() and not lab_address.exists()
    # Fail closed on a shared directory or occupied launcher path.
    for hello, endpoint in ((greeting, address), (lab, lab_address)):
        path.parent.chmod(0o750)
        try:
            with viewer(binary, path) as (proc, link):
                link.sendall(hello)
                assert proc.wait(5) == 1
                assert not endpoint.exists()
        finally:
            path.parent.chmod(0o700)
        endpoint.write_bytes(b"occupied")
        with viewer(binary, path) as (proc, link):
            link.sendall(hello)
            assert proc.wait(5) == 1
            assert endpoint.read_bytes() == b"occupied"
        endpoint.unlink()

    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:
        sender.settimeout(5)

        def launch(i, alias):
            sender.sendto(str(alias).encode(), str(address))
            assert link.recv(8, socket.MSG_WAITALL) == EVENT.pack(i, 4, alias, 0)

        def frame(i, image):
            x, y = (80 if i % 2 else 620), (80 if i <= 2 else 376)
            report(proc, f"KWL_SURFACE_FRAME id={i} x={x+ox} y={y+oy} width=8 height=8 checksum={checksum(image)}")

        def opened(i, title):
            image = bytes([i]) * 256
            packet = HEADER.pack(b"WZA1", i, 8, 8, 0x104) + title.encode().ljust(48, b"\0") + image
            link.sendall(packet[:33])
            link.sendall(packet[33:])
            frame(i, image)
            window = clients(d, root)[title + " (Windows)"]
            assert pixel(d, window, ox, oy) == i * 0x010101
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
            event(d, root, win[3], link, 3, 2, (ox, oy))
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

        end = HEADER.pack(b"WZE1", 0, 0, 0, 0)
        with viewer(binary, path) as (proc, link):
            link.sendall(greeting)
            report(proc, "KWL_LAUNCHER_READY")
            link.sendall(end[:5])
            link.sendall(end[5:])
            report(proc, "KWL_LAUNCHER_ENDED")
            assert proc.wait(5) == 0 and not address.exists()
        for invalid in (end, greeting + end[:9], greeting + end[:-1] + b"\1"):
            with viewer(binary, path) as (proc, link):
                link.sendall(invalid)
                link.shutdown(socket.SHUT_WR)
                assert proc.wait(5) == 1
                assert b"KWL_SURFACE_ERROR" in proc.stderr.read()
        with viewer(binary, path) as (proc, link):
            link.sendall(greeting)
            report(proc, "KWL_LAUNCHER_READY")
            launch(1, 1)
            link.sendall(end)
            assert proc.wait(5) == 1  # missing reply
            assert b"KWL_SURFACE_ERROR" in proc.stderr.read()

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


def check_resize(binary, path, d, decorated, *, about=False):
    root = function("XDefaultRootWindow", U, P)(d)
    move_resize = function("XMoveResizeWindow", I, P, U, I, I, c.c_uint, c.c_uint)
    legacy = path.parent / "oswiz-launch.sock"
    lab = path.parent / "oswiz-launch3.sock"
    address = lab if about else legacy
    bar = 52 if decorated else 0
    small = 360 if decorated else 320
    margin = (small - 320) // 2
    paper = bytes([0x45]) * (320 * 176 * 4)
    dot = (320 * 9 + 12) * 4
    paper = paper[:dot] + bytes([0x92]) * 4 + paper[dot+4:]
    large = bytes([0x76]) * (1152 * 620 * 4)
    original, expanded = checksum(paper), checksum(large)

    def frame(x, y, w, h, digest=original):
        report(proc, f"KWL_SURFACE_FRAME id=1 x={x} y={y+bar} width={w} height={h} checksum={digest}")

    def open_app(choice):
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:
            sender.sendto(str(choice).encode(), str(address))
        assert link.recv(8, socket.MSG_WAITALL) == EVENT.pack(1, 4, choice, 0)
        # Deliberately use the same title for all choices. Capability follows
        # the launch request, even when a closed editor's slot is reused.
        link.sendall(HEADER.pack(b"WZA1", 1, 320, 176, 0x104) + b"Test".ljust(48, b"\0") + paper)
        frame(80 + margin, 80, 320, 176)
        return clients(d, root)["Test (Windows)"]

    def configure(w, h):
        move_resize(d, window, 0, 0, w, h + bar)
        function("XSync", I, P, I)(d, 0)

    def request(w, h):
        assert link.recv(8, socket.MSG_WAITALL) == EVENT.pack(1, 5, w, h)

    def close_app():
        event(d, root, window, link, 1, 3)
        link.sendall(HEADER.pack(b"WZA1", 1, 0, 0, 0x304))
        report(proc, "KWL_SURFACE_CLOSED id=1")

    greeting = HEADER.pack(b"WZL3", 0, 7, 1, 0) if about else HEADER.pack(b"WZL2", 0, 3, 1, 0)
    with viewer(binary, path) as (proc, link):
        link.sendall(greeting)
        report(proc, "KWL_LAUNCHER_READY")
        assert not (legacy if about else lab).exists()
        info = address.lstat()
        assert stat.S_ISSOCK(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:
            for bad in (b"", b"0", b"4", b"3\0", b"3 /path", b"\x03", b"33" if about else b"3"):
                sender.sendto(bad, str(address))
        assert not select.select([link], [], [], 0.1)[0]
        if about:
            window = open_app(3)
            event(d, root, window, link, 1, 1, ignored=True)
            event(d, root, window, link, 1, 2, (margin, bar), ignored=True)
            configure(640, 352)
            frame(0, 0, 640 if decorated else 320, 352 if decorated else 176)
            event(d, root, window, link, 1, 2, (0, bar), ignored=True)
            close_app()
        window = open_app(1)
        configure(1152, 620)
        frame(0, 0, 320, 176)
        request(1152, 620)
        link.sendall(HEADER.pack(b"WZA1", 1, 1152, 620, 0x504) + large[:91])
        event(d, root, window, link, 1, 2, (20, bar), ignored=True)
        assert pixel(d, window, 20, bar) == 0x454545
        assert pixel(d, window, 12, bar+9) == 0x929292
        link.sendall(large[91:])
        frame(0, 0, 1152, 620, expanded)
        report(proc, "KWL_SURFACE_RESIZED id=1 width=1152 height=620")
        assert pixel(d, window, 1151, bar+619) == 0x767676
        event(d, root, window, link, 1, 2, (0, bar))
        link.sendall(HEADER.pack(b"WZA1", 1, 1152, 620, 0x204) +
                     EVENT.pack(1151, 619, 1, 1) + large[-4:])
        frame(0, 0, 1152, 620, expanded)
        configure(small, 176)
        if decorated:
            frame(margin, 0, 320, 176, expanded)
        else:
            frame(0, 0, 1152, 620, expanded)
        request(320, 176)
        link.sendall(HEADER.pack(b"WZA1", 1, 320, 176, 0x504) + paper)
        frame(margin, 0, 320, 176)
        report(proc, "KWL_SURFACE_RESIZED id=1 width=320 height=176")
        assert clients(d, root)["Test (Windows)"] == window
        for w, h in ((640, 352), (720, 396), (800, 440)):
            configure(w, h)
            frame(0, 0, 320, 176)
            if w == 640:
                request(w, h)
        assert not select.select([link], [], [], 0.1)[0]
        refusal = HEADER.pack(b"WZA1", 1, 320, 176, 0x604)
        for i in range(2):
            link.sendall(refusal)
            report(proc, "KWL_SURFACE_RESIZE_REFUSED id=1 width=320 height=176")
            if i == 0:
                request(800, 440)
        if decorated:
            assert pixel(d, window, 799, bar+439) == 0x454545
            assert pixel(d, window, 30, bar+23) == 0x929292
        close_app()
        window = open_app(2)
        configure(640, 352)
        frame(0, 0, 640 if decorated else 320, 352 if decorated else 176)
        close_app()
        link.shutdown(socket.SHUT_WR)
        assert proc.wait(5) == 1
        assert not address.exists()

    if about:
        print("Verified WZL3 private socket, read-only About, local move, close and editor reuse.")
        return

    for bad in ((1, 640, 351, 0x504), (2, 640, 352, 0x504), (1, 640, 352, 0x604),
                (1, 320, 176, 0x204), (1, 1153, 640, 0x504)):
        with viewer(binary, path) as (proc, link):
            link.sendall(greeting)
            report(proc, "KWL_LAUNCHER_READY")
            window = open_app(1)
            configure(640, 352)
            request(640, 352)
            link.sendall(HEADER.pack(b"WZA1", *bad))
            assert proc.wait(5) == 1
    print("Verified WZL2 resize, restore, coalescing, refusal, fixed slot reuse and invalid replies.")


def check_header(binary, path, d, root):
    # This display belongs to virtual_display(). Listen for WM requests without
    # redirecting the viewer's map/resize requests or starting a desktop session.
    xtst = c.CDLL("libXtst.so.6")
    move = xtst.XTestFakeMotionEvent
    move.argtypes = [P, I, I, I, U]
    button = xtst.XTestFakeButtonEvent
    button.argtypes = [P, c.c_uint, I, U]
    sync = function("XSync", I, P, I)
    atom = function("XInternAtom", U, P, c.c_char_p, I)
    check_event = function("XCheckTypedEvent", I, P, I, P)
    select_input = function("XSelectInput", I, P, U, c.c_long)

    def click(x, y):
        assert move(d, 0, 196 + x, 252 + y, 0)
        assert button(d, 1, 1, 0) and button(d, 1, 0, 0)
        sync(d, 0)

    def wm_message(name):
        buf = c.create_string_buffer(24 * c.sizeof(U))
        deadline = time.monotonic() + 5
        while not check_event(d, 33, buf):  # ClientMessage
            assert time.monotonic() < deadline, name
            time.sleep(0.01)
        msg = Close.from_buffer(buf)
        assert msg.window == window and msg.atom == atom(d, name, 0) and msg.format == 32
        return list(msg.data)

    with viewer(binary, path) as (proc, link):
        image = bytearray([0x45]) * (480 * 120 * 4)
        link.sendall(HEADER.pack(b"WZA1", 1, 480, 120, 0x101) +
                     b"Header".ljust(48, b"\0") + image)
        report(proc, f"KWL_SURFACE_FRAME id=1 x=196 y=304 width=480 height=120 checksum={checksum(image)}")
        window = clients(d, root)["Header (Windows)"]
        select_input(d, root, 1 << 19)  # SubstructureNotifyMask
        assert pixel(d, window, 5, 5) not in (0, 0x454545)
        assert pixel(d, window, 0, 52) == 0x454545
        click(373, 26)
        assert wm_message(b"WM_CHANGE_STATE")[0] == 3  # IconicState
        maximize = [1, atom(d, b"_NET_WM_STATE_MAXIMIZED_HORZ", 0),
                    atom(d, b"_NET_WM_STATE_MAXIMIZED_VERT", 0)]
        click(413, 26)
        assert wm_message(b"_NET_WM_STATE")[:3] == maximize
        click(160, 26)
        click(160, 26)
        assert wm_message(b"_NET_WM_STATE")[:3] == maximize
        # A drag starts where the pointer was pressed, even when the first
        # motion beyond the threshold covers dozens of pixels.
        assert button(d, 1, 1, 0)
        assert move(d, 0, 358, 279, 0)
        assert move(d, 0, 410, 295, 0)
        sync(d, 0)
        assert wm_message(b"_NET_WM_MOVERESIZE") == [196 + 160, 252 + 26, 8, 1, 1]
        assert button(d, 1, 0, 0)
        # 1.5x scale with a 30px gap above and below the client.
        function("XResizeWindow", I, P, U, c.c_uint, c.c_uint)(d, window, 720, 292)
        sync(d, 0)

        def frame():
            report(proc, f"KWL_SURFACE_FRAME id=1 x=196 y=334 width=720 height=180 checksum={checksum(image)}")

        frame()
        assert pixel(d, window, 10, 81) == pixel(d, window, 4, 4)  # ShellWiz background
        assert pixel(d, window, 10, 82) == 0x454545
        click(10, 81)
        click(10, 262)
        click(719, 261)
        assert link.recv(8, socket.MSG_WAITALL) == EVENT.pack(1, 2, 479, 119)
        image[-4:] = bytes([0xab]) * 4
        link.sendall(HEADER.pack(b"WZA1", 1, 480, 120, 0x201) + EVENT.pack(479, 119, 1, 1) + image[-4:])
        frame()
        assert pixel(d, window, 719, 261) == 0xababab and pixel(d, window, 718, 261) == 0x454545
        click(693, 26)
        assert link.recv(8, socket.MSG_WAITALL) == EVENT.pack(1, 3, 0, 0)
        link.sendall(HEADER.pack(b"WZA1", 1, 0, 0, 0x301))
        report(proc, "KWL_SURFACE_CLOSED id=1")
        assert proc.wait(5) == 0
        select_input(d, root, 0)
    print("Verified ShellWiz header clicks, drag, WM requests, resize, margins, scaled input and patches.")


def check(binary, path, d, decorated):
    ox, oy = (20, 52) if decorated else (0, 0)  # 320px centered in a 360px window
    root = function("XDefaultRootWindow", U, P)(d)
    with viewer(binary, path) as (proc, link):
        images = {1: bytearray(320 * 176 * 4), 2: bytearray(320 * 176 * 4)}
        def frame(i):
            report(proc, f"KWL_SURFACE_FRAME id={i} x={(196 if i == 1 else 636)+ox} y={252+oy} "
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
            event(d, root, windows[i], link, i, 2, (ox, oy))
            # Mark the server-side window without changing the viewer's backing
            # image or generating Expose. Full-window blits erase this marker.
            marker = 0x13579b
            function("XSetWindowBackground", I, P, U, U)(d, windows[i], marker)
            clear = function("XClearArea", I, P, U, I, I, c.c_uint, c.c_uint, I)
            clear(d, windows[i], ox + 317, oy + 174, 3, 2, 0)
            assert pixel(d, windows[i], ox + 317, oy + 174) == marker
            patch = HEADER.pack(b"WZA1", i, 320, 176, 0x202)
            link.sendall(patch + EVENT.pack(318, 174, 2, 2) + bytes([i]) * 16)
            for y in (174, 175):
                start = (y * 320 + 318) * 4
                images[i][start:start+8] = bytes([i]) * 8
            frame(i)
            assert pixel(d, windows[i], ox + 317, oy + 174) == marker
            assert pixel(d, windows[i], ox + 318, oy + 174) == i * 0x010101
            assert pixel(d, windows[i], ox + 319, oy + 175) == i * 0x010101
            clear(d, windows[i], ox + 319, oy + 175, 1, 1, 0)
            assert pixel(d, windows[i], ox + 319, oy + 175) == marker
            link.sendall(patch + bytes(8))
            frame(i)
            assert pixel(d, windows[i], ox + 319, oy + 175) == marker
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
                event(d, root, names[title], link, i, i, (ox, oy))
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
            if decorated:
                x += max(0, 360 - w) // 2
                y = max(0, min(y, 656 - h - 52)) + 52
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
            report(proc, f"KWL_SURFACE_FRAME id=1 x={372 if decorated else 196} y={252+oy} width=8 height=8 checksum={checksum(bytes(256))}")
            event(d, root, clients(d, root)["App (Windows)"], link, 1, 1)
            link.sendall(HEADER.pack(b"WZA1", 1, 8, 8, 0x201) + EVENT.pack(*rect))
            assert proc.wait(5) == 1
            assert b"KWL_SURFACE_ERROR" in proc.stderr.read()
    check_launch(binary, path, d, decorated)
    check_resize(binary, path, d, decorated)
    check_resize(binary, path, d, decorated, about=True)
    if decorated:
        check_header(binary, path, d, root)
    print("Verified WZF1, WZN1, WZA1 and WZL1 through four windows, patches, input, close order and invalid streams.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("viewer", type=Path)
    parser.add_argument("server", type=Path)
    parser.add_argument("--wiz-header", action="store_true",
                        help="Exercise a ShellWiz-decorated viewer with XTEST and libXtst")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, virtual_display(args.server, Path(tmp)) as display:
        check(args.viewer, Path(tmp) / "wire", display, args.wiz_header)
