"""Build a diskless KernelWiz-to-Linux handoff CD from a pinned ShellWiz base."""
import argparse
import gzip
import hashlib
import io
import json
import re
from pathlib import Path
import stat
import struct
import sys

from disc import Disc, SECTOR

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from image import Archive

KERNEL = "boot/kernel.bin"
GUEST = "boot/guest.bin"
CONFIG = "boot/grub/grub.cfg"
MODE = "kernelwiz-handoff-v1"
# The local QEMU distribution's SeaBIOS ROM. Only the disposable WinPE
# stage uses this firmware. Installed Windows and other guests use OVMF.
SETUP_BIOS_SHA256 = "ae6f6aa973aaccc143f57aa960fb035fd9de4daee4ad0cd713322f8c259e7650"

# Ubuntu linux-modules-6.8.0-163-generic, 6.8.0-163.163 amd64. These are
# the decompressed, signed modules for the exact Linux image below.
KVM_KERNEL = "fd1bce36d1f445baf7e5c93bf05c0eb33ae48889dddc099401f7c7f3a90ceb65"
KVM_MODULES = {
    "irqbypass.ko": "279d3e3b0ce5b3375669e200696e1e10bfc36cbdb4ba7f12fe6d6c72c36c3bd1",
    "kvm.ko": "9c76003c5dbdd8a741e448c75907d41c633734d56c3f595c4eabb6e30926ffd3",
    "ccp.ko": "a5e3b29852020fea42324c72702f5a20d7a184a140290a5c56874c8634589e25",
    "kvm-amd.ko": "72995c86db5402ead444dee480f2d6c0cf5ac6bda9ecd15dbcb8c0d48662496e",
    "kvm-intel.ko": "751bea34349cf1ff16287e92e0263ec252a2cdcecc598b5c7f691670c464f8cb",
}
ATA_MODULES = {
    "libahci.ko": "5332aa6f10773f04fc57670973f931e4f46df17b161fa72ffdb57514a06e3ab2",
    "ahci.ko": "2167ba7a34f4f933b4e482ea147cc60dc6789d6377c6b310583d58bb02be912d",
}


def kvm_overlay(archive, folder, kernel):
    module_overlay(archive, folder, kernel, "kvm", KVM_MODULES, "five KVM")


def module_overlay(archive, folder, kernel, target, modules, label):
    if hashlib.sha256(kernel).hexdigest() != KVM_KERNEL:
        raise ValueError("GuestWiz requires the pinned Linux 6.8.0-163 kernel")
    if not stat.S_ISDIR(folder.lstat().st_mode) or set(p.name for p in folder.iterdir()) != modules.keys():
        raise ValueError(f"Expected the {label} module files only")
    archive.directory("opt/guestwiz/" + target)
    for name, digest in modules.items():
        path = folder / name
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or not 1 <= info.st_size <= 4 << 20:
            raise ValueError("Expected a bounded, regular Linux module")
        with path.open("rb") as stream:
            data = stream.read((4 << 20) + 1)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Unexpected Linux module digest for " + name)
        archive.add(f"opt/guestwiz/{target}/{name}", data)


def static_relay(data):
    """Require a bounded x86-64 executable without a dynamic loader."""
    if not 64 <= len(data) <= 4 << 20 or data[:7] != b"\x7fELF\x02\x01\x01":
        return False
    kind, machine = struct.unpack_from("<HH", data, 16)
    start, = struct.unpack_from("<Q", data, 32)
    stride, count = struct.unpack_from("<HH", data, 54)
    if (kind not in (2, 3) or machine != 62 or start < 64 or stride != 56 or
            not 1 <= count <= 128 or start + count * stride > len(data)):
        return False
    types = {struct.unpack_from("<I", data, start + i*stride)[0] for i in range(count)}
    return 1 in types and 3 not in types  # PT_LOAD, no PT_INTERP


def application_files(folder):
    """Only add a locally built panel, surfaces viewer and matching header library."""
    for path, limit, mode in (("bin/setupwiz", 64, 0o755), ("bin/wiz-surfaces", 4, 0o755),
                              ("lib/libwiz_header.so", 48, 0o644)):
        file = folder / Path(path).name
        info = file.lstat()
        if not stat.S_ISREG(info.st_mode) or not 64 <= info.st_size <= limit << 20:
            raise ValueError(f"Expected a bounded Linux build of {file.name}")
        with file.open("rb") as stream:
            data = stream.read((limit << 20) + 1)
        if (len(data) != info.st_size or data[:7] != b"\x7fELF\x02\x01\x01"
                or struct.unpack_from("<HH", data, 16) not in ((2, 62), (3, 62))):
            raise ValueError(f"Expected a Linux x86-64 ELF file for {file.name}")
        yield "usr/local/" + path, data, stat.S_IFREG | mode


def setup_bios(archive, path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size != 256 << 10:
        raise ValueError("Expected a regular 256 KiB SeaBIOS ROM")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != SETUP_BIOS_SHA256:
        raise ValueError("Unexpected SeaBIOS ROM digest")
    archive.add("opt/guestwiz/share/bios-256k.bin", data, mode=stat.S_IFREG | 0o444)


def linux_overlay(archive, folder, *, boot_disc=False, bios=None, intel_controls=False):
    """Include just the local supervisor, pinned firmware and private QEMU dependencies."""
    import uefi
    for sub in ("opt", "opt/guestwiz", "opt/guestwiz/lib", "opt/guestwiz/share"):
        archive.directory(sub)
    binary = folder / "guestwiz"
    if not stat.S_ISREG(binary.lstat().st_mode) or binary.stat().st_size > 4 << 20:
        raise ValueError("Expected a bounded GuestWiz executable")
    data = binary.read_bytes()
    if not static_relay(data) or b"OW_LINUX_MANAGER_READY" not in data:
        raise ValueError("Expected the static GuestWiz Linux supervisor")
    if boot_disc and b"OW_LINUX_DVD_READY" not in data:
        raise ValueError("Rebuild GuestWiz with boot DVD support before adding AHCI")
    if boot_disc and b"OW_LINUX_SIERRA_DVD" not in data:
        raise ValueError("Rebuild GuestWiz with Sierra DVD support before adding AHCI")
    if boot_disc and b"OW_LINUX_FRESH_READY" not in data:
        raise ValueError("Rebuild GuestWiz with RAM deployment support before adding AHCI")
    generic_efi = boot_disc and b"OW_LINUX_GENERIC_EFI" in data
    if boot_disc and intel_controls and b"OW_LINUX_INTEL_CONTROLS open" in data:
        archive.add("etc/kw-intel-controls", b"v1\n", mode=stat.S_IFREG | 0o444)
    if bios is not None:
        if b"OW_LINUX_SETUP_BIOS" not in data:
            raise ValueError("Rebuild GuestWiz with SeaBIOS setup support")
        setup_bios(archive, bios)
    archive.add("usr/local/bin/guestwiz", data, mode=stat.S_IFREG | 0o755)
    flash = uefi.firmware(folder / "firmware", reader="preview")
    split = uefi.READER_FIRMWARE[0][1]
    archive.add("opt/guestwiz/vars.fd", flash[:split])
    archive.add("opt/guestwiz/code.fd", flash[split:])
    runtime = folder / "runtime"
    required = {"loader", "qemu", "lib/libc.so.6", "lib/accel-tcg-x86_64.so", "share/kvmvapic.bin",
                "share/linuxboot_dma.bin", "share/vgabios-stdvga.bin"}
    for name in ("", "lib", "share"):
        if not stat.S_ISDIR((runtime / name).lstat().st_mode):
            raise ValueError("Expected real runtime directories")
    remaining = 96 << 20
    for path in sorted(runtime.rglob("*")):
        name = path.relative_to(runtime).as_posix()
        if name in {"lib", "share"}:
            continue
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or not 1 <= info.st_size <= remaining
                or (name not in required and not re.fullmatch(r"lib/lib[\w.+-]+\.so[\w.]*", name, re.ASCII))):
            raise ValueError("Unexpected QEMU runtime entry")
        required.discard(name)
        remaining -= info.st_size
        data = path.read_bytes()
        if not name.startswith("share/") and (len(data) < 64 or data[:7] != b"\x7fELF\x02\x01\x01"
                                               or data[18:20] != b"\x3e\x00"):
            raise ValueError("Expected x86-64 Linux QEMU and libraries")
        mode = 0o755 if name in {"loader", "qemu"} else 0o644
        archive.add("opt/guestwiz/" + name, data, mode=stat.S_IFREG | mode)
    if required:
        raise ValueError("Incomplete QEMU runtime")
    return generic_efi


def payload(source, ports, session, *, app_overlay=None, linux_guests=None, linux_kvm=None, linux_ata=None,
            linux_display=None, linux_setup_bios=None, capabilities=None):
    if linux_setup_bios is not None and not all((app_overlay, linux_display, linux_guests, linux_ata, linux_kvm)):
        raise ValueError("The setup BIOS requires the Windows app, local display, GuestWiz, AHCI and KVM overlays")
    if linux_ata is not None and linux_guests is None:
        raise ValueError("Optical discovery requires --linux-guests")
    if linux_kvm is not None and linux_guests is None:
        raise ValueError("KVM requires --linux-guests")
    if len(source) < 16 or len(source) > 320 << 20 or source[:8] != b"OSWIZL2\x04":
        raise ValueError("Expected the standalone nested Linux desktop payload")
    n, r = struct.unpack_from("<II", source, 8)
    if n < 4096 or r < 110 or n + r + 16 != len(source) or source[16+n:19+n] != b"\x1f\x8b\x08":
        raise ValueError("Invalid kernel or archive lengths")
    if not static_relay(ports):
        raise ValueError("Expected a static x86-64 Linux wiz-ports binary")
    if not session.startswith(b"#!/bin/sh\n") or b"OW_DIRECT_READY" not in session:
        raise ValueError("Expected the handoff-aware OsWiz desktop script")
    # newc alignment is relative to the initramfs, independent of bzImage size.
    target = io.BytesIO()
    padding = -r % 4
    overlay = Archive(target)
    overlay.add("session", session, mode=stat.S_IFREG | 0o755)
    overlay.add("usr/local/bin/wiz-ports", ports, mode=stat.S_IFREG | 0o755)
    if linux_display is not None:
        from desktop.vga import display_overlay
        if hashlib.sha256(source[16:16+n]).hexdigest() != KVM_KERNEL:
            raise ValueError("The VGA console requires the pinned Linux 6.8.0-163 kernel")
        display_overlay(overlay, linux_display)
    intel_controls = False
    if app_overlay is not None:
        for path, data, mode in application_files(app_overlay):
            overlay.add(path, data, mode=mode)
            # Only a paired panel that understands the extended greeting can
            # opt in. Older panels and bases keep the original watch-only mode.
            if (linux_ata is not None and path == "usr/local/bin/setupwiz"
                    and b"KWL_PAIRED_CONTROLS_READY" in data):
                overlay.add("etc/kw-preview-controls", b"v1\n", mode=stat.S_IFREG | 0o444)
                intel_controls = b"KWL_INTEL_CONTROLS_READY" in data
    if linux_guests is not None:
        generic_efi = linux_overlay(overlay, linux_guests, boot_disc=linux_ata is not None,
                                    bios=linux_setup_bios, intel_controls=intel_controls)
        if linux_kvm is not None:
            kvm_overlay(overlay, linux_kvm, source[16:16+n])
        if linux_ata is not None:
            module_overlay(overlay, linux_ata, source[16:16+n], "ata", ATA_MODULES, "two AHCI")
            if generic_efi and capabilities is not None:
                capabilities["intel_media"] = "efi-dvd-v1"
    overlay.add("TRAILER!!!", mode=0)
    extra = target.getvalue()
    if app_overlay is not None or linux_guests is not None or linux_display is not None:
        extra = gzip.compress(extra, compresslevel=3, mtime=0)
    extra = b"\0" * padding + extra
    if len(source) + len(extra) > 320 << 20:
        raise ValueError("Handoff payload too large")
    return source[:7] + struct.pack("<BII", 8, n, r + len(extra)) + source[16:] + extra


def assemble(base, digest, kernel, ports, target, *, app_overlay=None, linux_guests=None, linux_kvm=None,
             linux_ata=None, linux_display=None, linux_setup_bios=None, playback=None):
    import pycdlib
    from pycdlib.pycdlibexception import PyCdlibException
    if not kernel.startswith(struct.pack("<II", 0x1badb002, 0x10003)) or b"KW_HANDOFF_LINUX" not in kernel:
        raise ValueError("Build KernelWiz with DIRECT_MEDIA=1 first")
    if target.suffix.lower() != ".iso" or target.exists() or target.is_symlink():
        raise ValueError("Use a new private .iso path")
    with Disc(base) as original:
        meta = original.meta
        if meta["profile"] != "ShellWiz" or original.verify_image() != digest or set(meta["files"]) != {KERNEL, GUEST, CONFIG} or any(
                meta.get(k) is not None for k in ("windows", "macos", "desktop_mode", "guest_media", "app_media",
                                                  "fresh_media", "intel_media")):
            raise ValueError("Use a pinned standalone ShellWiz ISO without guest media")
        script = (ROOT / "media/desktop/session").read_bytes().replace(b"\r\n", b"\n")
        if playback is not None:
            if not linux_display or any((app_overlay, linux_guests, linux_kvm, linux_ata, linux_setup_bios)):
                raise ValueError("Playback requires a standalone VGA desktop")
            script = playback.session(script)
        guest = payload(original.read(original.section(GUEST)[0], 320 << 20), ports, script,
                        app_overlay=app_overlay, linux_guests=linux_guests, linux_kvm=linux_kvm,
                        linux_ata=linux_ata, linux_display=linux_display, linux_setup_bios=linux_setup_bios,
                        capabilities=meta)
        if playback is not None:
            guest = playback.append_to(guest)
        meta["desktop_mode"] = MODE
        if linux_ata is not None:
            meta["guest_media"] = "ahci-v1"
            meta["app_media"] = "sierra-dvd-v1"
            if linux_setup_bios is not None:
                meta["fresh_media"] = "tiny11-ram-v2"
        files = {KERNEL: kernel, GUEST: guest}
        for name, data in files.items():
            meta["files"][name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        files["manifest.json"] = json.dumps(meta, indent=2).encode()
        image = pycdlib.PyCdlib()
        try:
            original.stream.seek(0)
            image.open_fp(original.stream)
            try:
                for name, data in files.items():
                    entry = image.get_record(rr_path="/" + name)
                    parent, _, filename = name.rpartition("/")
                    root = "/" + parent + "/" if parent else "/"
                    image.rm_file(iso_path=root + entry.file_identifier().decode("ascii"))
                    image.add_fp(io.BytesIO(data), len(data), iso_path=root + filename.upper() + ";1", rr_name=filename)
                with target.open("xb") as out:
                    image.write_fp(out, blocksize=4 << 20)
            finally:
                image.close()
            original.unchanged()
            with Disc(target) as product:
                if product.meta != meta:
                    raise ValueError("Optical manifest changed during assembly")
                result = product.verify_image()
                product.stream.seek(0)
                check = pycdlib.PyCdlib()
                check.open_fp(product.stream)
                try:
                    entry = check.eltorito_boot_catalog.initial_entry
                    if entry.load_rba * SECTOR != product.locate("boot/grub/bios.img").start:
                        raise ValueError("Invalid GRUB boot catalog")
                finally:
                    check.close()
                return result
        except PyCdlibException as exc:
            raise ValueError("Unable to author handoff CD") from exc


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("base", type=Path)
    parser.add_argument("sha256")
    parser.add_argument("kernelwiz", type=Path)
    parser.add_argument("ports", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--app-overlay", type=Path, metavar="BUILD_DIR",
                        help="Include trusted local builds of setupwiz, wiz-surfaces and libwiz_header.so")
    parser.add_argument("--linux-guests", type=Path, metavar="BUILD_DIR",
                        help="Include the private GuestWiz supervisor and local QEMU runtime")
    parser.add_argument("--linux-kvm", type=Path, metavar="MODULE_DIR",
                        help="Include pinned modules to accelerate the Linux-managed Windows guest")
    parser.add_argument("--linux-ata", type=Path, metavar="MODULE_DIR",
                        help="Read the two diskless installers from the Linux boot DVD")
    parser.add_argument("--linux-display", type=Path, metavar="DISPLAY_DIR",
                        help="Include the standard QEMU VGA and PS/2 desktop fallback")
    parser.add_argument("--linux-setup-bios", type=Path, metavar="ROM",
                        help="Include the pinned local SeaBIOS ROM for RAM-only Tiny11 deployment")
    args = parser.parse_args()
    print(assemble(args.base, args.sha256.lower(), args.kernelwiz.read_bytes(), args.ports.read_bytes(),
                   args.output, app_overlay=args.app_overlay, linux_guests=args.linux_guests,
                   linux_kvm=args.linux_kvm, linux_ata=args.linux_ata, linux_display=args.linux_display,
                   linux_setup_bios=args.linux_setup_bios))
