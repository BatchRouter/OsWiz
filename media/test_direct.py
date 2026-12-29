"""Exercise the handoff initramfs overlay with synthetic bytes only."""
import gzip
import hashlib
import io
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import direct


class HandoffTest(unittest.TestCase):
    def setUp(self):
        self.binary = bytearray(176)
        self.binary[:7] = b"\x7fELF\x02\x01\x01"
        struct.pack_into("<HH", self.binary, 16, 2, 62)
        struct.pack_into("<Q", self.binary, 32, 64)
        struct.pack_into("<HH", self.binary, 54, 56, 2)
        struct.pack_into("<I", self.binary, 64, 1)
        self.session = b"#!/bin/sh\necho OW_DIRECT_READY\n"
        self.archive = gzip.compress(bytes(range(140)))
        self.image = b"K" * 4097
        self.source = (b"OSWIZL2\x04" + struct.pack("<II", len(self.image), len(self.archive))
                       + self.image + self.archive)

    def test_alignment_and_existing_payload_preserved(self):
        out = direct.payload(self.source, self.binary, self.session)
        self.assertEqual(out[:8], b"OSWIZL2\x08")
        n, size = struct.unpack_from("<II", out, 8)
        self.assertEqual(n, len(self.image))
        self.assertEqual(out[16:len(self.source)], self.source[16:])
        initrd = out[16+n:]
        self.assertEqual(len(initrd), size)
        pos = (len(self.archive) + 3) & ~3
        for name, body in [(b"session", self.session), (b"usr/local/bin/wiz-ports", self.binary),
                           (b"TRAILER!!!", b"")]:
            self.assertEqual(initrd[pos:pos+6], b"070701")
            pos += 110
            self.assertEqual(initrd[pos:pos+len(name)+1], name+b"\0")
            pos = (pos + len(name) + 4) & ~3
            self.assertEqual(initrd[pos:pos+len(body)], body)
            pos = (pos + len(body) + 3) & ~3
        self.assertEqual(pos, size)

    def test_kvm_requires_the_matching_kernel_and_only_pinned_modules(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with self.assertRaisesRegex(ValueError, "requires --linux-guests"):
                direct.payload(self.source, self.binary, self.session, linux_kvm=folder)
            def overlay():
                out = io.BytesIO()
                direct.kvm_overlay(direct.Archive(out), folder, self.image)
                return out.getvalue()
            with self.assertRaisesRegex(ValueError, "kernel"):
                overlay()
            pins = {k: hashlib.sha256(k.encode()).hexdigest() for k in direct.KVM_MODULES}
            with patch.object(direct, "KVM_KERNEL", hashlib.sha256(self.image).hexdigest()), \
                    patch.object(direct, "KVM_MODULES", pins):
                for name in pins:
                    with self.assertRaisesRegex(ValueError, "five KVM module"):
                        overlay()
                    (folder / name).write_bytes(name.encode())
                for name in pins:
                    self.assertIn(b"opt/guestwiz/kvm/" + name.encode() + b"\0", overlay())
                extra = folder / "extra.ko"
                extra.write_bytes(b"unexpected")
                with self.assertRaisesRegex(ValueError, "five KVM module"):
                    overlay()
                extra.unlink()
                (folder / "ccp.ko").write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "module digest"):
                    overlay()

    def test_ata_modules_are_optional_and_pinned(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with self.assertRaisesRegex(ValueError, "requires --linux-guests"):
                direct.payload(self.source, self.binary, self.session, linux_ata=folder)
            pins = {k: hashlib.sha256(k.encode()).hexdigest() for k in direct.ATA_MODULES}
            def overlay():
                out = io.BytesIO()
                direct.module_overlay(direct.Archive(out), folder, self.image, "ata", pins, "two AHCI")
                return out.getvalue()
            with self.assertRaisesRegex(ValueError, "kernel"):
                overlay()
            with patch.object(direct, "KVM_KERNEL", hashlib.sha256(self.image).hexdigest()):
                for name in pins:
                    with self.assertRaisesRegex(ValueError, "two AHCI"):
                        overlay()
                    (folder / name).write_bytes(name.encode())
                for name in pins:
                    self.assertIn(b"opt/guestwiz/ata/" + name.encode() + b"\0", overlay())
                (folder / "ahci.ko").write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "module digest"):
                    overlay()

    def test_local_console_uses_only_the_pinned_display_files(self):
        from desktop import vga
        original = direct.payload(self.source, self.binary, self.session)
        self.assertNotIn(b"wiz-vga", original)
        self.assertIn("usr/lib/xorg/Xorg", vga.FILES)
        self.assertIn("usr/lib/xorg/bochs.ko", vga.FILES)
        self.assertIn("usr/lib/xorg/psmouse.ko", vga.FILES)
        self.assertEqual(len(vga.FILES), len({Path(p).name for p in vga.FILES}))
        pins = {k: hashlib.sha256(k.encode()).hexdigest() for k in vga.FILES}
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            def overlay():
                output = direct.payload(self.source, self.binary, self.session, linux_display=folder)
                return gzip.decompress(output[len(self.source)+(-len(self.archive) % 4):])
            with self.assertRaisesRegex(ValueError, "kernel"):
                overlay()
            with patch.object(direct, "KVM_KERNEL", hashlib.sha256(self.image).hexdigest()), \
                    patch.object(vga, "FILES", pins):
                for name in pins:
                    with self.assertRaisesRegex(ValueError, "display file set"):
                        overlay()
                    (folder / Path(name).name).write_bytes(name.encode())
                data = overlay()
                for name in pins:
                    self.assertIn(name.encode() + b"\0", data)
                self.assertIn(b"usr/local/bin/wiz-vga\0", data)
                self.assertNotIn(b"guestwiz/qemu", data)
                extra = folder / "unexpected.conf"
                extra.write_bytes(b"fixture")
                with self.assertRaisesRegex(ValueError, "display file set"):
                    overlay()
                extra.unlink()
                (folder / "Xorg").write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "display digest"):
                    overlay()
                (folder / "Xorg").unlink()
                (folder / "Xorg").mkdir()
                with self.assertRaisesRegex(ValueError, "regular display file"):
                    overlay()

    def test_guest_overlay_is_bounded_and_excludes_unexpected_files(self):
        with tempfile.TemporaryDirectory() as tmp, patch("uefi.firmware", return_value=b"fixture"):
            folder = Path(tmp)
            (folder / "guestwiz").write_bytes(self.binary+b"OW_LINUX_MANAGER_READY")
            runtime = folder / "runtime"
            for name in ("loader", "qemu", "lib/libc.so.6", "lib/accel-tcg-x86_64.so",
                         "share/kvmvapic.bin", "share/linuxboot_dma.bin", "share/vgabios-stdvga.bin"):
                path = runtime / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_bytes(self.binary)
            def overlay():
                output = direct.payload(self.source, self.binary, self.session, linux_guests=folder)
                return gzip.decompress(output[len(self.source)+(-len(self.archive) % 4):])
            self.assertIn(b"opt/guestwiz/qemu\0", overlay())
            with self.assertRaisesRegex(ValueError, "setup BIOS requires"):
                direct.payload(self.source, self.binary, self.session, linux_setup_bios=folder)
            with self.assertRaisesRegex(ValueError, "SeaBIOS setup support"):
                direct.linux_overlay(direct.Archive(io.BytesIO()), folder, bios=folder)
            with self.assertRaisesRegex(ValueError, "boot DVD support"):
                direct.payload(self.source, self.binary, self.session, linux_guests=folder, linux_ata=folder)
            (folder / "guestwiz").write_bytes(self.binary+b"OW_LINUX_MANAGER_READY OW_LINUX_DVD_READY")
            with self.assertRaisesRegex(ValueError, "Sierra DVD support"):
                direct.payload(self.source, self.binary, self.session, linux_guests=folder, linux_ata=folder)
            (folder / "guestwiz").write_bytes(
                self.binary+b"OW_LINUX_MANAGER_READY OW_LINUX_DVD_READY OW_LINUX_SIERRA_DVD")
            with self.assertRaisesRegex(ValueError, "RAM deployment support"):
                direct.payload(self.source, self.binary, self.session, linux_guests=folder, linux_ata=folder)
            manager = (folder / "guestwiz").read_bytes() + b" OW_LINUX_FRESH_READY"
            for ahci, marker in ((True, False), (False, True), (True, True)):
                binary = manager + (b" OW_LINUX_GENERIC_EFI" if marker else b"")
                (folder / "guestwiz").write_bytes(binary)
                capabilities = {}
                with patch.object(direct, "module_overlay"):
                    direct.payload(self.source, self.binary, self.session, linux_guests=folder,
                                   linux_ata=folder if ahci else None, capabilities=capabilities)
                self.assertEqual(capabilities, {"intel_media": "efi-dvd-v1"} if ahci and marker else {})
            for ahci, windows, intel, manager_input in (
                    (True, True, True, True), (False, True, True, True), (True, False, True, True),
                    (True, True, False, True), (True, True, True, False)):
                app = b"KWL_PAIRED_CONTROLS_READY" if windows else b""
                if intel:
                    app += b" KWL_INTEL_CONTROLS_READY"
                (folder / "guestwiz").write_bytes(manager + (b" OW_LINUX_INTEL_CONTROLS open" if manager_input else b""))
                with patch.object(direct, "application_files", return_value=[("usr/local/bin/setupwiz", app, 0o755)]), \
                        patch.object(direct, "module_overlay"):
                    output = direct.payload(self.source, self.binary, self.session, linux_guests=folder,
                                            linux_ata=folder if ahci else None, app_overlay=folder)
                data = gzip.decompress(output[len(self.source)+(-len(self.archive) % 4):])
                self.assertEqual(b"etc/kw-preview-controls\0" in data, ahci and windows)
                self.assertEqual(b"etc/kw-intel-controls\0" in data, ahci and windows and intel and manager_input)
            extra = runtime / "lib" / "unknown.txt"
            extra.write_bytes(b"fixture")
            with self.assertRaisesRegex(ValueError, "Unexpected"):
                overlay()
            extra.unlink()
            (runtime / "lib/accel-tcg-x86_64.so").unlink()
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                overlay()

    def test_only_the_bounded_pinned_bios_can_be_added(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bios-256k.bin"
            out = io.BytesIO()
            archive = direct.Archive(out)
            path.write_bytes(b"small")
            for wrong in (path, Path(tmp)):
                with self.assertRaisesRegex(ValueError, "regular 256"):
                    direct.setup_bios(archive, wrong)
            fixture = b"Q" * (256 << 10)
            path.write_bytes(fixture)
            with self.assertRaisesRegex(ValueError, "digest"):
                direct.setup_bios(archive, path)
            self.assertEqual(out.getvalue(), b"")
            with patch.object(direct, "SETUP_BIOS_SHA256", hashlib.sha256(fixture).hexdigest()):
                direct.setup_bios(archive, path)
            data = out.getvalue()
            self.assertEqual(int(data[14:22], 16), 0o100444)
            self.assertIn(b"opt/guestwiz/share/bios-256k.bin\0", data)
            self.assertTrue(data.endswith(fixture))

    def test_optional_panel_requires_the_complete_fixed_file_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for path in ("setupwiz", "wiz-surfaces", "libwiz_header.so"):
                with self.assertRaises(FileNotFoundError):
                    direct.payload(self.source, self.binary, self.session, app_overlay=folder)
                (folder / path).write_bytes(self.binary)
            (folder / "ignored").write_bytes(b"not in the image")
            output = direct.payload(self.source, self.binary, self.session, app_overlay=folder)
            pos = len(self.source) + (-len(self.archive) % 4)
            overlay = gzip.decompress(output[pos:])
            for path in (b"bin/setupwiz", b"bin/wiz-surfaces", b"lib/libwiz_header.so"):
                self.assertIn(b"usr/local/" + path + b"\0", overlay)
            self.assertNotIn(b"not in the image", overlay)
            (folder / "setupwiz").write_bytes(b"MZ" + bytes(100))
            with self.assertRaisesRegex(ValueError, "ELF"):
                direct.payload(self.source, self.binary, self.session, app_overlay=folder)

    def test_wrong_profile_truncation_or_interpreter_rejected(self):
        for value in (self.source[:7]+b"\x08"+self.source[8:], self.source[:-1],
                      self.source+b"x", self.source[:8], b""):
            with self.assertRaises(ValueError):
                direct.payload(value, self.binary, self.session)
        for offset, value in [(0, 0), (18, 3), (32, 192), (54, 16), (56, 0), (64, 2), (120, 3)]:
            malformed = self.binary.copy()
            malformed[offset] = value
            with self.assertRaises(ValueError):
                direct.payload(self.source, malformed, self.session)
        with self.assertRaises(ValueError):
            direct.payload(self.source, self.binary, b"#!/bin/sh\n")
