"""One private, explicitly opted-in Mac WZM1 offer with WZB1 button feedback."""
import argparse
import os
from pathlib import Path
import re
import secrets
import select
import signal
import socket
import stat
import struct
import sys
import time

READY = b"OSWIZ-BUTTONS-1\n"
HEADER = struct.Struct("<4sIIIiiHHHHHHI")
BUTTON = struct.Struct("<4sIIIHH")
WAIT, IDLE, STALL = 1200, 180, 30


def endpoint(session):
    if not re.fullmatch(r"[a-f0-9]{32}", session):
        raise ValueError("Expected the 32-character button session ID from the Mac.")
    return Path("/tmp") / ("oswiz-wzb-" + session) / "buttons"


def private(path):
    folder, node = path.parent.lstat(), path.lstat()
    if (not stat.S_ISDIR(folder.st_mode) or not stat.S_ISSOCK(node.st_mode)
            or folder.st_uid != os.getuid() or node.st_uid != os.getuid()
            or folder.st_mode & 0o077 or node.st_mode & 0o077):
        raise ValueError("Expected this user's private button socket.")


def channel(fd, mode, *, ssh=False):
    import fcntl
    kind = os.fstat(fd).st_mode
    access = fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE
    if stat.S_ISFIFO(kind) and access == mode:
        return
    if ssh and stat.S_ISSOCK(kind) and access in (mode, os.O_RDWR):
        return
    raise ValueError("Expected a dedicated binary pipe with the correct direction.")


def wait(events, deadline):
    poll = select.poll()
    for fd, mask in events.items():
        poll.register(fd, mask)
    remaining = deadline - time.monotonic()
    if remaining <= 0 or not (ready := poll.poll(int(remaining * 1000) + 1)):
        raise TimeoutError("Button session timed out.")
    return dict(ready)


class Windows:
    """Track only fully published frames. Closed IDs remain retired."""

    def __init__(self):
        self.pid = None
        self.sequence = 0
        self.sizes = {}
        self.revisions = {}

    def check(self, header):
        magic, pid, wid, seq, x, y, w, h, dx, dy, dw, dh, op = HEADER.unpack(header)
        if (magic != b"WZM1" or not pid or not wid or self.pid not in (None, pid)
                or seq != self.sequence + 1):
            raise ValueError("Invalid WZM1 identity or sequence.")
        if wid not in self.sizes:
            if len(self.sizes) >= 4 or op != 1:
                raise ValueError("Expected one of up to four WZM1 windows.")
        elif self.sizes[wid] is None:
            raise ValueError("Retired WZM1 window.")
        if op == 4:
            if any((x, y, w, h, dx, dy, dw, dh)):
                raise ValueError("Invalid WZM1 close.")
        else:
            if (not 1 <= w <= 2048 or not 1 <= h <= 1536 or op not in (1, 2, 3)
                    or (op != 1 and self.sizes[wid] != (w, h))):
                raise ValueError("Invalid WZM1 operation or dimensions.")
            if op == 3:
                if any((dx, dy, dw, dh)):
                    raise ValueError("Unexpected WZM1 move payload.")
            elif (not dw or not dh or dx + dw > w or dy + dh > h
                  or (op == 1 and (w, h) != (dw, dh))):
                raise ValueError("Invalid WZM1 damage.")
        # A newer frame has started. Do not send clicks on the old one.
        self.revisions.pop(wid, None)
        return dw * dh * 4

    def publish(self, frame):
        _, self.pid, wid, self.sequence, _, _, w, h, *_, op = HEADER.unpack_from(frame)
        self.sizes[wid] = None if op == 4 else (w, h)
        if op != 4:
            self.revisions[wid] = self.sequence

    def consume(self, packet):
        magic, pid, wid, seq, x, y = BUTTON.unpack(packet)
        if magic != b"WZB1" or not pid or not wid or not seq or x >= 2048 or y >= 1536:
            raise ValueError("Invalid WZB1 packet.")
        # A frame can change in flight. Drop stale requests without retrying.
        if self.pid != pid or self.revisions.get(wid) != seq:
            return False
        w, h = self.sizes[wid]
        if x >= w or y >= h:
            return False
        del self.revisions[wid]
        return True


def relay(frames, output, clicks, sink):
    """One bounded frame and one button at a time, even under backpressure."""
    state = Windows()
    frame, button = bytearray(), bytearray()
    needed = HEADER.size
    pending = None
    button_deadline = None
    draining = False
    deadline = time.monotonic() + WAIT
    for fd in {frames, output, clicks, sink}:
        os.set_blocking(fd, False)
    while True:
        # The private socket is shared by the two directions.
        events = {output: 0, clicks: select.POLLIN}
        if sink != frames and not draining:
            events[sink] = 0
        if pending is None:
            events[frames] = select.POLLIN
        else:
            events[output] |= select.POLLOUT
        ready = wait(events, min(deadline, button_deadline) if button_deadline else deadline)
        closed = select.POLLERR | select.POLLNVAL | select.POLLHUP
        if ready.get(output, 0) & closed:
            raise ConnectionError("Window output disconnected.")
        if sink != frames and ready.get(sink, 0) & closed:
            # AppRelay closes both pipes together, possibly with close
            # records still queued. Drain them but never send another click.
            check = select.poll()
            check.register(frames, 0)
            if not dict(check.poll(0)).get(frames, 0) & select.POLLHUP:
                raise ConnectionError("Button output disconnected.")
            draining = True
        if ready.get(clicks, 0) & (select.POLLIN | select.POLLHUP | select.POLLERR):
            data = os.read(clicks, BUTTON.size - len(button))
            if not data:
                raise ConnectionError("Button input closed.")
            if not button:
                button_deadline = time.monotonic() + STALL
            button.extend(data)
            if len(button) == BUTTON.size:
                if state.consume(button) and not draining and os.write(sink, button) != BUTTON.size:
                    raise ConnectionError("Short button write.")
                button.clear()
                button_deadline = None
        if pending is not None:
            if ready.get(output, 0) & select.POLLOUT:
                written = os.write(output, pending)
                if not written:
                    raise ConnectionError("Window output closed.")
                pending = pending[written:]
                if not pending:
                    state.publish(frame)
                    frame, needed, pending = bytearray(), HEADER.size, None
                    deadline = time.monotonic() + IDLE
            continue
        if frames not in ready:
            continue
        data = os.read(frames, min(65536, needed - len(frame)))
        if not data:
            if frame or button or not state.sequence or any(state.sizes.values()):
                raise ValueError("Truncated or incomplete window session.")
            return
        if not frame:
            deadline = time.monotonic() + STALL
        frame.extend(data)
        if len(frame) == HEADER.size:
            needed += state.check(frame)
        if len(frame) == needed:
            pending = memoryview(frame)
            deadline = time.monotonic() + STALL


def offer(source=0, buttons=3):
    channel(source, os.O_RDONLY)
    channel(buttons, os.O_WRONLY)
    session = secrets.token_hex(16)
    path = endpoint(session)
    path.parent.mkdir(mode=0o700)
    try:
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(path))
            path.chmod(0o600)
            private(path)
            server.listen(1)
            print(f"Button session ID: {session}", file=sys.stderr, flush=True)
            ready = wait({server.fileno(): select.POLLIN, source: 0, buttons: 0}, time.monotonic() + WAIT)
            if source in ready or buttons in ready:
                raise ConnectionError("Provider pipe closed before reader attached.")
            peer, _ = server.accept()
        with peer:
            path.unlink()
            peer.settimeout(STALL)
            peer.sendall(READY)
            print("Button reader attached. Wait for the viewer before approving.", file=sys.stderr, flush=True)
            relay(source, peer.fileno(), peer.fileno(), buttons)
    finally:
        path.unlink(missing_ok=True)
        path.parent.rmdir()


def read_request(source=0, output=1):
    channel(source, os.O_RDONLY, ssh=True)
    channel(output, os.O_WRONLY, ssh=True)
    # Do not let a buffered readline swallow part of the first button.
    deadline = time.monotonic() + STALL
    line = bytearray()
    while len(line) < 33:
        if output in wait({source: select.POLLIN, output: 0}, deadline):
            raise ConnectionError("Window reader disconnected.")
        part = os.read(source, 33 - len(line))
        if not part or (b"\n" in part and len(line) + part.index(b"\n") != 32):
            raise ValueError("Invalid button session line.")
        line.extend(part)
    if line[-1:] != b"\n":
        raise ValueError("Expected LF after the button session ID.")
    path = endpoint(line[:-1].decode("ascii"))
    try:
        private(path)
    except FileNotFoundError as exc:
        raise ValueError("Button offer unavailable, expired or already claimed.") from exc
    with socket.socket(socket.AF_UNIX) as peer:
        peer.settimeout(10)
        peer.connect(str(path))
        greeting = bytearray()
        while len(greeting) < len(READY):
            data = peer.recv(len(READY) - len(greeting))
            if not data:
                raise ConnectionError("Button offer disconnected.")
            greeting.extend(data)
        os.set_blocking(output, False)
        if greeting != READY or os.write(output, READY) != len(READY):
            raise ConnectionError("Invalid button handshake.")
        relay(peer.fileno(), output, source, peer.fileno())


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", choices=("offer", "read"))
    args = parser.parse_args()
    if sys.platform != "darwin" or os.geteuid() == 0:
        parser.error("Use a regular account on the companion Mac.")
    os.umask(0o077)

    def stop(signum, _frame):
        raise SystemExit(128 + signum)

    for signum in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(signum, stop)
    try:
        if args.action == "offer":
            offer()
        else:
            read_request()
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
