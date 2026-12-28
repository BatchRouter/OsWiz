"""Synthetic WZM1 pipes and a mocked diskless desktop. No VM or SSH."""
from contextlib import redirect_stderr
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, call, patch

import mac_apps as apps

OPTIONS = ["--iso", "OsWiz.iso", "--iso-sha256", "a"*64, "--inside-oswiz", "--mac-apps"]
KEY = apps.bridge.HEADER.pack(b"WZM1", 42, 7, 1, 0, 0, 1, 1, 0, 0, 1, 1, 1) + b"\x00\r\n\x1a"
CLOSE = apps.bridge.HEADER.pack(b"WZM1", 42, 7, 2, 0, 0, 0, 0, 0, 0, 0, 0, 4)


def pipe(data):
    read, write = os.pipe()
    with os.fdopen(write, "wb") as target:
        target.write(data)
    return os.fdopen(read, "rb")


class MacAppsTests(unittest.TestCase):
    def test_explicit_mode_and_no_other_channels(self):
        self.assertEqual(apps.arguments(OPTIONS).iso, Path("OsWiz.iso"))
        with redirect_stderr(io.StringIO()):
            for args in [OPTIONS[:-1], OPTIONS[:-2] + ["--mac-apps"], OPTIONS[:-1] + ["--mac-a"],
                         OPTIONS + ["--mac-console"], OPTIONS + ["--state", "test"],
                         OPTIONS + ["--buttons"], OPTIONS + ["--evidence", "test"]]:
                with self.assertRaises(SystemExit):
                    apps.arguments(args)

    def test_only_mac_app_slot_and_read_only_cd(self):
        cmd = apps.desktop_command("qemu", Path(__file__))
        self.assertEqual(cmd.count("-drive"), 1)
        self.assertIn("media=cdrom,format=raw,readonly=on", cmd[cmd.index("-drive")+1])
        self.assertEqual(cmd[cmd.index("-nic")+1], "none")
        self.assertEqual(cmd.count("-chardev"), 1)
        self.assertIn("socket,id=macos,server=on,wait=off,path=macos.sock", cmd)
        self.assertIn("virtio-serial-pci,id=macosbus,addr=0xd,disable-modern=on,max_ports=1", cmd)
        self.assertEqual(cmd[cmd.index("-serial")+1], "file:desktop.log")
        self.assertEqual(cmd[cmd.index("-display")+1], "gtk")

    def test_reject_files_and_unfinished_or_malformed_feeds(self):
        with tempfile.TemporaryFile() as source, patch.object(apps.sys, "platform", "win32"), \
                self.assertRaisesRegex(ValueError, "binary pipe"):
            apps.run(apps.arguments(OPTIONS), source)
        desktop = Mock()
        desktop.vm.poll.return_value = None
        for data in [b"", b"P6\n", b"WZB1" + KEY[4:], KEY[:-1], KEY, KEY + CLOSE[:-1]]:
            with pipe(data) as source, self.assertRaises((ValueError, EOFError)):
                apps.watch(desktop, Mock(), source)

    def test_closing_desktop_with_silent_writer(self):
        desktop = Mock()
        desktop.vm.poll.return_value = 0
        read, write = os.pipe()
        with os.fdopen(read, "rb") as source, os.fdopen(write, "wb"):
            apps.watch(desktop, Mock(), source)
        desktop.vm.poll.assert_called()

    def test_boot_guards_and_complete_session(self):
        with patch.object(apps.sys, "platform", "win32"), \
                patch.object(apps.shutil, "which", return_value="qemu"), \
                patch.object(apps.whpx, "Disc") as disc, \
                patch.object(apps.whpx, "process") as process, patch.object(apps, "cable") as cable:
            cd = disc.return_value.__enter__.return_value
            cd.path = Path(__file__)
            cd.verify_image.return_value = "a"*64
            cd.meta = dict(profile="ShellWiz", files={"boot/kernel.bin", "boot/guest.bin", "boot/grub/grub.cfg"})
            args = apps.arguments(OPTIONS)
            for extra in [dict(windows={}), dict(macos={}), dict(files={"unknown"}), dict(profile="probe")]:
                with patch.dict(cd.meta, extra), pipe(b"") as source, self.assertRaises(ValueError):
                    apps.run(args, source)
            with patch.object(cd, "verify_image", return_value="b"*64), pipe(b"") as source, \
                    self.assertRaisesRegex(ValueError, "digest"):
                apps.run(args, source)
            process.assert_not_called()
            desktop, timer = Mock(), Mock()
            desktop.vm.poll.return_value = None
            process.return_value.__enter__.return_value = (desktop, timer)
            desktop.wait.return_value = "KWL_MAC_VIEWER_WZM1"
            with pipe(b"") as source, self.assertRaisesRegex(RuntimeError, "marker"):
                apps.run(args, source)
            cable.assert_not_called()
            desktop.wait.reset_mock()
            log = "\n".join([*apps.whpx.boot.MARKERS, "KW_DISPLAY_FRAME bytes=3317760",
                             "KWL_MAC_VIEWER_WZM1", "KWL_CONSOLE_OPEN macos",
                             *(marker for _, marker in apps.bridge.records(io.BytesIO(KEY + CLOSE)))])

            def wait(predicate, seconds):
                self.assertTrue(predicate(log))
                return log

            desktop.wait.side_effect = wait
            with pipe(KEY + CLOSE) as source:
                apps.run(args, source)
            timer.cancel.assert_called_once()
            cd.unchanged.assert_called_once()
            self.assertEqual(desktop.wait.call_count, 4)
            channel = cable.return_value.__enter__.return_value
            self.assertEqual(channel.sendall.call_args_list, [call(KEY), call(CLOSE)])
            channel.recv.assert_not_called()
            desktop.request.assert_not_called()
