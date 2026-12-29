"""Synthetic preview preparation and handoff. No VM, firmware or installer."""
from contextlib import nullcontext
import io
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

import app_preview as preview
import deploy_new as deploy


class PreviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.argv = ["--preview", "--state", str(self.root / "new"), "--iso", "desktop.iso",
                     "--ovmf", "firmware", "--tools", "tools.iso", "--iso-sha256", "a"*64,
                     "--install-sha256", "b"*64, "--tools-sha256", "c"*64, "--dvd-sha256", "d"*64]
        self.install = ["--prepare", "--source", "original.iso", "--helper", "stage.exe",
                        "--driver", "drivers", "--helper-sha256", "e"*64]
        self.enterContext(patch.object(preview.whpx, "process", side_effect=AssertionError("unexpected VM")))
        self.launch = self.enterContext(patch.object(preview.installed_apps, "run"))
        self.tools = self.enterContext(patch.object(preview.installed_apps, "tools_image"))
        self.disc = self.enterContext(patch.object(preview.whpx, "Disc"))
        self.enterContext(patch.object(preview.sys, "stdout", io.StringIO()))

    def test_linux_owned_apps_are_only_for_a_prepared_handoff(self):
        opts = self.argv + ["--linux-apps"]
        with patch.object(preview.sys, "stderr", io.StringIO()):
            for flags in ([], ["--fast", "--preload"], ["--handoff", "--on-demand"],
                          ["--handoff", "--preload", "--mac-apps"],
                          ["--handoff", "--preload", "--mac-apps", "--inside-oswiz",
                           "--recovery-iso", "local.iso", "--recovery-sha256", "e"*64, "--intel-sha256", "f"*64],
                          ["--handoff", "--preload"] + self.install):
                with self.subTest(flags), self.assertRaises(SystemExit):
                    preview.arguments(opts + flags)
        preview.run(preview.arguments(opts + ["--handoff", "--preload"]))
        self.assertTrue(self.launch.call_args.args[0].linux_apps)
        self.assertTrue(self.launch.call_args.kwargs["preview"])
        opts += ["--handoff", "--preload", "--mac-apps", "--inside-oswiz"]
        with patch.object(preview.installed_apps, "check_mac_pipe") as check:
            preview.run(preview.arguments(opts))
            check.assert_called_once_with(False)
        self.assertTrue(self.launch.call_args.args[0].mac_apps)
        self.assertTrue(self.launch.call_args.args[0].linux_apps)
        self.assertIsNone(self.launch.call_args.kwargs["button_link"])

    def test_local_display_is_limited_to_linux_managed_apps(self):
        opts = self.argv + ["--local-display", "--handoff", "--preload"]
        with patch.object(preview.sys, "stderr", io.StringIO()):
            for extra in ([], ["--mac-apps", "--inside-oswiz"], ["--linux-apps", "--mac-apps"]):
                with self.assertRaises(SystemExit):
                    preview.arguments(opts + extra)
        preview.run(preview.arguments(opts + ["--linux-apps"]))
        self.assertTrue(self.launch.call_args.args[0].local_display)
        with patch.object(preview.installed_apps, "check_mac_pipe") as check:
            preview.run(preview.arguments(opts + ["--linux-apps", "--mac-apps", "--inside-oswiz"]))
            check.assert_called_once_with(False)
        session = self.launch.call_args.args[0]
        self.assertTrue(session.mac_apps and session.local_display and session.linux_apps)

    def test_explicit_opt_in_and_disjoint_inputs(self):
        with patch.object(preview.sys, "stderr", io.StringIO()):
            for bad in (self.argv[1:], self.argv[:-2], self.argv + self.install[:-2],
                        self.argv + self.install[1:], self.argv + ["--prepare"],
                        self.argv + ["--mac-console"], self.argv + ["--command", "calc"],
                        self.argv + ["--mac-apps"], self.argv + ["--inside-oswiz"],
                        self.argv + ["--mac-buttons"], self.argv + ["--fast"],
                        self.argv + ["--preload"],
                        self.argv + ["--fast", "--preload", "--on-demand"],
                        self.argv + ["--fast", "--preload", "--prepare-warm"],
                        self.argv + self.install + ["--fast", "--preload"],
                        self.argv + ["--fast", "--on-demand", "--mac-apps", "--inside-oswiz", "--prepare-warm"],
                        self.argv + ["--prepare-warm"],
                        self.argv + self.install + ["--fast", "--on-demand", "--prepare-warm"]):
                with self.subTest(bad), self.assertRaises(SystemExit):
                    preview.arguments(bad)
        args = preview.arguments(self.argv + self.install)
        args.preview = False
        with self.assertRaises(ValueError):
            preview.run(args)
        self.tools.assert_not_called()
        self.disc.assert_not_called()
        self.launch.assert_not_called()

    def idle(self, extra, *, preload=False):
        args = preview.arguments(self.argv + (["--preload"] if preload else ["--on-demand"]) + extra)
        preview.run(args)
        demand = self.launch.call_args.kwargs["demand"]
        desktop = Mock()
        desktop.vm.poll.return_value = None
        desktop.transcript.return_value = ""
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        b.settimeout(1)
        demand.greet(desktop, a)
        self.assertEqual(b.recv(5), b"OWS1\x9f" if preload else b"OWS1\x9c" if args.prepare else b"OWS1\x9d")
        return demand, b

    def test_recovery_requires_all_pins_and_a_separate_channel(self):
        opts = ["--recovery-iso", "combined.iso", "--recovery-sha256", "5"*64, "--intel-sha256", "6"*64]
        with patch.object(preview.sys, "stderr", io.StringIO()):
            for other in (["--handoff", "--preload"] + opts[:-2], ["--fast", "--preload"] + opts,
                          ["--handoff", "--on-demand"] + opts + self.install,
                          ["--handoff", "--preload", "--mac-apps", "--inside-oswiz"] + opts):
                with self.assertRaises(SystemExit):
                    preview.arguments(self.argv + other)
        for mode in ("--on-demand", "--preload"):
            preview.run(preview.arguments(self.argv + ["--handoff", mode] + opts))
            session = self.launch.call_args.args[0]
            self.assertTrue(session.temporary and session.handoff and not session.mac_apps)
            self.assertEqual(session.install_sha256, "b"*64)
            source = self.launch.call_args.kwargs["recovery"]
            self.assertEqual(source.iso, Path("combined.iso"))
            self.assertEqual(source.iso_sha256, "5"*64)
            self.assertEqual(source.intel_sha256, "6"*64)
            self.assertFalse(source.boot_standalone)
        with patch.object(preview.sys, "stderr", io.StringIO()), self.assertRaises(SystemExit):
            preview.arguments(self.argv + ["--handoff", "--preload", "--boot-standalone"])
        preview.run(preview.arguments(self.argv + ["--handoff", "--preload", "--boot-standalone"] + opts))
        self.assertTrue(self.launch.call_args.kwargs["recovery"].boot_standalone)

    def test_first_combined_boot_waits_for_one_panel_request_and_binds_the_source(self):
        opts = ["--handoff", "--recovery-iso", "original.iso", "--recovery-sha256", "b"*64,
                "--intel-sha256", "6"*64] + self.install
        with patch.object(preview.sys, "stderr", io.StringIO()):
            for value, wrong in (("--recovery-iso", "different.iso"), ("--recovery-sha256", "f"*64)):
                invalid = opts.copy()
                invalid[invalid.index(value)+1] = wrong
                with self.assertRaises(SystemExit):
                    preview.arguments(self.argv + ["--on-demand"] + invalid)
            with self.assertRaises(SystemExit):
                preview.arguments(self.argv + ["--preload"] + opts)
        with patch.object(preview, "prepare") as prepare:
            demand, guest = self.idle(opts)
            prepare.assert_not_called()
            self.assertTrue(demand.args.prepare)
            self.assertEqual(self.launch.call_args.kwargs["recovery"].iso, demand.args.source)
            guest.sendall(b'{"mode":"preview-apps"}\n')
            self.assertTrue(demand.start())
            prepare.assert_called_once_with(demand.args, progress=demand)
            with self.assertRaises(RuntimeError):
                demand.start()

    def test_preload_resumes_one_offline_preview_only(self):
        with patch.object(preview, "prepare") as prepare:
            panel, guest = self.idle(["--fast"], preload=True)
            guest.sendall(b'{"mode":"resume"}\n')
            self.assertTrue(panel.start())
            self.assertIn(b"WSL2", guest.recv(1024))
            self.assertTrue(self.launch.call_args.args[0].temporary)
            with self.assertRaises(RuntimeError):
                panel.start()
            for other in (b'{"mode":"preview-apps"}\n', b'{"mode":"resume","other":1}\n'):
                panel, guest = self.idle(["--fast"], preload=True)
                guest.sendall(other)
                with self.assertRaises(ValueError):
                    panel.start()
            panel, guest = self.idle(["--fast"])
            guest.sendall(b'{"mode":"resume"}\n')
            with self.assertRaises(ValueError):
                panel.start()
            prepare.assert_not_called()

    def test_handoff_needs_offline_panel_and_separate_desktop(self):
        with patch.object(preview.sys, "stderr", io.StringIO()):
            for invalid in ([], ["--fast", "--on-demand"], ["--on-demand", "--prepare-warm"],
                            ["--preload", "--on-demand"], ["--preload"] + self.install):
                with self.assertRaises(SystemExit):
                    preview.arguments(self.argv + ["--handoff"] + invalid)
        for mode in ("--on-demand", "--preload"):
            preview.run(preview.arguments(self.argv + ["--handoff", mode]))
            args = self.launch.call_args.args[0]
            self.assertTrue(args.handoff and args.temporary and args.inside_oswiz and not args.fast)
            self.assertTrue(self.launch.call_args.kwargs["preview"])
            self.assertIsInstance(self.launch.call_args.kwargs["demand"], preview.Demand)

    def test_fast_mac_feed_still_requires_a_private_pipe(self):
        flags = ["--fast", "--on-demand", "--mac-apps", "--inside-oswiz"]
        with patch.object(preview.installed_apps, "check_mac_pipe", side_effect=ValueError("WZM1")) as check:
            with self.assertRaisesRegex(ValueError, "WZM1"):
                preview.run(preview.arguments(self.argv + flags))
            self.launch.assert_not_called()
            check.side_effect = None
            preview.run(preview.arguments(self.argv + flags))
        args = self.launch.call_args.args[0]
        self.assertTrue(args.fast and args.mac_apps and args.inside_oswiz and args.temporary)
        self.assertIsInstance(self.launch.call_args.kwargs["demand"], preview.Demand)

    def test_start_requires_one_exact_request(self):
        for invalid in (b'{"mode":"persistent"}\n', b'{"mode":"preview-apps","exe":"anything"}\n',
                        b'{"mode":"preview-apps"}\nmore'):
            demand, guest = self.idle(self.install)
            guest.sendall(invalid)
            with self.assertRaises(ValueError):
                demand.start()
        self.tools.assert_not_called()
        self.disc.assert_not_called()

    def test_clean_disconnect_and_no_early_disk(self):
        demand, guest = self.idle(self.install)
        guest.close()
        self.assertFalse(demand.start())
        self.tools.assert_not_called()
        self.disc.assert_not_called()

    def test_only_deploy_after_click_and_cannot_replay(self):
        with patch.object(preview, "prepare") as prepare:
            demand, guest = self.idle(self.install + ["--fast"])
            prepare.assert_not_called()
            guest.sendall(b'{"mode":"preview-apps"}\n')
            self.assertTrue(demand.start())
            prepare.assert_called_once_with(demand.args, progress=demand)
            self.assertIn(b"WSL2", guest.recv(1024))
            with self.assertRaises(RuntimeError):
                demand.start()
            demand.tick(None, 1, "APPLY")
            guest.sendall(b"X")
            self.assertFalse(demand.connected())

    def test_existing_base_never_redeployed(self):
        with patch.object(preview, "prepare") as prepare:
            demand, guest = self.idle([])
            guest.sendall(b'{"mode":"preview-apps"}\n')
            self.assertTrue(demand.start())
            self.assertIn(b"KernelWiz", guest.recv(1024))
            prepare.assert_not_called()

    def test_mac_pipe_required_before_preparing_a_preview(self):
        flags = ["--mac-apps", "--inside-oswiz"]
        with patch.object(preview.installed_apps, "check_mac_pipe", side_effect=ValueError("WZM1")) as check:
            with self.assertRaisesRegex(ValueError, "WZM1"):
                preview.run(preview.arguments(self.argv + self.install + flags))
            check.assert_called_once_with(False)
            self.tools.assert_not_called()
            self.launch.assert_not_called()
            check.side_effect = None
            preview.run(preview.arguments(self.argv + flags))
        session, = self.launch.call_args.args
        self.assertTrue(session.mac_apps and session.temporary and session.inside_oswiz)
        self.assertFalse(session.mac_console)

    def test_mac_button_handshake_precedes_any_disk_preparation(self):
        args = preview.arguments(self.argv + self.install + ["--mac-apps", "--inside-oswiz", "--mac-buttons"])
        link = (Mock(), Mock())
        with patch.object(preview.installed_apps, "authorized_buttons",
                          side_effect=ValueError("Mac offer")) as auth, patch.object(preview, "prepare") as prep:
            with self.assertRaisesRegex(ValueError, "Mac offer"):
                preview.run(args)
            prep.assert_not_called()
            self.launch.assert_not_called()
            auth.side_effect = None
            auth.return_value = nullcontext(link)
            preview.run(args)
            prep.assert_called_once_with(args)
            self.assertIs(self.launch.call_args.kwargs["button_link"], link)
            self.assertTrue(self.launch.call_args.args[0].mac_apps)

    def test_resume_never_redeploys(self):
        args = preview.arguments(self.argv)
        with patch.object(deploy, "run") as prepare:
            preview.run(args)
            prepare.assert_not_called()
        session, = self.launch.call_args.args
        self.assertEqual(self.launch.call_args.kwargs, {"preview": True, "button_link": None})
        self.assertTrue(session.temporary and session.inside_oswiz)
        self.assertFalse(session.mac_apps or session.mac_console)
        for key in ("state", "tools", "tools_sha256", "iso", "iso_sha256", "install_sha256",
                    "dvd_sha256", "ovmf"):
            self.assertEqual(getattr(session, key), getattr(args, key))

    def test_verify_before_deployment_and_stop_on_failure(self):
        args = preview.arguments(self.argv + self.install)
        desktop = Mock()
        self.disc.return_value = nullcontext(desktop)
        with patch.object(deploy, "run", side_effect=RuntimeError("apply failed")) as prepare, \
                patch.object(preview.whpx, "verified_desktop") as verify:
            args.state.mkdir()
            with self.assertRaises(ValueError):
                preview.run(args)
            self.tools.assert_not_called()
            args.state.rmdir()
            self.tools.return_value = None
            with self.assertRaises(ValueError):
                preview.run(args)
            self.disc.assert_not_called()
            self.tools.return_value = args.tools
            desktop.unchanged.side_effect = ValueError("desktop changed")
            with self.assertRaisesRegex(ValueError, "desktop changed"):
                preview.run(args)
            verify.assert_called_once_with(desktop, args)
            prepare.assert_not_called()
            desktop.unchanged.side_effect = None
            with self.assertRaisesRegex(RuntimeError, "apply failed"):
                preview.run(args)
            self.tools.assert_called_with(args.tools, args.tools_sha256)
            deployment, = prepare.call_args.args
            self.assertEqual(prepare.call_args.kwargs, {"preview_tools_sha256": args.tools_sha256})
            self.assertTrue(deployment.deploy_new)
            self.assertFalse(deployment.check_boot)
            self.assertEqual(deployment.iso, args.source)
            self.assertEqual(deployment.iso_sha256, args.install_sha256)
            for key in ("state", "driver", "helper", "helper_sha256", "ovmf", "dvd_sha256"):
                self.assertEqual(getattr(deployment, key), getattr(args, key))
            self.assertFalse(deployment.evidence.parent.exists())
            self.launch.assert_not_called()
            deployment.check_boot = True
        with patch.object(deploy.sys, "platform", "win32"), self.assertRaisesRegex(ValueError, "separately"):
            deploy.run(deployment, preview_tools_sha256=args.tools_sha256)

    def test_only_preview_stages_audit_profile_and_binds_tools_before_launch(self):
        args = preview.arguments(self.argv + self.install)
        desktop, source, state = Mock(), Mock(path=args.source), Mock()
        desktop.meta = dict(profile="ShellWiz", files={
            "boot/kernel.bin": {}, "boot/guest.bin": {}, "boot/grub/grub.cfg": {}})
        desktop.verify_image.return_value = args.iso_sha256
        source.verify_image.return_value = args.install_sha256
        source.windows.return_value = (Mock(), None, dict(profile="tiny11", index=1, locale="en-US"))
        self.disc.side_effect = [nullcontext(desktop), nullcontext(source)]
        with patch.object(deploy.sys, "platform", "win32"), \
                patch.object(deploy.shutil, "which", return_value="qemu"), \
                patch.object(deploy.whpx.uefi, "firmware", return_value=b"varsCODE"), \
                patch.object(deploy.whpx.uefi, "READER_FIRMWARE", [("vars", 4, "hash")]), \
                patch.object(deploy.setup_state, "session", return_value=nullcontext(state)) as save, \
                patch.object(deploy, "tools") as stage, patch.object(deploy, "apply") as apply:
            def check_apply(qemu, dvd, region, machine, folder, token, *, proof):
                self.launch.assert_not_called()
                self.assertIs(machine, state)
                self.assertEqual(dvd, args.source)
                self.assertEqual((folder / "code.fd").read_bytes(), b"CODE")
                pe = ET.fromstring((folder / "diagnostic.img").read_bytes()[33*512:].rstrip(b"\0"))
                self.assertEqual([x.get("pass") for x in pe], ["windowsPE"])
                self.assertIn("STAGE.EXE", pe.findtext(".//{*}Path"))
                self.assertNotIn(b"--guest-launcher", ET.tostring(pe))
                self.assertEqual(stage.call_args.args[:5],
                                 (folder / "stage.iso", args.helper, args.helper_sha256, args.driver, token))

            apply.side_effect = check_apply
            preview.run(args)
            apply.assert_called_once()
            source.windows.assert_called_once_with(args.dvd_sha256)
            self.assertFalse(save.call_args.kwargs["resume"])
            self.assertEqual(save.call_args.kwargs["preview_tools_sha256"], args.tools_sha256)
            self.assertEqual(save.call_args.kwargs["iso_sha256"], args.install_sha256)
            self.launch.assert_called_once()
            profile = ET.fromstring(stage.call_args.args[-1])
            self.assertEqual([x.get("pass") for x in profile], ["oobeSystem", "auditUser"])
            self.assertEqual(profile[0].findtext(".//{*}Reseal/{*}Mode"), "Audit")
            self.assertEqual([x.text for x in profile.iterfind(".//{*}Path")],
                             [r"D:\OSWIZ.EXE --guest-launcher"])
            for name in ("AutoLogon", "UserAccounts", "Password", "ProductKey"):
                self.assertIsNone(profile.find(".//{*}" + name))
            deploy.stage_files(self.root / "normal", args, dict(name="Lab", locale="en-US",
                               keyboard="en-US", timezone="UTC"), b"CODE")
            normal = stage.call_args.args[-1]
            self.assertNotIn(b"--guest-launcher", normal)
            self.assertNotIn(b"Audit", normal)
