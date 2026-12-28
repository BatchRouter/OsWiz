from io import BytesIO
from types import SimpleNamespace
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import setup_host
import setup_input
import setup_mac
import setup_monitor
import whpx


class Channel(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("TEST_QEMU"), "Set TEST_QEMU to a trusted local QEMU")
    def test_snapshot_scratch_is_private_and_reclaimed_after_forced_exit(self):
        cmd = [os.environ["TEST_QEMU"], "-machine", "none", "-nodefaults", "-no-user-config",
               "-nic", "none", "-S", "-display", "none", "-monitor", "none", "-serial", "none",
               "-drive", "if=none,id=test,file=fixture.raw,format=raw,snapshot=on"]
        keys = ("TMPDIR", "TEMP", "TMP")
        before = [os.environ.get(k) for k in keys]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            base = folder / "fixture.raw"
            base.write_bytes(b"fixture".ljust(1 << 20, b"\0"))
            sibling = folder / "vl.unrelated"
            sibling.write_bytes(b"keep")
            with whpx.process(cmd, folder, folder / "unused", "fixture") as (guest, _):
                scratch, = folder.glob("qemu-*")
                self.assertEqual(before, [os.environ.get(k) for k in keys])
                if os.name == "nt":
                    self.assertTrue(list(scratch.iterdir()), "Expected the live QEMU overlay")
                (scratch / "unfinished").write_bytes(b"partial")
                guest.vm.kill()
                guest.vm.wait(timeout=6)
            self.assertFalse(scratch.exists())
            self.assertEqual(sorted(folder.iterdir()), [base, sibling])
            self.assertEqual(sibling.read_bytes(), b"keep")
            self.assertEqual(base.read_bytes(), b"fixture".ljust(1 << 20, b"\0"))

    @unittest.skipUnless(os.environ.get("TEST_QEMU"), "Set TEST_QEMU to a trusted local QEMU")
    def test_real_qmp_exit_during_frame_request(self):
        cmd = [os.environ["TEST_QEMU"], "-machine", "none", "-nodefaults", "-no-user-config",
               "-nic", "none", "-S", "-display", "none", "-monitor", "none", "-serial", "none"]
        for force in (False, True):
            with self.subTest(force=force), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                with whpx.process(cmd, folder, folder / "unused", "fixture") as (guest, _):
                    send = guest.request

                    def close_first(name, **kwargs):
                        if force:
                            guest.vm.kill()
                        else:
                            send("quit")
                        guest.vm.wait(timeout=6)
                        return send(name, **kwargs)

                    guest.request = close_first
                    self.assertFalse(setup_host.request_frame(guest, folder / "frame.png"))
                    self.assertEqual(bool(guest.vm.returncode), force)

    def test_guest_exit_while_capturing_frames(self):
        for error in (OSError(22, "Invalid argument"), json.JSONDecodeError("EOF", "", 0)):
            windows = Mock()
            windows.vm.poll.side_effect = [None, 0]
            windows.request.side_effect = error
            self.assertFalse(setup_host.request_frame(windows, Path("frame.png")))
            windows.vm.wait.assert_called_once_with(timeout=2)
            windows.vm.poll.side_effect = None
            windows.vm.poll.return_value = None
            windows.vm.wait.side_effect = subprocess.TimeoutExpired("vm", 2)
            with self.assertRaises(type(error)):
                setup_host.request_frame(windows, Path("frame.png"))

    def test_shutdown_while_waiting_for_frame_checks_exit_status(self):
        for status in (0, 1):
            desktop, windows, monitor = Mock(), Mock(), Mock()
            desktop.vm.poll.return_value = None
            desktop.transcript.return_value = ""
            windows.vm.poll.side_effect = [None, status, status]
            windows.vm.returncode = status
            with patch.object(setup_host.select, "select", return_value=([], [], [])), \
                    patch.object(setup_host.time, "monotonic", side_effect=[0, 0, 1]):
                args = self.options(control=True, resume=True)
                if status:
                    with self.assertRaisesRegex(RuntimeError, "Windows VM stopped"):
                        setup_host.watch(args, monitor, desktop, windows, Path("."), None, True)
                    monitor.send.assert_not_called()
                else:
                    setup_host.watch(args, monitor, desktop, windows, Path("."), None, True)
                    monitor.send.assert_called_once_with(b"E", b"")
                windows.request.assert_not_called()

    def test_continuous_input_cannot_postpone_frames(self):
        desktop, windows, monitor = Mock(), Mock(), Mock()
        desktop.vm.poll.return_value = windows.vm.poll.return_value = None
        desktop.transcript.return_value = ""
        captures = []
        tick = 0

        def ready(readers, *_):
            nonlocal tick
            tick += 1
            return (readers if tick > 32 else [], [], [])

        def capture(guest, path):
            captures.append(tick)
            path.write_bytes(bytes([tick]))
            return True

        # A key every 31.25 ms. Ack the first frame immediately, hold the
        # second across another deadline, then permit a third refresh.
        key = b"K\x04\x00"
        monitor.stream.recv.side_effect = [b"FC" + key] + [key] * 9 + [b"F" + key] + [key] * 4 + [b"X"]
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(setup_host.select, "select", side_effect=ready), \
                patch.object(setup_host.time, "monotonic", side_effect=lambda: tick / 32), \
                patch.object(setup_host, "request_frame", side_effect=capture):
            setup_host.watch(self.options(control=True, resume=True), monitor,
                             desktop, windows, Path(tmp), None, True)
        self.assertEqual(captures, [32, 37, 47])
        self.assertEqual(monitor.send.call_count, 3)
        self.assertEqual(windows.request.call_count, 15)

    def options(self, **args):
        defaults = dict(state=None, resume=False, evidence=None, check_profile=False,
                        dvd=None, control=False, mac_feed=False)
        return SimpleNamespace(**{**defaults, **args})

    def test_require_explicit_state_and_no_interactive_evidence(self):
        for opts in (dict(resume=True), dict(evidence="e", control=True),
                     dict(evidence="e", mac_feed=True), dict(check_profile=True),
                     dict(state=Path("test")), dict(state=Path("test"), control=True),
                     dict(state=Path("test"), control=True, dvd=Path("test.iso"))):
            with self.assertRaises(ValueError):
                setup_host.validate_options(self.options(**opts))
        self.assertEqual(setup_host.session_flags(self.options(), True), 1)
        self.assertEqual(setup_host.session_flags(self.options(evidence="e"), True), 2)
        self.assertEqual(setup_host.session_flags(self.options(evidence="e",check_profile=True), True), 67)

    def test_saved_disk_cannot_be_treated_as_fresh(self):
        monitor = setup_monitor.Monitor({"name": "Example"}, BytesIO())
        with self.assertRaisesRegex(ValueError, "setup mode"):
            monitor.configure([], None, {"profile": "tiny11"}, state=SimpleNamespace(resumed=True))
        monitor.profile = None
        with self.assertRaisesRegex(ValueError, "setup mode"):
            monitor.configure([], None, {"profile": "tiny11"}, state=SimpleNamespace(resumed=False), resume=True)

    def test_no_answer_on_resume(self):
        self.assertIsNone(setup_monitor.read_profile(b'{"mode":"resume"}', resume=True, save=True))
        for mode in ("preview", "disposable", "persistent"):
            with self.assertRaises(ValueError):
                setup_monitor.read_profile(json.dumps({"mode":mode}), resume=True, save=True)
        with self.assertRaises(ValueError):
            setup_monitor.read_profile(b'{"mode":"resume"}')

    def test_input_opt_in_and_fragments(self):
        for data in (b"K\x04\x00", b"C", b"L\x00\x00\x00\x00"):
            with self.assertRaises(ValueError):
                list(setup_input.Controls().parse(data))
        controls = setup_input.Controls(True)
        self.assertEqual(list(controls.parse(b"FCK\x04")), [b"F"])
        key, mouse, end = list(controls.parse(b"\x01L\x01\x00\xff\x7fZX"))
        self.assertEqual([e["data"]["key"]["data"] for e in key], ["shift", "a", "a", "shift"])
        self.assertEqual([e["data"]["down"] for e in key], [True, True, False, False])
        self.assertEqual(mouse[1]["data"]["value"], 32767)
        self.assertEqual(end, b"X")
        with self.assertRaises(ValueError):
            list(controls.parse(b"K\x04\x01"))

    def test_navigation_only(self):
        controls = setup_input.Controls(navigation_test=True)
        events, = controls.parse(b"CK\x2b\x00Z")
        self.assertEqual(events[0]["data"]["key"]["data"], "tab")
        for data in (b"CK\x28\x00", b"CL\x00\x00\x00\x00", b"CK\x2b\x01"):
            with self.assertRaises(ValueError):
                list(controls.parse(data))

    def test_packet_limits(self):
        for packet in (b"K\x01\x00", b"K\x04\x08", b"L\x00\x80\x00\x00", b"Junk"):
            with self.assertRaises(ValueError):
                setup_input.translate(packet)

    def test_mac_events_are_bounded(self):
        data = b'OSWIZ_MAC_EVENT {"stage":"setup","progress":1,"message":"never forward"}\n'
        kind, meta = setup_mac.read_record(BytesIO(struct.pack("<cI", b"M",len(data))+data))
        self.assertEqual((kind,meta),(b"M",{"stage":"setup","progress":1}))
        for raw in (b"M",b"P\xff\xff\xff\xff",b"M\x03\x00\x00\x00abc",b"P\x01\x00\x00\x00a"):
            with self.assertRaises(ValueError):
                setup_mac.read_record(BytesIO(raw))

    def test_only_restore_video(self):
        def packet(kind, data):
            return struct.pack("<cI",kind,len(data))+data
        meta = b'OSWIZ_MAC_EVENT {"stage":"setup","progress":1}\n'
        sample = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"+struct.pack(">II",1,1)+bytes(9)
        feed = setup_mac.MacFeed()
        feed.consume(BytesIO(packet(b"M",meta)+packet(b"P",sample)))
        self.assertIsNone(feed.frame)
        self.assertIn(b"setup", feed.status)
        feed.consume(BytesIO(packet(b"M",meta.replace(b"setup",b"installing"))+packet(b"P",sample)))
        self.assertIsNone(feed.frame)
        self.assertIn(b"disconnected",feed.status)
