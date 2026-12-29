"""Run with /usr/bin/python3 test_surface.py /path/to/libwiz_header.so on Ubuntu.

Requires gcc, libc6-dev, libx11-dev, xvfb, xauth and python3-xlib.
Only the child under xvfb-run opens an X connection.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import time


def header(seq, kind=b"WZV1", width=960, height=540):
    return struct.pack("<4sIHH", kind, seq, width, height)


def reply(peer, expected):
    assert peer.recv(4, socket.MSG_WAITALL) == expected, "unexpected playback command"


@contextmanager
def session(server, status, markers):
    with subprocess.Popen(["./surface"], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as process:
        try:
            with server.accept()[0] as peer:
                peer.settimeout(5)
                reply(peer, b"PLAY")
                yield peer
                out, err = process.communicate(timeout=5)
                assert process.returncode == status
                assert out.splitlines() == markers
                assert err.splitlines() == ([b"OW_VIDEO_SURFACE_ERROR"] if status else [])
                assert peer.recv(1) == b"", "extra command"
        finally:
            if process.poll() is None:
                process.kill()


def eventually(check):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(.01)
    raise AssertionError("timed out waiting for X11")


def exercise(server, display):
    from Xlib import X, XK
    from Xlib.protocol import event

    root = display.screen().root

    def find_window():
        return next((w for w in root.query_tree().children
                     if w.get_wm_class() == ("oswiz-win-vlc", "OsWizWinVLC")
                     and w.get_attributes().map_state == X.IsViewable), None)

    def pixel(x, y, color):
        return window.get_image(x, y, 1, 1, X.ZPixmap, 0xffffff).data[:3] == color[:3]

    def press(kind, detail, x=20, y=100):
        window.send_event(kind(time=X.CurrentTime, root=root, window=window, child=X.NONE,
                               root_x=x, root_y=y, event_x=x, event_y=y, state=0,
                               detail=detail, same_screen=1))
        display.sync()

    first = b"OW_VIDEO_SURFACE_FIRST"
    red, blue = b"\x10\x20\xe0\x00", b"\xe0\x20\x10\x00"
    bands = red * (960 * 270) + blue * (960 * 270)
    flipped = blue * (960 * 270) + red * (960 * 270)
    def packed(payload):
        return header(1, b"WZVR") + struct.pack("<I", len(payload)) + payload

    def stripe(color):
        full, extra = divmod(960 * 270, 256)
        return (color[:3] + b"\xff") * full + color[:3] + bytes([extra - 1])

    runs = stripe(red) + stripe(blue)
    with session(server, 0, [first, b"OW_VIDEO_SURFACE_FRAME frames=30",
                             b"OW_VIDEO_SURFACE_END frames=30"]) as peer:
        peer.sendall(packed(runs))
        reply(peer, b"NEXT")
        window = eventually(find_window)
        assert window.get_wm_name() == "VLC media player (Windows)"
        g = window.get_geometry()
        assert (g.width, g.height) == (960, 592)
        eventually(lambda: pixel(20, 52, red) and pixel(20, 591, blue))

        # Leave half of the new frame outstanding during expose and resize.
        peer.sendall(header(2) + flipped[:len(flipped) // 2])
        window.clear_area(10, 90, 30, 30, exposures=True)
        display.sync()
        eventually(lambda: pixel(20, 100, red))
        window.configure(width=480, height=322)
        display.sync()
        eventually(lambda: pixel(20, 100, red) and pixel(20, 280, blue))
        space = display.keysym_to_keycode(XK.XK_space)
        press(event.KeyPress, space)
        press(event.KeyRelease, space)
        peer.sendall(flipped[len(flipped) // 2:])
        reply(peer, b"PAUS")
        eventually(lambda: pixel(20, 100, blue) and pixel(20, 280, red))
        press(event.ButtonPress, 1)
        press(event.ButtonRelease, 1)
        peer.sendall(header(3) + bands)
        reply(peer, b"PAUS")
        press(event.ButtonPress, 3)
        press(event.KeyPress, display.keysym_to_keycode(XK.XK_a))
        for seq in range(4, 31):
            peer.sendall(header(seq) + (bands if seq % 2 else flipped))
            reply(peer, b"NEXT")
        peer.sendall(header(31, b"WZVE", 0, 0))

    eventually(lambda: not root.query_tree().children)
    with session(server, 0, [first, b"OW_VIDEO_SURFACE_END frames=2"]) as peer:
        peer.sendall(header(1) + bands)
        reply(peer, b"NEXT")
        window = eventually(find_window)
        peer.sendall(header(2)[:5])
        window.send_event(event.ClientMessage(
            window=window, client_type=display.intern_atom("WM_PROTOCOLS"),
            data=(32, [display.intern_atom("WM_DELETE_WINDOW"), 0, 0, 0, 0])))
        display.sync()
        peer.sendall(header(2)[5:] + flipped)
        reply(peer, b"STOP")

    for bad in (header(1)[:11], header(1) + b"x", header(0), header(2),
                header(1, b"BAD!"), header(1, width=959), header(1, height=541),
                header(1, b"WZVE", 0, 1), header(1, b"WZVE", 0, 0),
                packed(b""), packed(runs[:-4]), packed(runs + blue),
                header(1, b"WZVR") + struct.pack("<I", 3),
                header(1, b"WZVR") + struct.pack("<I", len(bands) + 4)):
        with session(server, 1, []) as peer:
            peer.sendall(bad)
            peer.shutdown(socket.SHUT_WR)
    with session(server, 1, [first]) as peer:
        peer.sendall(header(1) + bands)
        reply(peer, b"NEXT")
        peer.sendall(header(1, b"WZVE", 0, 0))
    print("X11 raw and packed playback, resize, expose, pause, stop, EOF and 15 rejection checks passed")


def run(library):
    if library.name != "libwiz_header.so" or not library.is_file():
        raise SystemExit("Expected a built libwiz_header.so")
    script = Path(__file__).resolve()
    with tempfile.TemporaryDirectory(prefix="ow-video-", dir="/tmp") as work:
        subprocess.run(["gcc", "-O2", "-Wall", "-Wextra", "-Werror", "-std=c11",
                        "-I.", "-DOW_VIDEO_SURFACE_TEST", script.with_name("surface.c"),
                        "-L", library.parent, "-lwiz_header", "-lX11", "-o", "surface"],
                       cwd=work, check=True)
        env = dict(os.environ, LD_LIBRARY_PATH=str(library.parent))
        env.pop("DISPLAY", None)
        subprocess.run(["xvfb-run", "-a", "-s", "-screen 0 1280x720x24 -nolisten tcp",
                        sys.executable, script, "--isolated"], cwd=work, env=env, check=True)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2:
        raise SystemExit(__doc__)
    if sys.argv[1] == "--isolated":
        from Xlib.display import Display

        with socket.socket(socket.AF_UNIX) as listener:
            listener.bind("./video.sock")
            listener.listen(1)
            listener.settimeout(5)
            exercise(listener, Display())
    else:
        run(Path(sys.argv[1]).absolute())
