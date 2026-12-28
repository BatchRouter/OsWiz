"""Exercise the local DMG staging contract without extracting or running software."""
import hashlib
import io
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from macos import sierra


def spec(data):
    return len(data), hashlib.sha256(data).hexdigest()


class SierraTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / "user provided.dmg"
        self.tools = self.root / "kit"
        self.tools.mkdir()
        pieces = [bytes([n])*13 for n in range(46)]
        table = struct.pack("<4sI4B3Q", b"CNKL", 36, 1, 1, 1, 0, len(pieces), 36, 1692)
        table += b"".join(struct.pack("<I32s", len(p), hashlib.sha256(p).digest()) for p in pieces)
        self.data = {name: name.encode() for name in sierra.FILES}
        self.data["BaseSystem.dmg"] = b"".join(pieces)
        self.data["BaseSystem.chunklist"] = table + bytes(256)
        self.source.write_bytes(self.data["InstallOS.dmg"])
        tools = {}
        for file in (*sierra.TOOLS, "recovery.efi"):
            data = b"inert fixture " + file.encode()
            (self.tools / file).write_bytes(data)
            tools[file] = spec(data)
        pin = tools.pop("recovery.efi")[1]
        self.enterContext(patch.dict(os.environ, OSWIZ_SIERRA_TOOLS=str(self.tools), OSWIZ_RECOVERY_SHA256=pin))
        self.enterContext(patch.object(sierra, "TOOLS", tools))
        self.enterContext(patch.object(sierra, "FILES", {k: spec(v) for k, v in self.data.items()}))
        self.enterContext(patch.object(sierra.shutil, "disk_usage", return_value=SimpleNamespace(free=20 << 30)))
        self.command = self.enterContext(patch.object(sierra.subprocess, "run", side_effect=self.extract))
        self.build = self.enterContext(patch.object(sierra.recovery_iso, "build", side_effect=self.optical))

    def extract(self, args, *, cwd, stdin, **kwargs):
        self.assertEqual(args[0], str(cwd / "7z.exe"))
        self.assertEqual(stdin, subprocess.DEVNULL)
        self.assertFalse(kwargs.get("shell"))
        names = args[args.index("--")+1:]
        self.assertEqual((cwd / names[0]).read_bytes(), self.data[names[0]])
        for item in names[1:]:
            name = item.split("\\")[-1]
            (cwd / name).write_bytes(self.data[name])
        return SimpleNamespace(returncode=0)

    def optical(self, base, loader, pin, driver, output):
        self.assertEqual(base.read_bytes(), self.data["4.hfs"])
        self.assertEqual(pin, spec(loader.read_bytes())[1])
        self.assertEqual(driver.read_bytes(), (self.tools / driver.name).read_bytes())
        output.write_bytes(b"fixture")
        return spec(output.read_bytes())[1]

    def prepare(self):
        return sierra.prepare(self.source, sierra.INSTALLER, self.root)

    def test_only_inner_iso_survives_until_caller_finishes(self):
        with self.prepare() as (result, pin):
            self.assertEqual(result.read_bytes(), b"fixture")
            self.assertEqual(pin, spec(b"fixture")[1])
            for name in ("InstallOS.dmg", "InstallOS.pkg", "InstallESD.dmg", "4.hfs"):
                self.assertFalse((result.parent / name).exists())
        self.assertFalse(result.exists())
        self.assertEqual(self.source.read_bytes(), self.data["InstallOS.dmg"])
        self.assertEqual(self.command.call_count, 4)

    def test_reject_changed_dmg_and_tool_before_execution(self):
        for path in (self.source, self.tools / "7z.dll", self.tools / "recovery.efi"):
            old = path.read_bytes()
            path.write_bytes(bytes(len(old)))
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "SHA-256"), self.prepare():
                self.fail()
            path.write_bytes(old)
        self.command.assert_not_called()
        self.assertFalse(list(self.root.glob(".oswiz-sierra-*")))

    def test_reject_invalid_profile_configuration_and_insufficient_space(self):
        with self.assertRaisesRegex(ValueError, "tested"), sierra.prepare(self.source, "", self.root):
            self.fail()
        with patch.dict(os.environ, OSWIZ_SIERRA_TOOLS=""), self.assertRaisesRegex(ValueError, "tools"), self.prepare():
            self.fail()
        with patch.object(sierra.shutil, "disk_usage", return_value=SimpleNamespace(free=1)), \
                self.assertRaisesRegex(ValueError, "GiB"), self.prepare():
            self.fail()
        self.command.assert_not_called()

    def test_extraction_error_and_corrupt_intermediate_cleanup(self):
        self.command.side_effect = None
        self.command.return_value = SimpleNamespace(returncode=1)
        with self.assertRaisesRegex(ValueError, "7-Zip"), self.prepare():
            self.fail()
        self.command.side_effect = self.extract
        self.data["InstallOS.pkg"] = bytes(len(self.data["InstallOS.pkg"]))
        with self.assertRaisesRegex(ValueError, "SHA-256"), self.prepare():
            self.fail()
        self.build.assert_not_called()
        self.assertFalse(list(self.root.glob(".oswiz-sierra-*")))

    def test_chunk_order_lengths_truncation_and_trailing_data(self):
        table = self.data["BaseSystem.chunklist"]
        image = self.data["BaseSystem.dmg"]
        for invalid, data in [(table[1:], image), (table, image[:-1]), (table, image+b"x"),
                              (table, image[::-1]), (table[:36] + bytes(4) + table[40:], image)]:
            with self.assertRaises(ValueError):
                sierra.check_chunks(invalid, io.BytesIO(data))
