"""Synthetic tests for the disposable, Linux-owned Windows install."""
from contextlib import redirect_stderr
from io import StringIO
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import fresh_apps as fresh


class FreshTests(unittest.TestCase):
    def test_explicit_mode_and_paired_desktop_pin(self):
        opts = ["--iso", "source.iso", "--iso-sha256", "a"*64, "--dvd-sha256", "b"*64,
                "--tools", "apps.iso", "--tools-sha256", "c"*64, "--helper", "stage.exe",
                "--helper-sha256", "d"*64, "--driver", "drivers"]
        for extra in ([], ["--install-in-ram", "--desktop-iso", "boot.iso"],
                      ["--install-in-ram", "--desktop-sha256", "e"*64],
                      ["--install-in-ram", "--state", "existing"]):
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                fresh.arguments(opts+extra)
        self.assertTrue(fresh.arguments(opts+["--install-in-ram"]).install_in_ram)

    def test_memory_requires_available_physical_and_commit_headroom(self):
        for available, commit, ok in [(19, 19, True), (24, 18, False), (18, 30, False)]:
            def fill(buffer):
                buffer._obj[2] = available << 30
                buffer._obj[4] = commit << 30
                return True
            win = SimpleNamespace(kernel32=SimpleNamespace(GlobalMemoryStatusEx=fill))
            with patch.object(fresh.ctypes, "windll", win, create=True):
                if ok:
                    fresh.memory()
                else:
                    with self.assertRaises(ValueError):
                        fresh.memory()

    def test_only_pinned_reviewed_tiny11_image_without_settings(self):
        args = SimpleNamespace(iso_sha256="b"*64, dvd_sha256="c"*64)
        cd = Mock()
        cd.verify_image.return_value = args.iso_sha256
        cd.meta = dict(profile="ShellWiz", desktop_mode="kernelwiz-handoff-v1",
                       windows=dict(profile="tiny11"), macos=dict(profile="intel-efi"),
                       files={name: {} for name in ("windows/setup.iso", "macos/intel.iso",
                                                    "boot/kernel.bin", "boot/guest.bin", "boot/grub/grub.cfg")})
        profile = dict(profile="tiny11", index=1, locale="en-US", slim=False)
        region = object()
        cd.windows.return_value = (region, None, profile)
        with patch.object(fresh.optical, "inventory") as inspect:
            fresh.verify_source(cd, args)
            inspect.assert_called_once_with(cd.stream, region, require_bios=True)
        cd.windows.assert_called_once_with(args.dvd_sha256)
        for settings, changes in [(b"extra", {}), (None, {"profile": "other"}), (None, {"index": 2})]:
            cd.windows.return_value = (None, settings, dict(profile, **changes))
            with self.assertRaises(ValueError):
                fresh.verify_source(cd, args)
        cd.verify_image.return_value = "0"*64
        with self.assertRaisesRegex(ValueError, "digest"):
            fresh.verify_source(cd, args)
