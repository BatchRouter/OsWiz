"""Exercise the VM library with a synthetic optical image, never a guest."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_disc
from test_disc import SECTOR, entry
import vm_library as lib


class LibraryTests(unittest.TestCase):
    def setUp(self):
        disc = test_disc.DiscTest()
        disc.setUp()
        self.addCleanup(disc.doCleanups)
        self.root = disc.root / "private library"
        self.path = disc.iso.with_name("OsWiz (VM) & Tools.iso")
        with lib.Disc(disc.iso) as cd:
            self.meta = cd.meta
        del self.meta["files"]["windows/answer.img"]
        self.meta["windows"].update(index=1, profile="tiny11")
        self.image = bytearray(disc.iso.read_bytes())
        self.publish()
        pins = dict(OSWIZ_BASE_SHA256="b"*64, OSWIZ_HELPER_SHA256="c"*64, OSWIZ_TOOLS_SHA256="d"*64)
        env = patch.dict(os.environ, pins)
        env.start()
        self.addCleanup(env.stop)

    def publish(self):
        data = json.dumps(self.meta).encode()
        key = (entry(b"BOOT", 18, flags=2) + entry(b"WINDOWS", 20, flags=2)
               + entry(b"MANIFEST.JSON;1", 21, len(data)))
        for n, value in [(17, key), (21, data)]:
            self.image[n*SECTOR:(n+1)*SECTOR] = value.ljust(SECTOR, b"\0")
        self.path.write_bytes(self.image)
        self.key = hashlib.sha256(self.image).hexdigest()

    def register(self):
        return lib.record_product(self.root, self.path, self.key)

    def test_build_and_first_launch_use_pinned_optical_media(self):
        self.assertEqual(lib.entries(self.root), [])
        with patch.object(lib.subprocess, "Popen") as process:
            item = self.register()
            self.assertEqual(item, self.register())
            self.assertEqual(lib.entries(self.root), [item])
            cmd = lib.command(self.root, self.key)
            self.assertIn("--deploy-new", cmd)
            self.assertNotIn("--resume", cmd)
            self.assertIn(str(self.path), cmd)
            self.assertIn(self.key, cmd)
            self.assertIn(self.meta["files"]["windows/setup.iso"]["sha256"], cmd)
            self.assertEqual(cmd[cmd.index("--helper-sha256")+1], "c"*64)
            self.assertFalse(item.state(self.root).exists())
            for kwargs in (dict(apps=True), dict(mac=True)):
                with self.assertRaises(ValueError):
                    lib.command(self.root, self.key, **kwargs)
            process.assert_not_called()

    def test_checked_packer_handoff_and_replacement(self):
        with patch.object(lib.Disc, "verify_image", side_effect=AssertionError("duplicate read")):
            item = lib.record_product(self.root, self.path, self.key, verified_manifest=self.meta)
            with self.assertRaisesRegex(ValueError, "differs"):
                lib.record_product(self.root, self.path, self.key, verified_manifest={})
        self.assertEqual(item.iso, self.key)
        self.path.unlink()
        with self.assertRaisesRegex(ValueError, "unavailable"):
            lib.command(self.root, self.key)

    def test_saved_disk_and_tools_do_not_require_installer(self):
        item = self.register()
        state = item.state(self.root)
        lib.setup_state._mkdir(state)
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            lib.command(self.root, self.key)
        lib.setup_state._write(state / "state.json", b"fixture")
        self.path.unlink()
        for apps in (False, True):
            cmd = lib.command(self.root, self.key, apps=apps)
            self.assertNotIn(str(self.path), cmd)
            self.assertNotIn("--deploy-new", cmd)
            self.assertEqual(cmd[cmd.index("--install-sha256")+1], self.key)
            self.assertEqual(cmd[cmd.index("--iso-sha256")+1], "b"*64)
            self.assertEqual("--disk-only" in cmd, not apps)
            self.assertEqual("--resume" in cmd, not apps)
            self.assertEqual("--tools" in cmd, apps)
            self.assertEqual("--inside-oswiz" in cmd, apps)

    def test_external_mac_windows_are_independent_of_restore_media(self):
        item = self.register()
        state = item.state(self.root)
        lib.setup_state._mkdir(state)
        lib.setup_state._write(state / "state.json", b"fixture")
        for kwargs, expected in ((dict(mac=True), "--mac-apps"), (dict(mac_console=True), "--mac-console")):
            cmd = lib.command(self.root, self.key, apps=True, **kwargs)
            self.assertNotIn("--temporary", cmd)
            self.assertEqual(lib.command(self.root, self.key, apps=True, temporary=True, **kwargs),
                             cmd + ["--temporary"])
            self.assertIn(expected, cmd)
            self.assertIn("--inside-oswiz", cmd)
            self.assertNotIn("--mac-feed", cmd)
        for options in (dict(mac=True), dict(temporary=True), dict(mac_console=True), dict(apps=True, mac=True, mac_console=True)):
            with self.assertRaises(ValueError):
                lib.command(self.root, self.key, **options)

    def test_mac_feeds_are_explicit_and_separate(self):
        item = self.register()
        path = self.root / (self.key+".json")
        payload = json.loads(path.read_bytes())
        payload["ipsw"] = "a"*64
        path.write_text(json.dumps(payload))
        self.assertNotIn("--mac-feed", lib.command(self.root, self.key))
        self.assertIn("--mac-feed", lib.command(self.root, self.key, mac=True))
        state = item.state(self.root)
        lib.setup_state._mkdir(state)
        lib.setup_state._write(state / "state.json", b"fixture")
        self.assertIn("--mac-apps", lib.command(self.root, self.key, apps=True, mac=True))

    def test_invalid_key_or_record_cannot_select_another_state(self):
        self.register()
        path = self.root / (self.key+".json")
        payload = json.loads(path.read_bytes())
        for key in ("../other", "", None, 1, "z"*64):
            with self.assertRaises(ValueError):
                lib.read(self.root, key)
        for change in (dict(iso="e"*64), dict(dvd="1"), dict(image="../new.iso"),
                       dict(extra_args="--override"), dict(state="other"), dict(image=None)):
            path.write_text(json.dumps({**payload, **change}))
            with self.assertRaises(ValueError):
                lib.command(self.root, self.key)
        path.write_text("x"*(lib.MAX_RECORD+1))
        with self.assertRaises(ValueError):
            lib.read(self.root, self.key)

    def test_bad_image_or_edition_never_registered(self):
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            lib.record_product(self.root, self.path, "0"*64)
        self.meta["windows"]["locale"] = "fr-FR"
        self.publish()
        with self.assertRaisesRegex(ValueError, "English Tiny11"):
            self.register()
        self.assertFalse(self.root.exists())
        with self.assertRaises(ValueError):
            lib.library(Path("relative"), create=True)

    def test_pins_are_trusted_kit_inputs(self):
        self.register()
        with patch.dict(os.environ, OSWIZ_HELPER_SHA256=""):
            with self.assertRaisesRegex(ValueError, "OSWIZ_HELPER_SHA256"):
                lib.command(self.root, self.key)
