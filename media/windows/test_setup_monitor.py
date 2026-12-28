import io
import json
import socket
import struct
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import setup_monitor
import setup_host
import whpx


class Stream(io.BytesIO):
    sendall = io.BytesIO.write


class Tests(unittest.TestCase):
    def setUp(self):
        self.data = dict(mode="disposable", name="Test Owner", locale="sv-SE",
                         keyboard="en-GB", timezone="UTC")

    def test_explicit_option(self):
        self.assertIsNone(setup_monitor.read_profile(b'{"mode":"preview"}'))
        for data in ({}, dict(self.data, password="hidden"), dict(self.data, mode="install"),
                     dict(self.data, disk="C:"), dict(self.data, locale="bogus")):
            with self.assertRaises(ValueError):
                setup_monitor.read_profile(json.dumps(data))

    def test_no_disk_in_preview(self):
        monitor = setup_monitor.Monitor(None, Stream())
        with self.assertRaises(ValueError):
            monitor.configure([], Path("."), {"profile": "tiny11"})

    def test_only_disposable(self):
        data = setup_monitor.read_profile(json.dumps(self.data))
        stream = Stream()
        monitor = setup_monitor.Monitor(data, stream)
        command = whpx.setup("qemu", Path("test.iso"), 0, 2048)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with patch.object(setup_monitor, "sparse_disk") as create:
                monitor.configure(command, folder, {"profile": "tiny11", "locale": "en-US",
                                                    "index": 1, "slim": False})
                create.assert_called_once_with(folder / "test.raw")
                answer = (folder / "answer.img").read_bytes()
                self.assertIn(b"Test Owner", answer)
                self.assertNotIn(b"AcceptEula", answer)
                self.assertNotIn(b"Password", answer)
                self.assertNotIn(b"Test Owner", stream.getvalue())
                with self.assertRaises(FileExistsError):
                    monitor.configure(command, folder, {"profile": "tiny11", "locale": "en-US",
                                                        "index": 1, "slim": False})
        self.assertIn("ide-hd,bus=ide.0,drive=test", command)
        self.assertEqual(command[command.index("-nic")+1], "none")
        self.assertNotIn("Test Owner", str(command))

    def test_frame_bound(self):
        with self.assertRaises(ValueError):
            setup_monitor.Monitor(None, Stream()).send(b"P", bytes(8388609))

    def test_guest_channel(self):
        class Desktop:
            class vm:
                @staticmethod
                def poll():
                    return None

        guest, host = socket.socketpair()
        with guest, host:
            guest.settimeout(2)
            host.settimeout(2)
            guest.sendall(b'{"mode":"preview"}\n')
            self.assertIsNone(setup_monitor.read_profile(setup_host.request(host, Desktop())))
            monitor = setup_monitor.Monitor(None, host)
            monitor.report(2, "Ready")
            stream = guest.makefile("rb")
            with stream:
                kind, length = struct.unpack("<cI", stream.read(5))
                self.assertEqual(kind, b"S")
                self.assertEqual(json.loads(stream.read(length)), {"step": 2, "message": "Ready"})
            guest.sendall(b"z" * 4097)
            with self.assertRaises(ValueError):
                setup_host.request(host, Desktop())
