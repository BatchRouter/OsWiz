"""Synthetic tests only. Never invoke guest disk tools on the host."""
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from contextlib import nullcontext
import socket
from xml.etree import ElementTree as ET

import deploy_new as deploy
import setup_state


class DeploymentTests(unittest.TestCase):
    def test_standalone_cd_verifies_separate_installation_pin(self):
        cd = Mock()
        cd.verify_image.return_value = "1" * 64
        files = {"boot/kernel.bin": {}, "boot/guest.bin": {}, "boot/grub/grub.cfg": {}}
        cd.meta = dict(files=files, profile="ShellWiz")
        args = SimpleNamespace(iso_sha256="1"*64, install_sha256="A"*64)
        self.assertEqual(deploy.whpx.verified_desktop(cd, args), "a"*64)
        for field, value in (("iso_sha256", "9"*64), ("install_sha256", "1"*64),
                             ("install_sha256", ""), ("install_sha256", "X"*64)):
            with self.assertRaises(ValueError):
                deploy.whpx.verified_desktop(cd, SimpleNamespace(**{**vars(args), field: value}))
        for change in (dict(windows={}), dict(macos={}), dict(profile="probe"),
                       dict(files={**files, "windows/dvd.iso": {}})):
            with patch.dict(cd.meta, change), self.assertRaises(ValueError):
                deploy.whpx.verified_desktop(cd, args)
        cd.windows.assert_not_called()

    def test_standalone_requires_disk_only_resume_and_original_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            opts = SimpleNamespace(control=True, state=path, resume=True, disk_only=True,
                                   evidence=None, dvd=None, check_profile=False, mac_feed=False,
                                   install_sha256="a"*64, iso_sha256="b"*64, dvd_sha256="c"*64)
            deploy.setup_host.validate_options(opts)
            for changed in ({"disk_only": False}, {"resume": False}, {"state": None},
                            {"dvd": path}, {"control": False}, {"deploy_new": True}):
                with self.assertRaises(ValueError):
                    deploy.setup_host.validate_options(SimpleNamespace(**{**vars(opts), **changed}))
            (path / "vars.fd").write_bytes(b"vars")
            (path / "code.fd").write_bytes(b"code")
            state = setup_state.State(path / "test.raw", path / "saved.fd", True)
            wire, guest, timer = Mock(), Mock(), Mock()
            guest.vm.poll.return_value = 0
            with patch.object(deploy.setup_host, "cable", return_value=nullcontext(wire)), \
                    patch.object(deploy.setup_host, "request", return_value=b'{"mode":"resume"}'), \
                    patch.object(setup_state, "session", return_value=nullcontext(state)) as save, \
                    patch.object(deploy.whpx, "setup", side_effect=AssertionError("unexpected DVD")), \
                    patch.object(deploy.whpx, "process", return_value=nullcontext((guest, timer))) as launch, \
                    patch.object(deploy.setup_host, "watch"), patch.object(deploy.setup_host, "wait_shell"):
                deploy.setup_host.serve(opts, Mock(), timer, path, path / "log", "qemu", None, 0, 0, None)
            self.assertEqual(save.call_args.kwargs["iso_sha256"], opts.install_sha256)
            self.assertEqual(save.call_args.kwargs["dvd_sha256"], opts.dvd_sha256)
            self.assertIn("order=c,strict=on", launch.call_args.args[0])
            self.assertEqual(wire.sendall.call_args_list[0].args[0], b"OWS1\x1d")

    def test_deployment_and_first_run_have_disjoint_settings(self):
        disk, settings = deploy.answers("Lab & Test", "sv-SE", "en-US", "W. Europe Standard Time")
        pe = ET.fromstring(disk[33*512:].rstrip(b"\0"))
        profile = ET.fromstring(settings)
        self.assertEqual([x.get("pass") for x in pe], ["windowsPE"])
        self.assertEqual([x.get("pass") for x in profile], ["oobeSystem"])
        self.assertEqual(profile.findtext(".//{*}RegisteredOwner"), "Lab & Test")
        self.assertEqual(profile.findtext(".//{*}UserLocale"), "sv-SE")
        self.assertEqual(profile.findtext(".//{*}InputLocale"), "en-US")
        self.assertEqual(profile.findtext(".//{*}HideEULAPage"), "false")
        self.assertIn("STAGE.EXE", pe.findtext(".//{*}Path"))
        for xml in (profile, pe):
            for name in ("AcceptEula", "AutoLogon", "UserAccounts", "ProductKey",
                         "SkipMachineOOBE", "SkipUserOOBE", "FirstLogonCommands",
                         "DiskConfiguration", "ImageInstall"):
                self.assertIsNone(xml.find(".//{*}" + name))
        with self.assertRaises(ValueError):
            deploy.answers("Lab", "invalid", "en-US", "UTC")

    def test_fresh_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            disk = Path(tmp) / "test.raw"
            disk.write_bytes(bytes(4096))
            state = setup_state.State(disk, disk.with_name("vars.fd"), False)
            resumed = setup_state.State(disk, state.variables, True)
            token = b"a"*32
            with self.assertRaises(ValueError):
                deploy.mark_new(state, token)
            with patch.object(setup_state, "DISK_BYTES", 4096):
                with self.assertRaises(ValueError):
                    deploy.mark_new(resumed, token)
                deploy.mark_new(state, token)
                self.assertEqual(disk.read_bytes(), token+bytes(4096-32))
                with self.assertRaises(ValueError):
                    deploy.mark_new(state, token)

    def test_only_one_guest_disk(self):
        disk = Path("test.raw")
        state = setup_state.State(disk, Path("new-vars.fd"), False)
        args = ("qemu", Path("combined.iso"), SimpleNamespace(start=1024, length=4096))
        cmd = deploy.command(*args, state, Path("stage.iso"))
        self.assertEqual(cmd[cmd.index("-display")+1], "none")
        self.assertEqual(cmd[cmd.index("-nic")+1], "none")
        self.assertNotIn("-vnc", cmd)
        self.assertNotIn("-virtfs", cmd)
        self.assertIn("name=org.oswiz.deploy.0", " ".join(cmd))
        self.assertEqual(sum("ide-hd," in part for part in cmd), 1)
        self.assertEqual(cmd.count(state.drive("disk")), 1)
        self.assertIn(state.drive("variables"), cmd)
        self.assertNotIn("clean", deploy.LAYOUT.decode().lower())
        self.assertIn("select disk 0", deploy.LAYOUT.decode())
        with self.assertRaises(ValueError):
            deploy.command(*args, setup_state.State(disk, state.variables, True), Path("stage.iso"))

    def test_progress_order_cannot_skip_deployment(self):
        events = []
        for bad in [b"READY", b"DRIVER", b"", b"CHECK\x00", b"FAILED"]:
            with self.assertRaises(RuntimeError):
                deploy.accept(events, bad)
        for stage in deploy.STEPS:
            deploy.accept(events, stage.encode())
        with self.assertRaises(RuntimeError):
            deploy.accept(events, b"READY")
        self.assertEqual(events, list(deploy.STEPS))

    def test_trial_never_attaches_setup_or_writes_saved_state(self):
        state = setup_state.State(Path("test.raw"), Path("saved.fd"), False)
        trial = deploy.disk_command("qemu", state, overlay=True)
        self.assertIn(state.drive("disk") + ",snapshot=on", trial)
        self.assertNotIn(state.drive("variables"), trial)
        actual = deploy.disk_command("qemu", state, overlay=False)
        self.assertIn(state.drive("disk"), actual)
        self.assertIn(state.drive("variables"), actual)
        for cmd in (trial, actual):
            self.assertIn("order=c,strict=on", cmd)
            self.assertNotIn("-no-reboot", cmd)
            self.assertEqual(cmd[cmd.index("-display")+1], "none")
            self.assertEqual(cmd[cmd.index("-nic")+1], "none")
            for value in ("-blockdev", "ide-cd", "usb-storage", "answer.img", "-vnc"):
                self.assertNotIn(value, " ".join(cmd))

    def test_automatic_deployment_requires_explicit_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            opts = SimpleNamespace(control=True, state=path / "new", resume=False,
                                   evidence=None, dvd=None, check_profile=False,
                                   deploy_new=True, driver=path, helper=path / "tools",
                                   helper_sha256="b"*64)
            deploy.setup_host.validate_options(opts)
            for changed in ({"state": None}, {"deploy_new": False}, {"driver": None},
                            {"resume": True, "state": path}, {"disk_only": True}):
                with self.assertRaises(ValueError):
                    deploy.setup_host.validate_options(SimpleNamespace(**{**vars(opts), **changed}))

    def test_preview_discards_deployment_input(self):
        desktop, video, vm = Mock(), Mock(), Mock()
        desktop.vm.poll.return_value = None
        desktop.transcript.return_value = "KWL_DESKTOP_DONE"
        a, b = socket.socketpair()
        with tempfile.TemporaryDirectory() as tmp, a, b:
            video.stream = a
            view = deploy.Preview(desktop, video, Path(tmp), None)
            view.sample = 100
            b.sendall(b"CK\x04\x00Z")
            view.tick(vm, 1, "APPLY")
            self.assertFalse(view.closed)
            vm.request.assert_not_called()
            self.assertEqual(tuple(view.labels), ("START", *deploy.STEPS))
            video.report.assert_called_once_with(3, view.labels["APPLY"], install=(4, 10))
            b.sendall(b"X")
            view.tick(vm, 2, "BOOT")
            self.assertTrue(view.closed)
            vm.request.assert_not_called()

    def test_only_saved_install_choice_starts_deployment(self):
        for profile in (None, dict(name="Lab", timezone="UTC", locale="en-US", keyboard="en-US")):
            state = setup_state.State(Path("test.raw"), Path("saved.fd"), False)
            guest, timer, wire = Mock(), Mock(), Mock()
            guest.vm.poll.return_value = 0
            args = SimpleNamespace(control=True, resume=False, deploy_new=True, check_profile=False,
                                   state=Path("new"), evidence=None, mac_feed=False)
            with tempfile.TemporaryDirectory() as tmp, \
                    patch.object(deploy.setup_host, "cable", return_value=nullcontext(wire)), \
                    patch.object(deploy.setup_host, "request", return_value=b"data"), \
                    patch.object(deploy.setup_host, "read_profile", return_value=profile), \
                    patch.object(deploy.setup_host, "saved_session", return_value=nullcontext(state)) as save, \
                    patch.object(deploy, "stage_files", return_value=b"a"*32), \
                    patch.object(deploy, "apply") as apply, \
                    patch.object(deploy.whpx, "process", return_value=nullcontext((guest, timer))) as launch, \
                    patch.object(deploy.setup_host, "watch"), patch.object(deploy.setup_host, "wait_shell"):
                folder = Path(tmp)
                (folder / "code.fd").write_bytes(b"test")
                deploy.setup_host.serve(args, Mock(), timer, folder, folder / "test.log",
                                        "qemu", folder / "mix.iso", 512, 2048,
                                        dict(profile="tiny11", locale="en-US", index=1, slim=False))
                self.assertEqual(save.call_count, int(profile is not None))
                self.assertEqual(apply.call_count, int(profile is not None))
                cmd = launch.call_args.args[0]
                self.assertEqual("order=c,strict=on" in cmd, profile is not None)
                self.assertEqual("-blockdev" in cmd, profile is None)
