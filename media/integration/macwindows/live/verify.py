"""Exercise the selected-window relay with synthetic or test-owned panels only."""
import argparse
from contextlib import contextmanager, redirect_stdout
import os
from pathlib import Path
import select
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time

MEDIA = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(MEDIA / "windows"), str(MEDIA)]
import installed_apps
from integration.macwindows.bridge import BUTTON, HEADER
from macos.transport.buttons import relay

UPDATES = ((11, 1, 0), (12, 1, 184), (11, 2, 0), (11, 4, 0), (12, 4, 0))


def require(ok):
    if not ok:
        raise RuntimeError("Unexpected X11 fixture state")


def synthetic():
    """Private producer child. Only update the red panel after the exact click."""
    require(all(stat.S_ISFIFO(os.fstat(fd).st_mode) for fd in (0, 1)))
    out = sys.stdout.buffer
    black = b"\0\0\0\xff"
    for seq, (wid, op, x) in enumerate(UPDATES, 1):
        if seq == 3:
            require(sys.stdin.buffer.read(BUTTON.size) == BUTTON.pack(b"WZB1", 71, 11, 1, 80, 48))
        if op == 1:
            color = b"\0\0\xff\xff" if wid == 11 else b"\0\xff\0\xff"
            border = black * (160 * 16)
            pixels = border + (black * 20 + color * 120 + black * 20) * 64 + border
            geometry = (160, 96, 0, 0, 160, 96)
        elif op == 2:
            geometry = (160, 96, 20, 16, 120, 64)
            pixels = b"\xff\0\0\xff" * (120 * 64)
        else:
            geometry, pixels = (0,) * 6, b""
        out.write(HEADER.pack(b"WZM1", 71, wid, seq, x, 0, *geometry, op) + pixels)
        out.flush()


class Desktop:
    """One reader at a time: boot, mac_view's five receipts, then poweroff."""

    def __init__(self, vm):
        self.vm = vm
        self.pending = bytearray()
        self.seen = 0
        self.done = threading.Event()

    def expect(self, marker, deadline):
        while True:
            left = deadline - time.monotonic()
            require(left > 0)
            if b"\n" not in self.pending:
                require(len(self.pending) < 4096 and select.select([self.vm.stdout], [], [], left)[0])
                chunk = os.read(self.vm.stdout.fileno(), 4096)
                if not chunk:
                    require(marker is None and not self.pending)
                    return
                self.pending.extend(chunk)
                continue
            line, _, self.pending = self.pending.partition(b"\n")
            line = line.rstrip(b"\r")
            if marker is not None and line == marker.encode("ascii"):
                print("OSWIZ_X11_STAGE=" + (marker if marker.startswith("OW_X11_") else str(self.seen + 1)),
                      file=sys.stderr, flush=True)
                return
            if line.startswith((b"OW_X11_ERROR ", b"OSWIZ_X11_OBSERVER=failed ")):
                for reason in ("boot", "port", "privileges", "Xvfb", "endpoint", "viewer",
                               "transport timeout", "button size", "unexpected input", "stream", "write",
                               "observer exit", "viewer exit", "invocation", "test display", "receipt",
                               "panel state", "pointer target", "button", "trailing data", "output"):
                    if line.endswith(b" " + reason.encode()):
                        print("OSWIZ_X11_ERROR=" + reason, file=sys.stderr, flush=True)
                        break
            # Ignore ordinary kernel and XKB diagnostics. Never echo guest data.
            require(not any(tag in line for tag in (
                b"OW_X11_", b"OSWIZ_X11_", b"KWL_MAC_", b"Kernel panic", b"WZM1 invalid")))

    def wait(self, predicate, seconds):
        try:
            require(self.seen < len(UPDATES))
            wid, op, x = UPDATES[self.seen]
            w, h = (0, 0) if op == 4 else (160, 96)
            marker = (f"KWL_MAC_WINDOW pid=71 id={wid} seq={self.seen + 1} op={op} "
                      f"x={x} y=0 width={w} height={h}")
            require(predicate(marker))
            self.expect(marker, time.monotonic() + min(seconds, 10))
            self.seen += 1
        except Exception:
            self.done.set()
            raise
        if self.seen == len(UPDATES):
            self.done.set()


@contextmanager
def child(args, timeout):
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as process:
        watchdog = threading.Timer(timeout, process.kill)
        watchdog.start()
        try:
            yield process
        finally:
            watchdog.cancel()
            if process.poll() is None:
                process.kill()


def exercise(desktop, peer, producer):
    # relay owns only the nonblocking pipe ends. mac_view gets a buffered
    # reader and a dedicated write-only pipe and alone negotiates WZB1.
    with child(producer, 25) as app:
        frames, output = os.pipe()
        clicks, sink = os.pipe()
        with os.fdopen(frames, "rb") as source, os.fdopen(sink, "wb") as buttons, \
                os.fdopen(clicks, "rb") as incoming, os.fdopen(output, "wb") as outgoing, \
                redirect_stdout(None), installed_apps.mac_view(
                    desktop, None, source, buttons=buttons, app_channel=peer):
            try:
                relay(app.stdout.fileno(), outgoing.fileno(), incoming.fileno(), app.stdin.fileno())
            except (OSError, ValueError):
                if app.wait(timeout=2) == 77:
                    print("OSWIZ_X11_OWNED=unverified", file=sys.stderr, flush=True)
                raise
            finally:
                outgoing.close()
            require(app.wait(timeout=5) == 0)
            require(desktop.done.wait(12) and desktop.seen == len(UPDATES))
            # The display worker consumes EOF and disconnects the virtio
            # socket. Only then can PID 1 reap the viewer and observer.
            desktop.expect("OW_X11_COMPLETE", time.monotonic() + 15)


def run(guest, producer):
    require(guest.is_absolute() and all((guest / f).is_file() for f in ("vmlinuz", "initrd.gz")))
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="ow-") as folder, \
            socket.socket(socket.AF_UNIX) as server:
        path = folder + "/mw"
        server.bind(path)
        server.listen(1)
        server.settimeout(3)
        args = ["qemu-system-x86_64", "-machine", "q35", "-accel", "tcg", "-m", "768",
                "-smp", "2", "-cpu", "max", "-no-user-config", "-nodefaults", "-nic", "none",
                "-no-reboot", "-monitor", "none", "-display", "none", "-serial", "stdio",
                "-kernel", guest / "vmlinuz", "-initrd", guest / "initrd.gz",
                "-append", "console=ttyS0,115200 quiet loglevel=0 panic=-1",
                "-chardev", "socket,id=mw,path=" + path, "-device", "virtio-serial-pci,id=wiz",
                "-device", "virtserialport,bus=wiz.0,nr=1,chardev=mw,name=ow.mac"]
        with child(args, 180) as vm:
            desktop = Desktop(vm)
            deadline = time.monotonic() + 120
            for marker in ("OW_X11_INIT", "OW_X11_PORT", "OW_X11_READY"):
                desktop.expect(marker, deadline)
            print("OSWIZ_X11_BOOT=ready", flush=True)
            try:
                peer, _ = server.accept()
                with peer:
                    exercise(desktop, peer, producer)
                desktop.expect(None, time.monotonic() + 10)
                require(vm.wait(timeout=5) == 0)
            except Exception:
                raise SystemExit("OSWIZ_X11_FAILURE=after-ready") from None


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("guest", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--synthetic", action="store_true")
    mode.add_argument("--owned-panels", type=Path)
    args = parser.parse_args()
    if args.synthetic:
        require(sys.platform == "linux")
        producer = [sys.executable, "-B", str(Path(__file__).resolve()), "--emit"]
    else:
        require(sys.platform == "darwin" and os.geteuid() and args.owned_panels.is_absolute()
                and args.owned_panels.is_file())
        producer = [args.owned_panels, "--owned-panels"]
    run(args.guest, producer)
    print("OSWIZ_X11_SYNTHETIC=verified" if args.synthetic else "OSWIZ_X11_OWNED=verified")


if __name__ == "__main__":
    if sys.argv[1:] == ["--emit"]:
        synthetic()
    else:
        try:
            main()
        except Exception:
            raise SystemExit("OSWIZ_X11_FAILURE=before-ready") from None
