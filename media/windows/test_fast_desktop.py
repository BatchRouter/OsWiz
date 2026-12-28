"""Synthetic cache and private launcher tests. No WSL, installed VM or viewer."""
import gzip
import hashlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import whpx  # Make the same shared integration modules available as in app_preview.
import fast_desktop as desktop
import fast_guest
import fast_pack


class CacheTests(unittest.TestCase):
    def test_fragmented_transfer_stops_before_bridge(self):
        class Writer(io.BytesIO):
            def write(self, data):
                return super().write(data[:7])
        iso = "d1" * 32
        payload = b"OWCACHE1" + bytes.fromhex(iso) + gzip.compress(b"contents")
        pin = hashlib.sha256(payload).hexdigest()
        pipe = Writer()
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "desktop.pack"
            cache.write_bytes(payload)
            desktop.send_cache(cache, pipe)
        source = io.BytesIO(pipe.getvalue() + b"bridge")
        with patch.object(fast_guest, "extract") as extract:
            fast_guest.unpack(lambda n: source.read(min(3, n)), pin, iso)
            extract.assert_called_once_with(b"contents", mac_apps=False)
            self.assertEqual(source.read(), b"bridge")
            for bad_pin, bad_iso in ((pin, "1"*64), ("1"*64, iso)):
                with self.assertRaises(ValueError):
                    fast_guest.unpack(io.BytesIO(pipe.getvalue()).read, bad_pin, bad_iso)
            extract.assert_called_once()

    def test_incomplete_or_excessive_cache_rejected(self):
        for data in (b"", b"\1", (99).to_bytes(4, "big") + bytes(10), b"\xff"*4, bytes(4)):
            with self.assertRaises((ValueError, EOFError)):
                fast_guest.unpack(io.BytesIO(data).read, "a"*64, "b"*64)

    def test_no_directories_links_or_escape(self):
        self.assertTrue(fast_pack.selected("usr/bin/shellwiz", 0o100755))
        self.assertFalse(fast_pack.selected("usr/bin/shellwiz", 0o120777))
        self.assertFalse(fast_pack.selected("usr/bin/wiz-console", 0o100755))
        for name in (b"/etc/passwd", b"usr/share/../etc", b"usr//share", b"."):
            record = b"070701"+b"00000000"*11 + b"%08x" % (len(name)+1) + b"00000000" + name + bytes(4)
            with self.assertRaises(ValueError):
                list(fast_guest.members(record))

    def test_explicit_distro_pins_and_namespaces(self):
        with patch.object(desktop, "linux_path", return_value="/mnt/x/kit path/fast_root.sh"), \
                patch.dict(os.environ, SystemRoot="C:/Windows", OSWIZ_FAST_DISTRO="Lab",
                           OSWIZ_CACHE_SHA256="f"*64):
            args = desktop.command("e"*64)
            for flag in ("--net", "--pid", "--mount", "--ipc", "--kill-child"):
                self.assertIn(flag, args)
            self.assertEqual(args[-3], "/mnt/x/kit path/fast_root.sh")
            self.assertEqual(desktop.command("e"*64, mac_apps=True), [*args, "mac-apps"])
            for bad in ("", "--shutdown", "name;sh", "wrong/thing"):
                os.environ["OSWIZ_FAST_DISTRO"] = bad
                with self.assertRaises(ValueError):
                    desktop.command("e"*64)

    def test_mac_cache_and_channel_are_separate(self):
        self.assertTrue(fast_pack.selected("usr/local/bin/mac-viewer", 0o100755))
        self.assertFalse(fast_pack.selected("usr/local/bin/mac-viewer", 0o120777))
        main = [object() for _ in range(3)]
        vm = Mock()
        self.assertIsNone(desktop.Desktop(vm, main).mac)
        mac = object()
        screen = desktop.Desktop(vm, [*main, mac])
        self.assertIs(screen.mac, mac)
        self.assertEqual([screen.display, screen.panel, screen.surfaces], main)

    def test_mac_frame_receipts_do_not_grow_or_depend_on_windows_transcript(self):
        vm = Mock()
        vm.poll.return_value = None
        last = "KWL_MAC_WINDOW pid=7 id=9 seq=20001 op=4 x=0 y=0 width=0 height=0\n"
        vm.stderr = io.BytesIO(
            b"KWL_WINDOWS_IDLE\n" +
            b"KWL_MAC_WINDOW pid=7 id=9 seq=1 op=1 x=0 y=0 width=1 height=1\n"*20000 +
            last.encode() + b"OW_FAST_MAC_CLOSED\nKWL_LAUNCHER_READY\n")
        screen = desktop.Desktop(vm, list(range(4)))
        screen.read_log()
        self.assertEqual(screen.wait(lambda line: line == last, .1), last)
        with self.assertRaises(EOFError):
            screen.wait(lambda _: False, .1)
        self.assertEqual(screen.transcript(), "KWL_WINDOWS_IDLE\nOW_FAST_MAC_CLOSED\nKWL_LAUNCHER_READY\n")

    def test_mac_wait_timeout_and_close(self):
        vm = Mock()
        vm.poll.return_value = None
        screen = desktop.Desktop(vm, list(range(4)))
        with self.assertRaises(TimeoutError):
            screen.wait(lambda _: False, 0)
        screen.stop()
        with self.assertRaises(EOFError):
            screen.wait(lambda _: False, .1)
