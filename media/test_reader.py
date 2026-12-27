"""An ordinary firmware test, an image load and a prompt are distinct claims."""
import unittest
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
    def test_require_matching_profile(self):
        for mode, tag in [(None, b"ordinary"), ("load", b"KW_EFI_READER"), ("start", b"KW_EFI_HANDOFF"),
                          ("manager", b"KW_EFI_MANAGER"), ("wim", b"KW_EFI_FULL")]:
            uefi.check_reader(tag, mode)
            for wrong in {None, "load", "start", "manager", "wim"} - {mode}:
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
