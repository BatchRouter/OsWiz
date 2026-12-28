"""Relay WZF1 or WZN1 between two private QEMU chardev sockets on Linux."""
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


def exact(peer, size):
    data = bytearray()
    while len(data) < size:
        part = peer.recv(size - len(data))
        if not part:
            raise EOFError("WZF1 stream interrupted")
        data.extend(part)
    return data


def frame(windows, linux, ident, close=False, magic=None):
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


def exchange(linux, windows):
    # One request in flight. Backpressure stays in the socket queues, and no
    # bytes from the Linux guest reach Windows before the initial window set.
    magic = frame(windows, linux, 1)
    live = {1}
    if magic == b"WZF1":
        frame(windows, linux, 2, magic=magic)
        live.add(2)
    print("WZF1_BRIDGE_CONNECTED", flush=True)
    with selectors.DefaultSelector() as selector:
        for peer in (windows, linux):
            selector.register(peer, selectors.EVENT_READ)
        while live:
            for key, _ in selector.select():
                if key.fileobj is windows:
                    raise EOFError("Unexpected Windows data or disconnect")
                event = exact(linux, EVENT.size)
                ident, op, a, b = EVENT.unpack(event)
                if ident not in live or not (
                    (ident == 1 and op == 1 and (a in (8, 13) or 32 <= a <= 126) and b == 0)
                    or (ident == 2 and op == 2 and a < WIDTH and b < HEIGHT)
                    or (op == 3 and a == b == 0)
                ):
                    raise ValueError("Invalid WZF1 event")
                windows.sendall(event)
                frame(windows, linux, ident, op == 3, magic)
                if op == 3:
                    live.remove(ident)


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
