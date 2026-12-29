"""Exercise the fixed vocabulary and private failure path with inert input."""
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from macos import recovery_trace as trace


class RecoveryTraceTests(unittest.TestCase):
    def test_graphics_session_and_exit_only_publish_labels(self):
        data = (b"IOConsoleUsers: gIOScreenLockState 0\nIOFramebufferUserClient::attach\n"
                b"IOFramebufferSharedUserClient::attach\nIOConsoleUsers: time(235) private\n"
                b"pid 1 exited -- description private\n")
        observed = trace.summarize(io.BytesIO(data))
        self.assertEqual(observed["first_seen_in_order"],
                         ["display_client", "display_shared", "console_update", "init_exit"])
        self.assertNotIn("private", json.dumps(observed))
        self.assertNotIn("235", json.dumps(observed))

    def test_root_selection_and_vm_initialization_need_complete_fields(self):
        data = (b"vm_page_bootstrap: WARNING -- strange page hash\nBSD root: en0\n"
                b"vm_page_bootstrap: 32313 free pages and 12 wired pages\r\n"
                b"Still waiting for root device\nBSD root: disk0s2, major 1, minor 27\n"
                b"cannot mount root, errno = 23\nmounted OS X Base System\n")
        expected = ["vm_pages", "root_wait", "disk_selected", "root_mount_error", "base_system_mount"]
        for split in range(len(data) + 1):
            stream = trace.MarkerStream()
            self.assertEqual(stream.feed(data[:split]) + stream.feed(data[split:]), expected)
            self.assertEqual(stream.feed(data), [])
        self.assertEqual(trace.summarize(io.BytesIO(data))["first_seen_in_order"], expected)
        self.assertEqual(trace.MarkerStream().feed(
            b"BSD root: disk1, major 2, minor ?\nBSD root: en0, major 1, minor 3\n"
            b"vm_page_bootstrap: 1 free pages and 2 wired pages"), [])

    def test_later_wait_outcomes_are_independent(self):
        data = (b"busy timeout[0], (240s)\nbusy extended ok[1], (240s, 14s)\n"
                b"busy timeout[0], (240s)\nbusy timeout[1], (240s)\n")
        self.assertEqual(trace.MarkerStream().feed(data), ["busy_first", "busy_extended_ok", "busy_second"])

    def test_stream_every_split_and_duplicate(self):
        for name, marker in trace.MARKERS.items():
            for cut in range(len(marker)+1):
                with self.subTest(name=name, cut=cut):
                    stream = trace.MarkerStream()
                    result = stream.feed(b"\xff\0private" + marker[:cut])
                    result += stream.feed(b"")
                    result += stream.feed(marker[cut:] + marker)
                    self.assertEqual(result, [name])
                    self.assertLessEqual(len(stream.tail), stream.overlap)
                    self.assertEqual(stream.feed(marker), [])

    def test_stream_and_offline_agree_on_order_with_truncated_end(self):
        data = (b"\x00OSWIZ_EFI EXIT_BOOT_SERVICES\r\nDarwin Kernel Version 16.7.0"
                b"\xffWaiting for DSMOS...Waiting for DSMOS...DSMOS has arr")
        for width in (1, 9, len(data)):
            stream = trace.MarkerStream()
            labels = [label for i in range(0, len(data), width)
                      for label in stream.feed(data[i:i+width])]
            self.assertEqual(labels, ["efi_exit_event", "darwin_16", "dsmos_wait"])
            self.assertEqual(labels, trace.summarize(io.BytesIO(data))["first_seen_in_order"])

    def test_wait_and_arrival_are_independent(self):
        wait, arrival = b"Waiting for DSMOS...", b"DSMOS has arrived"
        for data, order, counts in [
                (b"\x00partial", [], (0, 0)),
                (wait + b"\nDSMOS has arr", ["dsmos_wait"], (1, 0)),
                (arrival, ["dsmos_arrival"], (0, 1)),
                (wait + wait + arrival, ["dsmos_wait", "dsmos_arrival"], (2, 1)),
                (arrival + wait, ["dsmos_arrival", "dsmos_wait"], (1, 1))]:
            with self.subTest(order=order):
                result = trace.summarize(io.BytesIO(data))
                self.assertEqual(result["first_seen_in_order"], order)
                self.assertEqual((result["dsmos_wait_count"], result["dsmos_arrival_count"]), counts)

    def test_capture_is_bounded(self):
        with patch.object(trace, "LIMIT", 7):
            for value in [b"", b"abcdefgh"]:
                with self.assertRaises(ValueError):
                    trace.summarize(io.BytesIO(value))
            self.assertEqual(trace.summarize(io.BytesIO(b"abcdefg"))["first_seen_in_order"], [])

    def test_cli_never_echoes_path_or_guest_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            capture = Path(tmp) / "private-path"
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(trace.main([capture]), 1)
                capture.write_bytes(b"private-data\xff mounted OS X Base System\r\n"
                                    b"IOFramebufferUserClient::attach(.Display_boot)")
                self.assertEqual(trace.main([capture]), 0)
            self.assertNotIn("private-", out.getvalue() + err.getvalue())
            self.assertEqual(json.loads(out.getvalue())["first_seen_in_order"],
                             ["base_system_mount", "display_client"])
