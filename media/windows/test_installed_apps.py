"""Private command and transport fixtures. Never execute a VM or guest app."""
from contextlib import nullcontext
import hashlib
import io
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import installed_apps as apps
from integration.guest_bridge import EVENT, HEADER, exact


class InstalledAppsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.state = apps.setup_state.State(self.folder / "name,1" / "test.raw",
                                           self.folder / "name,1" / "vars.fd", resumed=True)
        self.cd = self.folder / "test.iso"
        data = bytearray(18 * 2048)
        pos = 16 * 2048
        data[pos:pos+7] = b"\x01CD001\x01"
        data[pos+40:pos+72] = b"OSWIZTOOLS".ljust(32)
        self.cd.write_bytes(data)
        self.sha = hashlib.sha256(data).hexdigest()

    def test_command_is_offline_and_paused(self):
        cmd = apps.windows_command("qemu", self.state, None)
        self.assertIn("-S", cmd)
        self.assertEqual(cmd[cmd.index("-display")+1], "gtk")
        self.assertIn(self.state.drive("variables"), cmd)
        self.assertIn(self.state.drive("disk"), cmd)
        self.assertIn("name,,1", " ".join(cmd))
        self.assertEqual(cmd[cmd.index("-boot")+1], "order=c,strict=on")
        self.assertEqual(cmd[cmd.index("-accel")+1], "whpx")
        self.assertEqual(cmd[cmd.index("-nic")+1], "none")
        self.assertIn("socket,id=wzf,path=provider.sock,server=on,wait=off", cmd)
        self.assertIn("virtserialport,bus=wzfbus.0,chardev=wzf,name=org.oswiz.windows.0", cmd)
        for token in ("-blockdev", "ide-cd", "-vnc", "hostfwd", "answer.img", "-virtfs"):
            self.assertNotIn(token, " ".join(cmd))
        desktop = apps.desktop_command("qemu", self.cd, "sdl")
        self.assertEqual(desktop[desktop.index("-display")+1], "sdl")
        self.assertIn("addr=0xc,", " ".join(desktop))
        self.assertIn("path=windows.sock", " ".join(desktop))
        self.assertEqual(desktop[desktop.index("-serial")+1], "file:desktop.log")
        self.assertEqual(desktop[desktop.index("-nic")+1], "none")

    def test_mac_windows_are_explicit_and_isolated(self):
        default = apps.desktop_command("qemu", self.cd)
        self.assertNotIn("macos.sock", " ".join(default))
        command = apps.desktop_command("qemu", self.cd, "none", mac_apps=True)
        for item in ("addr=0xc,", "addr=0xd,", "path=windows.sock", "path=macos.sock"):
            self.assertIn(item, " ".join(command))
        self.assertEqual(command[command.index("-nic")+1], "none")
        self.assertIsNone(apps.mac_source(False))
        with patch.object(apps.os, "fstat", return_value=Mock(st_mode=0o100600)), self.assertRaises(ValueError):
            apps.mac_source(True)

    def test_mac_windows_use_an_independent_view_only_pipe(self):
        sender, viewer = socket.socketpair()
        image = apps.mac.HEADER.pack(b"WZM1", 1, 3, 1, 0, 0, 1, 1, 0, 0, 1, 1, 1) + b"bgra"
        close = apps.mac.HEADER.pack(b"WZM1", 1, 3, 2, *([0]*8), 4)
        stream = io.BytesIO(image + close)
        with viewer, patch.object(apps, "cable", return_value=sender) as connect:
            viewer.settimeout(4)
            with apps.mac_view(Mock(), self.folder, stream):
                self.assertEqual(exact(viewer, len(image + close)), image + close)
                self.assertEqual(viewer.recv(1), b"")
            self.assertTrue(stream.closed)
            connect.assert_called_once_with(self.folder / "macos.sock")

    def test_tools_must_be_explicit_and_pinned(self):
        self.assertIsNone(apps.tools_image(None, None))
        for path, digest in ((self.cd, None), (None, self.sha), (self.cd, "0"*64)):
            with self.assertRaises(ValueError):
                apps.tools_image(path, digest)
        tools = apps.tools_image(self.cd, self.sha)
        cmd = apps.windows_command("qemu", self.state, tools)
        dvd = json.loads(cmd[cmd.index("-blockdev")+1])
        self.assertTrue(dvd["read-only"] and dvd["file"]["read-only"])
        self.assertEqual(dvd["file"]["filename"], str(self.cd))
        self.assertEqual((dvd["offset"], dvd["size"]), (0, self.cd.stat().st_size))
        self.cd.write_bytes(bytes(2048 * 18))
        with self.assertRaisesRegex(ValueError, "OSWIZTOOLS"):
            apps.tools_image(self.cd, hashlib.sha256(self.cd.read_bytes()).hexdigest())

    def test_private_provider_exchange_and_shutdown(self):
        linux, renderer = socket.socketpair()
        windows, provider = socket.socketpair()
        desktop, guest = Mock(), Mock()
        desktop.vm.poll.return_value = guest.vm.poll.return_value = None
        def fixture():
            head = HEADER.pack(b"WZN1", 1, 320, 176, 0)
            pixels = bytes(320 * 176 * 4)
            # Fragment large frames so Windows socket buffer sizes do not matter.
            provider.sendall(head)
            for i in range(0, len(pixels), 4096):
                provider.sendall(pixels[i:i+4096])
            self.assertEqual(exact(renderer, len(head) + len(pixels)), head + pixels)
            event = EVENT.pack(1, 3, 0, 0)
            renderer.sendall(event)
            self.assertEqual(exact(provider, len(event)), event)
            ack = HEADER.pack(b"WZN1", 1, 0, 0, 0)
            provider.sendall(ack)
            self.assertEqual(exact(renderer, len(ack)), ack)
        from concurrent.futures import ThreadPoolExecutor
        pool = ThreadPoolExecutor(1)
        self.addCleanup(pool.shutdown)
        started = threading.Event()
        guest.request.side_effect = lambda command: started.set()
        with renderer, provider, patch.object(apps, "cable", side_effect=[linux, windows]) as connect, \
                patch.object(apps, "wait_shutdown") as wait:
            renderer.settimeout(4)
            provider.settimeout(4)
            future = pool.submit(apps.serve, desktop, guest, self.folder)
            self.assertTrue(started.wait(5))
            fixture()
            future.result(5)
            self.assertEqual([x.args[0].name for x in connect.call_args_list],
                             ["windows.sock", "provider.sock"])
            guest.request.assert_called_once_with("cont")
            wait.assert_called_once_with(guest)

    def test_connection_error_does_not_resume_guest(self):
        guest = Mock()
        with patch.object(apps, "cable", side_effect=OSError("unavailable")), self.assertRaises(OSError):
            apps.serve(Mock(), guest, self.folder)
        guest.request.assert_not_called()

    def test_rejected_resume_does_not_wait_for_paused_guest(self):
        guest = Mock()
        guest.request.side_effect = RuntimeError("QMP rejected cont")
        linux, renderer = socket.socketpair()
        windows, provider = socket.socketpair()
        with renderer, provider, patch.object(apps, "cable", side_effect=[linux, windows]), \
                patch.object(apps, "wait_shutdown") as wait:
            with self.assertRaisesRegex(RuntimeError, "QMP rejected"):
                apps.serve(Mock(), guest, self.folder)
            wait.assert_not_called()

    def test_shutdown_waits_for_guest_exit(self):
        guest = Mock()
        guest.vm.poll.side_effect = [None, None, None, 0]
        guest.vm.returncode = 0
        with patch.object(apps.time, "sleep", side_effect=[KeyboardInterrupt(), None]) as sleep:
            apps.wait_shutdown(guest)
        self.assertEqual(sleep.call_count, 2)
        guest.vm.terminate.assert_not_called()
        guest.vm.kill.assert_not_called()

    def test_existing_state_only_and_media_binding(self):
        args = Mock(state=self.folder / "state", iso=self.cd, iso_sha256=self.sha, install_sha256=None,
                    dvd_sha256="b"*64, tools=None, tools_sha256=None, ovmf=self.folder)
        cd = Mock(path=self.cd)
        cd.verify_image.return_value = self.sha
        cd.windows.return_value = (None, None, {"profile": "tiny11"})
        with patch.object(apps.sys, "platform", "win32"), \
                patch.object(apps.shutil, "which", return_value="qemu"), \
                patch.object(apps.whpx, "Disc", return_value=nullcontext(cd)), \
                patch.object(apps.whpx.uefi, "firmware", return_value=b"varsCODE"), \
                patch.object(apps.whpx.uefi, "READER_FIRMWARE", [("vars", 4, "hash")]), \
                patch.object(apps.setup_state, "session", side_effect=ValueError("state refused")) as session, \
                patch.object(apps.whpx, "process") as process:
            with self.assertRaisesRegex(ValueError, "state refused"):
                apps.run(args)
            session.assert_called_once_with(args.state, resume=True, variables=b"vars",
                                            iso_sha256=self.sha, dvd_sha256="b"*64,
                                            code_sha256=hashlib.sha256(b"CODE").hexdigest())
            args.iso_sha256 = "0"*64
            with self.assertRaisesRegex(ValueError, "ISO digest"):
                apps.run(args)
            self.assertEqual(session.call_count, 1)
            args.iso_sha256 = self.sha
            args.install_sha256 = "a"*64
            cd.meta = dict(profile="ShellWiz", files={
                "boot/kernel.bin": {}, "boot/guest.bin": {}, "boot/grub/grub.cfg": {}})
            with self.assertRaisesRegex(ValueError, "state refused"):
                apps.run(args)
            self.assertEqual(session.call_args.kwargs["iso_sha256"], args.install_sha256)
            cd.windows.assert_called_once_with(args.dvd_sha256)
            process.assert_not_called()
