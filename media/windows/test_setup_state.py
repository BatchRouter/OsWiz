"""Temporary synthetic files only. No VM, real firmware or installer."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import setup_state


class StateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # A Windows runner can expose a DOS alias in TEMP. Resolve the
        # synthetic directory before creating files subject to sharing locks.
        self.root = Path(tmp.name).resolve(strict=True)
        self.path = self.root / "private, VM"
        self.opts = dict(variables=b"fixture", iso_sha256="A" * 64, dvd_sha256="b" * 64,
                         code_sha256="c" * 64)
        self.enterContext(patch.object(setup_state, "DISK_BYTES", 4096))
        self.create = self.enterContext(patch.object(setup_state, "_disk",
                                                      side_effect=lambda p: setup_state._write(p, bytes(4096))))

    def open(self, resume=True, **changes):
        return setup_state.session(self.path, resume=resume, **{**self.opts, **changes})

    def test_resume_keeps_guest_writes_and_escapes_paths(self):
        with self.open(False) as state:
            self.assertEqual(state.variables.read_bytes(), self.opts["variables"])
            self.assertIn("private,, VM", state.drive("variables"))
            self.assertTrue(state.drive("disk").startswith("if=none,id=test,format=raw,file="))
            with self.assertRaises(ValueError):
                state.drive("answer")
            state.variables.write_bytes(b"changed")
            with state.disk.open("r+b") as f:
                f.write(b"vm")
        with self.open(iso_sha256="a" * 64) as state:
            self.assertEqual(state.variables.read_bytes(), b"changed")
            self.assertEqual(state.disk.read_bytes()[:2], b"vm")
            self.assertEqual({p.name for p in self.path.iterdir()}, {"test.raw", "vars.fd", "state.json", "lock"})
        self.create.assert_called_once()

    def test_read_only_preview_requires_an_enrolled_preview(self):
        for resume, tools in ((True, None), (False, "e" * 64)):
            with self.assertRaisesRegex(ValueError, "previously enrolled"), self.open(
                    resume, read_only_preview=True, preview_tools_sha256=tools):
                self.fail("read-only session created an installation")
        self.assertFalse(self.path.exists())

    @unittest.skipUnless(os.name == "nt", "Windows sharing locks")
    def test_read_only_preview_holds_both_files_until_exit(self):
        opts = dict(preview_tools_sha256="e" * 64)
        with self.open(False, **opts):
            pass
        with self.assertRaises(ValueError), self.open(read_only_preview=True, preview_tools_sha256="f" * 64):
            self.fail("accepted unregistered tools")
        with self.open(read_only_preview=True, **opts) as state:
            for path in (state.disk, state.variables):
                self.assertTrue(path.read_bytes())
                with self.assertRaises(OSError), path.open("r+b"):
                    self.fail("writable media while the VM could be running")
        for path in (state.disk, state.variables):
            with path.open("r+b"):
                pass

    def test_exclusion_and_release_on_exception(self):
        with self.assertRaisesRegex(RuntimeError, "guest stopped"):
            with self.open(False):
                with self.assertRaises(OSError), self.open():
                    self.fail("overlapping session")
                raise RuntimeError("guest stopped")
        with self.open() as state:
            disk = state.disk
        with setup_state._exclusive(disk), self.assertRaises(OSError), self.open():
            self.fail("active disk")
        with self.open():
            pass

    def test_no_overwrite_and_invalid_parameters(self):
        for changes in (dict(iso_sha256="no"), dict(dvd_sha256=None), dict(variables=b""),
                        dict(variables=42), dict(resume="yes")):
            with self.subTest(changes), self.assertRaises(ValueError), self.open(**{"resume": False, **changes}):
                self.fail("invalid inputs")
        self.assertFalse(self.path.exists())
        self.path.mkdir()
        (self.path / "vars.fd").write_bytes(b"keep")
        for resume in (True, False):
            with self.assertRaises((ValueError, OSError)), self.open(resume):
                self.fail("reused a directory")
        self.assertEqual((self.path / "vars.fd").read_bytes(), b"keep")

    def test_reject_different_media_or_damaged_state(self):
        with self.open(False) as state:
            pass
        for key in self.opts:
            value = b"another" if key == "variables" else "0" * 64
            with self.subTest(key), self.assertRaises(ValueError), self.open(**{key: value}):
                self.fail("unexpected pins")
        state.disk.write_bytes(b"x")
        with self.assertRaises(ValueError), self.open():
            self.fail("truncated disk")

    def test_refuse_linked_or_replaced_files(self):
        with self.open(False) as state:
            pass
        linked = self.root / "another"
        os.link(state.disk, linked)
        with self.assertRaises(ValueError), self.open():
            self.fail("hardlinked disk")
        linked.unlink()
        state.disk.rename(linked)
        setup_state._write(state.disk, bytes(4096))
        with self.assertRaises(ValueError), self.open():
            self.fail("substituted disk")

    def test_reject_symlink_parent(self):
        real = self.root / "real"
        real.mkdir()
        try:
            self.path.symlink_to(real, target_is_directory=True)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                self.skipTest("symlinks unavailable")
            raise
        self.path /= "vm"
        with self.assertRaises(ValueError), self.open(False):
            self.fail("followed symlink")
        self.assertFalse((real / "vm").exists())

    def test_refuse_extra_files_and_incomplete_creation(self):
        self.create.side_effect = OSError("no sparse support")
        with self.assertRaises(OSError), self.open(False):
            self.fail("created regular disk")
        with self.assertRaises(OSError), self.open():
            self.fail("incomplete")
        self.path = self.root / "fresh"
        self.create.side_effect = lambda p: setup_state._write(p, bytes(4096))
        with self.open(False):
            pass
        (self.path / "answer.img").touch()
        with self.assertRaises(ValueError), self.open():
            self.fail("unexpected setup image")

    def test_preview_base_is_separate_and_bound_to_tools(self):
        record = self.path / "state.json"
        with self.open(False, preview_tools_sha256="D"*64) as state:
            self.assertFalse(record.exists())
            with state.disk.open("r+b") as disk:
                disk.write(b"preview")
        self.assertTrue(record.is_file())
        for pin in (None, "0"*64, "invalid"):
            with self.subTest(pin), self.assertRaises(ValueError), self.open(preview_tools_sha256=pin):
                self.fail("unexpected preview access")
        with self.open(preview_tools_sha256="d"*64) as state:
            self.assertEqual(state.disk.read_bytes()[:7], b"preview")
        self.path = self.root / "ordinary"
        with self.open(False):
            pass
        with self.assertRaises(ValueError), self.open(preview_tools_sha256="d"*64):
            self.fail("ordinary VM opened as preview")

    def test_incomplete_or_substituted_preview_is_never_published(self):
        pin = "e"*64
        with self.assertRaises(ValueError), self.open(False, preview_tools_sha256="bad"):
            self.fail("bad tools digest accepted")
        self.assertFalse(self.path.exists())
        for fault in ("failure", "extra", "disk", "variables"):
            self.path = self.root / fault
            with self.subTest(fault), self.assertRaises(RuntimeError if fault == "failure" else ValueError):
                with self.open(False, preview_tools_sha256=pin) as state:
                    if fault == "failure":
                        raise RuntimeError("failed deployment")
                    if fault == "extra":
                        (self.path / "extra").touch()
                    else:
                        file = getattr(state, fault)
                        old = file.rename(self.root / (fault + ".old"))
                        setup_state._write(file, old.read_bytes())
            self.assertFalse((self.path / "state.json").exists())
            for resume_pin in (None, pin):
                with self.assertRaises(OSError), self.open(preview_tools_sha256=resume_pin):
                    self.fail("resumed unverified base")
