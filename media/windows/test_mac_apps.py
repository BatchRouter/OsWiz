"""Synthetic WZM1 pipes and a mocked diskless desktop. No VM or SSH."""
from contextlib import redirect_stderr
import io
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, Mock, call, patch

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
    def test_explicit_control_attach(self):
        control = MagicMock()
        source, buttons = Mock(), Mock()
        control.attach.return_value.__enter__.return_value = source, buttons
        with patch.dict(sys.modules, {"macos.transport.control": control}), \
                patch("macos.transport.control", control, create=True), \
                patch.object(apps, "run") as run, patch.object(sys, "stdin") as stdin, \
                patch.object(sys, "argv", ["mac_apps.py", *OPTIONS]) as argv:
            apps.main()
            control.attach.assert_not_called()
            run.assert_called_once_with(apps.arguments(OPTIONS), stdin.buffer)
            argv.append("--mac-buttons")
            apps.main()
            control.attach.assert_called_once_with(stdin.buffer)
            run.assert_called_with(apps.arguments(argv[1:]), source, buttons=buttons)
            control.attach.return_value.__exit__.assert_called_once()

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


@unittest.skipIf(os.name == "nt" and sys.version_info < (3, 12), "Windows nonblocking pipes")
class ButtonTests(unittest.TestCase):
    def setUp(self):
        self.link, self.peer = socket.socketpair()
        self.addCleanup(self.link.close)
        self.addCleanup(self.peer.close)
        self.peer.settimeout(2)
        self.reader, write = os.pipe()
        self.addCleanup(os.close, self.reader)
        os.set_blocking(self.reader, False)
        self.buttons = os.fdopen(write, "wb")
        self.addCleanup(self.buttons.close)
        self.desktop = Mock()
        self.desktop.vm.poll.return_value = None

    def packet(self, wid=7, seq=1, x=0, y=0, pid=42):
        return apps.bridge.BUTTON.pack(b"WZB1", pid, wid, seq, x, y)

    def expect(self, data):
        received = bytearray()
        deadline = time.monotonic() + 2
        while len(received) < len(data) and time.monotonic() < deadline:
            try:
                received.extend(os.read(self.reader, 100))
            except BlockingIOError:
                time.sleep(.005)
        self.assertEqual(received, data)

    def stopped(self):
        self.assertFalse(any(t.name == "Mac window buttons" for t in threading.enumerate()))
        self.assertTrue(os.get_blocking(self.buttons.fileno()))
        with self.assertRaises(BlockingIOError):
            os.read(self.reader, 100)

    def test_fragmentation_lifetime_bounds_and_revision_per_window(self):
        pack = apps.bridge.HEADER.pack
        records = [KEY, pack(b"WZM1", 42, 8, 2, 0, 0, 2, 1, 0, 0, 2, 1, 1) + bytes(8),
                   pack(b"WZM1", 42, 7, 3, 1, 1, 1, 1, 0, 0, 0, 0, 3),
                   pack(b"WZM1", 42, 7, 4, 0, 0, 0, 0, 0, 0, 0, 0, 4),
                   pack(b"WZM1", 42, 8, 5, 0, 0, 0, 0, 0, 0, 0, 0, 4)]
        steps = iter(enumerate(records, 1))

        def wait(predicate, seconds):
            n, data = next(steps)
            expected = b"WZB1" + data[4:] if n == 1 else data
            frame = bytearray()
            while len(frame) < len(expected):
                part = self.peer.recv(len(expected) - len(frame))
                self.assertTrue(part)
                frame.extend(part)
            self.assertEqual(frame, expected)
            if n == 2:
                for bad in [self.packet(pid=1), self.packet(wid=9), self.packet(seq=2),
                            self.packet(x=1), self.packet(y=1)]:
                    self.peer.sendall(bad)
                self.peer.sendall(self.packet()[:3])
                self.peer.sendall(self.packet()[3:] + self.packet())
                self.expect(self.packet())
            if n == 3:
                self.peer.sendall(self.packet() + self.packet(seq=3))
                self.expect(self.packet(seq=3))
            if n == 4:
                other = self.packet(wid=8, seq=2, x=1)
                self.peer.sendall(self.packet(seq=4) + self.packet(seq=3) + other)
                self.expect(other)

        self.desktop.wait.side_effect = wait
        with pipe(b"ready" + b"".join(records)) as source:
            self.assertEqual(source.read(5), b"ready")
            self.assertTrue(source.peek(1).startswith(b"WZM1"))
            apps.watch(self.desktop, self.link, source, self.buttons)
            self.assertFalse(source.closed)
        self.assertEqual(self.desktop.wait.call_count, 5)
        self.stopped()

    def test_input_stops_on_bad_magic_and_socket_hangup(self):
        def wait(*args):
            self.peer.sendall(b"bad!" + self.packet()[4:] + self.packet())
            self.peer.shutdown(socket.SHUT_WR)
            time.sleep(.05)

        self.desktop.wait.side_effect = wait
        with self.assertRaises(EOFError):
            apps.display(self.desktop, self.link, io.BytesIO(KEY), self.buttons)
        self.stopped()

    def test_full_pipe_disables_buttons_without_stalling_video(self):
        fd = self.buttons.fileno()
        count = 0

        def wait(*args):
            nonlocal count
            if self.desktop.wait.call_count == 1:
                self.assertFalse(os.get_blocking(fd))
                try:
                    while True:
                        written = os.write(fd, bytes(4096))
                        if not written:
                            break
                        count += written
                except BlockingIOError:
                    pass
                worker = next(t for t in threading.enumerate() if t.name == "Mac window buttons")
                self.peer.sendall(self.packet())
                worker.join(2)
                self.assertFalse(worker.is_alive())

        self.desktop.wait.side_effect = wait
        apps.display(self.desktop, self.link, io.BytesIO(KEY + CLOSE), self.buttons)
        self.assertEqual(self.desktop.wait.call_count, 2)
        self.assertEqual(os.read(self.reader, count), bytes(count))
        self.stopped()

    def test_idle_writer_and_partial_button_cannot_hold_desktop_open(self):
        self.desktop.vm.poll.return_value = 0
        self.peer.sendall(self.packet()[:7])
        read, write = os.pipe()
        with os.fdopen(read, "rb") as source, os.fdopen(write, "wb"):
            apps.watch(self.desktop, self.link, source, self.buttons)
        self.stopped()

    def test_guest_exit_revokes_live_revision_while_provider_idle(self):
        acknowledged = threading.Event()
        self.desktop.wait.side_effect = lambda *args: acknowledged.set()
        read, write = os.pipe()
        with os.fdopen(read, "rb") as source, os.fdopen(write, "wb") as writer:
            writer.write(KEY)
            writer.flush()
            with apps.button_session(self.link, self.buttons, desktop=self.desktop) as update:
                # The supervising session must be able to stop input without
                # waiting for the frame provider's next write.
                errors = []

                def forward():
                    try:
                        apps.forward_frames(self.desktop, self.link, source, update)
                    except Exception as error:
                        errors.append(error)

                worker = threading.Thread(target=forward)
                worker.start()
                self.assertTrue(acknowledged.wait(2))
                listener = next(t for t in threading.enumerate() if t.name == "Mac window buttons")
                self.desktop.vm.poll.return_value = 0
                self.peer.sendall(self.packet())
                listener.join(2)
                self.assertFalse(listener.is_alive())
                self.assertTrue(worker.is_alive())
            self.stopped()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], EOFError)

    def test_refuse_read_pipe_file_and_text(self):
        with pipe(b"") as reader, tempfile.TemporaryFile() as output:
            for bad in [reader, output, io.StringIO()]:
                with self.assertRaises(ValueError):
                    apps.display(self.desktop, self.link, io.BytesIO(KEY), bad)
