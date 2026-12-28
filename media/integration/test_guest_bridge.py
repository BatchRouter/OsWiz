"""Private WZF1 socket fixtures. Never open a VM or connect to a real device."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest

import guest_bridge as wire
import native_windows


def sample(ident, close=False, magic=b"WZF1"):
    w, h = (0, 0) if close else (320, 176)
    return wire.HEADER.pack(magic, ident, w, h, 0) + bytes([ident]) * (w * h * 4)


@contextmanager
def pair():
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        paths = [Path(tmp) / name for name in ("linux", "windows")]
        listeners = []
        for path in paths:
            server = stack.enter_context(socket.socket(socket.AF_UNIX))
            server.bind(str(path))
            server.listen()
            server.settimeout(5)
            listeners.append(server)
        pool = stack.enter_context(ThreadPoolExecutor(1))
        result = pool.submit(wire.bridge, *paths)
        peers = [stack.enter_context(server.accept()[0]) for server in listeners]
        for peer in peers:
            peer.settimeout(5)
        yield *peers, result


@unittest.skipUnless(sys.platform == "linux", "Linux QEMU sockets")
class BridgeTests(unittest.TestCase):
    def test_one_notepad_window(self):
        with pair() as (linux, windows, result):
            packet = sample(1, magic=b"WZN1")
            windows.sendall(packet)
            self.assertEqual(wire.exact(linux, len(packet)), packet)
            for op, key in ((1, 65), (3, 0)):
                event = wire.EVENT.pack(1, op, key, 0)
                linux.sendall(event)
                self.assertEqual(wire.exact(windows, 8), event)
                packet = sample(1, op == 3, b"WZN1")
                windows.sendall(packet)
                self.assertEqual(wire.exact(linux, len(packet)), packet)
            result.result(5)

    def test_notepad_rejects_second_id_and_protocol_change(self):
        for ident in (1, 2):
            with pair() as (linux, windows, result):
                packet = sample(1, magic=b"WZN1")
                windows.sendall(packet)
                wire.exact(linux, len(packet))
                linux.sendall(wire.EVENT.pack(ident, 3, 0, 0))
                if ident == 1:
                    wire.exact(windows, 8)
                    windows.sendall(sample(1, True))
                with self.assertRaises(ValueError):
                    result.result(5)

    def test_fragmentation_order_and_independent_close(self):
        with pair() as (linux, windows, result):
            for ident in (1, 2):
                packet = sample(ident)
                windows.sendall(packet[:7])
                windows.sendall(packet[7:])
                self.assertEqual(wire.exact(linux, len(packet)), packet)
            for args in ((2, 3, 0, 0), (1, 1, 65, 0), (1, 3, 0, 0)):
                event = wire.EVENT.pack(*args)
                linux.sendall(event[:1])
                linux.sendall(event[1:])
                self.assertEqual(wire.exact(windows, 8), event)
                packet = sample(args[0], args[1] == 3)
                windows.sendall(packet)
                self.assertEqual(wire.exact(linux, len(packet)), packet)
            result.result(5)

    def test_no_forwarding_invalid_or_partial_frame(self):
        for packet, expected in ((sample(2)[:12], ValueError),
                                 (sample(1)[:42], EOFError)):
            with pair() as (linux, windows, result):
                windows.sendall(packet)
                windows.shutdown(socket.SHUT_WR)
                with self.assertRaises(expected):
                    result.result(5)
                self.assertEqual(linux.recv(1), b"")

    def test_no_forwarding_invalid_events(self):
        for args in ((1, 1, 27, 0), (2, 2, 320, 0), (3, 3, 0, 0)):
            with pair() as (linux, windows, result):
                for ident in (1, 2):
                    windows.sendall(sample(ident))
                    wire.exact(linux, len(sample(ident)))
                linux.sendall(wire.EVENT.pack(*args))
                with self.assertRaises(ValueError):
                    result.result(5)
                self.assertEqual(windows.recv(1), b"")

    def test_reject_shared_directories_or_identical_sockets(self):
        with tempfile.TemporaryDirectory() as tmp, socket.socket(socket.AF_UNIX) as server:
            path = Path(tmp) / "endpoint"
            server.bind(str(path))
            with self.assertRaisesRegex(ValueError, "distinct"):
                wire.bridge(path, path)
            os.chmod(tmp, 0o750)
            with self.assertRaisesRegex(ValueError, "private"):
                wire.bridge(path, path)

    @unittest.skipUnless(os.environ.get("OSWIZ_WIN32_FIXTURE"), "Explicit trusted control fixture")
    def test_windows_fixture_through_both_sockets(self):
        with pair() as (linux, windows, result):
            with native_windows.connected(windows, Path(os.environ["OSWIZ_WIN32_FIXTURE"])) as helper:
                def read(ident):
                    data = wire.exact(linux, len(sample(ident)))
                    self.assertEqual(data[:12], sample(ident)[:12])
                    return data
                initial = {i: read(i) for i in (1, 2)}
                for args in ((1, 1, 65, 0), (2, 2, 70, 42)):
                    ident = args[0]
                    linux.sendall(wire.EVENT.pack(*args))
                    self.assertNotEqual(read(ident), initial[ident])
                    linux.sendall(wire.EVENT.pack(ident, 3, 0, 0))
                    self.assertEqual(wire.exact(linux, 12), sample(ident, True))
                result.result(5)
                self.assertEqual(helper.wait(5), 0)
