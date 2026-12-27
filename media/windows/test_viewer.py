"""Persistent companion tests using fake QMP messages, never a VM or real state."""
import io
import json
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import guest


class ViewerTests(unittest.TestCase):
    def test_persistent_only(self):
        for fd in (None, 42):
            args = guest.command(fd, False, False, vnc_socket=True, wait_viewer=True)
            self.assertIn("-S", args)
            self.assertIn("unix:screen.sock", args)
            self.assertIn("unix:control,server=on,wait=off", args)
            self.assertNotIn("-no-reboot", args)
            self.assertEqual("-blockdev" in args, fd is not None)
            for vnc in (True, False):
                ordinary = guest.command(fd, False, False, vnc_socket=vnc)
                self.assertNotIn("-S", ordinary)
                self.assertNotIn("-qmp", ordinary)

    def test_reject_incompatible_modes_before_launch(self):
        for extra in ([], ["--vnc-socket", "--setup-preview"], ["--vnc-socket", "--probe-seconds", "30"]):
            argv = ["guest.py", "--install", "--state", "test", "--wait-viewer", "--iso", "test.iso",
                    "--ovmf", "firmware", "--sha256", "a" * 64, *extra]
            with (patch.object(sys, "argv", argv), patch("sys.stderr"), patch.object(guest, "regular") as op,
                  self.assertRaises(SystemExit) as result):
                guest.main()
            self.assertEqual(result.exception.code, 2)
            op.assert_not_called()

    def test_boot_waits_for_initialized_viewer_then_tracks_vm(self):
        argv = ["guest.py", "--boot", "--state", "test", "--vnc-socket", "--wait-viewer"]
        ctl = MagicMock()
        stream = ctl.makefile.return_value.__enter__.return_value
        stream.readline.side_effect = [
            b'{"QMP":{"version":{}}}\n', b'{"return":{}}\n',
            b'{"event":"VNC_CONNECTED"}\n', b'{"event":"VNC_DISCONNECTED"}\n',
            b'{"event":"VNC_INITIALIZED"}\n', b'{"event":"RESUME"}\n', b'{"return":{}}\n',
        ]
        output = io.StringIO()

        def validate(data):
            if json.loads(data)["execute"] == "cont":
                self.assertEqual(stream.readline.call_count, 5)
                self.assertIn("OSWIZ_WINDOWS_WAITING", output.getvalue())

        stream.write.side_effect = validate
        with (patch.object(sys, "argv", argv), patch.object(sys, "stdout", output),
              patch.object(guest, "check_state"), patch.object(guest, "wait_socket"),
              patch.object(guest.os.path, "lexists", return_value=False),
              patch.object(guest, "pin_display", return_value=None),
              patch.object(guest, "process") as process, patch.object(guest, "socket") as socket,
              self.assertRaises(SystemExit) as result):
            socket.socket.return_value.__enter__.return_value = ctl
            vm = process.return_value.__enter__.return_value
            vm.wait.return_value = 0
            guest.main()
        self.assertEqual(result.exception.code, 0)
        self.assertIn("-S", process.call_args.args[0])
        self.assertNotIn("-blockdev", process.call_args.args[0])
        self.assertEqual([json.loads(call.args[0])["execute"] for call in stream.write.call_args_list],
                         ["qmp_capabilities", "cont"])
        self.assertIn("OSWIZ_WINDOWS_CONNECTED", output.getvalue())
        vm.wait.assert_called_once_with()

    @unittest.skipUnless(sys.platform == "linux", "Linux display socket")
    def test_only_remove_original_display_after_exit(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as directory:
            state = Path(directory)
            path = state / "screen.sock"
            for replace in (False, True):
                with (socket.socket(socket.AF_UNIX) as peer,
                      patch.object(guest, "process") as process,
                      patch.object(guest, "wait_socket", side_effect=lambda vm, p: peer.bind(str(p)))):
                    vm = process.return_value.__enter__.return_value
                    vm.poll.return_value = 0
                    with guest.virtual_machine([], state, (), True):
                        self.assertEqual(path.lstat().st_mode & 0o777, 0o600)
                        if replace:
                            path.unlink()
                            path.write_text("replacement")
                    if replace:
                        self.assertEqual(path.read_text(), "replacement")
                        with self.assertRaises(ValueError), guest.virtual_machine([], state, (), True):
                            self.fail("reused an existing path")
                    else:
                        self.assertFalse(path.exists())

    def test_no_resume_on_disconnect_or_error(self):
        for reply in (b"", b'{"error":{"desc":"failed"}}\n'):
            stream = MagicMock()
            stream.readline.side_effect = [b'{"event":"VNC_CONNECTED"}\n', reply]
            with patch("sys.stdout"), self.assertRaises(RuntimeError):
                guest.start_when_viewed(stream)
            stream.write.assert_not_called()


if __name__ == "__main__":
    unittest.main()
