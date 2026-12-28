"""Synthetic cache and private launcher tests. No WSL, installed VM or viewer."""
import gzip
import hashlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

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
            extract.assert_called_once_with(b"contents")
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
            for bad in ("", "--shutdown", "name;sh", "wrong/thing"):
                os.environ["OSWIZ_FAST_DISTRO"] = bad
                with self.assertRaises(ValueError):
                    desktop.command("e"*64)
