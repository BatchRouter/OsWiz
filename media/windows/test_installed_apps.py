"""Private command and transport fixtures. Never execute a VM or guest app."""
from contextlib import nullcontext
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import socket
import struct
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
        self.assertNotIn("surfaces.sock", " ".join(desktop))

    def test_temporary_boot_uses_both_overlay_and_copied_variables(self):
        self.state.variables.parent.mkdir()
        self.state.variables.write_bytes(b"synthetic firmware state")
        temp = self.folder / "guest"
        temp.mkdir()
        cmd = apps.windows_command("qemu", self.state, self.cd, "none", temporary_folder=temp)
        self.assertIn("if=pflash,unit=1,format=raw,file=vars.fd", cmd)
        self.assertNotIn(self.state.drive("variables"), cmd)
        self.assertIn(self.state.drive("disk") + ",snapshot=on", cmd)
        self.assertNotIn(self.state.drive("disk"), cmd)
        self.assertEqual(cmd[cmd.index("-nic")+1], "none")
        self.assertEqual((temp / "vars.fd").read_bytes(), self.state.variables.read_bytes())
        (temp / "vars.fd").write_bytes(b"guest changes")
        self.assertEqual(self.state.variables.read_bytes(), b"synthetic firmware state")
        with self.assertRaises(FileExistsError):
            apps.windows_command("qemu", self.state, None, temporary_folder=temp)

    def test_embedded_commands_keep_three_distinct_desktop_channels(self):
        desktop = apps.desktop_command("qemu", self.cd, "sdl", inside_oswiz=True, mac_apps=True)
        self.assertEqual(desktop[desktop.index("-display")+1], "sdl")
        for name, addr in (("windows", "0xa"), ("macos", "0xd"), ("surfaces", "0xe")):
            self.assertIn(f"socket,id={name},server=on,wait=off,path={name}.sock", desktop)
            self.assertIn(f"id={name}bus,addr={addr},", " ".join(desktop))
        guest = apps.windows_command("qemu", self.state, self.cd, display="none")
        self.assertEqual(guest[guest.index("-display")+1], "none")
        self.assertEqual(guest.count("usb-tablet"), 1)
        self.assertIn("-S", guest)
        self.assertNotIn("-vnc", guest)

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

    def test_mac_fast_channel_never_connects_to_kernel_consoles(self):
        sender, viewer = socket.socketpair()
        image = apps.mac.HEADER.pack(b"WZM1", 1, 3, 1, 0, 0, 1, 1, 0, 0, 1, 1, 1) + b"bgra"
        close = apps.mac.HEADER.pack(b"WZM1", 1, 3, 2, *([0]*8), 4)
        stream = io.BytesIO(image + close)
        with viewer, patch.object(apps, "cable", side_effect=AssertionError), \
                patch.object(apps, "mac_ready", side_effect=AssertionError):
            viewer.settimeout(4)
            with apps.mac_view(Mock(), self.folder, stream, app_channel=sender):
                self.assertEqual(exact(viewer, len(image + close)), image + close)
                self.assertEqual(viewer.recv(1), b"")
            self.assertTrue(stream.closed)
        for source, console in ((None, False), (Mock(), True)):
            with self.assertRaises(ValueError):
                with apps.mac_view(Mock(), self.folder, source, console=console, app_channel=Mock()):
                    self.fail("Unexpected console or missing Mac app source")

    def test_mac_console_cli_is_explicit_and_exclusive(self):
        argv = ["installed_apps.py", "--iso", "test.iso", "--iso-sha256", self.sha,
                "--dvd-sha256", self.sha, "--ovmf", "firmware", "--state", "state"]
        with patch.object(apps, "run") as run, patch.object(apps.sys, "argv", argv):
            apps.main()
            self.assertFalse(run.call_args.args[0].mac_console)
            argv.extend(["--inside-oswiz", "--mac-console"])
            apps.main()
            args = run.call_args.args[0]
            self.assertTrue(args.mac_console and args.inside_oswiz)
            self.assertFalse(args.mac_apps)
            argv.append("--mac-apps")
            with patch.object(apps.sys, "stderr", io.StringIO()), self.assertRaises(SystemExit):
                apps.main()
            self.assertEqual(run.call_count, 2)
        with patch.object(apps.sys, "platform", "win32"), \
                patch.object(apps.os, "fstat", return_value=Mock(st_mode=0o100600)), \
                patch.object(apps.whpx, "process") as process:
            with self.assertRaisesRegex(ValueError, "--mac-console.*P6"):
                apps.run(args)
            process.assert_not_called()

    def test_mac_console_converts_private_pipe_to_one_view_only_window(self):
        sender, viewer = socket.socketpair()
        desktop = Mock()
        frame = b"P6\n1 1\n255\n\x11\x22\x33"
        read, write = apps.os.pipe()
        with apps.os.fdopen(write, "wb") as target:
            target.write(frame * 2)
        with apps.os.fdopen(read, "rb") as original, viewer, \
                patch.object(apps.os, "fstat", return_value=apps.os.fstat(read)), \
                patch.object(apps.os, "dup", return_value=apps.os.dup(read)), \
                patch.object(apps, "cable", return_value=sender) as connect:
            viewer.settimeout(4)
            source = apps.mac_source(True, console=True)
            with apps.mac_view(desktop, self.folder, source, console=True):
                header = apps.mac.HEADER.unpack(exact(viewer, apps.mac.HEADER.size))
                self.assertEqual(header[:4], (b"WZM1", apps.os.getpid(), 1, 1))
                self.assertEqual(exact(viewer, 4), b"\x33\x22\x11\xff")
                self.assertEqual(viewer.recv(1), b"")
            self.assertFalse(original.closed)
            self.assertTrue(source.closed)
            connect.assert_called_once_with(self.folder / "macos.sock")
            desktop.request.assert_not_called()

    def test_mac_console_failure_is_deferred_until_windows_session_ends(self):
        sender, viewer = socket.socketpair()
        source = io.BytesIO(b"P6\n1 1\n255\n")
        windows, _, _ = self.embedded_peers()
        connect = self.connect.side_effect
        self.connect.side_effect = lambda path: sender if path.name == "macos.sock" else next(connect)
        with viewer, ThreadPoolExecutor(1) as pool:
            viewer.settimeout(4)
            with self.assertRaisesRegex(RuntimeError, "Mac console pipe failed") as failure:
                with apps.mac_view(self.desktop, self.folder, source, console=True):
                    self.assertEqual(viewer.recv(1), b"")
                    self.assertTrue(source.closed)
                    future = pool.submit(apps.serve_embedded, self.desktop, self.guest, self.folder)
                    with windows:
                        self.assertEqual(exact(windows, 5), b"OWS1\x1f")
                        windows.sendall(b'{"mode":"resume"}\n')
                        self.assertEqual(exact(windows, 1), b"S")
                        windows.sendall(b"HX")
                        future.result(5)
                    self.guest.request.assert_any_call("system_powerdown")
                    self.disconnect.assert_called_once_with(self.guest.vm)
            self.assertIsInstance(failure.exception.__cause__, ValueError)

    def test_mac_console_closes_reader_if_viewer_unavailable(self):
        source = io.BytesIO()
        with patch.object(apps, "mac_ready", side_effect=TimeoutError), self.assertRaises(TimeoutError):
            with apps.mac_view(Mock(), self.folder, source, console=True):
                self.fail("Windows started without its requested Mac viewer")
        self.assertTrue(source.closed)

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

    def embedded_peers(self):
        host, remote = zip(*(socket.socketpair() for _ in range(3)))
        for peer in host + remote:
            self.addCleanup(peer.close)
        for peer in remote:
            peer.settimeout(6)
        self.desktop, self.guest = Mock(), Mock()
        self.desktop.vm.poll.return_value = self.guest.vm.poll.return_value = None
        self.desktop.transcript.return_value = ""
        self.connect = self.enterContext(patch.object(apps, "cable", side_effect=host))
        self.disconnect = self.enterContext(patch.object(apps.setup_host, "disconnect_saved"))
        self.disconnect.side_effect = lambda vm: setattr(vm.poll, "return_value", 0)
        return remote

    def test_embedded_console_and_application_exchange(self):
        console, renderer, provider = self.embedded_peers()

        def packet(kind):
            tag, length = struct.unpack("<cI", exact(console, 5))
            self.assertEqual(tag, kind)
            return exact(console, length)

        def qmp(command, **kwargs):
            if command == "screendump":
                Path(kwargs["filename"]).write_bytes(b"fixture")

        self.guest.request.side_effect = qmp
        with ThreadPoolExecutor(1) as pool, console, renderer, provider:
            future = pool.submit(apps.serve_embedded, self.desktop, self.guest, self.folder)
            self.assertEqual(exact(console, 5), b"OWS1\x1f")
            self.guest.request.assert_not_called()
            console.sendall(b'{"mode":"resume"}\n')
            self.assertEqual([json.loads(packet(b"S"))["step"] for _ in range(3)], [1, 2, 3])
            self.guest.request.assert_any_call("cont")
            frame = HEADER.pack(b"WZA1", 1, 1, 1, 0x101) + b"Fixture".ljust(48, b"\0") + b"bgra"
            provider.sendall(frame)
            self.assertEqual(exact(renderer, len(frame)), frame)
            self.assertEqual(packet(b"P"), b"fixture")
            console.sendall(b"FCK\x2b\x00Z")
            self.assertEqual(json.loads(packet(b"S"))["step"], 4)
            self.desktop.transcript.return_value = "KWL_LAUNCHER_READY\nKWL_LAUNCH_FAI"
            self.assertIn("Linked", json.loads(packet(b"S"))["message"])
            self.desktop.transcript.return_value += "LED id=1\nKWL_SURFACE_FRAME id=2 x=12 y=34\n"
            self.assertIn("could not open", json.loads(packet(b"S"))["message"])
            self.assertIn("opened", json.loads(packet(b"S"))["message"])
            self.assertEqual(packet(b"W"), b"")
            # Repainting the same slot must not report or minimize again.
            self.desktop.transcript.return_value += (
                "KWL_SURFACE_FRAME id=2 x=12 y=34\nKWL_SURFACE_CLOSED id=2\n"
                "KWL_SURFACE_FRAME id=2 x=12 y=34\n")
            self.assertIn("still running", json.loads(packet(b"S"))["message"])
            self.assertIn("opened", json.loads(packet(b"S"))["message"])
            close = EVENT.pack(1, 3, 0, 0)
            renderer.sendall(close)
            self.assertEqual(exact(provider, len(close)), close)
            ack = HEADER.pack(b"WZA1", 1, 0, 0, 0x301)
            provider.sendall(ack)
            self.assertEqual(exact(renderer, len(ack)), ack)
            self.assertFalse(future.done())
            console.sendall(b"H")
            self.assertEqual(json.loads(packet(b"S"))["step"], 4)
            self.disconnect.assert_not_called()
            console.sendall(b"X")
            future.result(5)
        self.assertEqual([x.args[0].name for x in self.connect.call_args_list],
                         ["windows.sock", "surfaces.sock", "provider.sock"])
        commands = [x.args[0] for x in self.guest.request.call_args_list]
        self.assertEqual(commands.count("input-send-event"), 1)
        self.assertNotIn("send-key", commands)
        self.guest.request.assert_any_call("system_powerdown")
        self.disconnect.assert_called_once_with(self.guest.vm)

    def test_embedded_rejects_setup_profile_before_resume(self):
        console, _, _ = self.embedded_peers()
        console.sendall(b'{"mode":"preview"}\n')
        with self.assertRaisesRegex(ValueError, "resumed VM"):
            apps.serve_embedded(self.desktop, self.guest, self.folder)
        self.guest.request.assert_not_called()
        self.disconnect.assert_not_called()

    def test_embedded_rejected_cont_keeps_guest_paused(self):
        console, _, _ = self.embedded_peers()
        console.sendall(b'{"mode":"resume"}\n')
        self.guest.request.side_effect = RuntimeError("QMP rejected cont")
        with self.assertRaisesRegex(RuntimeError, "QMP rejected"):
            apps.serve_embedded(self.desktop, self.guest, self.folder)
        self.disconnect.assert_not_called()

    def test_embedded_console_failure_disconnects_saved_guest(self):
        console, _, _ = self.embedded_peers()
        console.sendall(b'{"mode":"resume"}\n')
        with patch.object(apps.setup_host, "watch", side_effect=OSError("console failed")), \
                self.assertRaisesRegex(OSError, "console failed"):
            apps.serve_embedded(self.desktop, self.guest, self.folder)
        self.disconnect.assert_called_once_with(self.guest.vm)

    def test_panel_reset_ignored_only_when_preview_viewer_closed(self):
        console, _, _ = self.embedded_peers()
        console.sendall(b'{"mode":"resume"}\n')
        self.desktop.closed = threading.Event()
        self.desktop.closed.set()
        with patch.object(apps.setup_host, "watch", side_effect=ConnectionResetError):
            apps.serve_embedded(self.desktop, self.guest, self.folder, preview=True)
        self.disconnect.assert_called_once_with(self.guest.vm)

    def test_panel_reset_on_a_live_preview_is_an_error(self):
        console, _, _ = self.embedded_peers()
        console.sendall(b'{"mode":"resume"}\n')
        self.desktop.closed = threading.Event()
        with patch.object(apps.setup_host, "watch", side_effect=ConnectionResetError), \
                self.assertRaises(ConnectionResetError):
            apps.serve_embedded(self.desktop, self.guest, self.folder, preview=True)
        self.disconnect.assert_called_once_with(self.guest.vm)

    def test_bad_application_stream_leaves_console_available_for_shutdown(self):
        console, _, provider = self.embedded_peers()
        console.sendall(b'{"mode":"resume"}\n')
        provider.sendall(HEADER.pack(b"BAD!", 1, 0, 0, 0))
        failed = threading.Event()

        def watch(*args, **kwargs):
            self.assertTrue(failed.wait(5))
            self.disconnect.assert_not_called()

        with patch.object(apps.setup_host, "watch", side_effect=watch), \
                patch.object(apps.sys.stderr, "write", side_effect=lambda text: failed.set()), \
                self.assertRaisesRegex(RuntimeError, "app stream failed"):
            apps.serve_embedded(self.desktop, self.guest, self.folder)
        self.disconnect.assert_called_once_with(self.guest.vm)

    def test_launch_requires_verified_channels_before_hidden_guest(self):
        args = Mock(state=self.folder / "state", iso=self.cd, iso_sha256=self.sha, install_sha256=None,
                    dvd_sha256="b"*64, tools=None, tools_sha256=None, ovmf=self.folder,
                    display="sdl", mac_apps=False, mac_console=False, inside_oswiz=True, temporary=False)
        cd = Mock(path=self.cd)
        cd.verify_image.return_value = self.sha
        cd.windows.return_value = (None, None, {"profile": "tiny11"})
        desktop, guest = Mock(), Mock()
        markers = ["KWL_CONSOLE_OPEN windows", "KWL_SURFACE_STARTED",
                   "KWL_CONSOLE_OPEN surfaces", "KWL_SETUP_LAUNCHED"]
        log = "\n".join(markers)

        def wait(ready, timeout):
            for marker in markers:
                self.assertFalse(ready(log.replace(marker, "")))
            self.assertTrue(ready(log))
            return log

        desktop.wait.side_effect = wait
        with patch.object(apps.sys, "platform", "win32"), \
                patch.object(apps.shutil, "which", return_value="qemu"), \
                patch.object(apps.whpx, "Disc", return_value=nullcontext(cd)), \
                patch.object(apps.whpx.uefi, "firmware", return_value=b"varsCODE"), \
                patch.object(apps.setup_state, "session", return_value=nullcontext(self.state)), \
                patch.object(apps.whpx, "process", side_effect=[
                    nullcontext((desktop, Mock())), nullcontext((desktop, Mock())),
                    nullcontext((guest, Mock()))]) as process, \
                patch.object(apps.whpx.boot, "verify", side_effect=[RuntimeError("bad boot"), None]), \
                patch.object(apps, "serve_embedded") as embedded, patch.object(apps, "serve") as legacy:
            with self.assertRaisesRegex(RuntimeError, "bad boot"):
                apps.run(args)
            self.assertEqual(process.call_count, 1)
            apps.run(args)
            self.assertEqual(process.call_count, 3)
            command, folder = process.call_args.args[:2]
            self.assertEqual(command[command.index("-display")+1], "none")
            self.assertIn(self.state.drive("disk"), command)
            self.assertIn(self.state.drive("variables"), command)
            embedded.assert_called_once_with(desktop, guest, folder)
            legacy.assert_not_called()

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
                    mac_apps=False, mac_console=False,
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
                                            preview_tools_sha256=None,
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

    def preview_session(self):
        args = apps.SimpleNamespace(state=self.folder / "state", iso=self.folder / "desktop.iso",
                                    iso_sha256="a"*64, install_sha256="b"*64, dvd_sha256="c"*64,
                                    tools=self.cd, tools_sha256=self.sha, ovmf=self.folder,
                                    display="gtk", mac_apps=False, mac_console=False,
                                    inside_oswiz=True, temporary=True)
        self.state.variables.parent.mkdir()
        self.state.variables.write_bytes(b"vars")
        args.iso.write_bytes(bytes(2048))
        cd = Mock(path=args.iso)
        cd.verify_image.return_value = args.iso_sha256
        cd.meta = dict(profile="ShellWiz", files={
            "boot/kernel.bin": {}, "boot/guest.bin": {}, "boot/grub/grub.cfg": {}})
        self.enterContext(patch.object(apps.sys, "platform", "win32"))
        self.enterContext(patch.object(apps.shutil, "which", return_value="qemu"))
        self.enterContext(patch.object(apps.whpx, "Disc", return_value=nullcontext(cd)))
        self.enterContext(patch.object(apps.whpx.uefi, "firmware", return_value=b"varsCODE"))
        self.enterContext(patch.object(apps.whpx.uefi, "READER_FIRMWARE", [("vars", 4, "hash")]))
        self.enterContext(patch.object(apps.whpx.boot, "verify"))
        self.desktop, self.guest = Mock(), Mock()
        self.desktop.wait.return_value = "verified boot"
        self.process = self.enterContext(patch.object(apps.whpx, "process", side_effect=[
            nullcontext((self.desktop, Mock())), nullcontext((self.guest, Mock()))]))
        self.session = self.enterContext(patch.object(apps.setup_state, "session",
                                                      return_value=nullcontext(self.state)))
        self.embedded = self.enterContext(patch.object(apps, "serve_embedded"))
        return args

    def test_linux_prepared_session_uses_one_outer_vm_and_no_host_relay(self):
        args = self.preview_session()
        args.linux_apps = args.handoff = args.local_display = True
        demand = Mock(args=apps.SimpleNamespace(preload=True, prepare=False, on_demand=False))
        self.desktop.transcript.return_value = ""
        with patch("direct_desktop.process", return_value=nullcontext((self.desktop, None))) as start, \
                patch.object(apps, "cable", side_effect=AssertionError("unexpected host cable")), \
                patch.object(apps.setup_host, "wait_shell") as wait:
            apps.run(args, preview=True, demand=demand)
        self.session.assert_called_once()
        self.assertEqual(self.session.call_args.kwargs["preview_tools_sha256"], self.sha)
        self.assertTrue(self.session.call_args.kwargs["resume"])
        start.assert_called_once()
        self.assertTrue(start.call_args.kwargs["local_display"])
        state, tools = start.call_args.kwargs["local_apps"]
        self.assertIs(state, self.state)
        self.assertNotEqual(tools, args.tools)
        self.assertEqual(tools.name, "OSWIZTOOLS.iso")
        wait.assert_called_once_with(self.desktop)
        self.process.assert_not_called()
        self.embedded.assert_not_called()
        demand.greet.assert_not_called()
        for key in ("prepare", "on_demand"):
            with patch.object(demand.args, key, True), self.assertRaisesRegex(ValueError, "GuestWiz"):
                apps.run(args, preview=True, demand=demand)
        self.session.assert_called_once()

    def test_inner_windows_failure_is_reported_even_after_the_desktop_exits_cleanly(self):
        args = self.preview_session()
        args.linux_apps = args.handoff = args.local_display = True
        demand = Mock(args=apps.SimpleNamespace(preload=True, prepare=False, on_demand=False))
        with patch("direct_desktop.process", return_value=nullcontext((self.desktop, None))), \
                patch.object(apps.setup_host, "wait_shell"):
            for line in ("OW_LINUX_GUEST_STOPPED Apps signal: 11 (SIGSEGV)",
                         "OW_LINUX_GUEST_STOPPED Apps exit status: 1",
                         "OW_LINUX_SESSION_ERROR InvalidData", "OW_LINUX_MANAGER_FAILED"):
                self.desktop.transcript.return_value = line + "\r\nOW_LINUX_PREVIEW_ENDED\r\n"
                with self.assertRaises(RuntimeError):
                    apps.run(args, preview=True, demand=demand)
            self.desktop.transcript.return_value = "OW_LINUX_GUEST_STOPPED Apps exit status: 0\r\n"
            apps.run(args, preview=True, demand=demand)
        self.process.assert_not_called()

    def test_guestwiz_mac_link_opens_only_the_dedicated_channel(self):
        args = self.preview_session()
        args.linux_apps = args.handoff = args.mac_apps = args.local_display = True
        demand = Mock(args=apps.SimpleNamespace(preload=True, prepare=False, on_demand=False))
        self.desktop.transcript.return_value = ""
        with patch("direct_desktop.process", return_value=nullcontext((self.desktop, None))) as start, \
                patch.object(apps, "check_mac_pipe") as check, patch.object(apps, "mac_source") as source, \
                patch.object(apps, "mac_view", return_value=nullcontext()) as view, \
                patch.object(apps.setup_host, "wait_shell") as wait:
            apps.run(args, preview=True, demand=demand)
            check.assert_called_once_with(False)
            source.assert_called_once_with(True)
            self.assertTrue(start.call_args.kwargs["mac_apps"])
            self.assertIsNone(start.call_args.kwargs["local_sierra"])
            self.assertTrue(start.call_args.kwargs["local_display"])
            self.assertIs(view.call_args.args[2], source.return_value)
            self.assertEqual(view.call_args.kwargs, {"buttons": None, "app_channel": self.desktop.mac})
            selected = (Mock(), Mock())
            apps.run(args, preview=True, demand=demand, button_link=selected)
            self.assertIs(view.call_args.args[2], selected[0])
            self.assertIs(view.call_args.kwargs["buttons"], selected[1])
            source.assert_called_once()
            with self.assertRaisesRegex(ValueError, "Local recovery"):
                apps.run(args, preview=True, demand=demand, recovery=Mock())
            self.desktop.mac = None
            with self.assertRaisesRegex(RuntimeError, "Missing Mac"):
                apps.run(args, preview=True, demand=demand)
            self.assertEqual(wait.call_count, 2)
        self.embedded.assert_not_called()
        self.process.assert_not_called()

    def test_guestwiz_uses_only_validated_sierra_extents_with_the_prepared_disk(self):
        args = self.preview_session()
        args.linux_apps = args.handoff = True
        demand = Mock(args=apps.SimpleNamespace(preload=True, prepare=False, on_demand=False))
        recovery = apps.SimpleNamespace(boot_standalone=False)
        regions = (Mock(), Mock(), Mock())
        self.desktop.transcript.return_value = ""
        with patch("direct_desktop.process", return_value=nullcontext((self.desktop, None))) as start, \
                patch("intel_preview.recovery_source", return_value=nullcontext(regions)) as checked, \
                patch("intel_preview.app_console", side_effect=AssertionError("unexpected host console")), \
                patch.object(apps.setup_host, "wait_shell"):
            for separate in (False, True):
                recovery.boot_standalone = separate
                apps.run(args, preview=True, demand=demand, recovery=recovery)
                base, request, dvd = checked.call_args.args
                self.assertEqual(checked.call_args.kwargs, {"linux_apps": True})
                self.assertIs(request, recovery)
                self.assertEqual(dvd, args.dvd_sha256)
                self.assertIs(start.call_args.args[1], base if separate else regions[0])
                self.assertIs(start.call_args.kwargs["local_sierra"], regions)
                self.assertIs(start.call_args.kwargs["local_apps"][0], self.state)
            self.assertEqual(start.call_count, 2)
            checked.side_effect = ValueError("unverified media")
            with self.assertRaisesRegex(ValueError, "unverified media"):
                apps.run(args, preview=True, demand=demand, recovery=recovery)
            self.assertEqual(start.call_count, 2)
            self.assertEqual(self.session.call_count, 2)
        self.process.assert_not_called()
        self.embedded.assert_not_called()

    def test_on_demand_close_never_opens_disk_or_starts_windows(self):
        args = self.preview_session()
        demand = Mock()
        demand.start.return_value = False
        with patch.object(apps, "cable", return_value=nullcontext("panel")), \
                patch.object(apps.setup_host, "wait_shell"):
            apps.run(args, preview=True, demand=demand)
        demand.greet.assert_called_once_with(self.desktop, "panel")
        self.session.assert_not_called()
        self.process.assert_called_once()

    def test_fast_preview_without_kernel_or_duplicate_channel(self):
        args = self.preview_session()
        args.fast = True
        demand = Mock()
        self.process.side_effect = [nullcontext((self.guest, Mock()))]
        with patch("fast_desktop.process", return_value=nullcontext((self.desktop, None))), \
                patch.object(apps, "cable", side_effect=AssertionError("unexpected console")), \
                patch.object(apps.setup_host, "wait_shell"):
            apps.run(args, preview=True, demand=demand)
        apps.whpx.boot.verify.assert_not_called()
        demand.greet.assert_called_once_with(self.desktop, self.desktop.panel)
        demand.start.assert_called_once()
        self.process.assert_called_once()
        self.assertIn(self.state.drive("disk") + ",snapshot=on", self.process.call_args.args[0])
        self.assertIs(self.embedded.call_args.kwargs["surface_channel"], self.desktop.surfaces)

    def test_fast_mac_link_does_not_require_starting_windows(self):
        args = self.preview_session()
        args.fast = args.mac_apps = True
        demand = Mock()
        demand.start.return_value = False
        link = (Mock(), Mock())
        with patch("fast_desktop.process", return_value=nullcontext((self.desktop, None))) as start, \
                patch.object(apps, "cable", side_effect=AssertionError), \
                patch.object(apps, "mac_view") as view, patch.object(apps.setup_host, "wait_shell"):
            apps.run(args, preview=True, button_link=link, demand=demand)
        self.assertTrue(start.call_args.kwargs["mac_apps"])
        self.assertIs(view.call_args.args[2], link[0])
        self.assertIs(view.call_args.kwargs["buttons"], link[1])
        self.assertIs(view.call_args.kwargs["app_channel"], self.desktop.mac)
        self.session.assert_not_called()
        self.process.assert_not_called()

    def test_preview_requires_private_temporary_session(self):
        args = self.preview_session()
        for key, value in (("mac_console", True), ("temporary", False),
                           ("inside_oswiz", False), ("tools", None), ("tools_sha256", None),
                           ("install_sha256", None)):
            with self.subTest(key), patch.object(args, key, value), self.assertRaisesRegex(ValueError, "Preview"):
                apps.run(args, preview=True)
        self.process.assert_not_called()
        self.session.assert_not_called()

    def test_opt_in_only_uses_the_dedicated_mac_channel(self):
        args = self.preview_session()
        link = (Mock(), Mock())
        with self.assertRaisesRegex(ValueError, "Mac buttons"):
            apps.run(args, preview=True, button_link=link)
        self.process.assert_not_called()
        args.mac_apps = True
        with patch.object(apps, "mac_source") as source, patch.object(apps, "mac_view") as view:
            apps.run(args, preview=True, button_link=link)
        source.assert_not_called()
        view.assert_called_once_with(self.desktop, self.embedded.call_args.args[2],
                                     link[0], console=False, buttons=link[1])
        first, second = [call.args[0] for call in self.process.call_args_list]
        self.assertIn("macos.sock", " ".join(first))
        self.assertNotIn("macos.sock", " ".join(second))
        self.assertNotIn("--mac-buttons", first + second)

    def test_preview_mac_windows_use_only_the_desktop_viewer(self):
        args = self.preview_session()
        args.mac_apps = True
        with patch.object(apps, "check_mac_pipe", side_effect=ValueError("WZM1")) as check:
            with self.assertRaisesRegex(ValueError, "WZM1"):
                apps.run(args, preview=True)
            self.process.assert_not_called()
            check.side_effect = None
            with patch.object(apps, "mac_source") as source, patch.object(apps, "mac_view") as view:
                apps.run(args, preview=True)
            source.assert_called_once_with(True, console=False)
            view.assert_called_once_with(self.desktop, self.embedded.call_args.args[2], source.return_value,
                                         console=False, buttons=None)
        desktop, guest = (call.args[0] for call in self.process.call_args_list)
        for name in ("windows.sock", "macos.sock", "surfaces.sock"):
            self.assertIn(name, " ".join(desktop))
            self.assertNotIn(name, " ".join(guest))
        for cmd in (desktop, guest):
            self.assertEqual(cmd[cmd.index("-nic")+1], "none")
        self.assertIn(self.state.drive("disk") + ",snapshot=on", guest)

    def test_preview_attaches_only_pinned_private_copy(self):
        args = self.preview_session()
        original = self.cd.read_bytes()

        def during_boot(ready, timeout):
            self.cd.write_bytes(b"source changed")
            return "verified boot"

        def connected(desktop, guest, folder, *, preview):
            self.assertTrue(preview)
            self.assertIs(desktop, self.desktop)
            self.assertIs(guest, self.guest)
            cmd = self.process.call_args.args[0]
            self.assertEqual(cmd.count("-blockdev"), 1)
            dvd = json.loads(cmd[cmd.index("-blockdev")+1])
            self.assertTrue(dvd["read-only"] and dvd["file"]["read-only"])
            copy = Path(dvd["file"]["filename"])
            self.assertEqual(copy, folder / "OSWIZTOOLS.iso")
            self.assertEqual(copy.read_bytes(), original)
            self.assertNotEqual(copy, self.cd)
            self.assertIn(self.state.drive("disk") + ",snapshot=on", cmd)
            self.assertNotIn(self.state.drive("variables"), cmd)
            self.assertEqual((folder / "vars.fd").read_bytes(), b"vars")
            self.assertEqual(cmd[cmd.index("-display")+1], "none")
            self.assertEqual(cmd[cmd.index("-nic")+1], "none")
            self.assertIn("-S", cmd)

        self.desktop.wait.side_effect = during_boot
        self.embedded.side_effect = connected
        apps.run(args, preview=True)
        self.assertTrue(self.session.call_args.kwargs["resume"])
        self.assertEqual(self.session.call_args.kwargs["preview_tools_sha256"], self.sha)
        self.assertEqual(self.session.call_args.kwargs["iso_sha256"], args.install_sha256)
        self.embedded.assert_called_once()
        self.assertFalse(self.embedded.call_args.args[2].exists())

    def test_preview_refuses_corrupt_copy_before_resume_or_guest_start(self):
        args = self.preview_session()
        corrupt = self.cd.read_bytes()[:-1] + b"!"
        with patch.object(apps.shutil, "copyfile", side_effect=lambda src, dst: dst.write_bytes(corrupt)), \
                self.assertRaises(ValueError):
            apps.run(args, preview=True)
        self.session.assert_not_called()
        self.process.assert_not_called()

        def tamper(ready, timeout):
            folder = self.process.call_args.args[1]
            (folder / "OSWIZTOOLS.iso").write_bytes(corrupt)
            return "verified boot"

        self.desktop.wait.side_effect = tamper
        with self.assertRaises(ValueError):
            apps.run(args, preview=True)
        self.process.assert_called_once()
        self.embedded.assert_not_called()

    def test_preview_relay_can_finish_while_handles_are_open(self):
        console, renderer, provider = self.embedded_peers()
        observed = []
        stopping = threading.Event()
        shutdown = socket.socket.shutdown

        def notify(peer, how):
            shutdown(peer, how)
            stopping.set()

        def finish(linux, win):
            # The relay can still be entering its selector after the
            # shutdown notification wakes it up.
            self.assertTrue(stopping.wait(2))
            observed.extend([linux.fileno(), win.fileno()])

        with console, renderer, provider, patch.object(apps, "open_panel"), \
                patch.object(apps, "exchange", side_effect=finish), \
                patch.object(socket.socket, "shutdown", notify), patch.object(apps.setup_host, "watch"):
            apps.serve_embedded(self.desktop, self.guest, self.folder, preview=True)
        self.assertEqual(len(observed), 2)
        self.assertNotIn(-1, observed)

    def test_preview_console_auto_link_and_shutdown(self):
        console, renderer, provider = self.embedded_peers()

        def packet(kind):
            tag, length = struct.unpack("<cI", exact(console, 5))
            self.assertEqual(tag, kind)
            return exact(console, length)

        self.desktop.transcript.return_value = "KWL_LAUNCHER_READY\n"
        with patch.object(apps.sys, "stdout", io.StringIO()) as output, \
                ThreadPoolExecutor(1) as pool, console, renderer, provider:
            future = pool.submit(apps.serve_embedded, self.desktop, self.guest, self.folder, preview=True)
            self.assertEqual(exact(console, 5), b"OWS1\x9f")
            self.guest.request.assert_not_called()
            console.sendall(b'{"mode":"resume"}\n')
            reports = [json.loads(packet(b"S")) for _ in range(3)]
            self.assertEqual([report["step"] for report in reports], [1, 2, 3])
            self.assertIn("automatically", reports[-1]["message"])
            ready = HEADER.pack(b"WZL1", 0, 3, 0, 0)
            provider.sendall(ready)
            self.assertEqual(exact(renderer, len(ready)), ready)
            self.assertIn("Linked", json.loads(packet(b"S"))["message"])
            self.assertFalse(any(c.args[0] == "screendump" for c in self.guest.request.call_args_list))
            console.sendall(b"HX")
            future.result(5)
            self.assertNotIn("SHOWAPPS", output.getvalue())
        self.guest.request.assert_any_call("cont")
        self.guest.request.assert_any_call("system_powerdown")
        self.disconnect.assert_called_once_with(self.guest.vm)

    def test_preview_console_rejects_non_resume_before_start(self):
        console, _, _ = self.embedded_peers()
        console.sendall(b'{"mode":"preview"}\n')
        with self.assertRaisesRegex(ValueError, "resumed VM"):
            apps.serve_embedded(self.desktop, self.guest, self.folder, preview=True)
        self.guest.request.assert_not_called()
        self.disconnect.assert_not_called()
