"""Synthetic compact app preview, with no installation or guest startup."""
from contextlib import contextmanager, ExitStack, nullcontext, redirect_stderr
import io
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import compact_apps as apps
import direct_desktop as direct
import quick_preview as preview


class CompactApps(unittest.TestCase):
    def setUp(self):
        self.base = ["--base-iso", "base.iso", "--base-sha256", "a" * 64,
                     "--source", "previous.iso", "--source-sha256", "b" * 64]
        self.lab = ["--prepared-apps", "c" * 64, "--vm-library", "VMs", "--app-kit", "kit"]
        self.args = preview.arguments(self.base + self.lab + ["--check-only"])
        self.cd = Mock(spec=preview.LogicalDisc)
        self.cd.meta = dict(desktop_mode="kernelwiz-handoff-v1", app_media="sierra-dvd-v1",
                            guest_media="ahci-v1", intel_media="efi-dvd-v1")
        self.cd.stream = io.BytesIO(b"OSWIZL2\x08" + bytes(8))
        self.cd.section.return_value = (SimpleNamespace(start=0, length=16), "d" * 64)
        self.cd.windows.return_value = (Mock(), None, {"profile": "tiny11"})

    def test_explicit_and_never_export(self):
        for extra in (self.lab[:4], self.lab[2:], self.lab[4:], self.lab[:2] + self.lab[4:],
                      self.lab + ["--save-after-preview", "new.iso"]):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                preview.arguments(self.base + extra + ["--boot"])

    def test_hold_media_and_original_enrollment_for_whole_session(self):
        build = SimpleNamespace(iso="c" * 64, dvd="e" * 64)
        tools = "f" * 64
        stack = self.enterContext(ExitStack())

        def fix(module, name, value):
            return stack.enter_context(patch.object(module, name, return_value=value))

        fix(apps.vm_library, "read", build)
        fix(apps.vm_library, "kit_pin", tools)
        fix(apps.vm_library, "local", Path("kit"))
        fix(apps.intel_preview, "recovery_volume", None)
        fix(apps.whpx.uefi, "firmware", b"firmware")
        fix(apps, "locked_file", nullcontext(Path("tools.iso")))
        fix(apps.installed_apps, "tools_image", Path("tools.iso"))
        session = fix(apps.setup_state, "session", nullcontext("state"))
        with apps.prepared(self.cd, self.args) as (devices, intel):
            self.assertEqual(devices, ("state", Path("tools.iso")))
            self.assertIs(intel[0], self.cd)
            self.cd.windows.assert_called_once_with(build.dvd)
            self.assertEqual(session.call_args.args[0], Path("VMs") / f"Ready-Preview-{build.iso}-{tools}")
            kwargs = session.call_args.kwargs
            self.assertTrue(kwargs["read_only_preview"] and kwargs["resume"])
            self.assertEqual((kwargs["iso_sha256"], kwargs["dvd_sha256"], kwargs["preview_tools_sha256"]),
                             (build.iso, build.dvd, tools))
            self.cd.unchanged.assert_called_once()
        self.assertEqual(self.cd.unchanged.call_count, 2)
        session.reset_mock()
        for answer, mode in ((b"answer", "tiny11"), (None, "windows")):
            self.cd.windows.return_value = (Mock(), answer, {"profile": mode})
            with self.assertRaises(ValueError), apps.prepared(self.cd, self.args):
                self.fail("unexpected Windows profile")
        self.cd.windows.side_effect = ValueError("DVD mismatch")
        with self.assertRaisesRegex(ValueError, "DVD mismatch"), apps.prepared(self.cd, self.args):
            self.fail("wrong DVD")
        session.assert_not_called()

    def test_launch_only_local_same_dvd(self):
        opts = dict(local_apps=("disk", "tools"), local_sierra=(self.cd, Mock(), None),
                    local_display=True, preview_drive=Path(Path.cwd().anchor) / "preview.vmdk")
        with patch.object(direct, "app_views", return_value=[]) as views:
            cmd, ports = direct.command("qemu", self.cd, **opts)
            self.assertEqual(ports, [])
            self.assertEqual(cmd[cmd.index("-nic") + 1], "none")
            self.assertEqual(cmd.count("-drive"), 1)
            self.assertIn("readonly=on", cmd[cmd.index("-drive") + 1])
            views.assert_called_once_with("disk", "tools", dvd=0)
            for change in (dict(local_sierra=(Mock(), Mock(), None)), dict(local_sierra=None),
                           dict(local_display=False), dict(installer=True), dict(boot_disc=True),
                           dict(mac_apps=True), dict(fresh=()), dict(local_pair=())):
                with self.assertRaises(ValueError):
                    direct.command("qemu", self.cd, **{**opts, **change})
            del self.cd.meta["app_media"]
            with self.assertRaises(ValueError):
                direct.command("qemu", self.cd, **opts)

    def test_worker_check_only_and_boot(self):
        events = []
        devices = (Mock(), Mock())
        intel = (self.cd, Mock(), None)

        @contextmanager
        def held(*_):
            events.append("locked")
            try:
                yield devices, intel
            finally:
                events.append("released")

        path = Path(Path.cwd().anchor) / "preview.vmdk"
        desktop = Mock()
        desktop.transcript.return_value = "OW_LINUX_APP_LINKED\nOW_LINUX_GUEST_STOPPED Apps exit status: 0"
        with (patch.object(preview.sys, "platform", "win32"), patch.object(preview.shutil, "which", return_value="qemu"),
              patch.object(preview.tempfile, "TemporaryDirectory", return_value=nullcontext(".")),
              patch.object(preview, "scratch_root", return_value=path.parent),
              patch.object(preview.setup_state, "_mkdir"), patch.object(preview.setup_state, "_private", return_value=True),
              patch.object(preview, "prepare", return_value=nullcontext((self.cd, path))),
              patch.object(apps, "prepared", held), patch.object(preview, "check_memory") as memory,
              patch.object(direct, "process", return_value=nullcontext((desktop, None))) as process,
              patch.object(apps.setup_host, "wait_shell", side_effect=lambda _: events.append("active"))):
            preview.run(self.args)
            process.assert_not_called()
            memory.assert_not_called()
            self.assertEqual(events, ["locked", "released"])
            args = preview.arguments(self.base + self.lab + ["--boot"])
            preview.run(args)
            self.assertEqual(events[-3:], ["locked", "active", "released"])
            self.assertEqual(memory.call_args_list, [call(apps=True)] * 2)
            self.assertEqual(process.call_args.kwargs, dict(local_apps=devices, local_sierra=intel,
                                                            local_display=True, preview_drive=path))
            desktop.transcript.return_value = "OW_LINUX_GUEST_STOPPED Apps exit status: 1"
            with self.assertRaises(RuntimeError):
                preview.run(args)
            self.assertEqual(events[-1], "released")

    def test_low_memory_skips_preparation_or_releases_before_boot(self):
        args = preview.arguments(self.base + self.lab + ["--boot"])
        with (patch.object(preview.sys, "platform", "win32"), patch.object(preview.shutil, "which", return_value="qemu"),
              patch.object(preview.tempfile, "TemporaryDirectory", return_value=nullcontext(".")) as scratch,
              patch.object(preview, "scratch_root", return_value=Path(Path.cwd().anchor)),
              patch.object(preview.setup_state, "_mkdir"), patch.object(preview.setup_state, "_private", return_value=True),
              patch.object(preview, "prepare", return_value=nullcontext((self.cd, Mock()))) as seal,
              patch.object(apps, "prepared", return_value=nullcontext((Mock(), Mock()))) as lab,
              patch.object(preview, "check_memory", side_effect=ValueError("low RAM")) as memory,
              patch.object(direct, "process") as process):
            with self.assertRaisesRegex(ValueError, "low RAM"):
                preview.run(args)
            scratch.assert_not_called()
            seal.assert_not_called()
            lab.assert_not_called()
            memory.side_effect = [None, ValueError("low RAM")]
            with self.assertRaisesRegex(ValueError, "low RAM"):
                preview.run(args)
            lab.assert_called_once()
            process.assert_not_called()

    def test_check_both_memory_limits(self):
        for ram, commit in ((11, 12), (12, 11), (12, 12)):
            def fill(status):
                status._obj[2] = ram << 30
                status._obj[4] = commit << 30
                return True

            win = SimpleNamespace(kernel32=SimpleNamespace(GlobalMemoryStatusEx=fill))
            with patch.object(preview.ctypes, "windll", win, create=True):
                if min(ram, commit) < 12:
                    with self.assertRaisesRegex(ValueError, "12 GiB"):
                        preview.check_memory(apps=True)
                else:
                    preview.check_memory(apps=True)
