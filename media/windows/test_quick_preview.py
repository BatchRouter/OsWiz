"""No installation, virtualization or external files needed."""
from contextlib import contextmanager, nullcontext, redirect_stderr
import hashlib
import importlib.util
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import quick_preview as preview
import direct_desktop as direct
from disc import Extent, SECTOR
from macos import sierra


class CompactPreview(unittest.TestCase):
    def setUp(self):
        self.base = ["--base-iso", "base.iso", "--base-sha256", "a" * 64]
        self.source = ["--source", "previous.iso", "--source-sha256", "b" * 64]
        self.pair = ["--tiny11-iso", "win.iso", "--tiny11-report", "report.json",
                     "--intel-iso", "intel.iso", "--intel-sha256", "c" * 64]
        self.clean = [
            "OW_LINUX_DVD_VERIFIED", "OW_LINUX_DUAL_VIDEO",
            "OW_LINUX_GUEST_STOPPED Windows exit status: 0",
            "OW_LINUX_GUEST_STOPPED Sierra exit status: 0", "OW_LINUX_PREVIEW_ENDED",
        ]

    def test_export_is_explicit_and_needs_a_boot(self):
        opts = self.base + self.source
        save = ["--save-after-preview", "new.iso"]
        library = ["--vm-library", "VMs"]
        for extra in (["--check-only", *save], ["--boot", *library]):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                preview.arguments(opts + extra)
        args = preview.arguments(opts + ["--boot"] + save + library)
        self.assertEqual((args.save_after_preview, args.vm_library), (Path("new.iso"), Path("VMs")))

    def test_stop_requires_both_guests_after_a_verified_boot(self):
        complete = "\r\n".join(self.clean)
        self.assertTrue(preview.completed_preview(complete))
        self.assertTrue(preview.completed_preview(complete.replace("Sierra", "IntelEfi")))
        for missing in self.clean:
            self.assertFalse(preview.completed_preview(complete.replace(missing, "")))
        for error in ("OW_LINUX_GUEST_PANIC Sierra", "OW_LINUX_MANAGER_FAILED", "OW_LINUX_GUEST_SHUTDOWN Windows reset",
                      "OW_LINUX_PREVIEW_LOST Windows", "OW_LINUX_SESSION_ERROR"):
            self.assertFalse(preview.completed_preview(complete + "\n" + error))
        self.assertFalse(preview.completed_preview(complete.replace("status: 0", "status: 1")))
        self.assertFalse(preview.completed_preview("\n".join(reversed(self.clean))))

    def test_exactly_one_mode_and_one_complete_source(self):
        for argv in [[], ["--check-only"], self.source, self.pair,
                     ["--boot", "--check-only", *self.source], ["--boot", *self.pair[:-2]],
                     ["--boot", *self.source, *self.pair], ["--boot", *self.source[:-2]]]:
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                preview.arguments(self.base + argv)
        for option in (self.pair, self.source):
            args = preview.arguments([*self.base, "--check-only", *option])
            self.assertTrue(args.check_only)
            self.assertFalse(args.boot)
            self.assertFalse(args.sierra_diagnostics)
            self.assertTrue(preview.arguments([*self.base, "--check-only", *option,
                                              "--sierra-diagnostics"]).sierra_diagnostics)

    @unittest.skipUnless(importlib.util.find_spec("pycdlib"), "optional local builder")
    def test_console_requires_explicit_diskless_selection(self):
        opts = self.base + self.source + ["--check-only", "--sierra-console"]
        args = preview.arguments(opts)
        self.assertTrue(args.sierra_console)
        self.assertFalse(args.sierra_diagnostics)
        for extra in (["--sierra-diagnostics"],
                      ["--prepared-apps", "d" * 64, "--app-kit", "kit", "--vm-library", "library"]):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                preview.arguments(opts + extra)

    def test_console_loader_and_mode_must_agree(self):
        recovery = preview.recovery_iso
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        volume = Extent(0, recovery.DISC_SIZE)
        for console, args in ((True, "boot.efi -v debug=0x108 serial=1\0"),
                              (False, "boot.efi -v -s debug=0x100\0")):
            with (patch.object(sierra, "configuration", return_value=(folder, "a" * 64)),
                  patch.object(recovery, "trusted_boot_image", return_value=args.encode("utf-16le")),
                  self.assertRaisesRegex(ValueError, "matching recovery-console"),
                  preview.diagnostic_disc(None, volume, folder, lambda p: p, console=console)):
                self.fail("Cannot start the wrong recovery loader")

    def test_diagnostics_reuse_only_the_verified_gpt_with_a_new_catalog(self):
        recovery = preview.recovery_iso
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = folder / "old.iso"
        gpt = b"B" * (4 * SECTOR)
        old = b"Z" * (2 * SECTOR) + gpt + b"T" * SECTOR
        path.write_bytes(b"A" * SECTOR + old)
        fat = recovery.boot_image(b"local test loader", b"test driver")
        for obj, key, value in [(recovery, "DISC_SIZE", len(gpt)),
                                (recovery, "DISC_SHA", hashlib.sha256(gpt).hexdigest())]:
            self.enterContext(patch.object(obj, key, value))
        self.enterContext(patch.object(sierra, "configuration", return_value=(folder, "a" * 64)))
        self.enterContext(patch.object(recovery, "trusted_boot_image", return_value=fat))
        locks = []

        def lock(file):
            locks.append(file.name)
            return file

        def rebuild(volume):
            return preview.diagnostic_disc((path, SECTOR), volume, folder, lock)

        with self.assertRaisesRegex(ValueError, "verified Sierra"), rebuild(None):
            self.fail("Generic EFI must not use a Sierra loader")
        self.assertEqual(locks, [])
        with rebuild(Extent(2 * SECTOR, len(gpt))) as (view, region, source, sha):
            self.assertEqual(locks, ["recovery.efi", "OpenHfsPlus.efi", "sierra-layout.bin"])
            self.assertEqual(source, (path, 3 * SECTOR))
            self.assertEqual(region.length, len(gpt))
            self.assertEqual(hashlib.sha256(view.read()).hexdigest(), sha)
            view.seek(region.start)
            self.assertEqual(view.read(region.length), gpt)
        self.assertEqual(path.read_bytes(), b"A" * SECTOR + old)

    def test_diagnostics_reject_mismatched_loader_before_writing(self):
        recovery = preview.recovery_iso
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "recovery.efi").write_bytes(b"changed")
        with (patch.object(sierra, "configuration", return_value=(folder, "a" * 64)),
              self.assertRaisesRegex(ValueError, "SHA-256"),
              preview.diagnostic_disc(None, Extent(0, recovery.DISC_SIZE), folder, lambda p: p)):
            self.fail("Unexpected disc")
        self.assertFalse((folder / "sierra-layout.bin").exists())

    def test_input_pin_fails_closed_and_unlocks(self):
        events = []

        @contextmanager
        def lock(path):
            events.append("lock")
            try:
                yield path
            finally:
                events.append("release")

        args = preview.arguments(self.base + self.source + ["--boot"])
        with (patch.object(preview, "locked_file", lock),
              patch.object(preview, "Disc", return_value=nullcontext(Mock())),
              patch.object(preview, "pin", side_effect=ValueError("digest")),
              patch.object(preview, "author") as write, self.assertRaisesRegex(ValueError, "digest")):
            with preview.prepare(args, Path.cwd()):
                self.fail("unexpected preview")
        self.assertEqual(events, ["lock", "release"])
        write.assert_not_called()

    def test_temp_uses_canonical_name_and_checks_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            self.assertEqual(preview.scratch_root(tmp), path.resolve(strict=True))
            original = preview.setup_state._check
            seen = 0

            def swap(folder, **kwargs):
                nonlocal seen
                identity = original(folder, **kwargs)
                if folder.name == path.name:
                    seen += 1
                    if seen == 2:
                        return [-1, -1]
                return identity

            with patch.object(preview.setup_state, "_check", swap), self.assertRaisesRegex(ValueError, "identity"):
                preview.scratch_root(tmp)

    def test_check_memory_before_launch(self):
        for ram, commit, expected in ((8703, 12000, None), (12000, 8703, None),
                                      (8704, 12000, None), (12000, 9215, None),
                                      (9216, 12000, None), (12000, 10239, None),
                                      (10240, 10240, 7680), (20000, 20000, 7680)):
            def fill(status):
                status._obj[2] = ram << 20
                status._obj[4] = commit << 20
                return True

            win = SimpleNamespace(kernel32=SimpleNamespace(GlobalMemoryStatusEx=fill))
            with patch.object(direct.ctypes, "windll", win, create=True):
                if expected is None:
                    with self.assertRaisesRegex(ValueError, "10 GiB"):
                        preview.check_memory()
                else:
                    self.assertEqual(preview.check_memory(), expected)

    def test_check_only_never_opens_a_machine_and_boot_holds_inputs(self):
        events = []

        @contextmanager
        def prepare(args, folder):
            events.append("locked")
            try:
                yield Mock(), folder / "preview.vmdk"
            finally:
                events.append("released")

        with (patch.object(preview.sys, "platform", "win32"),
              patch.object(preview.shutil, "which", return_value="qemu"),
              patch.object(preview.tempfile, "TemporaryDirectory", return_value=nullcontext(".")),
              patch.object(preview.setup_state, "_mkdir"), patch.object(preview.setup_state, "_private", return_value=True),
              patch.object(preview, "prepare", prepare), patch.object(direct, "process") as process,
              patch.object(preview, "check_memory") as memory,
              patch.object(preview.setup_host, "wait_shell", side_effect=lambda _: events.append("active"))):
            # A CI checkout can exceed the AF_UNIX limit. Keep the synthetic
            # private directory short without opening a socket or touching it.
            with patch.object(preview, "scratch_root", return_value=Path(Path.cwd().anchor)):
                preview.run(preview.arguments(self.base + self.pair + ["--check-only"]))
                process.assert_not_called()
                memory.assert_not_called()
                self.assertEqual(events, ["locked", "released"])
                desktop = Mock()
                desktop.transcript.return_value = ""
                process.return_value = nullcontext((desktop, None))
                preview.run(preview.arguments(self.base + self.source + ["--boot"]))
                self.assertEqual(events[-3:], ["locked", "active", "released"])
                self.assertEqual(memory.call_args_list, [call(apps=False)] * 2)
                options = process.call_args.kwargs
                self.assertEqual(options.pop("preview_drive").name, "preview.vmdk")
                self.assertEqual(options, dict(installer=True, local_display=True, boot_disc=True))
                for marker in ("OW_LINUX_MANAGER_FAILED", "OW_LINUX_PREVIEW_LOST Windows InvalidData"):
                    desktop.transcript.return_value = marker
                    with self.assertRaises(RuntimeError):
                        preview.run(preview.arguments(self.base + self.source + ["--boot"]))
                    self.assertEqual(events[-1], "released")
                args = preview.arguments(self.base + self.source + ["--boot", "--save-after-preview", "new.iso"])
                with patch.object(preview, "check_destination"), patch.object(preview, "staged_preview") as stage:
                    desktop.transcript.return_value = "OW_LINUX_DUAL_VIDEO"
                    with self.assertRaises(preview.IncompletePreview):
                        preview.run(args)
                    stage.assert_not_called()
                    desktop.transcript.return_value = "\n".join(self.clean)
                    stage.return_value = nullcontext(lambda: events.append("published"))
                    preview.run(args)
                    stage.assert_called_once()
                    self.assertEqual(events[-4:], ["locked", "active", "released", "published"])

    def test_only_one_optical_drive_and_no_ports(self):
        cd = object.__new__(preview.LogicalDisc)
        cd.meta = {"desktop_mode": "kernelwiz-handoff-v1", "guest_media": "ahci-v1"}
        cd.section = lambda _: (SimpleNamespace(start=2, length=16), None)
        cd.stream = io.BytesIO(b"--OSWIZL2\x08" + bytes(8))
        path = Path.cwd() / "preview.vmdk"
        kwargs = dict(installer=True, boot_disc=True, local_display=True, preview_drive=path)
        cmd, ports = direct.command("qemu", cd, **kwargs)
        self.assertFalse(ports)
        self.assertIn("-S", cmd)
        self.assertEqual(cmd.count("-drive"), 1)
        self.assertTrue(cmd[cmd.index("-drive") + 1].endswith("readonly=on,file=" + str(path)))
        self.assertEqual(cmd[cmd.index("-nic") + 1], "none")
        self.assertNotIn("-blockdev", cmd)
        for change in (dict(installer=False), dict(boot_disc=False), dict(local_display=False), dict(fresh=()),
                       dict(mac_apps=True), dict(local_apps=()), dict(local_sierra=()), dict(local_pair=()),
                       dict(preview_drive=Path("preview.vmdk"))):
            with self.assertRaisesRegex(ValueError, "diskless"):
                direct.command("qemu", cd, **{**kwargs, **change})

    def test_bad_block_graph_never_resumes_cpus(self):
        session = Mock()
        cd = Mock()
        folder = Path.cwd()
        log = Mock()
        log.makefile.return_value = nullcontext(io.BytesIO())
        with (patch.object(direct, "command", return_value=(["qemu", "-m", "7680"], [])),
              patch.object(direct, "check_memory", return_value=7680) as check,
              patch.object(direct.whpx, "process", return_value=nullcontext((session, Mock()))) as spawn,
              patch.object(direct.setup_host, "cable", return_value=nullcontext(log)),
              patch.object(direct, "Desktop"), patch.object(direct.threading, "Thread"),
              patch.object(preview.preview_drive, "check_drive", side_effect=ValueError("drive")),
              self.assertRaisesRegex(ValueError, "drive")):
            with direct.process("qemu", cd, folder, folder / "log", installer=True, boot_disc=True,
                                local_display=True, preview_drive=folder / "preview.vmdk"):
                self.fail("unexpected resume")
        session.request.assert_not_called()
        check.assert_called_once_with()
        self.assertEqual(spawn.call_args.args[0], ["qemu", "-m", "7680"])
