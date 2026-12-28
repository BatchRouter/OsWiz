"""Relay WZF1, WZN1, WZA1 or WZL1–3 between private QEMU sockets."""
import argparse
from contextlib import ExitStack
from pathlib import Path
import selectors
import socket
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay import private

HEADER = struct.Struct("<4sHHHH")
EVENT = struct.Struct("<HHHH")
WIDTH, HEIGHT = 320, 176
LAUNCH_SLOTS = 4
LAUNCH_HELLO = HEADER.pack(b"WZL1", 0, 3, 0, 0)
RESIZE_HELLO = HEADER.pack(b"WZL2", 0, 3, 1, 0)
LAB_HELLO = HEADER.pack(b"WZL3", 0, 7, 1, 0)


def exact(peer, size, *, allow_eof=False):
    data = bytearray()
    while len(data) < size:
        part = peer.recv(size - len(data))
        if not part:
            if allow_eof and not data:
                return None
            raise EOFError("Surface stream interrupted")
        data.extend(part)
    return data


def frame(windows, linux, ident, close=False, magic=None, header=None):
    if header is None:
        header = exact(windows, HEADER.size)
    if magic is None:
        magic = bytes(header[:4])
        if magic not in (b"WZF1", b"WZN1"):
            raise ValueError("Invalid surface protocol")
    size = (0, 0) if close else (WIDTH, HEIGHT)
    if HEADER.unpack(header) != (magic, ident, *size, 0):
        raise ValueError("Invalid WZF1 reply")
    pixels = exact(windows, size[0] * size[1] * 4)
    linux.sendall(header + pixels)
    return magic


def keyframe(windows, linux, header, expected, count, *, editor=False):
    magic, ident, width, height, flags = HEADER.unpack(header)
    if (magic != b"WZA1" or ident != expected or flags != (0x100 | count)
            or not 1 <= width <= 960 or not 1 <= height <= 640
            or (editor and (width, height) != (WIDTH, HEIGHT))):
        raise ValueError("Invalid WZA1 initial window")
    label = exact(windows, 48)
    title = label.rstrip(b"\0")
    if not title or any(c < 32 or c > 126 for c in title):
        raise ValueError("Invalid WZA1 window label")
    pixels = exact(windows, width * height * 4)
    linux.sendall(header + label + pixels)
    return width, height


def applications(windows, linux, header):
    """Validate the bounded initial set before accepting input for any window."""
    count = HEADER.unpack(header)[4] & 0xff
    if not 1 <= count <= 4:
        raise ValueError("Invalid WZA1 window count")
    live = {}
    for expected in range(1, count + 1):
        if expected != 1:
            header = exact(windows, HEADER.size)
        live[expected] = keyframe(windows, linux, header, expected, count)
    return live


def application_reply(windows, linux, ident, size, count, close):
    header = exact(windows, HEADER.size)
    width, height = (0, 0) if close else size
    flags = (0x300 if close else 0x200) | count
    if HEADER.unpack(header) != (b"WZA1", ident, width, height, flags):
        raise ValueError("Invalid WZA1 reply")
    if close:
        linux.sendall(header)
        return
    rect = exact(windows, EVENT.size)
    x, y, w, h = EVENT.unpack(rect)
    if any((x, y, w, h)) and (not w or not h or x + w > width or y + h > height):
        raise ValueError("Invalid WZA1 patch bounds")
    pixels = exact(windows, w * h * 4)
    linux.sendall(header + rect + pixels)


def resize_reply(windows, linux, ident, current, requested):
    header = exact(windows, HEADER.size)
    fields = HEADER.unpack(header)
    if fields == (b"WZA1", ident, *current, 0x604):
        linux.sendall(header)
        return current
    if fields != (b"WZA1", ident, *requested, 0x504):
        raise ValueError("Invalid WZL2 resize reply")
    pixels = exact(windows, requested[0] * requested[1] * 4)
    linux.sendall(header + pixels)
    return requested


def exchange(linux, windows):
    # One request in flight. Backpressure stays in the socket queues, and no
    # bytes from the Linux guest reach Windows before the initial window set.
    header = exact(windows, HEADER.size)
    magic = bytes(header[:4])
    launcher = magic in (b"WZL1", b"WZL2", b"WZL3")
    resizable = set()
    view_only = set()
    apps = launcher or magic == b"WZA1"
    if launcher:
        if header not in (LAUNCH_HELLO, RESIZE_HELLO, LAB_HELLO):
            raise ValueError(f"Invalid {magic.decode()} launcher announcement")
        aliases = (1, 2, 3) if header == LAB_HELLO else (1, 2)
        linux.sendall(header)
        live = {}
    elif apps:
        live = applications(windows, linux, header)
    else:
        frame(windows, linux, 1, header=header)
        live = {1: (WIDTH, HEIGHT)}
        if magic == b"WZF1":
            frame(windows, linux, 2, magic=magic)
            live[2] = WIDTH, HEIGHT
    count = LAUNCH_SLOTS if launcher else len(live)
    print("WZF1_BRIDGE_CONNECTED", flush=True)
    with selectors.DefaultSelector() as selector:
        for peer in (windows, linux):
            selector.register(peer, selectors.EVENT_READ)
        while launcher or live:
            if any(key.fileobj is windows for key, _ in selector.select()):
                if launcher and not windows.recv(1):
                    return
                raise EOFError("Unexpected Windows data or disconnect")
            event = exact(linux, EVENT.size, allow_eof=launcher)
            if event is None:
                return
            ident, op, a, b = EVENT.unpack(event)
            if launcher and op == 4:
                if not 1 <= ident <= count or ident in live or a not in aliases or b:
                    raise ValueError(f"Invalid {magic.decode()} launch request")
            elif ident not in live:
                raise ValueError("Unknown or closed window")
            elif ident in view_only and op != 3:
                raise ValueError("Read-only Windows utility")
            elif not (
                ((apps or ident == 1) and op == 1 and (a in (8, 13) or 32 <= a <= 126) and b == 0)
                or ((apps or ident == 2) and op == 2 and a < live[ident][0] and b < live[ident][1])
                or (op == 3 and a == b == 0)
                or (op == 5 and ident in resizable and WIDTH <= a <= 1152 and HEIGHT <= b <= 640)
            ):
                raise ValueError("Invalid surface event")
            # A fragmented input event may have taken time to arrive.
            if apps and any(key.fileobj is windows for key, _ in selector.select(0)):
                raise EOFError("Unsolicited WZA1 reply or disconnect")
            windows.sendall(event)
            if op == 4:
                header = exact(windows, HEADER.size)
                if HEADER.unpack(header) == (b"WZA1", ident, 0, 0, 0x400 | count):
                    linux.sendall(header)
                else:
                    editor = magic in (b"WZL2", b"WZL3") and a == 1
                    live[ident] = keyframe(windows, linux, header, ident, count, editor=editor)
                    if editor:
                        resizable.add(ident)
                    if a == 3:
                        view_only.add(ident)
            elif op == 5:
                live[ident] = resize_reply(windows, linux, ident, live[ident], (a, b))
            elif apps:
                application_reply(windows, linux, ident, live[ident], count, op == 3)
            else:
                frame(windows, linux, ident, op == 3, magic)
            if op == 3:
                resizable.discard(ident)
                view_only.discard(ident)
                del live[ident]
        # Never wait for EOF from a persistent chardev. Reject an already
        # buffered payload on the last close, while allowing a clean EOF.
        if apps:
            for key, _ in selector.select(0):
                if key.fileobj.recv(1):
                    raise ValueError("Unexpected data after final WZA1 close")


def bridge(linux, windows):
    for path in (linux, windows):
        private(path)
    if linux.samefile(windows):
        raise ValueError("Expected distinct Linux and Windows sockets")
    with ExitStack() as stack:
        peers = []
        for path in (linux, windows):
            peer = stack.enter_context(socket.socket(socket.AF_UNIX))
            peer.settimeout(120)
            peer.connect(str(path))
            peers.append(peer)
        print("WZF1_BRIDGE_READY", flush=True)
        exchange(*peers)
        print("WZF1_BRIDGE_CLOSED", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("linux", type=Path)
    parser.add_argument("windows", type=Path)
    args = parser.parse_args()
    if sys.platform != "linux":
        parser.error("Use Linux with two private QEMU sockets")
    try:
        bridge(args.linux, args.windows)
    except (OSError, EOFError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
