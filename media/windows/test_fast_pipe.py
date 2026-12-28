import os
import socket
import struct
import threading
import unittest
from unittest.mock import Mock, patch

from fast_pipe import Bridge


def receive(peer, size):
    result = bytearray()
    while len(result) < size:
        part = peer.recv(size - len(result))
        if not part:
            raise EOFError("Early socket EOF")
        result.extend(part)
    return result


class PipeTests(unittest.TestCase):
    def setUp(self):
        self.ab, self.ba = os.pipe(), os.pipe()
        self.bridges = []
        self.sockets = []

    def endpoint(self, source, dest, stall=None):
        apps, peers = {}, {}
        for ch in range(1, 5):
            apps[ch], peers[ch] = socket.socketpair()
            self.sockets.append(apps[ch])
            apps[ch].settimeout(5)
        if stall:
            blocked, resume = stall
            peer = peers[3]

            def slow_delivery(data):
                blocked.set()
                resume.wait(5)
                peer.sendall(data)

            peers[3] = Mock(wraps=peer, sendall=slow_delivery)
        bridge = Bridge(source[0], dest[1], peers)
        self.bridges.append(bridge)
        bridge.start()
        return apps

    def tearDown(self):
        for bridge in self.bridges:
            bridge.stop()
        for app in self.sockets:
            app.close()
        for fd in (self.ab[1], self.ba[1], self.ab[0], self.ba[0]):
            if fd is not None:
                os.close(fd)

    def test_partial_io_and_half_close(self):
        read, write = os.read, os.write
        with patch("fast_pipe.os.read", lambda fd, n: read(fd, min(n, 3))), \
                patch("fast_pipe.os.write", lambda fd, data: write(fd, data[:2])):
            a = self.endpoint(self.ba, self.ab)
            b = self.endpoint(self.ab, self.ba)
            for ch in a:
                a[ch].sendall(bytes([ch]) * 257)
                a[ch].shutdown(socket.SHUT_WR)
            for ch in b:
                self.assertEqual(receive(b[ch], 257), bytes([ch]) * 257)
                self.assertEqual(b[ch].recv(1), b"")
                b[ch].sendall(b"response")
                self.assertEqual(receive(a[ch], 8), b"response")
            self.assertTrue(all(not bridge.done.is_set() for bridge in self.bridges))

    def test_busy_and_closed_peer_leave_other_channels_live(self):
        a = self.endpoint(self.ba, self.ab)
        blocked, resume = threading.Event(), threading.Event()
        b = self.endpoint(self.ab, self.ba, (blocked, resume))
        worker = threading.Thread(target=a[3].sendall, args=(b"x" * (4 << 20),), daemon=True)
        worker.start()
        self.assertTrue(blocked.wait(5))
        a[2].sendall(b"keyboard")
        self.assertEqual(receive(b[2], 8), b"keyboard")
        b[3].close()
        resume.set()
        worker.join(5)
        self.assertFalse(worker.is_alive())
        b[1].sendall(b"screen")
        self.assertEqual(receive(a[1], 6), b"screen")
        self.assertEqual(a[3].recv(1), b"")
        self.assertTrue(all(not bridge.done.is_set() for bridge in self.bridges))

    def test_duplex_many_windows(self):
        a = self.endpoint(self.ba, self.ab)
        b = self.endpoint(self.ab, self.ba)
        data = bytes(range(256)) * 16384
        streams = [(a[1], b[1], data), (b[1], a[1], data[::-1]), (b[3], a[3], data)]
        workers = []
        for source, _, payload in streams:
            worker = threading.Thread(target=source.sendall, args=(payload,), daemon=True)
            workers.append(worker)
            worker.start()
        for _, target, payload in streams:
            self.assertEqual(receive(target, len(payload)), payload)
        for worker in workers:
            worker.join(5)
            self.assertFalse(worker.is_alive())
        self.assertTrue(all(not bridge.done.is_set() for bridge in self.bridges))

    def check_end(self, payload, error):
        self.endpoint(self.ab, self.ba)
        bridge, = self.bridges
        if payload:
            os.write(self.ab[1], payload)
        os.close(self.ab[1])
        self.ab = (self.ab[0], None)
        self.assertTrue(bridge.done.wait(5))
        self.assertIsInstance(bridge.error, error)

    def test_clean_pipe_eof(self):
        self.check_end(b"", type(None))

    def test_truncated_header(self):
        self.check_end(b"\x01", EOFError)

    def test_truncated_payload(self):
        self.check_end(struct.pack("!BI", 1, 8) + b"x", EOFError)

    def test_bad_channel(self):
        self.check_end(struct.pack("!BI", 5, 0), ValueError)

    def test_large_length(self):
        self.check_end(struct.pack("!BI", 1, 65537), ValueError)

    def test_excess_credit(self):
        self.check_end(struct.pack("!BI", 1, 0xffffffff), ValueError)

    def test_data_after_fin(self):
        self.check_end(struct.pack("!BI", 1, 0) * 2, ValueError)

    def test_stop_leaves_fds_open(self):
        a = self.endpoint(self.ab, self.ba)
        bridge, = self.bridges
        bridge.stop()
        bridge.stop()
        self.assertTrue(bridge.done.is_set())
        self.assertIsNone(bridge.error)
        self.assertEqual(a[1].recv(1), b"")
        os.write(self.ba[1], b"x")
        self.assertEqual(os.read(self.ba[0], 1), b"x")
        os.write(self.ab[1], b"\0" * 5)


if __name__ == "__main__":
    unittest.main()
