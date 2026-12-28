"""Private full-duplex framing for matching OsWiz processes on binary pipes.

Each record is a channel byte and a big-endian uint32 length, then payload.
Zero is a directional FIN. The reserved CREDIT length returns half a window
of records. Each direction starts with a full window per channel. This lets a
slow socket apply backpressure without blocking the shared pipe reader.
"""
import os
import queue
import socket
import struct
import threading
from contextlib import suppress

_HEADER = struct.Struct("!BI")
_CHUNK = 64 * 1024
_WINDOW = 16
_CREDIT = 0xffffffff


class Bridge:
    """Own blocking socket endpoints, borrow raw binary reader/writer fds.

    done signals stop, pipe EOF or failure. Stop does not close or flush fds.
    The caller must unblock pending pipe I/O via the other end at teardown.
    """

    def __init__(self, reader: int, writer: int, peers: dict[int, socket.socket]):
        if not peers or not peers.keys() <= {1, 2, 3, 4}:
            raise ValueError("Expected private channels 1 through 4")
        self._reader = reader
        self._writer = writer
        self._peers = peers.copy()
        self._pending = {ch: queue.Queue(_WINDOW + 1) for ch in peers}
        self._credit = dict.fromkeys(peers, _WINDOW)
        self._condition = threading.Condition()
        self._next = self._serving = 0
        self.done = threading.Event()
        self.error = None

    def start(self):
        for ch in self._peers:
            self._spawn(self._send, ch)
            self._spawn(self._deliver, ch)
        self._spawn(self._receive)
        return self

    def _spawn(self, target, *args):
        def run():
            try:
                target(*args)
            except Exception as exc:
                self._finish(exc)

        threading.Thread(target=run, daemon=True, name=f"pipe-{target.__name__}").start()

    def stop(self):
        self._finish(None)

    def _finish(self, error):
        with self._condition:
            if self.done.is_set():
                return
            self.error = error
            self.done.set()
            self._condition.notify_all()
        for ch, peer in self._peers.items():
            with suppress(OSError):
                peer.shutdown(socket.SHUT_RDWR)
            with suppress(OSError):
                peer.close()
            with suppress(queue.Full):
                self._pending[ch].put_nowait(b"")

    def _write(self, ch, length, data=b""):
        # FIFO turns cover exactly one record, including partial writes. Never
        # hold the condition across pipe I/O, so stop and credits stay live.
        with self._condition:
            ticket = self._next
            self._next += 1
            self._condition.wait_for(lambda: self.done.is_set() or self._serving == ticket)
            if self.done.is_set():
                return
        remaining = memoryview(_HEADER.pack(ch, length) + data)
        while remaining and not self.done.is_set():
            count = os.write(self._writer, remaining)
            if not count:
                raise BrokenPipeError("Short private pipe write")
            remaining = remaining[count:]
        with self._condition:
            self._serving += 1
            self._condition.notify_all()

    def _send(self, ch):
        peer = self._peers[ch]
        while not self.done.is_set():
            try:
                data = peer.recv(_CHUNK)
            except OSError:
                data = b""
            if data:
                with self._condition:
                    self._condition.wait_for(lambda: self.done.is_set() or self._credit[ch])
                    if self.done.is_set():
                        return
                    self._credit[ch] -= 1
            self._write(ch, len(data), data)
            if not data:
                return

    def _read(self, size, *, header=False):
        data = os.read(self._reader, size)
        if len(data) == size or (header and not data):
            return data
        result = bytearray(data)
        while len(result) < size and not self.done.is_set():
            part = os.read(self._reader, size - len(result))
            if not part:
                raise EOFError("Truncated private pipe record")
            result.extend(part)
        return result

    def _receive(self):
        ended = set()
        while not self.done.is_set():
            header = self._read(_HEADER.size, header=True)
            if not header:
                self.stop()
                return
            ch, length = _HEADER.unpack(header)
            if ch not in self._peers:
                raise ValueError("Unknown private pipe channel")
            if length == _CREDIT:
                with self._condition:
                    self._credit[ch] += _WINDOW // 2
                    if self._credit[ch] > _WINDOW:
                        raise ValueError("Excess private pipe credit")
                    self._condition.notify_all()
                continue
            if ch in ended or length > _CHUNK:
                raise ValueError("Invalid private pipe record")
            if not length:
                ended.add(ch)
            self._pending[ch].put_nowait(self._read(length) if length else b"")

    def _deliver(self, ch):
        peer = self._peers[ch]
        delivered = 0
        closed = False
        while not self.done.is_set():
            data = self._pending[ch].get()
            if not data:
                with suppress(OSError):
                    peer.shutdown(socket.SHUT_WR)
                return
            if not closed:
                try:
                    peer.sendall(data)
                except OSError:
                    # Drain in-flight records even if the local consumer left.
                    closed = True
                    with suppress(OSError):
                        peer.shutdown(socket.SHUT_RDWR)
            delivered += 1
            if delivered == _WINDOW // 2:
                self._write(ch, _CREDIT)
                delivered = 0
