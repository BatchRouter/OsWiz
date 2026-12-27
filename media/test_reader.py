"""An ordinary firmware test, an image load and a prompt are distinct claims."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import boot
import optical_probe
import uefi

OPTICAL = "KW_OPTICAL_OK catalog=22 lba=536 bytes=1037120 crc32=8c0dba77"


def transcript(mode):
    pos = boot.MARKERS.index("KWL_MAPPED ShellWiz Desktop")
    lines = boot.MARKERS[:pos] + boot.HANDOFF[:5] + [
        OPTICAL,
        ("KW_EFI_HANDOFF" if mode == "start" else "KW_EFI_READER") + " dvd=5112850432",
        *boot.HANDOFF[5:8], "KW_OVMF_TPM absent=1",
        "KW_OVMF_ECAM base=0xe0000000 access=private",
        "KW_EFI_SERVICES crc=system,boot,runtime tables=7",
        "EFI_READER_START",
        "EFI_TIME status=0x00000000 year=2026",
        "EFI_READER_HANDLES block=5 fs=3",
        "EFI_READER_OK bytes=1037120 crc32=0x8c0dba77",
        "EFI_IMAGE_LOADED bytes=1298432 type=application",
    ]
    if mode == "start":
        lines += ["EFI_CALL_START", "KW_EFI_COM1 Press any key to boot from CD or DVD",
                  "EFI_RETURN status=0x8000000000000012"]
    else:
        lines += ["EFI_IMAGE_UNLOADED"]
    return lines + ["KW_EFI_STOP reader_reads=8 dvd_reads=142", boot.HANDOFF[-1]] + boot.MARKERS[pos:]


class ReaderTests(unittest.TestCase):
    def test_dvd_staging_requires_actual_verified_output(self):
        args = SimpleNamespace(reader="board", loader_sha256=optical_probe.LOADER, optical_iso="unused")
        size = 5_112_850_432
        with tempfile.TemporaryDirectory() as name, patch("disc.Disc") as disc, \
                patch("windows.optical.inventory") as inventory, patch("optical_probe.shutil.disk_usage") as space:
            temp = Path(name)
            image = disc.return_value.__enter__.return_value
            image.section.return_value = (SimpleNamespace(length=size, start=2048), optical_probe.DVD)
            image.path = temp / "original.iso"
            inventory.return_value = dict(fat_bytes=4096, sha256=optical_probe.LOADER, catalog_lba=22,
                                          efi_lba=536, bytes=1037120, crc32="8c0dba77")
            space.return_value.free = size - 1
            with self.assertRaisesRegex(ValueError, "Insufficient"):
                optical_probe.prepare(args, True, temp)
            image.verify.assert_not_called()
            space.return_value.free = size * 2
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                optical_probe.prepare(args, True, temp)
            with self.assertRaises(FileExistsError):
                optical_probe.prepare(args, True, temp)
            (temp / "setup.iso").unlink()
            # Simulate the size check without allocating a multi-gigabyte file.
            image.verify.side_effect = lambda key, output: output.write(b"validated")
            with patch.object(Path, "stat", return_value=SimpleNamespace(st_size=size)):
                options, marker = optical_probe.prepare(args, True, temp)
            device = json.loads(options[1])
            self.assertEqual(marker, OPTICAL)
            self.assertEqual(device["offset"], 0)
            self.assertEqual(device["size"], size)
            self.assertTrue(device["read-only"] and device["file"]["read-only"])
            self.assertEqual(Path(device["file"]["filename"]).read_bytes(), b"validated")
            self.assertEqual(image.verify.call_args.args[0], "windows/setup.iso")

    def test_require_matching_profile(self):
        for mode, tag in [(None, b"ordinary"), ("load", b"KW_EFI_READER"), ("start", b"KW_EFI_HANDOFF"),
                          ("manager", b"KW_EFI_MANAGER"), ("wim", b"KW_EFI_FULL"), ("board", b"KW_EFI_BOARD"),
                          ("nt", b"KW_EFI_NT"), ("hpet", b"KW_EFI_HPET")]:
            uefi.check_reader(tag, mode)
            for wrong in {None, "load", "start", "manager", "wim", "board", "nt", "hpet"} - {mode}:
                with self.assertRaises(ValueError):
                    uefi.check_reader(tag, wrong)
            with self.assertRaises(ValueError):
                uefi.check_reader(b"KW_EFI_HANDOFF KW_EFI_READER", mode)

    def test_fail_before_io_with_missing_pins(self):
        for disc, loader, probe in [(None, None, True), (None, optical_probe.LOADER, True),
                                    ("unknown", "a" * 64, True), ("unknown", optical_probe.LOADER, False)]:
            with self.assertRaises(ValueError):
                optical_probe.prepare(SimpleNamespace(reader="start", optical_iso=disc, loader_sha256=loader), probe)

    def test_no_false_success(self):
        for mode in ("load", "start"):
            lines = transcript(mode)
            boot.verify(lines, True, OPTICAL, mode)
            for other in {None, "load", "start"} - {mode}:
                with self.assertRaises(RuntimeError):
                    boot.verify(lines, True, OPTICAL, other)
            for i, line in enumerate(lines):
                if line.startswith(("KW_EFI_", "KW_OPTICAL_", "KW_OVMF_", "KW_DESKTOP_UEFI", "EFI_")):
                    for alt in ([], [line, line], [line + " bad"]):
                        with self.assertRaises(RuntimeError):
                            boot.verify(lines[:i] + alt + lines[i+1:], True, OPTICAL, mode)
            for changed in ("dvd_reads=0", "dvd_reads=-1", "dvd_reads=0.1"):
                with self.assertRaises(RuntimeError):
                    boot.verify([x.replace("dvd_reads=142", changed) for x in lines], True, OPTICAL, mode)

    def test_error_return_is_not_a_prompt(self):
        with self.assertRaises(RuntimeError):
            boot.verify([line.replace("00000012", "00000007") for line in transcript("start")],
                        True, OPTICAL, "start")
