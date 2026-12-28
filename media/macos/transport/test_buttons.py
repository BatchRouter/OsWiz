"""Offline button handoff checks. Only local pipes, Unix sockets and synthetic records."""
from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import buttons


def key(seq=1, wid=3, w=2, h=1):
    return buttons.HEADER.pack(b"WZM1", 42, wid, seq, -2, 4, w, h, 0, 0, w, h, 1) + b"\r\n\xff\x00" * (w * h)


def close(seq=2, wid=3):
    return buttons.HEADER.pack(b"WZM1", 42, wid, seq, *([0] * 8), 4)


def click(seq=1, wid=3, x=1, y=0, pid=42):
    return buttons.BUTTON.pack(b"WZB1", pid, wid, seq, x, y)


def exact(pipe, size):
    value = bytearray()
    while len(value) < size:
        if not select.select([pipe], [], [], 5)[0]:
            raise TimeoutError("Missing synthetic output")
        part = os.read(pipe.fileno(), size - len(value))
        if not part:
            raise EOFError("Early synthetic EOF")
        value.extend(part)
    return bytes(value)


def start(stack, code, fds=()):
    argv = [sys.executable, "-IB", "-c",
            "import sys; sys.path.insert(0,sys.argv[1]); import buttons; "
            "buttons.WAIT=buttons.IDLE=buttons.STALL=5; " + code,
            str(Path(__file__).resolve().parent)]
    child = stack.enter_context(subprocess.Popen(
        argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        pass_fds=fds, bufsize=0))
    stack.callback(child.kill)
    return child


@contextmanager
def pair(extra=b""):
    with ExitStack() as stack:
        read, write = os.pipe()
        sink = stack.enter_context(os.fdopen(read, "rb", buffering=0))
        with os.fdopen(write, "wb"):
            sender = start(stack, f"buttons.offer(0, {write})", (write,))
        prefix = b"Button session ID: "
        message = exact(sender.stderr, len(prefix) + 33)
        assert message.startswith(prefix) and message.endswith(b"\n")
        session = message[len(prefix):-1]
        path = buttons.endpoint(session.decode())
        stack.callback(lambda: path.parent.exists() and path.parent.rmdir())
        stack.callback(path.unlink, missing_ok=True)
        reader = start(stack, "buttons.read_request()")
        reader.stdin.write(session[:4])
        reader.stdin.write(session[4:] + b"\n" + extra)
        assert exact(reader.stdout, len(buttons.READY)) == buttons.READY
        yield sender, reader, sink, path


@unittest.skipUnless(os.name == "posix", "POSIX private pipes")
class ButtonTests(unittest.TestCase):
    def test_namespace_and_raw_request(self):
        self.assertEqual(buttons.READY, b"OSWIZ-BUTTONS-1\n")
        self.assertEqual(buttons.endpoint("a" * 32), Path("/tmp/oswiz-wzb-" + "a" * 32 + "/buttons"))
        for bad in ("A"*32, "f"*31, "f"*33, "a"*32+"\n", "../"+"b"*29, "g"*32, ""):
            with self.assertRaises(ValueError):
                buttons.endpoint(bad)
        for data in (b"", b"a\n", b"a"*32+b"\r\n", b"a"*33, b"\xff"*32+b"\n"):
            with self.subTest(data), ExitStack() as stack:
                reader = start(stack, "buttons.read_request()")
                self.assertEqual(reader.communicate(data, timeout=5)[0], b"")
                self.assertNotEqual(reader.returncode, 0)

    def test_refuse_files_wrong_direction_and_shared_socket(self):
        read, write = os.pipe()
        with os.fdopen(read, "rb"), os.fdopen(write, "wb"), tempfile.TemporaryFile() as output:
            for a, b in ((read, output.fileno()), (output.fileno(), write), (write, read), (read, read)):
                with self.assertRaises(ValueError):
                    buttons.offer(a, b)
                with self.assertRaises(ValueError):
                    buttons.read_request(a, b)
            self.assertEqual(output.tell(), 0)
        with tempfile.TemporaryDirectory() as tmp, socket.socket(socket.AF_UNIX) as server:
            path = Path(tmp) / "socket"
            server.bind(str(path))
            path.chmod(0o600)
            buttons.private(path)
            path.chmod(0o660)
            with self.assertRaises(ValueError):
                buttons.private(path)
            path.chmod(0o600)
            path.parent.chmod(0o750)
            with self.assertRaises(ValueError):
                buttons.private(path)
            path.parent.chmod(0o700)
            other = path.parent / "other"
            other.symlink_to(path)
            with self.assertRaises(ValueError):
                buttons.private(other)

    def test_one_use_large_frame_replay_and_simultaneous_close(self):
        with pair() as (sender, reader, sink, path):
            self.assertFalse(path.exists())
            frame = key(w=320, h=240)
            for offset in range(0, len(frame), 2048):
                sender.stdin.write(frame[offset:offset+2048])
            self.assertEqual(exact(reader.stdout, len(frame)), frame)
            for packet in (click(pid=7), click(wid=8), click(seq=2), click(x=320), click(y=240)):
                reader.stdin.write(packet)
            valid = click(x=319, y=239)
            reader.stdin.write(valid[:7])
            reader.stdin.write(valid[7:] + valid)
            self.assertEqual(exact(sink, 20), valid)
            self.assertFalse(select.select([sink], [], [], 0.1)[0])
            sender.stdin.write(close())
            sender.stdin.close()
            sink.close()
            self.assertEqual(exact(reader.stdout, 40), close())
            for child in (sender, reader):
                self.assertEqual(child.wait(5), 0, child.stderr.read())
                self.assertEqual(child.stdout.read(), b"")
            self.assertFalse(path.parent.exists())

    def test_revision_and_other_windows(self):
        with pair() as (sender, reader, sink, _):
            records = key() + key(2, 4)
            records += buttons.HEADER.pack(b"WZM1", 42, 3, 3, 1, 0, 2, 1, 1, 0, 1, 1, 2) + b"1234"
            records += buttons.HEADER.pack(b"WZM1", 42, 3, 4, 2, 0, 2, 1, 0, 0, 0, 0, 3)
            sender.stdin.write(records)
            self.assertEqual(exact(reader.stdout, len(records)), records)
            valid = click(2, 4) + click(4)
            reader.stdin.write(click() + click(3) + valid)
            self.assertEqual(exact(sink, 40), valid)
            records = close(5) + key(6, 4, 3, 2)
            sender.stdin.write(records)
            self.assertEqual(exact(reader.stdout, len(records)), records)
            reader.stdin.write(click(5) + click(6, 4, 2, 1))
            self.assertEqual(exact(sink, 20), click(6, 4, 2, 1))
            sender.stdin.write(close(7, 4))
            sender.stdin.close()
            self.assertEqual(exact(reader.stdout, 40), close(7, 4))
            for child in (sender, reader):
                self.assertEqual(child.wait(5), 0)

    def test_request_does_not_buffer_away_button_bytes(self):
        # A buffered readline could hide this invalid packet until timeout.
        with pair(b"BAD!" + click()[4:]) as (sender, reader, sink, _):
            self.assertNotEqual(reader.wait(3), 0)
            self.assertIn(b"Invalid WZB1 packet", reader.stderr.read())
            self.assertNotEqual(sender.wait(3), 0)
            self.assertEqual(sink.read(), b"")

    def test_stalled_frame_output_and_partial_button_have_deadlines(self):
        for stall in ("viewer", "button"):
            with self.subTest(stall), ExitStack() as stack:
                peer, remote = socket.socketpair()
                stack.enter_context(peer)
                stack.enter_context(remote)
                clicks, source = os.pipe()
                reader, output = os.pipe()
                for fd in (clicks, source, reader, output):
                    stack.callback(os.close, fd)
                if stall == "viewer":
                    os.set_blocking(output, False)
                    with self.assertRaises(BlockingIOError):
                        while True:
                            os.write(output, bytes(4096))
                    remote.sendall(key())
                else:
                    os.write(source, click()[:4])
                with patch.object(buttons, "STALL", 0.05), patch.object(buttons, "WAIT", 1):
                    with self.assertRaises(TimeoutError):
                        buttons.relay(peer.fileno(), output, clicks, peer.fileno())

    def test_malformed_reverse_and_half_open_endpoints(self):
        for fault in ("magic", "partial", "reader", "output", "sink"):
            with self.subTest(fault), pair() as (sender, reader, sink, path):
                sender.stdin.write(key())
                self.assertEqual(exact(reader.stdout, len(key())), key())
                if fault == "magic":
                    reader.stdin.write(b"BAD!" + click()[4:])
                elif fault == "partial":
                    reader.stdin.write(click()[:-1])
                    reader.stdin.close()
                elif fault == "reader":
                    reader.stdin.close()
                elif fault == "output":
                    reader.stdout.close()
                else:
                    sink.close()
                for child in (reader, sender):
                    self.assertNotEqual(child.wait(3), 0)
                if not sink.closed:
                    self.assertEqual(sink.read(), b"")
                self.assertFalse(path.parent.exists())

    def test_bad_forward_never_publishes_partial_frame(self):
        for data in (b"", key()[:-1], key()[:14], key(2), b"WZB1"+key()[4:], close(1)):
            with self.subTest(data), pair() as (sender, reader, sink, _):
                sender.stdin.write(data)
                sender.stdin.close()
                for child in (sender, reader):
                    self.assertNotEqual(child.wait(5), 0)
                self.assertEqual(reader.stdout.read(), b"")
                self.assertEqual(sink.read(), b"")

    def test_invalid_geometry_identity_and_retirement(self):
        state = buttons.Windows()
        def accept(frame):
            self.assertEqual(state.check(frame[:40]), len(frame) - 40)
            state.publish(frame)
        accept(key())
        original = list(buttons.HEADER.unpack(key(2)[:40]))
        for field, value in ((1, 7), (2, 0), (3, 1), (6, 2049), (7, 1537), (8, 1),
                             (9, 1), (10, 0), (11, 0), (12, 3), (12, 4), (12, 5)):
            fields = original.copy()
            fields[field] = value
            with self.assertRaises(ValueError):
                state.check(buttons.HEADER.pack(*fields))
        accept(close())
        with self.assertRaises(ValueError):
            state.check(key(3)[:40])
        for seq in range(3, 6):
            accept(key(seq, seq+1))
        with self.assertRaises(ValueError):
            state.check(key(6, 9)[:40])
        for packet in (click(seq=0), click(x=2048), click(y=1536), click(pid=0), click(wid=0)):
            with self.assertRaises(ValueError):
                state.consume(packet)

    def test_timeout_removes_unclaimed_offer(self):
        read, write = os.pipe()
        other, sink = os.pipe()
        session = os.urandom(16).hex()
        with os.fdopen(read, "rb"), os.fdopen(write, "wb"), os.fdopen(other, "rb"), os.fdopen(sink, "wb"):
            with (patch.object(buttons.secrets, "token_hex", return_value=session),
                  patch.object(buttons, "WAIT", 0), patch.object(buttons, "print")):
                with self.assertRaises(TimeoutError):
                    buttons.offer(read, sink)
        self.assertFalse(buttons.endpoint(session).parent.exists())
