"""Private surface socket fixtures. Never open a VM or connect to a real device."""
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


def app_header(ident=1, width=5, height=3, op=1, count=1, magic=b"WZA1"):
    return wire.HEADER.pack(magic, ident, width, height, op << 8 | count)


def app_start(linux, windows, sizes=((5, 3),)):
    for ident, (width, height) in enumerate(sizes, 1):
        header = app_header(ident, width, height, count=len(sizes))
        label = f"Window #{ident}".encode().ljust(48, b"\0")
        packet = header + label + bytes([ident]) * (width * height * 4)
        windows.sendall(packet[:7])
        windows.sendall(packet[7:18])
        windows.sendall(packet[18:])
        if wire.exact(linux, len(packet)) != packet:
            raise AssertionError("Wrong WZA1 initial frame")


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


@contextmanager
def launcher():
    with pair() as (linux, windows, result):
        hello = wire.HEADER.pack(b"WZL1", 0, 3, 0, 0)
        windows.sendall(hello[:5])
        windows.sendall(hello[5:])
        if wire.exact(linux, len(hello)) != hello:
            raise AssertionError("Wrong WZL1 announcement")
        yield linux, windows, result


@unittest.skipUnless(sys.platform == "linux", "Linux QEMU sockets")
class LauncherTests(unittest.TestCase):
    def test_launch_failure_retry_input_close_and_reuse(self):
        title = b"Demo".ljust(48, b"\0")
        with launcher() as (linux, windows, result):
            for args, reply in (
                ((4, 4, 2, 0), app_header(4, 0, 0, 4, 4)),
                ((4, 4, 1, 0), app_header(4, count=4) + title + bytes(60)),
                ((1, 4, 2, 0), app_header(1, 2, 1, 1, 4) + title + bytes(8)),
                ((4, 1, 65, 0), app_header(4, op=2, count=4) + bytes(8)),
                ((4, 3, 0, 0), app_header(4, 0, 0, 3, 4)),
                ((1, 2, 1, 0), app_header(1, 2, 1, 2, 4) + wire.EVENT.pack(1, 0, 1, 1) + bytes(4)),
                ((1, 3, 0, 0), app_header(1, 0, 0, 3, 4)),
                ((1, 4, 1, 0), app_header(1, count=4) + title + bytes(60)),
            ):
                event = wire.EVENT.pack(*args)
                linux.sendall(event[:1])
                linux.sendall(event[1:])
                self.assertEqual(wire.exact(windows, 8), event)
                windows.sendall(reply[:9])
                windows.sendall(reply[9:])
                self.assertEqual(wire.exact(linux, len(reply)), reply)
            linux.shutdown(socket.SHUT_WR)
            result.result(5)

    def test_one_outstanding_launch(self):
        with launcher() as (linux, windows, result):
            event = wire.EVENT.pack(2, 4, 2, 0)
            linux.sendall(event * 2)
            self.assertEqual(wire.exact(windows, 8), event)
            windows.settimeout(0.05)
            with self.assertRaises(socket.timeout):
                windows.recv(1)
            windows.settimeout(5)
            for attempt in range(2):
                if attempt:
                    self.assertEqual(wire.exact(windows, 8), event)
                reply = app_header(2, 0, 0, 4, 4)
                windows.sendall(reply)
                self.assertEqual(wire.exact(linux, 12), reply)
            windows.shutdown(socket.SHUT_WR)
            result.result(5)

    def test_invalid_announcement(self):
        for fields in ((1, 3, 0, 0), (0, 1, 0, 0), (0, 7, 0, 0), (0, 3, 1, 0), (0, 3, 0, 4)):
            with self.subTest(fields), pair() as (linux, windows, result):
                windows.sendall(wire.HEADER.pack(b"WZL1", *fields))
                with self.assertRaises(ValueError):
                    result.result(5)
                self.assertEqual(linux.recv(1), b"")

    def test_invalid_or_occupied_slot(self):
        for args in ((0, 4, 1, 0), (5, 4, 1, 0), (1, 4, 0, 0), (1, 4, 3, 0),
                     (1, 4, 1, 1), (1, 1, 65, 0), (1, 3, 0, 0), (2, 4, 2, 0), (2, 2, 5, 0)):
            with self.subTest(args), launcher() as (linux, windows, result):
                linux.sendall(wire.EVENT.pack(2, 4, 1, 0))
                wire.exact(windows, 8)
                packet = app_header(2, count=4) + b"Demo".ljust(48, b"\0") + bytes(60)
                windows.sendall(packet)
                wire.exact(linux, len(packet))
                linux.sendall(wire.EVENT.pack(*args))
                with self.assertRaises(ValueError):
                    result.result(5)
                self.assertEqual(windows.recv(1), b"")

    def test_invalid_launch_reply(self):
        for packet in (app_header(), app_header(2, count=4), app_header(width=961, count=4),
                       app_header(height=641, count=4), app_header(op=2, count=4),
                       app_header(2, 0, 0, 4, 4), app_header(1, 0, 0, 4, 1),
                       app_header(1, 0, 1, 4, 4), app_header(1, 0, 0, 4, 4, b"WZL1"),
                       app_header(count=4) + bytes(48)):
            with self.subTest(packet), launcher() as (linux, windows, result):
                linux.sendall(wire.EVENT.pack(1, 4, 1, 0))
                wire.exact(windows, 8)
                windows.sendall(packet)
                windows.shutdown(socket.SHUT_WR)
                with self.assertRaises(ValueError):
                    result.result(5)
                self.assertEqual(linux.recv(1), b"")

    def test_partial_event_or_keyframe_is_not_clean_eof(self):
        event = wire.EVENT.pack(1, 4, 1, 0)
        with launcher() as (linux, windows, result):
            linux.sendall(event[:-1])
            linux.shutdown(socket.SHUT_WR)
            with self.assertRaises(EOFError):
                result.result(5)
            self.assertEqual(windows.recv(1), b"")
        with launcher() as (linux, windows, result):
            linux.sendall(event)
            wire.exact(windows, 8)
            windows.sendall(app_header(count=4) + b"Demo".ljust(48, b"\0") + bytes(59))
            windows.shutdown(socket.SHUT_WR)
            with self.assertRaises(EOFError):
                result.result(5)
            self.assertEqual(linux.recv(1), b"")

    def test_unsolicited_reply_with_no_windows(self):
        with launcher() as (linux, windows, result):
            windows.sendall(app_header(1, 0, 0, 4, 4))
            with self.assertRaises(EOFError):
                result.result(5)
            self.assertEqual(linux.recv(1), b"")


@unittest.skipUnless(sys.platform == "linux", "Linux QEMU sockets")
class BridgeTests(unittest.TestCase):
    def test_multiple_apps_patch_no_change_and_independent_close(self):
        sizes = [(5, 3), (2, 4), (1, 1), (12, 8)]
        with pair() as (linux, windows, result):
            app_start(linux, windows, sizes)
            for ident, op, a, b, rect in (
                (4, 1, 126, 0, (10, 7, 2, 1)),
                (3, 3, 0, 0, None),
                (1, 2, 4, 2, (0, 0, 5, 3)),
                (2, 1, 8, 0, (0, 0, 0, 0)),
                (2, 1, 13, 0, (1, 2, 1, 2)),
                (4, 3, 0, 0, None),
                (1, 3, 0, 0, None),
                (2, 3, 0, 0, None),
            ):
                event = wire.EVENT.pack(ident, op, a, b)
                linux.sendall(event[:3])
                linux.sendall(event[3:])
                self.assertEqual(wire.exact(windows, 8), event)
                if rect is None:
                    packet = app_header(ident, 0, 0, 3, 4)
                else:
                    packet = app_header(ident, *sizes[ident - 1], 2, 4) + wire.EVENT.pack(*rect)
                    packet += bytes([ident]) * (rect[2] * rect[3] * 4)
                windows.sendall(packet[:9])
                windows.sendall(packet[9:])
                self.assertEqual(wire.exact(linux, len(packet)), packet)
            result.result(5)

    def test_invalid_initial_app_headers_or_labels(self):
        for packet in (app_header(2), app_header(count=0), app_header(count=5),
                       app_header(op=2), app_header(width=0), app_header(width=961),
                       app_header(height=0), app_header(height=641),
                       *(app_header() + label.ljust(48, b"\0")
                         for label in (b"", b"bad\0extra", b"a\n", b"a\x7f", b"\x80"))):
            with self.subTest(packet), pair() as (linux, windows, result):
                windows.sendall(packet)
                with self.assertRaises(ValueError):
                    result.result(5)
                self.assertEqual(linux.recv(1), b"")

    def test_initial_window_set_must_be_consistent(self):
        for invalid in (app_header(1, count=2), app_header(2, count=1), app_header(2, count=2, op=2),
                        app_header(2, count=2, magic=b"WZF1")):
            with self.subTest(invalid), pair() as (linux, windows, result):
                first = app_header(count=2) + b"App".ljust(48, b"\0") + bytes(60)
                windows.sendall(first)
                self.assertEqual(wire.exact(linux, len(first)), first)
                linux.sendall(wire.EVENT.pack(1, 1, 65, 0))
                windows.sendall(invalid)
                with self.assertRaises(ValueError):
                    result.result(5)
                self.assertEqual(windows.recv(1), b"")

    def test_invalid_app_events_and_stale_id(self):
        for args in ((1, 1, 65, 1), (1, 1, 127, 0), (1, 2, 5, 0), (1, 2, 0, 3),
                     (1, 3, 0, 1), (1, 4, 0, 0), (2, 3, 0, 0), (0, 3, 0, 0)):
            with self.subTest(args), pair() as (linux, windows, result):
                app_start(linux, windows, [(5, 3), (4, 4)])
                linux.sendall(wire.EVENT.pack(2, 3, 0, 0))
                wire.exact(windows, 8)
                windows.sendall(app_header(2, 0, 0, 3, 2))
                wire.exact(linux, 12)
                linux.sendall(wire.EVENT.pack(*args))
                with self.assertRaises(ValueError):
                    result.result(5)
                self.assertEqual(windows.recv(1), b"")

    def test_reject_invalid_app_replies_before_forwarding(self):
        patch = app_header(op=2)
        for packet in (app_header(), app_header(2, op=2), app_header(width=4, op=2),
                       app_header(op=2, count=2), app_header(op=2, magic=b"WZN1"),
                       app_header(1, 0, 0, 3),
                       *(patch + wire.EVENT.pack(*rect) for rect in (
                           (5, 0, 1, 1), (0, 2, 1, 2), (1, 0, 0, 0),
                           (0, 0, 1, 0), (0, 0, 0, 1), (65535, 0, 2, 1)))):
            with self.subTest(packet), pair() as (linux, windows, result):
                app_start(linux, windows)
                linux.sendall(wire.EVENT.pack(1, 2, 0, 0))
                wire.exact(windows, 8)
                windows.sendall(packet)
                with self.assertRaises(ValueError):
                    result.result(5)
                self.assertEqual(linux.recv(1), b"")

    def test_close_only_accepts_empty_matching_ack(self):
        for packet in (app_header(op=3), app_header(2, 0, 0, 3), app_header(op=2)):
            with self.subTest(packet), pair() as (linux, windows, result):
                app_start(linux, windows)
                linux.sendall(wire.EVENT.pack(1, 3, 0, 0))
                wire.exact(windows, 8)
                windows.sendall(packet)
                with self.assertRaises(ValueError):
                    result.result(5)
                self.assertEqual(linux.recv(1), b"")

    def test_no_partial_or_unsolicited_app_patch(self):
        for requested in (False, True):
            with self.subTest(requested), pair() as (linux, windows, result):
                app_start(linux, windows)
                if requested:
                    linux.sendall(wire.EVENT.pack(1, 1, 32, 0))
                    wire.exact(windows, 8)
                windows.sendall(app_header(op=2) + wire.EVENT.pack(0, 0, 1, 1) + b"abc")
                windows.shutdown(socket.SHUT_WR)
                with self.assertRaises(EOFError):
                    result.result(5)
                self.assertEqual(linux.recv(1), b"")

    def test_input_backpressure_and_final_close_payload(self):
        with pair() as (linux, windows, result):
            app_start(linux, windows)
            first = wire.EVENT.pack(1, 1, 65, 0)
            last = wire.EVENT.pack(1, 3, 0, 0)
            linux.sendall(first + last)
            self.assertEqual(wire.exact(windows, 8), first)
            windows.settimeout(0.05)
            with self.assertRaises(socket.timeout):
                windows.recv(1)
            windows.settimeout(5)
            patch = app_header(op=2) + bytes(8)
            windows.sendall(patch)
            self.assertEqual(wire.exact(linux, len(patch)), patch)
            self.assertEqual(wire.exact(windows, 8), last)
            windows.sendall(app_header(1, 0, 0, 3) + b"extra")
            with self.assertRaisesRegex(ValueError, "final"):
                result.result(5)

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
