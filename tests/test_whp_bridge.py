"""The isolated desktop can select a fixed app, never a path or a host command."""
import importlib.util
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "whp_bridge", Path(__file__).resolve().parents[1] / "scripts" / "whp.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


class Requests(unittest.TestCase):
    def test_bad_image_or_failed_boot_prevents_service_start(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            host = root / "host"
            images = root / "lib/kernelwiz"
            host.mkdir()
            images.mkdir(parents=True)
            for name in bridge.FILES:
                (host / name).write_bytes(name.encode())
                (images / name).write_bytes(name.encode())
            config = {"LAB": temp, "REAL_STAGE": temp, "OSWIZ_ACCEL": "whp"}
            with patch.dict(bridge.os.environ, config), patch.object(bridge, "HOST", host), \
                    patch.object(bridge, "launch", return_value=b"incomplete") as launch:
                (host / "linux.elf").write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "linux.elf"), bridge.bridge(root):
                    self.fail("mismatched app accepted")
                launch.assert_not_called()
                (host / "linux.elf").write_bytes(b"linux.elf")
                with self.assertRaisesRegex(RuntimeError, "self-test"), bridge.bridge(root):
                    self.fail("incomplete self-test accepted")
                launch.assert_called_once_with(["selftest"], host)
                self.assertFalse((root / "whp.sock").exists())

    def test_explicit_cpu_selection(self):
        with patch.object(bridge, "launch") as launch:
            with patch.dict(bridge.os.environ, OSWIZ_ACCEL="tcg"), bridge.bridge(None):
                launch.assert_not_called()
            with patch.dict(bridge.os.environ, OSWIZ_ACCEL="unknown"), \
                    self.assertRaisesRegex(ValueError, "Unknown guest CPU"), bridge.bridge(None):
                self.fail("unrecognized backend accepted")
            launch.assert_not_called()

    def test_allowed(self):
        for args in ("hash --jobs 1 message.txt empty.txt",
                     "hash --jobs 1 --algorithm sha256 message.txt empty.txt",
                     "hash --jobs 1 --algorithm sha256 hwz"):
            self.assertEqual(bridge.command(f"hwz {args}\n".encode()), ["hwz", *args.split()])
        for app in ("linux", "windows", "mac"):
            self.assertEqual(bridge.command((app + "\n").encode()), [app])
        for args in ("cal 2 2028", "seq 200", "factor 65535 2027"):
            request = f"busybox {args}\n".encode()
            self.assertEqual(bridge.command(request), ["busybox", *args.split()])

    def test_refused(self):
        for text in (b"hwz hash --jobs 1 /etc/passwd\n", b"hwz --help\n",
                     b"", b"linux", b"mac\r\n", b"linux\nwindows\n",
                     b"selftest\n", b"windows.exe\n", b"linux foo\n",
                     b"busybox\n", b"busybox sh\n", b"busybox seq 1;ls\n",
                     b"busybox seq 201\n", b"busybox seq 0\n", b"busybox seq 5 5\n",
                     b"busybox seq 1\x00\n", b"busybox cal 13 2028\n",
                     b"busybox factor 1 1 1 1 1 1 1 1 1\n", b"x" * 113):
            self.assertIsNone(bridge.command(text), text)

    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "Unix socket required")
    def test_bad_request_does_not_launch_or_block_the_next_one(self):
        with tempfile.TemporaryDirectory() as temp, socket.socket(socket.AF_UNIX) as server:
            endpoint = str(Path(temp) / "test.sock")
            server.bind(endpoint)
            server.listen(2)
            server.settimeout(.1)
            stop = threading.Event()
            trace = []
            reply = b"\r\nMODULE_DONE 0x100\r\n"
            with patch.object(bridge, "launch", return_value=reply) as launch:
                worker = threading.Thread(target=bridge.serve, args=(server, stop, trace))
                worker.start()
                try:
                    for command, expected in ((b"busybox sh\n", b""), (b"mac\n", reply)):
                        with socket.socket(socket.AF_UNIX) as connection:
                            connection.settimeout(4)
                            connection.connect(endpoint)
                            connection.sendall(command)
                            connection.shutdown(socket.SHUT_WR)
                            with connection.makefile("rb") as stream:
                                self.assertEqual(stream.read(), expected)
                finally:
                    stop.set()
                    worker.join(timeout=3)
                self.assertFalse(worker.is_alive())
                launch.assert_called_once_with(["mac"], bridge.HOST)
                self.assertEqual(trace, ["mac"])
