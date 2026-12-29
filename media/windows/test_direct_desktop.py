"""Exercise the handoff transport without running a VM or viewer."""
from contextlib import nullcontext
import io
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import direct_desktop as direct


class HandoffTest(unittest.TestCase):
    def setUp(self):
        self.cd = SimpleNamespace(
            path=Path("with,comma.iso"), meta={"desktop_mode": "kernelwiz-handoff-v1"},
            section=lambda name: (SimpleNamespace(start=2, length=16), None),
            stream=io.BytesIO(b"--OSWIZL2\x08" + bytes(8)))
        self.events = [
            "Entering KernelWiz", "OsWiz  /  KernelWiz 0.1.0", "KW_MEDIA bytes=123",
            "KW_HANDOFF_LINUX entry=0x18000200", "KWL_DESKTOP_INIT", "OW_DIRECT_CPUS 4",
            "KWL_X11_READY", "KWL_MAPPED ShellWiz Desktop", "KWL_MAPPED ShellWiz Taskbar",
            "KWL_DESKTOP_READY", "KWL_SURFACE_STARTED", "OW_DIRECT_MAC_READY", "OW_DIRECT_PANEL_READY",
            "OW_DIRECT_READY"]

    def test_ram_install_has_no_host_disk_or_app_ports_and_rejects_mixed_modes(self):
        self.cd.meta.update(guest_media="ahci-v1", fresh_media="tiny11-ram-v2")
        previous = SimpleNamespace(path=Path("previous.iso"), meta={"guest_media": "ahci-v1"})
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            for name, size in (("tools.iso", 65536), ("stage.iso", 65536), ("once.bin", 4096),
                               ("diagnostic.img", 2880 * 512)):
                (p / name).write_bytes(bytes(size))
            for index, source in enumerate((self.cd, previous)):
                fresh = (source, p, p / "tools.iso")
                cmd, names = direct.command("qemu", self.cd, fresh=fresh, local_display=True)
                self.assertEqual(names, [])
                self.assertEqual(cmd[cmd.index("-m")+1], str(direct.FRESH_MIB))
                self.assertEqual(cmd[cmd.index("-nic")+1], "none")
                self.assertEqual(cmd.count("-drive"), 1 + index)
                self.assertTrue(all("readonly=on" in cmd[n+1] for n,a in enumerate(cmd) if a == "-drive"))
                nodes = [json.loads(cmd[n+1]) for n,a in enumerate(cmd) if a == "-blockdev"]
                self.assertEqual([x["node-name"] for x in nodes],
                                 [f"ow-new-dvd{index}", "ow-win-tools", "ow-new-helper", "ow-new-usb"])
                self.assertTrue(all(x["read-only"] and x["file"]["read-only"] for x in nodes))
                self.assertNotIn("test.raw", " ".join(cmd))
                self.assertEqual(cmd.count("-chardev"), 1)
                self.assertNotIn("virtserialport", " ".join(cmd))
                for bad in (dict(local_display=False), dict(installer=True), dict(mac_apps=True),
                            dict(local_apps=(None, None)), dict(boot_disc=True), dict(local_pair=())):
                    with self.assertRaises(ValueError):
                        direct.command("qemu", self.cd, fresh=fresh, **{"local_display": True, **bad})
            (p / "once.bin").write_bytes(bytes(4095))
            with self.assertRaisesRegex(ValueError, "input size"):
                direct.command("qemu", self.cd, fresh=fresh, local_display=True)
            self.cd.meta["fresh_media"] = "tiny11-ram-v1"
            with self.assertRaisesRegex(ValueError, "SeaBIOS"):
                direct.command("qemu", self.cd, fresh=fresh, local_display=True)
            del self.cd.meta["fresh_media"]
            with self.assertRaisesRegex(ValueError, "compatible"):
                direct.command("qemu", self.cd, fresh=fresh, local_display=True)

    def test_diskless_optical_drive_and_local_ports(self):
        for mac in (False, True):
            cmd, names = direct.command("qemu", self.cd, mac_apps=mac)
            self.assertEqual(len(names), 4 if mac else 3)
            self.assertEqual(cmd[cmd.index("-nic")+1], "none")
            self.assertEqual(cmd[cmd.index("-accel")+1], "whpx")
            self.assertIn("-S", cmd)
            self.assertEqual(cmd.count("-drive"), 1)
            drive = cmd[cmd.index("-drive")+1]
            self.assertIn("readonly=on", drive)
            self.assertIn("with,,comma.iso", drive)
            self.assertEqual(cmd.count("-chardev"), len(names)+1)
            self.assertEqual("macos.sock" in " ".join(cmd), mac)
            for i, name in enumerate(names, 1):
                self.assertIn(f"name=org.oswiz.{name},nr={i}", " ".join(cmd))
                self.assertIn(f"path={name}.sock", " ".join(cmd))

    def test_installer_does_not_expose_app_ports(self):
        for mac, channel, number in ((False, "windows", 2), (True, "macos", 4)):
            cmd, names = direct.command("qemu", self.cd, installer=True, mac_apps=mac)
            self.assertEqual(names, ["display", channel])
            self.assertIn(f"name=org.oswiz.{channel},nr={number}", " ".join(cmd))
            self.assertNotIn("surfaces.sock", " ".join(cmd))
            events = self.events[:self.events.index("KWL_SURFACE_STARTED")]
            events += ["OW_DIRECT_MAC_READY" if mac else "OW_DIRECT_PANEL_READY", "OW_DIRECT_READY"]
            direct.verify("\n".join(events), mac, installer=True)

    def test_wrong_boot_mode(self):
        self.cd.stream = io.BytesIO(b"--OSWIZL2\x04")
        with self.assertRaisesRegex(ValueError, "payload"):
            direct.command("qemu", self.cd)
        self.cd.meta.clear()
        with self.assertRaisesRegex(ValueError, "handoff CD"):
            direct.command("qemu", self.cd)

    def test_linux_app_preview_only_exposes_read_only_preview_devices(self):
        def fake(name, size):
            file = Mock()
            file.absolute.return_value = Path(name).absolute()
            file.stat.return_value.st_size = size
            return file
        state = SimpleNamespace(resumed=True, disk=fake("a,b.raw", 64 << 30), variables=fake("vars.fd", 540672))
        local = (state, Path("tools.iso"))
        cmd, ports = direct.command("qemu", self.cd, local_apps=local)
        self.assertEqual(ports, ["display"])
        self.assertEqual(cmd.count("-drive"), 1)
        self.assertEqual(cmd[cmd.index("-nic")+1], "none")
        for token in ("surfaces.sock", "windows.sock", "provider.sock", "-virtfs"):
            self.assertNotIn(token, " ".join(cmd))
        nodes = [json.loads(cmd[i+1]) for i, v in enumerate(cmd) if v == "-blockdev"]
        self.assertEqual([n["node-name"] for n in nodes], ["ow-win-preview", "ow-win-tools", "ow-win-vars"])
        for node, path in zip(nodes, ("a,b.raw", "tools.iso", "vars.fd")):
            self.assertTrue(node["read-only"] and node["file"]["read-only"])
            self.assertEqual(node["file"]["filename"], str(Path(path).absolute()))
        self.cd.identity = SimpleNamespace(st_size=256*2048)
        intel = SimpleNamespace(start=32*2048, length=128*2048)
        volume = SimpleNamespace(start=64*2048, length=64*2048)
        sierra = (self.cd, intel, volume)
        cmd, ports = direct.command("qemu", self.cd, local_apps=local, local_sierra=sierra)
        self.assertEqual(ports, ["display"])
        self.assertNotIn("macos.sock", " ".join(cmd))
        nodes = [json.loads(cmd[i+1]) for i, v in enumerate(cmd) if v == "-blockdev"]
        self.assertEqual(len(nodes), 5)
        self.assertEqual([n["node-name"] for n in nodes[3:]], ["ow-sierra", "ow-base"])
        self.assertTrue(all(n["read-only"] and n["file"]["read-only"] for n in nodes))
        self.assertEqual([n["offset"] for n in nodes[3:]], [intel.start, volume.start])
        for extra in (None, sierra):
            cmd, ports = direct.command("qemu", self.cd, local_apps=local, local_sierra=extra, local_display=True)
            self.assertEqual(ports, [])
            self.assertEqual(cmd[cmd.index("-display")+1], "sdl")
            self.assertEqual(cmd[cmd.index("-nic")+1], "none")
            self.assertEqual(cmd.count("-drive"), 1)
            self.assertIn("VGA", cmd)
            self.assertEqual(cmd.count("-chardev"), 1)
            self.assertIn("path=log.sock", cmd[cmd.index("-chardev")+1])
            self.assertNotIn("virtio-serial", " ".join(cmd))
            self.assertNotIn("virtserialport", " ".join(cmd))
            devices = [json.loads(cmd[i+1]) for i, v in enumerate(cmd) if v == "-blockdev"]
            self.assertEqual(devices, nodes[:5 if extra else 3])
        cmd, ports = direct.command("qemu", self.cd, local_apps=local, local_display=True, mac_apps=True)
        self.assertEqual(ports, ["macos"])
        self.assertIn("virtserialport,bus=wiz.0,chardev=macos,name=org.oswiz.macos,nr=4", cmd)
        self.assertIn("virtio-serial-pci,id=wiz,addr=0xa", cmd)
        self.assertEqual(cmd[cmd.index("-display")+1], "sdl")
        self.assertEqual(cmd[cmd.index("-nic")+1], "none")
        self.assertEqual(cmd.count("-chardev"), 2)
        self.assertEqual([json.loads(cmd[i+1]) for i, v in enumerate(cmd) if v == "-blockdev"], nodes[:3])
        for token in ("display.sock", "windows.sock", "surfaces.sock", "provider.sock", "-virtfs"):
            self.assertNotIn(token, " ".join(cmd))
        with self.assertRaises(ValueError):
            direct.command("qemu", self.cd, local_apps=local, local_display=True, mac_apps=True, local_sierra=sierra)
        for options in ({}, {"installer": True}, {"mac_apps": True}, {"mac_apps": True, "installer": True}):
            with self.assertRaisesRegex(ValueError, "Local VGA"):
                direct.command("qemu", self.cd, local_display=True, **options)
        with self.assertRaises(ValueError):
            direct.command("qemu", self.cd, local_sierra=sierra)
        with self.assertRaises(ValueError):
            direct.command("qemu", self.cd, local_apps=local, local_sierra=(self.cd, volume, intel))
        linked, ports = direct.command("qemu", self.cd, local_apps=local, mac_apps=True)
        self.assertEqual(ports, ["display", "macos"])
        self.assertEqual(linked.count("-blockdev"), 3)
        self.assertEqual(linked[linked.index("-nic")+1], "none")
        self.assertIn("name=org.oswiz.macos,nr=4", " ".join(linked))
        for token in ("surfaces.sock", "windows.sock", "provider.sock", "-virtfs", "ow-sierra"):
            self.assertNotIn(token, " ".join(linked))
        for flags in ({"installer": True}, {"mac_apps": True, "local_sierra": sierra}, {"local_pair": ()}):
            with self.assertRaises(ValueError):
                direct.command("qemu", self.cd, local_apps=local, **flags)
        state.resumed = False
        with self.assertRaises(ValueError):
            direct.command("qemu", self.cd, local_apps=local)
        state.resumed = True
        state.disk.stat.return_value.st_size = 512
        with self.assertRaises(ValueError):
            direct.command("qemu", self.cd, local_apps=local)

    def test_guest_discovery_uses_the_boot_dvd_alone(self):
        def boot(**options):
            return direct.command("qemu", self.cd, boot_disc=True, **options)
        with self.assertRaisesRegex(ValueError, "compatible combined disc"):
            boot(installer=True)
        self.cd.meta["guest_media"] = "ahci-v1"
        cmd, ports = boot(installer=True)
        self.assertEqual(ports, ["display"])
        self.assertEqual(cmd.count("-drive"), 1)
        self.assertIn("media=cdrom,format=raw,if=ide,index=2,readonly=on,file=", cmd[cmd.index("-drive")+1])
        self.assertIn("with,,comma.iso", cmd[cmd.index("-drive")+1])
        self.assertNotIn("-blockdev", cmd)
        self.assertFalse(any("virtio-blk" in option for option in cmd))
        self.assertEqual(cmd[cmd.index("-m")+1], "7680")
        self.assertEqual(cmd[cmd.index("-nic")+1], "none")
        for flags in ({}, {"installer": True, "mac_apps": True}, {"installer": True, "local_pair": ()},
                      {"installer": True, "local_apps": ()}, {"installer": True, "local_sierra": ()}):
            with self.assertRaises(ValueError):
                boot(**flags)

    def test_prepared_windows_shares_the_boot_medium_without_sierra_host_slices(self):
        state = SimpleNamespace(resumed=True, disk=Mock(), variables=Mock())
        state.disk.stat.return_value.st_size = 64 << 30
        state.variables.stat.return_value.st_size = 540672
        local = (state, Path("tools.iso"))
        self.cd.meta.update(guest_media="ahci-v1", app_media="sierra-dvd-v1")
        previous = SimpleNamespace(path=Path("an,older.iso"), meta={"guest_media": "ahci-v1"})
        for index, source in enumerate((self.cd, previous)):
            sierra = (source, Mock(), Mock())
            for vga in (False, True):
                cmd, ports = direct.command("qemu", self.cd, local_apps=local,
                                            local_sierra=sierra, local_display=vga)
                self.assertEqual(ports, [] if vga else ["display"])
                self.assertEqual(cmd[cmd.index("-m")+1], "9728")
                self.assertEqual(cmd[cmd.index("-nic")+1], "none")
                drives = [cmd[i+1] for i, label in enumerate(cmd) if label == "-drive"]
                self.assertEqual(len(drives), 1+index)
                self.assertTrue(all("readonly=on" in d for d in drives))
                self.assertIn(f"index={2+index},", drives[-1])
                self.assertIn(str(source.path).replace(",", ",,"), drives[-1])
                nodes = [json.loads(cmd[i+1]) for i, label in enumerate(cmd) if label == "-blockdev"]
                self.assertEqual([n["node-name"] for n in nodes],
                                 ["ow-win-preview", "ow-win-tools", f"ow-vars-dvd{index}"])
                self.assertTrue(all("offset" not in n and n["read-only"] and n["file"]["read-only"]
                                    for n in nodes))
                self.assertNotIn("macos.sock", " ".join(cmd))
        with self.assertRaisesRegex(ValueError, "Generic Intel EFI"):
            direct.recovery_disc(self.cd, (previous, Mock(), None))
        self.cd.meta["intel_media"] = "efi-dvd-v1"
        for index, source in enumerate((self.cd, previous)):
            cmd, ports = direct.command("qemu", self.cd, local_apps=local,
                                        local_sierra=(source, Mock(), None))
            self.assertEqual(ports, ["display"])
            drives = [cmd[i+1] for i, label in enumerate(cmd) if label == "-drive"]
            self.assertEqual(len(drives), 1+index)
            self.assertTrue(all("readonly=on" in d for d in drives))
            nodes = [json.loads(cmd[i+1]) for i, label in enumerate(cmd) if label == "-blockdev"]
            self.assertEqual([n["node-name"] for n in nodes],
                             ["ow-win-preview", "ow-win-tools", f"ow-vars-dvd{index}"])
        previous.meta.clear()
        with self.assertRaisesRegex(ValueError, "Generic Intel EFI"):
            direct.recovery_disc(self.cd, (previous, Mock(), None))
        self.assertIsNone(direct.recovery_disc(self.cd, (previous, Mock(), Mock())))
        self.assertIsNone(direct.recovery_disc(self.cd, None))
        self.cd.meta.pop("guest_media")
        with self.assertRaisesRegex(ValueError, "AHCI"):
            direct.recovery_disc(self.cd, (self.cd, None, None))

    def test_linux_owns_both_guests_with_only_display_connected(self):
        def part(start, length):
            return SimpleNamespace(start=start*2048, length=length*2048)
        self.cd.identity = SimpleNamespace(st_size=256*2048)
        windows, intel, volume = part(20, 64), part(100, 100), part(120, 64)
        pair = (self.cd, windows, intel, volume)
        cmd, ports = direct.command("qemu", self.cd, installer=True, local_pair=pair)
        self.assertEqual(ports, ["display"])
        self.assertEqual(cmd.count("-drive"), 1)
        self.assertEqual(cmd[cmd.index("-nic")+1], "none")
        self.assertNotIn("windows.sock", " ".join(cmd))
        nodes = [json.loads(cmd[i+1]) for i, v in enumerate(cmd) if v == "-blockdev"]
        self.assertEqual([n["node-name"] for n in nodes], ["ow-tiny11", "ow-sierra", "ow-base"])
        for node, extent in zip(nodes, pair[1:]):
            self.assertTrue(node["read-only"] and node["file"]["read-only"])
            self.assertEqual(node["file"]["filename"], str(self.cd.path.absolute()))
            self.assertEqual((node["offset"], node["size"]), (extent.start, extent.length))
        for bad in ((windows, windows, volume), (windows, intel, part(100, 64)),
                    (windows, intel, part(120, 82)), (part(250, 18), intel, volume)):
            with self.assertRaises(ValueError):
                direct.command("qemu", self.cd, installer=True, local_pair=(self.cd, *bad))
        for flags in ({}, {"mac_apps": True, "installer": True}):
            with self.assertRaises(ValueError):
                direct.command("qemu", self.cd, local_pair=pair, **flags)
        with self.assertRaisesRegex(RuntimeError, "guest manager"):
            direct.verify("\n".join(self.events), False, installer=True, local_pair=True)
        direct.verify("\n".join(["OW_LINUX_MANAGER_READY", *self.events]), False, installer=True,
                      local_pair=True)

    def test_ordered_boot_evidence_and_per_frame_receipts(self):
        desktop = direct.Desktop(Mock(), [None]*4)
        lines = [*self.events, "KWL_MAC_WINDOW seq=5", "OW_DIRECT_CLOSED macos"]
        desktop.read_log(io.BytesIO(("\r\n".join(lines)+"\r\n").encode()))
        self.assertTrue(desktop.ready.is_set())
        direct.verify(desktop.transcript(), True)
        self.assertNotIn("seq=5", desktop.transcript())
        self.assertIn("seq=5", desktop.wait(lambda s: "seq=5" in s, 1))
        with self.assertRaises(EOFError):
            desktop.wait(lambda s: False, 1)
        for marker in ("KW_MEDIA bytes=123", "KW_HANDOFF_LINUX entry=0x18000200", "OW_DIRECT_MAC_READY"):
            with self.assertRaises(RuntimeError):
                direct.verify(desktop.transcript().replace(marker, "") + marker, True)

    def test_vga_requires_local_input_full_hd_and_no_host_channels(self):
        events = ["OW_LINUX_MANAGER_READY", *self.events]
        start = events.index("KWL_X11_READY")
        proof = ["OW_VGA_DEVICES_READY", "OW_DIRECT_DISPLAY 1920x1080", "KWL_X11_READY", "OW_VGA_READY"]
        events[start:start+1] = proof
        def verify(lines):
            direct.verify("\n".join(lines), True, local_pair=True, local_display=True)
        verify(events)
        for missing in proof:
            with self.assertRaises(RuntimeError):
                verify([s for s in events if s != missing])
        with self.assertRaises(RuntimeError):
            verify(["OW_DIRECT_PORT display", *events])
        with self.assertRaises(RuntimeError):
            verify([s.replace("1920x1080", "1280x800") for s in events])
        self.cd.meta["guest_media"] = "ahci-v1"
        cmd, ports = direct.command("qemu", self.cd, installer=True, boot_disc=True, local_display=True)
        self.assertEqual(ports, [])
        self.assertNotIn("-blockdev", cmd)
        self.assertEqual(cmd.count("-drive"), 1)
        self.assertNotIn("virtio-serial", " ".join(cmd))

    def local_mac_events(self):
        events = list(self.events)
        start = events.index("KWL_X11_READY")
        events[start:start+1] = [
            "OW_VGA_DEVICES_READY", "OW_LINUX_MAC_LINK", "OW_VGA_MAC_LINK",
            "OW_DIRECT_DISPLAY 1920x1080", "KWL_X11_READY", "OW_VGA_READY",
            "OW_LINUX_MANAGER_READY", "OW_DIRECT_PORT macos"]
        return events

    def test_local_mac_viewer_needs_only_one_verified_mac_port(self):
        events = self.local_mac_events()

        def verify(lines):
            direct.verify("\n".join(lines), True, local_pair=True, local_display=True, external_mac=True)
        verify(events)
        for marker in ("OW_VGA_MAC_LINK", "OW_LINUX_MAC_LINK", "OW_DIRECT_PORT macos",
                       "OW_DIRECT_MAC_READY", "OW_VGA_READY", "KWL_SURFACE_STARTED"):
            with self.subTest(marker=marker), self.assertRaises(RuntimeError):
                verify([s for s in events if s != marker])
        for name in ("windows", "surfaces", "display", "macos", "unexpected"):
            with self.subTest(name=name), self.assertRaises(RuntimeError):
                verify([f"OW_DIRECT_PORT {name}", *events])
        with self.assertRaises(RuntimeError):
            direct.verify("\n".join(events), True, local_pair=True, local_display=True)

    def test_local_mac_session_connects_only_mac_and_log_without_vmwiz(self):
        self.cd.unchanged = Mock()
        session, timer, log, mac = Mock(), Mock(), Mock(), Mock()
        session.vm.poll.return_value = None
        log.makefile.return_value = io.BytesIO("\n".join(self.local_mac_events()).encode())
        folder = Path("private")
        with patch.object(direct.whpx, "process", return_value=nullcontext((session, timer))), \
                patch.object(direct.whpx, "pinned", side_effect=AssertionError("unexpected viewer")), \
                patch.object(direct, "app_views", return_value=[]), \
                patch.object(direct.setup_host, "cable", side_effect=[nullcontext(mac), nullcontext(log)]) as cable:
            with direct.process("qemu", self.cd, folder, None, local_apps=(Mock(), Mock()),
                                local_display=True, mac_apps=True) as (desktop, _):
                self.assertEqual([call.args[0] for call in cable.call_args_list],
                                 [folder / "macos.sock", folder / "log.sock"])
                self.assertIs(desktop.mac, mac)
                self.assertEqual((desktop.display, desktop.panel, desktop.surfaces), (None, None, None))
                session.request.assert_called_once_with("cont")
                timer.cancel.assert_called_once()
                self.cd.unchanged.assert_called_once()

    def test_closed_viewer_reset_and_unexpected_failure(self):
        for closed in (False, True):
            desktop = direct.Desktop(Mock(), [None]*3)
            desktop.vm.poll.return_value = None
            if closed:
                desktop.stop()
            source = Mock()
            source.readline.side_effect = ConnectionResetError
            desktop.read_log(source)
            self.assertEqual(desktop.error is None, closed)
            self.assertTrue(desktop.closed.is_set())
            desktop.vm.terminate.assert_called_once()

    def test_local_window_reset_only_succeeds_after_clean_exit(self):
        for status in (0, 1):
            desktop = direct.Desktop(Mock(), [None]*4)
            desktop.vm.wait.return_value = status
            desktop.vm.poll.return_value = status
            log = Mock()
            log.readline.side_effect = ConnectionResetError
            desktop.read_log(log)
            self.assertEqual(desktop.error is None, status == 0)
            desktop.vm.terminate.assert_not_called()
