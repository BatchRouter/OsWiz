"""Diskless Intel previews use synthetic frames and mocked QMP sessions here."""
from contextlib import contextmanager, nullcontext, redirect_stdout, redirect_stderr
import base64
import io
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zlib

import intel_preview as lab

IMAGE = b"P6\n2 1\n255\n\x11\x22\x33\x55\x66\x77"


class IntelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "frame.ppm"
        self.desktop, self.guest, self.channel = Mock(), Mock(), Mock()
        self.desktop.transcript.return_value = ""
        self.guest.vm.poll.return_value = None
        self.display = lab.Display(self.desktop, self.guest, self.channel, self.path)
        self.payload = IMAGE

        def dump(command, *, filename):
            self.assertEqual(command, "screendump")
            self.assertEqual(filename, str(self.path))
            self.path.write_bytes(self.payload)
        self.guest.request.side_effect = dump

    def test_boot_disc_only_when_the_desktop_and_both_installers_are_on_it(self):
        args = SimpleNamespace(desktop_iso=None, desktop_sha256="b"*64, local_display=True)
        for support, separate in [(True, False), (False, False), (True, True)]:
            cd = Mock(meta=dict(desktop_mode="kernelwiz-handoff-v1", files={
                "boot/kernel.bin": 1, "boot/grub/grub.cfg": 2}))
            if support:
                cd.meta["guest_media"] = "ahci-v1"
            args.desktop_iso = self.path if separate else None
            other = Mock(meta=cd.meta)
            with patch.object(lab.whpx, "Disc", return_value=nullcontext(other)), \
                    patch.object(lab.whpx, "verified_desktop"), patch.object(lab, "layout"), \
                    patch.object(lab.setup_host, "wait_shell"), \
                    patch("direct_desktop.process", return_value=nullcontext((self.desktop, None))) as start:
                lab.linux_preview(args, "qemu", cd, self.root, "dvd", "mac", "recovery")
            options = start.call_args.kwargs
            self.assertTrue(options["local_display"])
            self.assertEqual(options["boot_disc"], support and not separate)
            self.assertEqual(options["local_pair"], None if options["boot_disc"] else
                             (cd, "dvd", "mac", "recovery"))

    def test_guest_loss_fails_saved_disc_even_after_clean_process_exit(self):
        cd = Mock(meta=dict(desktop_mode="kernelwiz-handoff-v1", guest_media="ahci-v1"))
        args = SimpleNamespace(desktop_iso=None, local_display=True)
        for marker, message in (("OW_LINUX_GUEST_SHUTDOWN Windows reset", "Windows"),
                                ("OW_LINUX_PREVIEW_LOST IntelEfi InvalidData", "Intel EFI"),
                                ("OW_LINUX_GUEST_PANIC Sierra pause", "Sierra"),
                                ("OW_LINUX_SESSION_ERROR InvalidData", "guest manager")):
            self.desktop.transcript.return_value = "\n".join([
                "OW_LINUX_DUAL_VIDEO", marker, "OW_LINUX_GUEST_STOPPED Windows exit status: 0",
                "OW_LINUX_GUEST_STOPPED Sierra exit status: 0", "OW_LINUX_PREVIEW_ENDED"])
            with (self.subTest(marker=marker), patch.object(lab.setup_host, "wait_shell"),
                  patch("direct_desktop.process", return_value=nullcontext((self.desktop, None))),
                  self.assertRaisesRegex(RuntimeError, message)):
                lab.linux_preview(args, "qemu", cd, self.root, "dvd", "mac", "recovery")

    def test_generic_efi_requires_one_capable_boot_dvd(self):
        args = SimpleNamespace(desktop_iso=None)
        cd = Mock(meta=dict(desktop_mode="kernelwiz-handoff-v1", guest_media="ahci-v1",
                            intel_media="efi-dvd-v1"))
        with patch.object(lab.setup_host, "wait_shell"), \
                patch("direct_desktop.process", return_value=nullcontext((self.desktop, None))) as start:
            for feature in ("guest_media", "intel_media"):
                with patch.dict(cd.meta, {feature: "unsupported"}), self.assertRaisesRegex(ValueError, "combined"):
                    lab.linux_preview(args, "qemu", cd, self.root, "dvd", "efi", None)
            args.desktop_iso = self.path
            with self.assertRaisesRegex(ValueError, "combined"):
                lab.linux_preview(args, "qemu", cd, self.root, "dvd", "efi", None)
            start.assert_not_called()
            args.desktop_iso = None
            lab.linux_preview(args, "qemu", cd, self.root, "dvd", "efi", None)
            self.assertTrue(start.call_args.kwargs["boot_disc"])
            self.assertIsNone(start.call_args.kwargs["local_pair"])

    def test_generic_efi_apps_check_the_actual_boot_desktop(self):
        opts = SimpleNamespace(iso=self.path, iso_sha256="b"*64, intel_sha256="e"*64, boot_standalone=True)
        base = Mock(meta=dict(desktop_mode="kernelwiz-handoff-v1", files={}, guest_media="ahci-v1",
                              app_media="sierra-dvd-v1", intel_media="efi-dvd-v1"))
        cd = Mock(meta=dict(desktop_mode="kernelwiz-handoff-v1", files={}, guest_media="ahci-v1"))
        with patch.object(lab.whpx, "Disc", side_effect=lambda path: nullcontext(cd)), \
                patch.object(lab, "media", return_value=("efi", "windows")), \
                patch.object(lab, "recovery_volume", return_value=None) as volume:
            with lab.recovery_source(base, opts, "d"*64, linux_apps=True) as parts:
                self.assertEqual(parts, (cd, "efi", None))
            opts.boot_standalone = False
            with self.assertRaisesRegex(ValueError, "Generic Intel EFI"), \
                    lab.recovery_source(base, opts, "d"*64, linux_apps=True):
                self.fail()
            cd.meta.update(base.meta)
            with self.assertRaisesRegex(ValueError, "Sierra"), lab.recovery_source(base, opts, "d"*64):
                self.fail()
            volume.side_effect = ValueError("Recovery volume SHA-256 mismatch")
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"), \
                    lab.recovery_source(base, opts, "d"*64, linux_apps=True):
                self.fail()

    def test_local_display_requires_linux_managed_optical_guests(self):
        flags = ["--iso", "combined.iso", "--iso-sha256", "a"*64, "--intel-sha256", "b"*64,
                 "--dvd-sha256", "c"*64, "--local-display"]
        with patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
            lab.arguments([*flags, "--ovmf", "firmware", "--with-windows"])
        self.assertTrue(lab.arguments([*flags, "--linux-guests"]).local_display)

    def test_recovery_requires_matching_verified_desktop_and_nested_volume(self):
        opts = SimpleNamespace(iso=self.path, iso_sha256="b"*64, intel_sha256="e"*64)
        base = SimpleNamespace(meta=dict(desktop_mode="kernelwiz-handoff-v1", files={"boot/guest.bin": 1}))
        cd = Mock(meta=dict(desktop_mode="kernelwiz-handoff-v1", files={"boot/guest.bin": 2}))
        with patch.object(lab.whpx, "Disc", side_effect=lambda path: nullcontext(cd)), \
                patch.object(lab, "media", return_value=("efi", "windows")) as media, \
                patch.object(lab, "recovery_volume", return_value=None) as volume:
            with self.assertRaisesRegex(ValueError, "same pinned"), lab.recovery_source(base, opts, "d"*64):
                self.fail()
            volume.assert_not_called()
            opts.boot_standalone = True
            volume.return_value = "hfs"
            with lab.recovery_source(base, opts, "d"*64) as parts:
                self.assertEqual(parts, (cd, "efi", "hfs"))
            base.meta["files"]["boot/kernel.bin"] = 3
            with self.assertRaisesRegex(ValueError, "same pinned"), lab.recovery_source(base, opts, "d"*64):
                self.fail()
            del base.meta["files"]["boot/kernel.bin"]
            opts.boot_standalone = False
            volume.return_value = None
            cd.unchanged.reset_mock()
            cd.meta["files"]["boot/guest.bin"] = 1
            with self.assertRaisesRegex(ValueError, "Sierra"), lab.recovery_source(base, opts, "d"*64):
                self.fail()
            volume.return_value = "hfs"
            with lab.recovery_source(base, opts, "d"*64) as parts:
                self.assertEqual(parts, (cd, "efi", "hfs"))
                self.assertEqual(media.call_args.args[1].dvd_sha256, "d"*64)
            cd.unchanged.assert_called_once()

    def test_recovery_worker_stops_during_missing_receipt(self):
        sent = threading.Event()
        self.desktop.closed = threading.Event()
        self.desktop.mac.sendall.side_effect = lambda data: sent.set()
        self.guest.request.side_effect = lambda cmd, filename: Path(filename).write_bytes(IMAGE)

        def wait(predicate, seconds):
            while not predicate(""):
                threading.Event().wait(.01)
        self.desktop.wait.side_effect = wait
        with patch.object(lab, "guest", return_value=nullcontext(self.guest)):
            with lab.app_console("qemu", Mock(), self.root, b"flash", self.desktop, "efi", "hfs"):
                self.assertTrue(sent.wait(2))
                packet = self.desktop.mac.sendall.call_args.args[0]
                self.assertEqual(packet[:4], b"WZE1")
        self.guest.vm.terminate.assert_not_called()
        self.desktop.stop.assert_not_called()
        self.assertFalse((self.root / "intel.ppm").exists())

    def test_disc_mapping(self):
        for compact in (True, False):
            region = SimpleNamespace(start=2048, length=8192)
            cmd = lab.disc_command("qemu", self.root / "DVD, 1.iso", region, compact=compact)
            self.assertEqual(cmd[cmd.index("-nic")+1], "none")
            self.assertEqual(cmd[cmd.index("-accel")+1], "whpx")
            self.assertEqual(cmd[cmd.index("-m")+1], "2048" if compact else "4096")
            self.assertEqual(cmd.count("-drive"), 2)
            for i, part in enumerate(cmd):
                if part == "-drive":
                    self.assertIn("if=pflash", cmd[i+1])
            block = json.loads(cmd[cmd.index("-blockdev")+1])
            self.assertEqual((block["driver"], block["offset"], block["size"]), ("raw", 2048, 8192))
            self.assertTrue(block["read-only"] and block["file"]["read-only"])
            for name in ("-netdev", "-vnc", "-hda", "-virtfs"):
                self.assertNotIn(name, cmd)

    def test_linux_pair_has_its_own_firmware_and_requires_both_pins_for_split_boot(self):
        flags = ["--iso", "test.iso", "--iso-sha256", "d"*64, "--intel-sha256", "a"*64,
                 "--dvd-sha256", "b"*64, "--linux-guests"]
        self.assertTrue(lab.arguments(flags).linux_guests)
        with patch.object(lab.sys, "stderr", io.StringIO()):
            for bad in (["--ovmf", "host"], ["--with-windows"], ["--desktop-iso", "boot.iso"],
                        ["--desktop-sha256", "a"*64], ["--desktop-iso", "boot.iso", "--desktop-sha256", ""]):
                with self.assertRaises(SystemExit):
                    lab.arguments(flags+bad)
        args = lab.arguments(flags+["--desktop-iso", "boot.iso", "--desktop-sha256", "a"*64])
        self.assertEqual(args.desktop_iso, Path("boot.iso"))

    def test_full_hd_console_positions_are_based_on_linux_screen(self):
        self.desktop.transcript.return_value = "OW_DIRECT_DISPLAY 1920x1080\n"
        display = lab.Display(self.desktop, self.guest, self.channel, self.path, beside_apps=True)
        self.payload = b"P6\n1280 800\n255\n"+bytes(1280*800*3)
        with patch.object(lab.bridge, "wait_for"):
            display.tick()
            self.desktop.transcript.return_value += "KWL_SURFACE_FRAME id=1\n"
            display.deadline = 0
            display.tick()
        positions = [lab.bridge.HEADER.unpack_from(call.args[0])[4:8]
                     for call in self.channel.sendall.call_args_list]
        self.assertEqual(positions, [(24, 768, 320, 200), (1256, 290, 640, 400)])

    def test_only_sierra_adds_the_guestwiz_virtual_usb_devices(self):
        size = lab.recovery_iso.DISC_SIZE
        region = lab.Extent(1 << 20, size + (5 << 20))
        dvd = lab.Extent(region.start + (2 << 20), size)
        common = ["VGA", "ide-cd,bus=ide.2,drive=dvd,id=setup"]
        sierra = ["ide-cd,bus=ide.3,drive=recovery,id=base",
                  "ich9-usb-uhci1,id=uhci,addr=1d.0",
                  "usb-kbd,bus=uhci.0,usb_version=1",
                  "usb-tablet,bus=uhci.0,usb_version=1"]
        for compact in (False, True):
            for recovery in (None, dvd):
                with self.subTest(compact=compact, recovery=recovery):
                    cmd = lab.disc_command("qemu", self.path, region, compact=compact, recovery=recovery)
                    devices = [cmd[i+1] for i, opt in enumerate(cmd) if opt == "-device"]
                    self.assertEqual(devices, common if recovery is None else common + sierra)
                    self.assertNotIn("-usbdevice", cmd)
                    self.assertNotIn("-object", cmd)

    def test_milestones_require_standalone_verified_recovery_before_boot(self):
        flags = ["--iso", "test.iso", "--iso-sha256", "d"*64, "--intel-sha256", "a"*64,
                 "--dvd-sha256", "b"*64]
        host = flags + ["--ovmf", "firmware"]
        self.assertFalse(lab.arguments(host).sierra_milestones)
        with redirect_stderr(io.StringIO()):
            for paired in (host + ["--with-windows"], flags + ["--linux-guests"]):
                with self.assertRaises(SystemExit):
                    lab.arguments(paired + ["--sierra-milestones"])
        args = lab.arguments(host + ["--sierra-milestones"])
        with (patch.object(lab.sys, "platform", "win32"), patch.object(lab.shutil, "which", return_value="qemu"),
              patch.object(lab.whpx, "Disc", return_value=nullcontext(Mock())),
              patch.object(lab, "media", return_value=("efi", "windows")),
              patch.object(lab, "recovery_volume", return_value=None),
              patch.object(lab.whpx, "process") as start, patch.object(lab.setup_state, "_mkdir") as mkdir,
              self.assertRaisesRegex(ValueError, "verified standalone Sierra")):
            lab.run(args)
        mkdir.assert_not_called()
        start.assert_not_called()

    def test_milestones_use_only_an_opt_in_memory_ring(self):
        size = lab.recovery_iso.DISC_SIZE
        region = lab.Extent(1 << 20, size + (5 << 20))
        dvd = lab.Extent(region.start + (2 << 20), size)
        for recovery in (None, dvd):
            cmd = lab.disc_command("qemu", self.path, region, recovery=recovery)
            self.assertEqual(cmd[cmd.index("-serial")+1], "none")
            self.assertNotIn("-chardev", cmd)
        for opts in ({}, {"compact": True, "recovery": dvd}):
            with self.assertRaisesRegex(ValueError, "standalone"):
                lab.disc_command("qemu", self.path, region, milestones=True, **opts)
        cmd = lab.disc_command("qemu", self.path, region, recovery=dvd, milestones=True)
        self.assertEqual(cmd.count("-serial"), 1)
        self.assertEqual(cmd[cmd.index("-serial")+1], "chardev:sierra")
        self.assertEqual(cmd.count("-chardev"), 1)
        self.assertEqual(cmd[cmd.index("-chardev")+1], "ringbuf,id=sierra,size=1048576")

    def test_milestones_report_only_fixed_labels(self):
        chunks = [b"", b"private\xff\x00\nKWL_private\x1b[31mDarwin Ker", b"nel Version 16.7 private",
                  b"Darwin Kernel Version 16.7 DSMOS has arr"]
        self.guest.request.side_effect = [base64.b64encode(chunk).decode() for chunk in chunks]
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out), patch.object(lab.time, "monotonic", side_effect=[1, 3]):
            observer = lab.SierraMilestones()
            for _ in chunks:
                observer.poll(self.guest)
        self.guest.request.assert_called_with("ringbuf-read", device="sierra", size=65536, format="base64")
        self.assertIn("inconclusive", out.getvalue())
        self.assertNotIn("private", out.getvalue())
        self.assertEqual(out.getvalue().splitlines()[1:], ["Sierra +2.0s observed darwin_16"])

    def test_standalone_display_loop_polls_only_when_requested(self):
        cd = Mock(meta={"desktop_mode": "kernelwiz-handoff-v1"})
        args = SimpleNamespace(iso=self.path, ovmf=self.root, with_windows=False, linux_guests=False)
        region = lab.Extent(1 << 20, lab.recovery_iso.DISC_SIZE + (5 << 20))
        dvd = lab.Extent(region.start + (2 << 20), lab.recovery_iso.DISC_SIZE)
        for enabled in (False, True):
            args.sierra_milestones = enabled
            self.desktop.vm.poll.side_effect = [None, 0, 0]
            self.guest.request.reset_mock()
            self.guest.request.side_effect = [base64.b64encode(b"OSWIZ_EFI EXIT_BOOT_SERVICES").decode()]
            out = io.StringIO()
            with (redirect_stdout(out), patch.object(lab.sys, "platform", "win32"),
                  patch.object(lab.shutil, "which", return_value="qemu"),
                  patch.object(lab.whpx, "Disc", return_value=nullcontext(cd)),
                  patch.object(lab, "media", return_value=(region, "windows")),
                  patch.object(lab, "recovery_volume", return_value=dvd),
                  patch.object(lab.setup_state, "_mkdir"), patch.object(lab.setup_state, "_private", return_value=True),
                  patch.object(lab.whpx.uefi, "firmware", return_value=b"firmware"),
                  patch("direct_desktop.process", return_value=nullcontext((self.desktop, Mock()))),
                  patch.object(lab, "guest", return_value=nullcontext(self.guest)) as launch,
                  patch.object(lab, "Display") as display, patch.object(lab.time, "sleep")):
                lab.run(args)
            display.return_value.tick.assert_called_once_with()
            self.assertEqual(launch.call_args.kwargs["milestones"], enabled)
            self.assertEqual(self.guest.request.call_count, int(enabled))
            self.assertEqual("observed efi_exit_event" in out.getvalue(), enabled)

    def test_milestone_errors_do_not_echo_guest_data(self):
        for bad in (None, {"private": 1}, "private!", "private"*14000,
                    base64.b64encode(b"x"*65537).decode(), RuntimeError("private")):
            self.guest.request.side_effect = [bad]
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(out), self.assertRaises(RuntimeError) as error:
                lab.SierraMilestones().poll(self.guest)
            self.assertTrue(error.exception.__suppress_context__)
            self.assertEqual(str(error.exception), "Sierra serial observation unavailable")
            self.assertNotIn("private", out.getvalue())

    def test_sierra_has_two_read_only_optical_ranges_and_its_own_cpu(self):
        size = lab.recovery_iso.DISC_SIZE
        region = lab.Extent(1 << 20, size + (5 << 20))
        dvd = lab.Extent(region.start + (2 << 20), size)
        cmd = lab.disc_command("qemu", self.path, region, recovery=dvd)
        self.assertIn("tcg,thread=multi", cmd)
        self.assertIn("Penryn", cmd)
        self.assertEqual(cmd[cmd.index("-m")+1], "2048")
        self.assertEqual(cmd[cmd.index("-smp")+1], "2")
        self.assertEqual(cmd[cmd.index("-nic")+1], "none")
        self.assertEqual(cmd.count("-drive"), 2)
        blocks = [json.loads(cmd[i+1]) for i, opt in enumerate(cmd) if opt == "-blockdev"]
        self.assertEqual(len(blocks), 2)
        for block, part in zip(blocks, (region, dvd)):
            self.assertEqual((block["offset"], block["size"]), (part.start, part.length))
            self.assertEqual(block["driver"], "raw")
            self.assertTrue(block["read-only"] and block["file"]["read-only"])
            self.assertEqual(block["file"]["filename"], str(self.path.absolute()))
        for bad in (lab.Extent(0, size), lab.Extent(dvd.start + 1, size),
                    lab.Extent(dvd.start, size - 2048), lab.Extent(dvd.start + (4 << 20), size)):
            with self.assertRaisesRegex(ValueError, "nested recovery"):
                lab.disc_command("qemu", self.path, region, recovery=bad)

    def test_wrong_image_or_profile_stops_before_guest(self):
        args = SimpleNamespace(iso_sha256="b"*64, intel_sha256="c"*64, dvd_sha256="d"*64)
        cd = Mock()
        with patch.object(lab, "layout"), patch.object(lab, "guest") as guest:
            cd.verify_image.return_value = "e"*64
            with self.assertRaisesRegex(ValueError, "digest"):
                lab.media(cd, args)
            cd.intel.assert_not_called()
            cd.verify_image.return_value = args.iso_sha256
            for answer, opts in ((None, {}), (b"answer", {"profile": "tiny11"})):
                cd.windows.return_value = ("dvd", answer, opts)
                with self.assertRaisesRegex(ValueError, "Tiny11"):
                    lab.media(cd, args)
            cd.windows.return_value = ("dvd", None, {"profile": "tiny11"})
            self.assertEqual(lab.media(cd, args), (cd.intel.return_value, "dvd"))
            cd.intel.assert_called_with(args.intel_sha256)
            cd.windows.assert_called_with(args.dvd_sha256)
            guest.assert_not_called()

    def test_efi_header_patch_resize_and_duplicate_suppression(self):
        with patch.object(lab.bridge, "wait_for") as ack:
            for data in (IMAGE, IMAGE, IMAGE[:-1]+b"0", b"P6\n1 2\n255\n"+bytes(6)):
                self.payload = data
                self.display.deadline = 0
                self.display.tick()
                self.assertFalse(self.path.exists())
            self.assertEqual(ack.call_count, 3)
        frames = [call.args[0] for call in self.channel.sendall.call_args_list]
        self.assertEqual(frames[0][:4], b"WZE1")
        events = list(lab.bridge.records(io.BytesIO(b"WZM1"+b"".join(frames)[4:])))
        self.assertEqual([lab.bridge.HEADER.unpack_from(row[0])[-1] for row in events], [1, 2, 1])
        self.assertEqual(self.display.sequence, 3)

    def test_sierra_leaves_windows_app_actions_exposed_across_resolution_changes(self):
        display = lab.Display(self.desktop, self.guest, self.channel, self.path, beside_apps=True)
        self.desktop.transcript.return_value = "KWL_LAUNCHER_READY\n"
        with patch.object(lab.bridge, "wait_for"):
            for w, h in ((640, 480), (960, 540), (1280, 800), (704, 400)):
                self.payload = f"P6\n{w} {h}\n255\n".encode() + bytes(w*h*3)
                display.deadline = 0
                display.tick()
                packet = self.channel.sendall.call_args.args[0]
                _, _, _, _, x, y, width, height, *_ = lab.bridge.HEADER.unpack_from(packet)
                self.assertEqual(x, 24)
                self.assertLess(x + max(width, 360), 752)
                self.assertGreaterEqual(y, 408)
                self.assertLessEqual(y + height + 52, 672)
            self.desktop.transcript.return_value += "KWL_SURFACE_FRAME id=1 x=100\n"
            for w, h in ((704, 400), (1280, 800), (640, 480)):
                self.payload = f"P6\n{w} {h}\n255\n".encode() + bytes(w*h*3)
                display.deadline = 0
                display.tick()
                packet = self.channel.sendall.call_args.args[0]
                _, _, _, _, x, y, width, height, *_ = lab.bridge.HEADER.unpack_from(packet)
                self.assertGreater(x, 440)
                self.assertLessEqual(x + max(width, 360), 1152)
                self.assertLessEqual(y + height + 52, 672)
                if w == 1280:
                    self.assertEqual((width, height), (640, 400))
                self.desktop.transcript.return_value = ""

    def test_two_panels_wait_for_ack_and_keep_rgb_order(self):
        monitor = Mock()
        self.display.tick(monitor)
        self.assertTrue(self.display.waiting)
        self.display.deadline = 0
        self.display.tick(monitor)
        self.guest.request.assert_called_once()
        self.display.waiting = False
        self.display.tick(monitor)
        monitor.send.assert_called_once()
        tag, png = monitor.send.call_args.args
        self.assertEqual(tag, b"A")
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(zlib.decompress(png[41:]), b"\0" + IMAGE[-6:])
        self.channel.sendall.assert_not_called()
        self.assertFalse(self.path.exists())
        self.guest.vm.poll.return_value = 1
        with self.assertRaisesRegex(RuntimeError, "stopped"):
            self.display.tick(monitor)

    def test_reject_empty_extra_and_malformed_frames(self):
        for data in (b"", IMAGE[:8], IMAGE+IMAGE):
            self.payload = data
            self.display.deadline = 0
            with self.assertRaises(ValueError):
                self.display.tick()
            self.assertFalse(self.path.exists())
        self.channel.sendall.assert_not_called()

    def test_progress_requires_both_display_acknowledgements(self):
        options = SimpleNamespace(intel_preview=True, control=False, resume=False,
                                  check_profile=False, evidence=None)
        for acknowledgements in ([b"F", b"a", b"X"], [b"a", b"F", b"X"], [b"F", b"X"], [b"a", b"X"]):
            with self.subTest(order=acknowledgements):
                monitor, feed, windows = Mock(), Mock(), Mock()
                pipe = monitor.stream
                windows.vm.poll.return_value = None
                self.desktop.vm.poll.return_value = None
                self.desktop.transcript.return_value = ""
                # First poll captures the Windows display. Send an acknowledgement
                # on each subsequent poll and stop via the guest's Exit packet.
                polls = iter([([], [], [])] + [([pipe], [], [])] * len(acknowledgements))
                pipe.recv.side_effect = acknowledgements
                feed.waiting = True
                def capture(vm, path):
                    path.write_bytes(b"fixture")
                    return True
                with patch.object(lab.setup_host.select, "select", side_effect=polls), \
                        patch.object(lab.setup_host, "request_frame", side_effect=capture), \
                        patch.object(lab.setup_host.time, "monotonic", side_effect=[0]+[1.1]*20):
                    lab.setup_host.watch(options, monitor, self.desktop, windows, self.root, feed, False)
                expected = int(len(acknowledgements) == 3)
                self.assertEqual(monitor.report.call_count, expected)
                if expected:
                    self.assertEqual(monitor.report.call_args.args[0], 4)

    def test_linux_setup_owns_both_guest_lifetimes(self):
        events = []
        pipe = Mock()

        def request(*_):
            events.append("request")
            return b'{"mode":"preview"}\n'

        @contextmanager
        def guest(qemu, cd, folder, flash, label, extent, **opts):
            events.append((label, extent, opts))
            try:
                yield Mock()
            finally:
                events.append("end " + label)

        with (patch.object(lab.setup_host, "request", side_effect=request),
              patch.object(lab, "guest", guest),
              patch.object(lab.setup_host, "watch", side_effect=EOFError),
              patch.object(lab.setup_host, "Monitor"), self.assertRaises(EOFError)):
            lab.show_both(None, None, self.root, None, "windows", self.desktop, "intel",
                          panel=pipe, recovery="gpt")
        self.assertEqual(events, ["request", ("Intel EFI disc", "intel", {"compact": True, "recovery": "gpt"}),
                                  ("Tiny11 DVD", "windows", {}), "end Tiny11 DVD", "end Intel EFI disc"])

    def test_release_optical_handles_on_stop_or_disconnect(self):
        cd = Mock(path=self.path)
        for i, status in enumerate((None, 0)):
            session = Mock()
            session.vm.poll.return_value = status
            child = nullcontext((session, Mock()))
            with patch.object(lab.whpx, "process", return_value=child), self.assertRaises(EOFError):
                with lab.guest("qemu", cd, self.root / str(i), b"vars", "preview", lab.Extent(2048, 4096)):
                    raise EOFError
            if status is None:
                session.vm.stdin.write.assert_called_once_with(b'{"execute":"quit"}\n')
                session.vm.stdin.flush.assert_called_once()
                session.vm.wait.assert_called_once_with(timeout=4)
            else:
                session.vm.stdin.write.assert_not_called()

    def test_setup_only_accepts_a_diskless_preview(self):
        pipe = Mock()
        with patch.object(lab.setup_host, "cable", return_value=nullcontext(pipe)), \
                patch.object(lab.setup_host, "request") as request, patch.object(lab, "guest") as guest:
            request.return_value = None
            lab.show_both(None, None, self.root, None, None, self.desktop, None)
            for bad in (b'{"mode":"resume","mode":"preview"}', b'{"mode":"preview","disk":"other"}'):
                request.return_value = bad
                with self.assertRaises(ValueError):
                    lab.show_both(None, None, self.root, None, None, self.desktop, None)
            for mode in ("persistent", "resume", "disposable"):
                request.return_value = json.dumps({"mode": mode})
                with self.assertRaisesRegex(ValueError, "read-only"):
                    lab.show_both(None, None, self.root, None, None, self.desktop, None)
            pipe.sendall.assert_called_with(b"OWS1\x82")
            guest.assert_not_called()
        options = SimpleNamespace(intel_preview=True, control=False, resume=False,
                                  check_profile=False, evidence=None)
        for saved, feed in ((True, self.display), (False, None)):
            with self.assertRaisesRegex(ValueError, "diskless"):
                lab.setup_host.watch(options, None, None, None, self.root, feed, saved)


if __name__ == "__main__":
    unittest.main()
