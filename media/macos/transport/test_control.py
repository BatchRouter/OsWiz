"""Opt-in Mac button launcher tests with private local processes, no SSH or guests."""
from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from macos.transport import buttons, control, receive

ID = "7"*32
FLAGS = ["--mac-apps", "--inside-oswiz"]


@contextmanager
def pipe(packet):
    read, write = os.pipe()
    with os.fdopen(read, "rb") as source:
        with os.fdopen(write, "wb") as target:
            target.write(packet)
        yield source


def python(code):
    return [sys.executable, "-IB", "-c", code]


@unittest.skipIf(os.name == "nt" and sys.version_info < (3, 12), "Python 3.12 Windows pipe support")
class TestControl(unittest.TestCase):
    def setUp(self):
        self.offer = control.PREFIX + b"mac-lab\n" + ID.encode() + b"\n"

    def test_only_the_separate_button_reader(self):
        expected = receive.command("mac-lab")
        actual = control.command("mac-lab")
        self.assertEqual(actual[:-1], expected[:-1])
        self.assertEqual(actual[-1], "python3 -IB .oswiz-window-buttons.py read")
        self.assertNotEqual(actual[-1], expected[-1])
        self.assertNotIn(ID, str(actual))
        with pipe(self.offer) as source:
            self.assertEqual(control.read_request(source), (actual, ID))

    def test_mode_and_request_checked_before_start(self):
        with patch.object(control.subprocess, "Popen") as start:
            for flags in ([], FLAGS[:1], FLAGS[1:], FLAGS*2, FLAGS+["--mac-buttons"],
                          FLAGS+["--mac-console"], FLAGS+["--mac-feed"]):
                with self.subTest(flags=flags), self.assertRaises(ValueError):
                    control.start_viewer(flags, "mac-lab", ID)
            for alias, session in (("-oForwardAgent=yes", ID), ("foo bar", ID), ("alias", "x"*32)):
                with self.assertRaises(ValueError):
                    control.start_viewer(FLAGS, alias, session)
            for packet in (b"WZM1", self.offer+b"\n", self.offer[:-1], self.offer+b"x"*100,
                           self.offer.replace(b"mac-lab", b"-o"), self.offer.replace(b"mac-lab", b"\xff")):
                with pipe(packet) as source, self.assertRaises(ValueError), control.attach(source):
                    self.fail("Invalid offer should never connect")
            with tempfile.TemporaryFile() as f:
                f.write(self.offer)
                f.seek(0)
                with self.assertRaises(ValueError), control.attach(f):
                    self.fail("File-based handoff accepted")
            start.assert_not_called()

    def test_gui_sends_request_on_stdin_only(self):
        sink = python("import sys; data=sys.stdin.buffer.read(); "
                      "assert data.startswith(b'OSWIZ-BUTTON-OFFER-1\\n'); "
                      "assert data.endswith(b'mac-lab\\n'+b'7'*32+b'\\n')")
        with control.start_viewer(sink + FLAGS, "mac-lab", ID) as child:
            self.assertNotIn("mac-lab", child.args)
            self.assertNotIn(ID, str(child.args))
            self.assertEqual(child.args[-1], "--mac-buttons")
            self.assertEqual(child.wait(timeout=10), 0)

    def test_handshake_preserves_buffered_frames_and_return_pipe(self):
        peer = python("import sys; src=sys.stdin.buffer; dst=sys.stdout.buffer; "
                      "assert src.readline()==b'7'*32+b'\\n'; "
                      f"dst.write({buttons.READY!r}+b'WZM1\\r\\n\\x1a\\xff');dst.flush();"
                      "assert src.read(4)==b'WZB1';dst.write(b'ack');dst.flush()")
        with pipe(self.offer) as source, patch.object(control, "command", return_value=peer):
            with control.attach(source) as (frames, clicks):
                self.assertEqual(frames.read(8), b"WZM1\r\n\x1a\xff")
                clicks.write(b"WZB1")
                clicks.flush()
                self.assertEqual(frames.read(3), b"ack")
            self.assertTrue(frames.closed and clicks.closed)

    def test_mismatched_or_stalled_handshake_never_connects(self):
        for peer, timeout, error in ((python("print('view only')"), 10, ValueError),
                                     (python("import time;time.sleep(20)"), .1, TimeoutError)):
            with pipe(self.offer) as source, patch.object(control, "command", return_value=peer), \
                    patch.object(control, "HANDSHAKE_TIMEOUT", timeout), self.assertRaises(error), \
                    control.attach(source):
                self.fail("Invalid handshake accepted")

    @unittest.skipUnless(os.name == "posix", "Local Mac helper pipes need POSIX")
    def test_round_trip_with_both_real_helpers(self):
        # Replace only the SSH hop with a child process. The operator's
        # launcher, offer, reader, handshake and binary protocols stay intact.
        from test_buttons import click, close, exact, key, start
        with ExitStack() as stack:
            offer = start(stack, "buttons.offer(0, 1)")
            prefix = b"Button session ID: "
            message = exact(offer.stderr, len(prefix) + 33)
            self.assertTrue(message.startswith(prefix))
            self.assertTrue(message.endswith(b"\n"))
            ticket = message[len(prefix):-1]
            path = buttons.endpoint(ticket.decode("ascii"))
            stack.callback(lambda: path.parent.exists() and path.parent.rmdir())
            stack.callback(path.unlink, missing_ok=True)
            local = python("import sys; sys.path.insert(0,sys.argv[1]); import buttons; "
                           "buttons.WAIT=buttons.IDLE=buttons.STALL=5; buttons.read_request()")
            local.append(str(Path(__file__).resolve().parent))
            offer.stdin.write(key())
            packet = control.PREFIX + b"mac-lab\n" + ticket + b"\n"
            with pipe(packet) as source, patch.object(control, "command", return_value=local):
                with control.attach(source) as (frames, presses):
                    self.assertEqual(frames.read(len(key())), key())
                    self.assertFalse(path.exists())
                    presses.write(click(seq=2) + click() + click())
                    presses.flush()
                    self.assertEqual(exact(offer.stdout, len(click())), click())
                    offer.stdin.write(close())
                    offer.stdin.close()
                    self.assertEqual(frames.read(), close())
            self.assertEqual(offer.wait(timeout=5), 0)
            self.assertEqual(offer.stdout.read(), b"")
            self.assertFalse(path.parent.exists())
