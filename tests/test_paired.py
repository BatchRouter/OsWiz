import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import paired
import uefi


class PairedTests(unittest.TestCase):
    def test_strict_order_and_counts(self):
        for uefi in (True, False):
            events = paired.markers(uefi)
            ok = "\n".join(events)
            paired.validate(ok, 33, uefi)
            for status, trace in [(35, ok), (33, ok + "\nOSWIZ_FAIL"), (33, ok + "\n" + events[-1]),
                                  (33, "\n".join(reversed(events))), (33, ok.replace("OSWIZ_READY", "", 1)),
                                  (33, ok.replace("slot=1", "slot=7"))]:
                with self.assertRaises(RuntimeError):
                    paired.validate(trace, status, uefi)

    def test_double_guest_worker_results(self):
        trace = "\n".join(paired.markers(False))
        self.assertIn("KW_PAIR_RPC round=8 request=0x5aa50008 reply=0xcafe0040", trace)
        self.assertEqual(trace.count("OSWIZ_READY"), 2)
        with self.assertRaises(RuntimeError):
            paired.validate(trace.replace("0xcafe0040", "0xcafe0008"), 33, False)

    def test_manager_requires_file_reads_and_resume(self):
        dvd = "KW_OPTICAL_OK catalog=22 lba=536 bytes=1037120 crc32=8c0dba77"
        expected = paired.markers(True, dvd)
        stop = "KW_EFI_STOP reader_reads=8 dvd_reads=287"
        events = paired.optical_probe.reader_events("manager", dvd, expected, [stop])
        full = "\n".join(events)
        paired.validate(full, 33, True, dvd, "manager")
        for marker in ["KW_EFI_TIMER vector=32", "KW_EFI_INPUT com1=space",
                       "KW_EFI_COM1 Loading files...", "KW_EFI_WIM lba=10688 bytes=16777216 stop=prefix",
                       "KW_OVMF_OK linux_resumed=1"]:
            with self.assertRaises(RuntimeError):
                paired.validate(full.replace(marker, ""), 33, True, dvd, "manager")
        for mode in ("start", "load", None):
            with self.assertRaises(RuntimeError):
                paired.validate(full, 33, True, dvd, mode)
        with self.assertRaises(RuntimeError):
            paired.validate(full.replace("16777216", "1048576"), 33, True, dvd, "manager")

    def test_full_wim_needs_file_length_and_checksum(self):
        dvd = "KW_OPTICAL_OK catalog=22 lba=536 bytes=1037120 crc32=8c0dba77"
        stop = "KW_EFI_STOP reader_reads=8 dvd_reads=760"
        events = paired.optical_probe.reader_events("wim", dvd, paired.markers(True, dvd), [stop])
        full = "\n".join(events)
        paired.validate(full, 33, True, dvd, "wim")
        for a,b in [("538987776", "538968064"), ("8fec27c3", "dce9a2af"),
                    ("stop=file", "stop=prefix"), ("Loading files...", "error")]:
            with self.assertRaises(RuntimeError):
                paired.validate(full.replace(a,b), 33, True, dvd, "wim")
        with self.assertRaises(RuntimeError):
            paired.validate(full, 33, True, dvd, "manager")

    def test_graphical_handoff_requires_verified_platform_and_notification(self):
        dvd = "KW_OPTICAL_OK catalog=22 lba=536 bytes=1037120 crc32=8c0dba77"
        stop = "KW_EFI_STOP reader_reads=8 dvd_reads=775"
        fb = "EFI_GOP_FB base=0x000000003e530000 bytes=3145728 width=1024 height=768 stride=4096"
        trace = paired.optical_probe.reader_events("board", dvd, paired.markers(True, dvd), [stop, fb])
        full = "\n".join(trace)
        paired.validate(full, 33, True, dvd, "board")
        for marker in ["EFI_ACPI_OK", fb, "KW_EFI_VIDEO", "8aa9a707", "KW_EFI_TIMER", "KW_EFI_INPUT",
                       "KW_EFI_TRANSFER bytes=134217728", "8fec27c3", "EFI_EXIT_BOOT_SERVICES",
                       "KW_EFI_EXIT", "KW_OVMF_OK"]:
            with self.subTest(marker=marker), self.assertRaises(RuntimeError):
                paired.validate(full.replace(marker, "missing"), 33, True, dvd, "board")
        for addr in ["3e530001", "00000000", "3fd01000", "40000000", "ffffffff"]:
            with self.assertRaises(RuntimeError):
                paired.validate(full.replace("3e530000", addr), 33, True, dvd, "board")
        for wrong in [full + "\n" + fb, full + "\nEFI_EXIT_BOOT_SERVICES",
                      full.replace("EFI_EXIT_BOOT_SERVICES", "EFI_RETURN status=0x8000000000000012")]:
            with self.assertRaises(RuntimeError):
                paired.validate(wrong, 33, True, dvd, "board")
        with self.assertRaises(RuntimeError):
            paired.validate(full, 33, True, dvd, "wim")
        with self.assertRaises(RuntimeError):
            paired.validate(full, 35, True, dvd, "board")

    def test_nt_requires_kernel_controller_and_resume(self):
        dvd = "KW_OPTICAL_OK catalog=22 lba=536 bytes=1037120 crc32=8c0dba77"
        stop = "KW_EFI_STOP reader_reads=11 dvd_reads=820"
        fb = "EFI_GOP_FB base=0x000000003e530000 bytes=3145728 width=1024 height=768 stride=4096"
        trace = paired.optical_probe.reader_events("nt", dvd, paired.markers(True, dvd), [stop, fb])
        full = "\n".join(trace)
        paired.validate(full, 33, True, dvd, "nt")
        for marker in ("KW_NT_DMA", "KW_EFI_NT", "EFI_EXIT_BOOT_SERVICES", "KW_NT_EXIT",
                       "KW_NT_PCI", "ntoskrnl.exe", "cpl=0", "KW_NT_IOAPIC", "pin0=masked",
                       "KW_NT_CLOCK", "pm=24bit", "lapic=decreasing", "timer-disabled",
                       "KW_EFI_STOP", "KW_EFI_TSC", "KW_OVMF_OK"):
            with self.subTest(marker=marker), self.assertRaises(RuntimeError):
                paired.validate(full.replace(marker, "missing"), 33, True, dvd, "nt")
        for mode in ("hpet", "board", "wim", "manager", None):
            with self.assertRaises(RuntimeError):
                paired.validate(full, 33, True, dvd, mode)
        for bad in [full + "\nKW_NT_EXEC", full.replace("ntoskrnl.exe", "winload.efi"),
                    full.replace("KW_NT_EXIT callback=1", "KW_EFI_EXIT stop=exit-notify")]:
            with self.assertRaises(RuntimeError):
                paired.validate(bad, 33, True, dvd, "nt")
        with self.assertRaises(RuntimeError):
            paired.validate(full, 35, True, dvd, "nt")

    def test_hpet_requires_routed_edge_rearm_eoi_and_linux_resume(self):
        dvd = "KW_OPTICAL_OK catalog=22 lba=536 bytes=1037120 crc32=8c0dba77"
        stop = "KW_EFI_STOP reader_reads=11 dvd_reads=820"
        fb = "EFI_GOP_FB base=0x000000003e530000 bytes=3145728 width=1024 height=768 stride=4096"
        trace = paired.optical_probe.reader_events("hpet", dvd, paired.markers(True, dvd), [stop, fb])
        full = "\n".join(trace)
        paired.validate(full, 33, True, dvd, "hpet")
        for marker in ("KW_EFI_HPET", "APIC,HPET", "KW_NT_EXEC", "KW_NT_IOAPIC", "continue=hpet",
                       "gsi=2", "vector=0xd1", "pending=1", "KW_NT_EOI", "image=ntoskrnl.exe rearmed=1",
                       "stop=first-ack", "KW_EFI_STOP", "KW_EFI_TSC", "OSWIZ_DONE", "linux_resumed=1"):
            self.assertIn(marker, full)
            with self.subTest(marker=marker), self.assertRaises(RuntimeError):
                paired.validate(full.replace(marker, "wrong"), 33, True, dvd, "hpet")
        for i, line in enumerate(trace):
            if line.startswith("KW_NT_"):
                for replacement in ([], [line, line], [trace[i+1], line]):
                    with self.subTest(line=line), self.assertRaises(RuntimeError):
                        paired.validate("\n".join(trace[:i] + replacement + trace[i+1:]), 33, True, dvd, "hpet")
        for mode in ("nt", "board", "wim", None):
            with self.assertRaises(RuntimeError):
                paired.validate(full, 33, True, dvd, mode)
        with self.assertRaises(RuntimeError):
            paired.validate(full, 35, True, dvd, "hpet")

    def test_backend(self):
        paired.require_backend("QEMU emulator version 11.2.0 (build)")
        for version in ("QEMU emulator version 8.2.2", "11.2.0", "QEMU emulator version 11.2.01"):
            with self.assertRaises(ValueError):
                paired.require_backend(version)

    def test_local_module_bounds_and_firmware_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            kernel, initrd, flash = root / "linux", root / "initrd", root / "TEST.fd"
            k = bytearray(4096)
            k[514:518] = b"HdrS"
            kernel.write_bytes(k)
            initrd.write_bytes(b"070701" + bytes(200))
            pair = paired.pack(kernel, initrd)
            self.assertEqual(pair[:8], b"OSWIZL2\x05")
            with patch.object(uefi, "FIRMWARE", [(flash.name, 4, hashlib.sha256(b"test").hexdigest())]):
                for invalid in [b"", b"bad!", b"extra"]:
                    flash.write_bytes(invalid)
                    with self.assertRaises(ValueError):
                        paired.pack(kernel, initrd, root)
                flash.write_bytes(b"test")
                module = paired.pack(kernel, initrd, root)
                self.assertEqual(module[:8], b"OSWIZL2\x06")
                self.assertEqual(module[8:], pair[8:] + b"test")

    def test_optical_read_is_opt_in_and_checked(self):
        marker = "KW_OPTICAL_OK catalog=1 lba=2 bytes=3 crc32=abcdef12"
        valid = "\n".join(paired.markers(True, marker))
        paired.validate(valid, 33, True, marker)
        with self.assertRaises(RuntimeError):
            paired.validate(valid, 33, True)
        for bad in ("", "KW_OPTICAL_REJECT", marker * 2, marker + "\n" + marker, marker + "0"):
            with self.assertRaises(RuntimeError):
                paired.validate(valid.replace(marker, bad), 33, True, marker)
