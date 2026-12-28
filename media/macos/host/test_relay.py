"""Use only synthetic pixels, pipes and unnamed local socket pairs."""
import os
import select
import socket
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def relay(mode, *, unsafe=False):
    with tempfile.TemporaryFile() as dummy:
        host, guest = socket.socketpair()
        frames, write = os.pipe()
        read, buttons = os.pipe()
        try:
            guest.settimeout(4)
            descriptors = host.fileno(), (dummy.fileno() if unsafe else write), read
            with subprocess.Popen([sys.argv[1], mode, *map(str, descriptors)], pass_fds=descriptors) as child:
                try:
                    yield child, guest, frames, buttons
                finally:
                    if child.poll() is None:
                        child.kill()
        finally:
            host.close()
            guest.close()
            for fd in frames, write, read, buttons:
                os.close(fd)


def key_header(pid=23, wid=101, seq=1, width=2):
    return struct.pack("<4sIIIiiHHHHHHI", b"WZM1", pid, wid, seq, -5, 0,
                       width, 1, 0, 0, width, 1, 1)


def key():
    return key_header() + b"bgra" * 2


def receive(fd, count):
    data = b""
    while len(data) < count:
        assert select.select([fd], [], [], 4)[0]
        data += os.read(fd, count - len(data))
    return data


def check():
    # Real provider serialization using synthetic content only. Drain the
    # pipe concurrently because a keyframe exceeds ordinary pipe capacity.
    sample = Path(sys.argv[2]).read_bytes()
    assert len(sample) == 609560
    with relay("view") as (child, guest, frames, _), ThreadPoolExecutor(max_workers=1) as pool:
        assert guest.recv(4, socket.MSG_WAITALL) == b"WZM1"
        result = pool.submit(receive, frames, len(sample))
        guest.sendall(sample)
        guest.shutdown(socket.SHUT_WR)
        assert result.result(timeout=10) == sample
        assert child.wait(4) == 0
    print("PASS all seven provider records and 609560 bytes through the relay")
    close = struct.pack("<4sIIIiiHHHHHHI", b"WZM1", 23, 101, 2, *([0] * 8), 4)
    for mode in ("view", "buttons"):
        with relay(mode) as (child, guest, frames, buttons):
            assert guest.recv(4, socket.MSG_WAITALL) == (b"WZM1" if mode == "view" else b"WZB1")
            first = key()
            guest.sendall(first[:13])
            guest.sendall(first[13:])
            assert receive(frames, len(first)) == first
            valid = struct.pack("<4sIIIHH", b"WZB1", 23, 101, 1, 1, 0)
            for fields in [(0, 101, 1, 1, 0), (23, 101, 2, 1, 0), (23, 101, 1, 2, 0)]:
                os.write(buttons, struct.pack("<4sIIIHH", b"WZB1", *fields))
            os.write(buttons, valid[:9])
            os.write(buttons, valid[9:])
            if mode == "buttons":
                assert guest.recv(20, socket.MSG_WAITALL) == valid
            else:
                assert not select.select([guest], [], [], .1)[0]
            guest.sendall(close)
            guest.shutdown(socket.SHUT_WR)
            assert receive(frames, len(close)) == close
            assert child.wait(4) == 0
    with relay("view", unsafe=True) as (child, *_):
        assert child.wait(4) == 1
    # A truncated frame needs EOF. Invalid headers must fail before the
    # relay reads any pixels, even if the sender leaves its socket open.
    # Sending a rejected 2049-pixel body can stall a small macOS socket.
    for bad, eof in [(key()[:-1], True), (key_header(width=2049), False),
                     (key_header(seq=2), False), (b"WZB1" + key_header()[4:], False),
                     (close, False)]:
        with relay("view") as (child, guest, frames, _):
            assert guest.recv(4, socket.MSG_WAITALL) == b"WZM1"
            guest.sendall(bad)
            if eof:
                guest.shutdown(socket.SHUT_WR)
            assert child.wait(4) == 1
            assert not select.select([frames], [], [], 0)[0]
    for greeting in [b"WZM1", b"WZB1", b"no"]:
        with relay("guest") as (child, guest, *_):
            guest.sendall(greeting)
            guest.shutdown(socket.SHUT_WR)
            assert child.wait(4) == (0 if greeting == b"WZM1" else 1)
    print("PASS private socket relay, read-only isolation, scoped buttons, malformed frames and handshake")


if __name__ == "__main__":
    check()
