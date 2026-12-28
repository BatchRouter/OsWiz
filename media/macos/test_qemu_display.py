"""Synthetic local QMP only. No monitor, Mac or guest account required."""
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import qemu_display as sender

FRAME = b"P6\n2 1\n255\n\x11\x22\x33\x55\x66\x77"


class ProtocolTests(unittest.TestCase):
    def test_bad_monitor_responses(self):
        for bad in (b"", b"[]\n", b"{}\n", b"{}\r", b"{bad}\n", b" " * 65536 + b"\n",
                    b'{"error": {}, "id": 2}\n', b'{"return":{},"id":1}\n',
                    b'{"event":"STOP"}\n' * 128):
            with self.subTest(bad=bad[:25]), self.assertRaises(ValueError):
                sender.exchange(Mock(), io.BytesIO(bad), {"execute": "screendump", "id": 2})


@unittest.skipUnless(sys.platform == "linux" and os.getuid() != 0, "regular Linux account")
class DisplayTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.endpoint = self.folder / "screen"
        self.sock = socket.socket(socket.AF_UNIX)
        self.addCleanup(self.sock.close)
        self.sock.bind(str(self.endpoint))
        self.sock.settimeout(4)
        self.sock.listen(1)
        r, w = os.pipe()
        self.output = os.fdopen(w, "wb")
        self.input = os.fdopen(r, "rb")
        self.addCleanup(self.output.close)
        self.addCleanup(self.input.close)

    def test_display_updates_and_removal(self):
        paths, requests = [], []

        def monitor():
            with self.sock.accept()[0] as s, s.makefile("rb") as reader:
                s.settimeout(4)
                s.sendall(b'{"QMP":{}}\r\n')
                for i in range(3):
                    req = json.loads(reader.readline())
                    requests.append(req)
                    if i:
                        path = Path(req["arguments"]["filename"])
                        paths.append(path)
                        if path.exists():
                            return
                        path.write_bytes(FRAME)
                    s.sendall(b'{"event":"RESUME"}\r\n')
                    s.sendall(json.dumps({"return": {}, "id": i}).encode() + b"\r\n")

        worker = threading.Thread(target=monitor)
        worker.start()
        try:
            with patch.object(sender.time, "sleep") as pause:
                sender.send(self.endpoint, self.output, 2, 1)
            pause.assert_called_once_with(1)
        finally:
            worker.join(6)
        self.output.close()
        self.assertEqual(self.input.read(), FRAME * 2)
        self.assertEqual([r["execute"] for r in requests], ["qmp_capabilities", "screendump", "screendump"])
        self.assertEqual([r["id"] for r in requests], [0, 1, 2])
        for path in paths:
            self.assertEqual(path.parent.parent, Path("/dev/shm"))
            self.assertFalse(path.parent.exists())

    def test_private_socket_pipe_and_bounded_session(self):
        for frames, interval in ((0, 1), (1201, 1), (1, 0), (1, 31)):
            with self.assertRaises(ValueError):
                sender.send(self.endpoint, self.output, frames, interval)
        with tempfile.TemporaryFile() as f, self.assertRaises(ValueError):
            sender.send(self.endpoint, f, 1, 1)
        alias = self.folder / "alias"
        alias.symlink_to(self.endpoint)
        with self.assertRaises(ValueError):
            sender.send(alias, self.output, 1, 1)
        self.folder.chmod(0o750)
        with self.assertRaises(ValueError):
            sender.send(self.endpoint, self.output, 1, 1)

    def test_unexpected_images(self):
        path = self.folder / "test.ppm"
        for data in (b"", FRAME[:-1], FRAME + b"x", FRAME.replace(b"2 1", b"5000 1"),
                     b"P3\n2 1\n255\n123456", FRAME.replace(b"255", b"254")):
            path.write_bytes(data)
            with self.assertRaises(ValueError):
                sender.ppm(path)
        path.write_bytes(FRAME)
        alias = self.folder / "link"
        alias.symlink_to(path)
        with self.assertRaises(OSError):
            sender.ppm(alias)
        os.link(path, self.folder / "second")
        with self.assertRaises(ValueError):
            sender.ppm(path)
