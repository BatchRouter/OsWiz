"""Forward the opt-in Swift test stream to one diskless Linux X11 viewer."""
import os
from pathlib import Path
import re
import select
import socket
import struct
import subprocess
import tempfile
import threading
import time
from video_wire import marker_row as _marker_row

HEADER = struct.Struct("<4sIHH")


def _left(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Video VM deadline expired")
    return remaining


def _read(fd, size, deadline, reader=None):
    data = bytearray()
    while len(data) < size:
        if reader is not None and reader.poll() is not None:
            raise RuntimeError("Video reader stopped")
        if not select.select([fd], [], [], min(.25, _left(deadline)))[0]:
            continue
        chunk = os.read(fd, size - len(data))
        if not chunk:
            raise EOFError("Video transport closed mid-record")
        data.extend(chunk)
    return data


def _control(reader, command, deadline):
    fd = reader.stdin.fileno()
    if not select.select([], [fd], [], _left(deadline))[1] or os.write(fd, command) != 4:
        raise RuntimeError("Cannot deliver playback control")


def _exchange(peer, reader, ready, deadline):
    source = reader.stdout.fileno()
    if _read(peer.fileno(), 4, deadline, reader) != b"PLAY" or _read(source, 4, deadline) != b"WVR1":
        raise ValueError("Invalid video handshake")
    _control(reader, b"PLAY", deadline)
    ready.set()
    deadline = time.monotonic() + 90
    positions = set()
    count = 0
    while True:
        header = _read(source, HEADER.size, deadline)
        kind, seq, width, height = HEADER.unpack(header)
        if seq != count + 1:
            raise ValueError("Out-of-order frame")
        if kind == b"WZVE" and not (width or height):
            if count < 2 or len(positions) < 2:
                raise ValueError("Unverified video movement")
            peer.settimeout(min(5, _left(deadline)))
            peer.sendall(header)
            return count, len(positions)
        if kind != b"WZVR" or (width, height) != (960, 540) or seq > 10000:
            raise ValueError("Unexpected video surface")
        size = _read(source, 4, deadline)
        length = int.from_bytes(size, "little")
        if not 0 < length <= width * height * 4 or length % 4:
            raise ValueError("Invalid packed video size")
        runs = _read(source, length, deadline)
        row = _marker_row(runs)
        white = [i for i, value in enumerate(row) if value >= 210]
        if len(white) == 48 and white[-1] - white[0] == 47:
            positions.add(white[0])
        frame_deadline = min(deadline, time.monotonic() + 10)
        peer.settimeout(_left(frame_deadline))
        peer.sendall(header + size)
        peer.settimeout(_left(frame_deadline))
        peer.sendall(runs)
        if _read(peer.fileno(), 4, frame_deadline, reader) != b"NEXT":
            raise ValueError("Unexpected video control")
        _control(reader, b"NEXT", deadline)
        count = seq


class _Console:
    """Inspect fixed receipts only. Guest diagnostics never leave this process."""

    def __init__(self, vm):
        self.fd = vm.stdout.fileno()
        self.pending = bytearray()

    def next(self, deadline, reader=None):
        while True:
            left = _left(deadline)
            if reader is not None and reader.poll() is not None:
                raise RuntimeError("Reader stopped during boot")
            if b"\n" not in self.pending:
                if len(self.pending) > 4096:
                    raise ValueError("Oversized guest diagnostic")
                if not select.select([self.fd], [], [], min(.25, left))[0]:
                    continue
                chunk = os.read(self.fd, 4096)
                if not chunk:
                    if self.pending:
                        raise EOFError("Truncated guest receipt")
                    return None
                self.pending.extend(chunk)
                continue
            raw, _, self.pending = self.pending.partition(b"\n")
            line = bytes(raw.rstrip(b"\r"))
            if b"Kernel panic" in line or b"OSWIZ_X11_OBSERVER=failed" in line:
                raise RuntimeError("Video guest failed")
            if line.startswith((b"OW_X11_", b"OW_VIDEO_")):
                return line

    def boot(self, deadline, reader):
        line = self.next(deadline, reader)
        for stage in (b"OW_X11_INIT", b"OW_X11_PORT"):
            if line == stage:
                line = self.next(deadline, reader)
        if line != b"OW_X11_READY":
            raise RuntimeError("Missing video guest readiness")

    def finish(self, count, deadline):
        if self.next(deadline) != b"OW_VIDEO_SURFACE_FIRST":
            raise RuntimeError("Missing first surface receipt")
        line = self.next(deadline)
        for milestone in range(30, count + 1, 30):
            if line != f"OW_VIDEO_SURFACE_FRAME frames={milestone}".encode():
                raise RuntimeError("Missing video progress receipt")
            line = self.next(deadline)
        if line != f"OW_VIDEO_SURFACE_END frames={count}".encode():
            raise RuntimeError("Incorrect video frame count")
        match = re.fullmatch(rb"OW_VIDEO_VERIFIED positions=([0-9]{1,4})", self.next(deadline) or b"")
        if not match or not 2 <= int(match[1]) <= min(count, 913):
            raise RuntimeError("Guest did not verify video movement")
        if self.next(deadline) != b"OW_X11_COMPLETE" or self.next(deadline) is not None:
            raise RuntimeError("Incomplete video guest shutdown")
        return int(match[1])


def forward(initramfs: Path, reader: subprocess.Popen, ready: threading.Event) -> dict[str, int]:
    """Own QEMU only. The caller owns the reader and starts VLC upon ready."""
    if not initramfs.is_absolute() or not all(
            (initramfs / name).is_file() for name in ("vmlinuz", "initrd.gz")):
        raise ValueError("Expected the absolute video guest directory")
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="ow-") as folder, \
            socket.socket(socket.AF_UNIX) as server:
        path = folder + "/video"
        server.bind(path)
        server.listen(1)
        args = ["qemu-system-x86_64", "-machine", "q35", "-accel", "tcg", "-m", "768",
                "-smp", "2", "-cpu", "max", "-no-user-config", "-nodefaults", "-nic", "none",
                "-no-reboot", "-monitor", "none", "-display", "none", "-serial", "stdio",
                "-kernel", initramfs / "vmlinuz", "-initrd", initramfs / "initrd.gz",
                "-append", "console=ttyS0,115200 quiet loglevel=0 panic=-1",
                "-chardev", "socket,id=mw,path=" + path, "-device", "virtio-serial-pci,id=wiz",
                "-device", "virtserialport,bus=wiz.0,nr=1,chardev=mw,name=ow.mac"]
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as vm:
            try:
                console = _Console(vm)
                deadline = time.monotonic() + 90
                console.boot(deadline, reader)
                server.settimeout(min(3, _left(deadline)))
                peer, _ = server.accept()
                with peer:
                    count, positions = _exchange(peer, reader, ready, deadline)
                    shutdown = time.monotonic() + 15
                    x11_positions = console.finish(count, shutdown)
                if vm.wait(timeout=_left(shutdown)):
                    raise RuntimeError("Video guest exited unsuccessfully")
                print(f"OSWIZ_VIDEO_X11 positions={x11_positions}", flush=True)
                return {"frames": count, "positions": positions}
            finally:
                if vm.poll() is None:
                    vm.kill()
