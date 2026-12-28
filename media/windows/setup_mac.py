"""Receive an explicitly supplied, local, read-only Mac restore feed."""
import json
import os
import stat
import struct
import threading

PREFIX = b"OSWIZ_MAC_EVENT "
STAGES = {"installing", "installed", "setup", "running", "stopped", "failed"}


def read_record(stream):
    header = stream.read(5)
    if not header:
        return None
    if len(header) != 5:
        raise ValueError("Incomplete Mac feed header")
    kind, length = struct.unpack("<cI", header)
    if not 0 < length <= {b"M": 512, b"P": 4 << 20}.get(kind, 0):
        raise ValueError("Invalid Mac feed frame")
    data = stream.read(length)
    if len(data) != length:
        raise ValueError("Incomplete Mac feed frame")
    if kind == b"M":
        if not data.startswith(PREFIX):
            raise ValueError("Expected a Mac installer event")
        meta = json.loads(data[len(PREFIX):])
        if not isinstance(meta, dict) or meta.get("stage") not in STAGES or (
                type(meta.get("progress")) not in (int, float) or not 0 <= meta["progress"] <= 1):
            raise ValueError("Invalid Mac progress")
        # No text, filename, user or arbitrary metadata supplied by another host is forwarded.
        return kind, {k: meta[k] for k in ("stage", "progress")}
    if not data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") or len(data) < 33:
        raise ValueError("Expected PNG")
    width, height = struct.unpack(">II", data[16:24])
    if not 0 < width <= 960 or not 0 < height <= 640:
        raise ValueError("Mac frame exceeds display limit")
    return kind, data


class MacFeed:
    def __init__(self):
        self.guard = threading.Lock()
        self.status = self.frame = None
        self.installing = False
        self.waiting = False

    def start(self, stream):
        if not stat.S_ISFIFO(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Mac feed requires an explicit local pipe")
        # The worker may be waiting in a blocking read during VM shutdown.
        # Avoid holding Python's shared buffered input lock at interpreter exit.
        private = os.fdopen(os.dup(stream.fileno()), "rb")
        threading.Thread(target=self.consume, args=(private,), daemon=True).start()

    def consume(self, stream):
        seen = False
        try:
            with stream:
                while item := read_record(stream):
                    kind, data = item
                    with self.guard:
                        if kind == b"M":
                            seen = True
                            self.status = PREFIX + json.dumps(data).encode() + b"\n"
                            self.installing = data["stage"] == "installing"
                            if not self.installing:
                                self.frame = None
                        elif self.installing:
                            # Backpressure is independent of the Windows frame channel.
                            self.frame = data
            self.close(force=not seen)
        except (OSError, ValueError, TypeError, RecursionError):
            self.close(force=True)

    def close(self, force=False):
        with self.guard:
            self.frame = None
            if self.installing or force:
                self.status = b"OSWIZ_MAC_EVENT " + b'{"stage":"disconnected","progress":0}\n'
            self.installing = False

    def flush(self, monitor):
        with self.guard:
            status, self.status = self.status, None
            frame = None
            if not self.waiting and self.frame:
                frame, self.frame = self.frame, None
                self.waiting = True
        if status:
            monitor.send(b"M", status)
        if frame:
            monitor.send(b"A", frame)
