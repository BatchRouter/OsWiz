"""Local transports only. Set OSWIZ_WIN32_FIXTURE to test a trusted host.rs build."""
import hashlib
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import unittest

import native_windows as client


class SurfaceTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32" and os.environ.get("TEST_QEMU"),
                         "Requires Windows and a trusted local TEST_QEMU path")
    def test_windows_local_peer(self):
        args = [os.environ["TEST_QEMU"], "-no-user-config", "-nodefaults", "-S",
                "-m", "64", "-display", "none", "-monitor", "none", "-nic", "none",
                "-accel", "tcg", "-chardev", "placeholder", "-serial", "chardev:windows"]
        with client.windows_listener(args) as server, subprocess.Popen(args) as vm:
            try:
                with client.windows_connect(server, vm) as wire:
                    self.assertEqual(wire.getpeername()[0], "127.0.0.1")
                    self.assertEqual(server.fileno(), -1)
            finally:
                if vm.poll() is None:
                    vm.terminate()
                    vm.wait(timeout=10)

    def test_positions(self):
        lines = ["KWL_SURFACE_FRAME id=1 x=17 y=20 width=320 height=176 checksum=abcd1010",
                 "KWL_SURFACE_FRAME id=2 x=99 y=37 width=320 height=176 checksum=8888abcd",
                 "KWL_SURFACE_FRAME id=1 x=-2 y=19 width=320 height=176 checksum=0000abcd"]
        self.assertEqual(client.frames("\n".join(lines)), {1: (-2, 19, "0000abcd"), 2: (99, 37, "8888abcd")})

    def test_pins(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "fixture"
            sample.write_bytes(b"fixture")
            good = hashlib.sha256(b"fixture").hexdigest()
            self.assertEqual(client.pinned(sample, good), sample.absolute())
            for expected in [good[:-1], "0" * 64, ""]:
                with self.assertRaises(ValueError):
                    client.pinned(sample, expected)
            sample.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                client.pinned(sample, good)

    @unittest.skipUnless(sys.platform == "linux" and os.environ.get("OSWIZ_WIN32_FIXTURE"),
                         "Use WSL with the local Windows control fixture")
    def test_native_round_trip(self):
        def read_frame(link):
            header = link.read(12)
            self.assertEqual(len(header), 12)
            tag, ident, w, h, reserved = struct.unpack("<4sHHHH", header)
            self.assertEqual((tag, reserved), (b"WZF1", 0))
            self.assertIn((w, h), [(0, 0), (320, 176)])
            data = link.read(w * h * 4)
            self.assertEqual(len(data), w * h * 4)
            return ident, data

        def event(link, *args):
            link.write(struct.pack("<HHHH", *args))
            link.flush()
            return read_frame(link)

        with tempfile.TemporaryDirectory(dir="/tmp") as tmp, socket.socket(socket.AF_UNIX) as server:
            path = Path(tmp) / "private"
            server.bind(str(path))
            server.listen(1)
            server.settimeout(10)
            host = Path(os.environ["OSWIZ_WIN32_FIXTURE"]).absolute()
            link = socket.socket(socket.AF_UNIX)
            self.addCleanup(link.close)
            link.connect(str(path))
            with client.connected(link, host) as helper:
                peer, _ = server.accept()
                peer.settimeout(15)
                with peer, peer.makefile("rwb") as stream:
                    edit, listing = read_frame(stream), read_frame(stream)
                    self.assertEqual((edit[0], listing[0]), (1, 2))
                    self.assertNotEqual(edit[1], listing[1])
                    typed = event(stream, 1, 1, 87, 0)
                    self.assertEqual(typed[0], 1)
                    self.assertNotEqual(typed[1], edit[1])
                    self.assertEqual(event(stream, 1, 1, 8, 0), edit)
                    self.assertEqual(event(stream, 1, 3, 0, 0), (1, b""))
                    selected = event(stream, 2, 2, 70, 42)
                    self.assertEqual(selected[0], 2)
                    self.assertNotEqual(selected[1], listing[1])
                    self.assertEqual(event(stream, 2, 3, 0, 0), (2, b""))
                    self.assertEqual(helper.wait(timeout=15), 0)
