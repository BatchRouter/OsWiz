"""Verify the one-time Windows lab preflight without real installation media."""
from contextlib import nullcontext
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import warm_preview as warm


class WarmTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.dest = self.folder / "empty"
        self.src = self.folder / "source"

    def test_only_read_allocated_bytes(self):
        self.src.write_bytes(b"one-two-three")
        self.dest.write_bytes(bytes(13))
        with patch.object(warm, "ranges", return_value=[(0, 3), (8, 5)]):
            warm.copy_allocated(self.src, self.dest)
        self.assertEqual(self.dest.read_bytes(), b"one" + bytes(5) + b"three")
        self.assertEqual(self.src.read_bytes(), b"one-two-three")
        with patch.object(warm, "ranges", return_value=[(8, 6)]), self.assertRaises(EOFError):
            warm.copy_allocated(self.src, self.dest)

    def test_new_copy_only(self):
        args = Mock(preview=True, prepare=False, mac_apps=False, fast=True, on_demand=True)
        for key in ("preview", "prepare", "mac_apps", "fast", "on_demand"):
            with patch.object(args, key, not getattr(args, key)), self.assertRaises(ValueError):
                warm.prepare(args, self.dest)
        self.dest.mkdir()
        with self.assertRaisesRegex(ValueError, "overwrite"):
            warm.prepare(args, self.dest)

    def test_only_offline_boot_and_clean_shutdown(self):
        with self.assertRaises(ValueError):
            warm.prime("qemu", warm.setup_state.State(self.dest, self.src, True), self.folder, None)
        state = warm.setup_state.State(self.dest, self.src, False)
        self.src.touch()
        self.dest.touch()
        windows = Mock()
        windows.vm.wait.return_value = 0
        expected = b'{"event":"SHUTDOWN","data":{"guest":true,"reason":"guest-reset"}}'
        windows.vm.stdout = [b'{"event":"STOP"}', expected]
        with patch.object(warm.whpx, "process", return_value=nullcontext((windows, None))) as start:
            warm.prime("qemu", state, self.folder, None)
            command = start.call_args.args[0]
            self.assertEqual(command[command.index("-display")+1], "none")
            self.assertEqual(command[command.index("-nic")+1], "none")
            self.assertIn(state.drive("disk") + ",cache=unsafe", command)
            self.assertEqual(command.count("-no-reboot"), 1)
            windows.request.assert_called_once_with("cont")
            for bad in ([], [expected.replace(b"true", b"false")],
                        [expected.replace(b"guest-reset", b"guest-shutdown")]):
                windows.vm.stdout = bad
                with self.assertRaises(RuntimeError):
                    warm.prime("qemu", state, self.folder, None)
            windows.vm.stdout = [expected]
            windows.vm.wait.return_value = 1
            with self.assertRaises(RuntimeError):
                warm.prime("qemu", state, self.folder, None)
