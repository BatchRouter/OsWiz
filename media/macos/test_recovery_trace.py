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
