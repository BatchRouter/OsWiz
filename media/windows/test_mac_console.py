"""Synthetic QEMU PPMs only. No desktop, SSH or hypervisor."""
import io
import os
import unittest
from unittest.mock import Mock

import mac_console as console

IMAGE = b"P6\n2 1\n255\n\x11\x22\x33\x55\x66\x77"


class ConsoleTests(unittest.TestCase):
    def test_frame_limits_must_stay_inside_the_transport_bounds(self):
        for options in (dict(width_limit=0), dict(height_limit=-1), dict(width_limit=961),
                        dict(height_limit=577), dict(width_limit=True), dict(height_limit=1.5)):
            with self.subTest(options=options), self.assertRaises(ValueError):
                next(console.frames(io.BytesIO(IMAGE), **options))

    def test_colors_bounds_and_sequence(self):
        resized = b"P6\n1 2\n255\n" + bytes(6)
        raw = b"".join(console.records(io.BytesIO(IMAGE*2 + resized)))
        parsed = list(console.bridge.records(io.BytesIO(raw)))
        self.assertEqual(len(parsed), 2)
        first = parsed[0][0]
        self.assertEqual(console.bridge.HEADER.unpack_from(first), (
            b"WZM1", os.getpid(), 1, 1, 575, 359, 2, 1, 0, 0, 2, 1, 1))
        self.assertEqual(first[console.bridge.HEADER.size:], b"\x33\x22\x11\xff\x77\x66\x55\xff")
        self.assertIn("seq=2 op=1", parsed[1][1])
        self.assertIn("width=1 height=2", parsed[1][1])

    def test_downsample_odd_width(self):
        header = b"P6\n961 3\n255\n"
        pixels = b"\xff\x01\xaa" * (961*3)
        w, h, frame = next(console.frames(io.BytesIO(header+pixels)))
        self.assertEqual((w, h), (481, 2))
        self.assertEqual(frame, b"\xaa\x01\xff\xff" * (481*2))

    def test_malformed_or_partial_input(self):
        for bad in [b"", b"P3\n2 1\n255\n", IMAGE[:-1], IMAGE+b"x", b"P6\n2 1\n256\n",
                    b"P6\n0 4\n255\n", b"P6\n4097 1\n255\n", b"P6\n1 3073\n255\n",
                    b"P6\n" + b"9"*100]:
            with self.assertRaises(ValueError):
                list(console.records(io.BytesIO(bad)))

    def test_read_only_window_and_ack(self):
        desktop, output = Mock(), Mock()
        console.display(desktop, output, io.BytesIO(IMAGE*2))
        output.sendall.assert_called_once()
        desktop.wait.assert_called_once()
        self.assertTrue(output.sendall.call_args.args[0].startswith(b"WZM1"))
        output.recv.assert_not_called()
        desktop.request.assert_not_called()

    def test_idle_writer_cannot_hold_an_exited_desktop(self):
        desktop = Mock()
        desktop.vm.poll.return_value = 0
        read, write = os.pipe()
        with os.fdopen(read, "rb") as source, os.fdopen(write, "wb"):
            console.watch(desktop, Mock(), source)
        desktop.vm.poll.assert_called()

    def test_pipe_reaches_viewer_and_reports_invalid_data(self):
        desktop = Mock()
        desktop.vm.poll.return_value = None
        out = Mock()
        for data in (IMAGE, b"wrong"):
            read, write = os.pipe()
            with os.fdopen(write, "wb") as target:
                target.write(data)
            with os.fdopen(read, "rb") as source:
                if data == IMAGE:
                    console.watch(desktop, out, source)
                    out.sendall.assert_called_once()
                else:
                    with self.assertRaises(ValueError):
                        console.watch(desktop, out, source)
