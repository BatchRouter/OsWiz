"""Use local processes and synthetic pipes. Never invoke SSH, a guest or a display."""
import io
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import handoff
import receive


def local(code):
    return [sys.executable, "-B", "-c",
            "import sys; sys.path.insert(0,sys.argv[1]); import handoff; " + code,
            str(Path(__file__).resolve().parent)]


def frames():
    # Include line endings, Ctrl-Z and invalid UTF-8. Exceed pipe capacity.
    pixels = b"\r\n\x1a\xff" * (320 * 240)
    key = receive.HEADER.pack(b"WZM1", 42, 3, 1, 0, 0, 320, 240, 0, 0, 320, 240, 1)
    close = receive.HEADER.pack(b"WZM1", 42, 3, 2, *([0] * 8), 4)
    return key + pixels + close


class CommandTests(unittest.TestCase):
    def test_window_picker_keeps_the_offer_private(self):
        session = "b" * 32
        prefix = receive.HEADER.pack(b"WZM1", 42, 3, 1, 0, 0, 1, 1, 0, 0, 1, 1, 1)
        wire = prefix + b"\r\n\x1a\xff" + frames()[-receive.HEADER.size:]
        sender = local("assert sys.stdin.buffer.readline() == b'b'*32+b'\\n'; "
                       "sys.stdout.buffer.write(handoff.READY + bytes.fromhex(sys.argv[2]))") + [wire.hex()]
        sink = local("assert sys.stdin.buffer.read() == bytes.fromhex(sys.argv[2])") + [
            wire.hex(), "--inside-oswiz", "--mac-apps"]
        with patch.object(receive, "command", return_value=sender):
            with receive.start_viewer(sink, "alias", session) as vm:
                self.assertNotIn(session, vm.args)
                self.assertEqual(vm.wait(10), 0)

    def test_no_mixed_or_invalid_viewer(self):
        with patch.object(subprocess, "Popen") as start:
            for args, alias, session in ((["--mac-feed"], "mac", "a"*32),
                                         (["--mac-apps", "--inside-oswiz", "--mac-buttons"], "mac", "a"*32),
                                         (["--mac-apps"], "mac", "a"*32),
                                         (["--mac-apps", "--inside-oswiz"], "bad alias", "a"*32),
                                         (["--mac-apps", "--inside-oswiz"], "mac", "bad")):
                with self.assertRaises(ValueError):
                    receive.start_viewer(args, alias, session)
            start.assert_not_called()

    def test_native_binary_pipe(self):
        small = receive.HEADER.pack(b"WZM1", 42, 3, 1, 0, 0, 1, 1, 0, 0, 1, 1, 1)
        small += b"\r\n\x1a\xff" + frames()[-40:]
        child = local("assert sys.stdin.buffer.readline() == b'a'*32+b'\\n'; "
                      "sys.stdout.buffer.write(handoff.READY + bytes.fromhex(sys.argv[2]))") + [small.hex()]
        read, write = os.pipe()
        with os.fdopen(read, "rb") as source:
            try:
                with patch.object(receive, "command", return_value=child):
                    receive.receive("mock", "a"*32, write)
            finally:
                os.close(write)
            self.assertEqual(source.read(), small)

    def test_constant_remote_command(self):
        argv = receive.command("Mac-Lab")
        self.assertEqual(argv[-2:], ["Mac-Lab", "python3 -IB .oswiz-window-feed.py read"])
        for option in ("-oStrictHostKeyChecking=yes", "-oClearAllForwardings=yes",
                       "-oForwardAgent=no", "-oBatchMode=yes", "-oUpdateHostKeys=no", "-T"):
            self.assertIn(option, argv)
        for bad in ("-p", "user@host", "bad alias", "x;exit", "a\nb", "$(pwd)", "../a", ""):
            with self.assertRaises(ValueError):
                receive.command(bad)
        for bad in ("../x", "a"*31, "a"*33, "Z"*32, "a"*32 + "\n"):
            with self.assertRaises(ValueError):
                handoff.endpoint(bad)
        with self.assertRaises(ValueError):
            handoff.read_request(io.BytesIO(b"x"*50), 1)

    def test_file_refusal(self):
        with tempfile.TemporaryFile() as output, patch.object(receive.subprocess, "Popen") as start:
            with self.assertRaises(ValueError):
                receive.receive("Mac-Lab", "a"*32, output.fileno())
            start.assert_not_called()
            with self.assertRaises(ValueError):
                handoff.offer(output.fileno())
            with self.assertRaises(ValueError):
                handoff.read_session("a"*32, output.fileno())

    def test_abrupt_and_invalid_streams(self):
        good = frames()
        for body in (b"login banner", b"", b"WZB1" + good[4:], good[:9], good[:-1], good[:-40]):
            with self.subTest(length=len(body)), patch.object(receive.os, "write", side_effect=lambda _, x: len(x)):
                with self.assertRaises((ValueError, ConnectionError)):
                    receive.transfer(io.BytesIO(handoff.READY + body), 1)
        with self.assertRaisesRegex(ValueError, "handshake"):
            receive.transfer(io.BytesIO(b"login banner\n" + handoff.READY + good), 1)


@unittest.skipUnless(os.name == "posix", "The socket endpoint runs on the Mac")
class LocalHandoffTests(unittest.TestCase):
    def start_offer(self):
        code = "\ntry: handoff.offer(0)\nexcept (OSError,ValueError) as e: sys.exit(str(e))"
        proc = subprocess.Popen(local(code), stdin=subprocess.PIPE, stderr=subprocess.PIPE)

        def finish():
            if proc.poll() is None:
                proc.kill()
            proc.wait(5)
            proc.stdin.close()
            proc.stderr.close()

        self.addCleanup(finish)
        self.assertTrue(select.select([proc.stderr], [], [], 30)[0])
        first = proc.stderr.readline().decode("ascii")
        self.assertTrue(first.startswith("Window session ID: "), first)
        session = first.split()[-1]
        path = handoff.endpoint(session)
        handoff.private(path)
        return proc, session, path

    def test_one_use_end_to_end(self):
        proc, session, path = self.start_offer()
        sample = frames()
        read, write = os.pipe()

        def send():
            proc.stdin.write(sample[:1])
            proc.stdin.flush()
            proc.stdin.write(sample[1:])
            proc.stdin.close()

        with os.fdopen(read, "rb") as source, ThreadPoolExecutor(max_workers=2) as pool:
            output = pool.submit(source.read)
            writer = pool.submit(send)
            try:
                # The replacement process runs the real Mac read routine over
                # local stdin/stdout pipes only. No OpenSSH executable is run.
                with patch.object(receive, "command", return_value=local("handoff.read_request(sys.stdin.buffer,1)")):
                    receive.receive("mock", session, write)
            finally:
                os.close(write)
            writer.result(5)
            self.assertEqual(output.result(5), sample)
            self.assertEqual(proc.wait(20), 0)
        self.assertFalse(path.parent.exists())
        with socket.socket(socket.AF_UNIX) as second, self.assertRaises(OSError):
            second.connect(str(path))

    def test_source_disappears_before_connection(self):
        proc, _, path = self.start_offer()
        proc.stdin.close()
        self.assertNotEqual(proc.wait(20), 0)
        self.assertIn(b"launcher closed", proc.stderr.read())
        self.assertFalse(path.parent.exists())

    def test_reader_disconnect_and_reverse_bytes(self):
        for reverse in (False, True):
            proc, _, path = self.start_offer()
            with socket.socket(socket.AF_UNIX) as reader:
                reader.connect(str(path))
                if reverse:
                    reader.sendall(b"WZB1")
            self.assertNotEqual(proc.wait(20), 0)
            self.assertIn(b"reader disconnected", proc.stderr.read())
            self.assertFalse(path.parent.exists())

    def test_public_and_linked_endpoints(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp, socket.socket(socket.AF_UNIX) as server:
            path = Path(tmp) / "window"
            server.bind(str(path))
            path.chmod(0o600)
            handoff.private(path)
            alias = path.with_name("link")
            alias.symlink_to(path)
            with self.assertRaises(ValueError):
                handoff.private(alias)
            path.chmod(0o666)
            with self.assertRaises(ValueError):
                handoff.private(path)
            path.chmod(0o600)
            path.parent.chmod(0o755)
            with self.assertRaises(ValueError):
                handoff.private(path)


if __name__ == "__main__":
    unittest.main()
