"""Only fixed channels into the session's nested display may cross the bridge."""
from io import BytesIO
from pathlib import Path
import socket
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import guest_display as display


class Display(unittest.TestCase):
    def test_bad_requests(self):
        for op, channel, size in [(0, 0, 0), (1, 32, 0), (3, 0, 65537), (5, 1, 2), (6, 0, 0)]:
            data = BytesIO(struct.pack("<4I", op, channel, size, 0))
            with self.assertRaises(ValueError):
                display.request({}, None, data, BytesIO())
        with self.assertRaises(EOFError):
            display.request({}, None, BytesIO(struct.pack("<4I", 2, 0, 12, 0)), BytesIO())

    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "Private Unix sockets required")
    def test_guest_channel(self):
        with tempfile.TemporaryDirectory() as temp, socket.socket(socket.AF_UNIX) as server:
            path = Path(temp) / "X71"
            server.bind(str(path))
            server.listen()
            streams = {}

            def exchange(op, size=0, arg=0, data=b""):
                src = BytesIO(struct.pack("<4I", op, 31, size, arg) + data)
                dest = BytesIO()
                display.request(streams, path, src, dest)
                return struct.unpack("<i", dest.getvalue()[:4])[0], dest.getvalue()[4:]

            self.assertEqual(exchange(1), (0, b""))
            with server.accept()[0] as peer:
                peer.settimeout(1)
                self.assertEqual(exchange(2, 3, 0, b"xyz"), (3, b""))
                self.assertEqual(peer.recv(3), b"xyz")
                self.assertEqual(exchange(4, arg=1)[0], 0)
                peer.sendall(b"hello")
                self.assertEqual(exchange(4, arg=1)[0], 1)
                self.assertEqual(exchange(3, 2), (2, b"he"))
                self.assertEqual(exchange(3, 16), (3, b"llo"))
                self.assertEqual(exchange(5), (0, b""))
                self.assertFalse(streams)
                self.assertLess(exchange(3, 2)[0], 0)

    def test_mismatch_refused_before_listening(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / "xcalc").mkdir()
            (path / "xcalc/kernelwiz.bin").write_bytes(b"bad")
            (path / "kernelwiz.bin").write_bytes(b"trusted")
            with self.assertRaisesRegex(ValueError, "input mismatch"), display.bridge(path, path, path):
                self.fail("mismatched kernel accepted")
            self.assertFalse((path / "xcalc.sock").exists())
