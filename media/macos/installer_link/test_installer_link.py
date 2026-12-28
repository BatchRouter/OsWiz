"""Synthetic local pipes and Unix sockets only. No SSH, displays or VM."""
import io
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import installer_offer as offer
import installer_receive as receive
from setup_mac import MacFeed, PREFIX, read_record


def packet(kind, data):
    return struct.pack("<cI", kind, len(data)) + data


START = packet(b"M", PREFIX + b'{"stage":"installing","progress":0.5,"message":"private"}\n')
DONE = packet(b"M", PREFIX + b'{"stage":"installed","progress":1}\n')
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", 960, 640) + b"\x1a\r\n\xff" * 10
VIDEO = packet(b"P", PNG)


class InstallerTests(unittest.TestCase):
    def test_viewer_rejects_bad_offers_without_starting_processes(self):
        with patch.object(receive.subprocess, "Popen") as start:
            for args, alias, session in (([], "alias", "a"*32),
                                         (["--mac-feed"], "bad alias", "a"*32),
                                         (["--mac-feed"], "alias", "no")):
                with self.assertRaises(ValueError):
                    receive.start_viewer(args, alias, session)
            start.assert_not_called()

    def test_viewer_routes_only_validated_records_and_closes_writer(self):
        token = "b"*32
        # A local helper stands in for SSH. Neither child starts a real guest.
        source = [sys.executable, "-IB", "-c",
                  "import sys; assert sys.stdin.buffer.readline().strip()==b'b'*32;"
                  f"sys.stdout.buffer.write({offer.READY + START + VIDEO + DONE!r})"]
        sink = [sys.executable, "-IB", "-c",
                "import sys; data=sys.stdin.buffer.read(); "
                "assert b'private' not in data and b'installed' in data and b'IHDR' in data",
                "--mac-feed"]
        with patch.object(receive, "command", return_value=source):
            with receive.start_viewer(sink, "alias", token) as vm:
                self.assertNotIn(token, vm.args)
                self.assertEqual(vm.wait(10), 0)
        feed = MacFeed()
        feed.consume(io.BytesIO())
        self.assertIn(b"disconnected", feed.status)

    def test_stalled_sender_exits_with_viewer(self):
        sender = [sys.executable, "-IB", "-c", "import time; time.sleep(60)"]
        viewer = [sys.executable, "-IB", "-c", "pass", "--mac-feed"]
        real = subprocess.Popen
        children = []
        def capture(*args, **kwargs):
            child = real(*args, **kwargs)
            children.append(child)
            return child
        with patch.object(receive, "command", return_value=sender), \
                patch.object(receive.subprocess, "Popen", side_effect=capture):
            with receive.start_viewer(viewer, "alias", "1"*32) as vm:
                self.assertEqual(vm.wait(10), 0)
                self.assertIsNotNone(children[0].wait(10))

    def test_strict_command(self):
        argv = receive.command("Mac-Lab")
        self.assertEqual(argv[-2:], ["Mac-Lab", "python3 -IB .oswiz-installer-feed.py read"])
        for flag in ("-oStrictHostKeyChecking=yes", "-oClearAllForwardings=yes",
                     "-oForwardAgent=no", "-oBatchMode=yes", "-oUpdateHostKeys=no", "-T"):
            self.assertIn(flag, argv)
        for alias in ("-oX", "user@host", "bad alias", "x;exit", "a\nb", ""):
            with self.assertRaises(ValueError):
                receive.command(alias)
        for token in ("../x", "a"*31, "a"*33, "Z"*32, "a"*32 + "\n"):
            with self.assertRaises(ValueError):
                offer.endpoint(token)

    def test_reject_files(self):
        with tempfile.TemporaryFile() as output, patch.object(receive.subprocess, "Popen") as start:
            with self.assertRaises(ValueError):
                receive.receive("Mac-Lab", "a"*32, output.fileno())
            start.assert_not_called()
            with self.assertRaises(ValueError):
                offer.offer(output.fileno())
            with self.assertRaises(ValueError):
                offer.read_session(io.BytesIO(), output.fileno())

    def test_native_pipe(self):
        body = offer.READY + VIDEO + START + VIDEO + DONE + VIDEO
        fake = [sys.executable, "-IB", "-c",
                "import sys; assert sys.stdin.buffer.readline() == b'a'*32+b'\\n'; "
                "sys.stdout.buffer.write(bytes.fromhex(sys.argv[1]))", body.hex()]
        read, write = os.pipe()
        with os.fdopen(read, "rb") as source:
            try:
                with patch.object(receive, "command", return_value=fake):
                    receive.receive("mock", "a"*32, write)
            finally:
                os.close(write)
            data = source.read()
        self.assertNotIn(b"private", data)
        stream = io.BytesIO(data)
        self.assertEqual(read_record(stream), (b"M", {"stage": "installing", "progress": .5}))
        self.assertEqual(read_record(stream), (b"P", PNG))
        self.assertEqual(read_record(stream), (b"M", {"stage": "installed", "progress": 1}))
        self.assertIsNone(read_record(stream))
        feed = MacFeed()
        feed.consume(io.BytesIO(data))
        self.assertIn(b"installed", feed.status)
        self.assertIsNone(feed.frame)

    def test_fail_closed(self):
        for body in (b"banner", offer.READY, offer.READY + START,
                     offer.READY + START + VIDEO[:-1], offer.READY + b"P" + b"\xff"*4,
                     offer.READY + packet(b"M", PREFIX + b'{"stage":"fake","progress":1}')):
            with self.assertRaises((ValueError, ConnectionError)), patch.object(
                    receive.os, "write", side_effect=lambda _, x: min(3, len(x))):
                receive.transfer(io.BytesIO(body), 1)

    @unittest.skipUnless(os.name == "posix", "Apple helper needs POSIX sockets")
    def test_one_reader(self):
        root = str(Path(__file__).resolve().parent)
        cmd = [sys.executable, "-IB", "-c",
               "import sys; sys.path.insert(0,sys.argv[1]); import installer_offer; installer_offer.offer(0)", root]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE) as sender:
            try:
                token = sender.stderr.readline().split()[-1].decode()
                path = offer.endpoint(token)
                offer.check(path)
                request = io.BytesIO(token.encode() + b"\n")
                read, write = os.pipe()
                with os.fdopen(read, "rb") as source, os.fdopen(write, "wb") as target:
                    from concurrent.futures import ThreadPoolExecutor
                    with ThreadPoolExecutor(1) as pool:
                        result = pool.submit(offer.read_session, request, target.fileno())
                        self.assertEqual(source.read(len(offer.READY)), offer.READY)
                        self.assertFalse(path.exists())
                        sender.stdin.write(START + VIDEO + DONE)
                        sender.stdin.close()
                        result.result(5)
                        target.close()
                        self.assertEqual(source.read(), START + VIDEO + DONE)
                self.assertEqual(sender.wait(5), 0)
                self.assertFalse(path.parent.exists())
            finally:
                if sender.poll() is None:
                    sender.kill()


if __name__ == "__main__":
    unittest.main()
