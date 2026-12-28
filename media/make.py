"""Create a private KernelWiz-first BIOS CD for the QEMU lab. No downloads."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import tempfile

from macos.macmedia import inspect
from windows.prepare import answer, volume

CONFIG = """serial --unit=0 --speed=115200
terminal_output console serial
echo 'OsWiz / Loading KernelWiz and its Linux desktop payload from CD'
multiboot /boot/kernel.bin
module /boot/guest.bin
echo 'Entering KernelWiz'
boot
"""
EARLY = """search --file --set=root /boot/guest.bin
set prefix=($root)/boot/grub
normal
"""


def regular(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"Expected a local regular file: {path.name}")
    return path


def digest(path):
    with regular(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def module(kernelwiz, linux, initrd, smoke):
    # A standalone Linux bzImage cannot be the Multiboot target.
    if regular(kernelwiz).stat().st_size > 2 << 20:
        raise ValueError("KernelWiz binary too large")
    first = kernelwiz.read_bytes()
    if (not first.startswith(struct.pack("<II", 0x1badb002, 0x10003))
            or b"KW_MEDIA" not in first or b"KW_DISPLAY_FRAME" not in first):
        raise ValueError("Build KernelWiz with media/build-kernel.sh first")
    n, r = (regular(p).stat().st_size for p in (linux, initrd))
    if n < 4096 or r < 110 or n + r + 16 > 320 << 20:
        raise ValueError("Guest exceeds the media profile or is incomplete")
    bz, data = linux.read_bytes(), initrd.read_bytes()
    magic = b"070701" if smoke else b"\x1f\x8b\x08"
    if (len(bz) != n or len(data) != r or bz[514:518] != b"HdrS"
            or bz[510:512] != b"\x55\xaa" or not data.startswith(magic)):
        raise ValueError("Expected a trusted Linux bzImage and matching newc archive")
    return first, struct.pack("<7sBII", b"OSWIZL2", 1 if smoke else 4, n, r) + bz + data


def base_probe(kernel, guest):
    """Preserve the profile of an independently pinned desktop base."""
    from uefi import FIRMWARE
    if kernel.stat().st_size > 2 << 20 or guest.stat().st_size > 320 << 20:
        raise ValueError("Base payload exceeds media profile")
    first = kernel.read_bytes()
    if b"KW_DISPLAY_FRAME" not in first:
        raise ValueError("Expected a KernelWiz display monitor")
    probe = b"KW_DESKTOP_UEFI_START" in first
    with guest.open("rb") as stream:
        header = stream.read(16)
        if len(header) != 16 or header[:8] != (b"OSWIZL2\x07" if probe else b"OSWIZL2\x04"):
            raise ValueError("Base desktop kernel and guest profiles disagree")
        n, r = struct.unpack_from("<II", header, 8)
        if n < 4096 or r < 110:
            raise ValueError("Invalid base guest sizes")
        stream.seek(16 + n + r)
        if probe:
            for name, length, expected in FIRMWARE:
                if hashlib.sha256(stream.read(length)).hexdigest() != expected:
                    raise ValueError(f"Unexpected embedded firmware for {name}")
        if stream.tell() != guest.stat().st_size:
            raise ValueError("Base payload length mismatch")
    return probe


def stage(src, out):
    if regular(src).stat().st_size == 0:
        raise ValueError("Empty companion image")
    # Keep one private staging tree. Hard-link large, immutable local inputs
    # where possible. Across filesystems fall back to a real private copy.
    try:
        os.link(src, out, follow_symlinks=False)
    except OSError:
        shutil.copyfile(src, out)
    before = out.stat()
    print(f"Checking {out.name} ({before.st_size:,} bytes)…", flush=True)
    return before


def attach(src, out, expected, inspector=None):
    if not expected or not re.fullmatch("[0-9a-fA-F]{64}", expected):
        raise ValueError("Supply the expected SHA-256 for each optional OS image")
    before = stage(src, out)
    metadata = inspector(out, expected) if inspector else None
    if not inspector and digest(out) != expected.lower():
        raise ValueError("Companion SHA-256 mismatch")
    return (before, expected.lower()), metadata


def validate_tiny11(args, windows):
    dvd = getattr(args, "tiny11_iso", None)
    report = getattr(args, "tiny11_report", None)
    if (dvd is None) != (report is None):
        raise ValueError("Supply both --tiny11-iso and --tiny11-report")
    if dvd is None:
        return False
    if windows or args.windows_sha256 or args.stock or str(args.image_index) != "1" or args.locale != "en-US":
        raise ValueError("Tiny11 replaces the standard Windows ISO, hash and setup options")
    for path in (dvd, report):
        if path.is_symlink() or not path.is_file():
            raise ValueError("Tiny11 requires a regular local ISO and report")
    return True


def bootloader(root, work, grub):
    folder = root / "boot/grub"
    (folder / "grub.cfg").write_text(CONFIG)
    (work / "early").write_text(EARLY)
    subprocess.run(["grub-mkimage", "-O", "i386-pc", "-d", grub, "-p", "/boot/grub",
                    "-o", work / "core", "-c", work / "early", "biosdisk", "iso9660",
                    "search", "search_fs_file", "normal", "echo", "multiboot", "serial",
                    "terminal"], check=True)
    (folder / "bios.img").write_bytes((grub / "cdboot.img").read_bytes()
                                      + (work / "core").read_bytes())


def build(args):
    reader = getattr(args, "reader", None)
    probe = getattr(args, "uefi_probe", None)
    if reader and not probe:
        raise ValueError("--reader requires --uefi-probe and a matching kernel")
    if probe and (args.base_iso or args.smoke):
        raise ValueError("The firmware test requires the special KernelWiz build and a desktop guest")
    iso = args.output.absolute()
    if iso.exists() or iso.is_symlink() or iso.suffix.lower() != ".iso":
        raise ValueError("Use a new output file with .iso extension")
    tiny11 = validate_tiny11(args, args.windows_iso)
    if args.require_all and not ((args.windows_iso or tiny11) and args.macos_image):
        raise ValueError("Both OS images required by --require-all")
    if bool(args.windows_iso) != bool(args.windows_sha256) or bool(args.macos_image) != bool(args.macos_sha256):
        raise ValueError("Pair each optional image with its SHA-256")
    with tempfile.TemporaryDirectory(dir=iso.parent) as tmp:
        work = Path(tmp)
        root = work / "cd"
        (root / "boot/grub").mkdir(parents=True)
        if args.base_iso:
            if any((args.kernelwiz, args.linux, args.initrd, args.smoke)):
                raise ValueError("Use a trusted desktop base ISO or three local build inputs")
            if not args.base_sha256 or digest(args.base_iso) != args.base_sha256.lower():
                raise ValueError("Base ISO SHA-256 mismatch")
            for name in ("kernel.bin", "guest.bin"):
                dest = root / "boot" / name
                subprocess.run(["xorriso", "-osirrox", "on", "-indev", args.base_iso,
                                "-extract", "/boot/" + name, dest], check=True)
                regular(dest)
            probe = base_probe(root / "boot/kernel.bin", root / "boot/guest.bin")
        else:
            if not all((args.kernelwiz, args.linux, args.initrd)) or args.base_sha256:
                raise ValueError("Supply --kernelwiz, --linux and --initrd or a verified base ISO")
            kw, guest = module(args.kernelwiz, args.linux, args.initrd, args.smoke)
            from uefi import check_reader
            check_reader(kw, reader)
            if bool(probe) != (b"KW_DESKTOP_UEFI_START" in kw):
                raise ValueError("Pair --uefi-probe with the special UEFI_PROBE=1 kernel")
            if probe:
                from uefi import firmware
                guest = guest[:7] + bytes([7]) + guest[8:] + firmware(probe, reader)
                if len(guest) > 320 << 20:
                    raise ValueError("Firmware and desktop exceed the lab limit")
            (root / "boot/kernel.bin").write_bytes(kw)
            (root / "boot/guest.bin").write_bytes(guest)
        bootloader(root, work, args.grub_dir)
        meta = {"format": 1, "boot": ["GRUB BIOS", "KernelWiz", "Linux"],
                "profile": "smoke" if args.smoke else "ShellWiz",
                "windows": None, "macos": None}
        if probe:
            meta["profile"] = "ShellWiz-UEFI-" + (reader or "probe")
        checked = {}
        if tiny11:
            from windows.slim.tiny11 import verify
            dvd = root / "windows/setup.iso"
            dvd.parent.mkdir()
            before = stage(args.tiny11_iso, dvd)
            verified = verify(dvd, args.tiny11_report)
            checked[dvd] = before, verified["iso_sha256"]
            print("Tiny11 DVD SHA-256", verified["iso_sha256"], flush=True)
            for warning in verified["warnings"]:
                print("Builder warning", warning, flush=True)
            # Tiny11 owns its answer file and exports a single edition.
            meta["windows"] = {"boot": "separate-guest", "index": 1, "locale": verified["locale"],
                               "slim": False, "profile": "tiny11"}
        elif args.windows_iso:
            folder = root / "windows"
            folder.mkdir()
            dvd = folder / "setup.iso"
            checked[dvd], _ = attach(args.windows_iso, dvd, args.windows_sha256)
            with (folder / "setup.iso").open("rb") as stream:
                stream.seek(32769)
                if stream.read(5) not in (b"CD001", b"BEA01"):
                    raise ValueError("Expected ISO 9660 or UDF optical media")
            data = volume(answer(args.image_index, args.locale, not args.stock))
            (folder / "answer.img").write_bytes(data)
            meta["windows"] = {"boot": "separate-guest", "index": args.image_index,
                               "locale": args.locale, "slim": not args.stock}
        if args.macos_image:
            folder = root / "macos"
            folder.mkdir()
            restore = folder / "restore.ipsw"
            checked[restore], meta["macos"] = attach(args.macos_image, restore, args.macos_sha256, inspect)
        files = {f.relative_to(root).as_posix(): {"bytes": f.stat().st_size, "sha256": checked[f][1] if f in checked else digest(f)}
                 for f in sorted(root.rglob("*")) if f.is_file() and f.name != "bios.img"}
        meta["files"] = files
        (root / "manifest.json").write_text(json.dumps(meta, indent=2) + "\n")
        product = work / "new.iso"
        # ISO level 3 uses multiple extents for files larger than 4 GiB.
        # The boot-info table patches bios.img while recording, hence its exclusion above.
        print("Creating the private optical image…", flush=True)
        subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-iso-level", "3", "-R",
                        "-V", "OSWIZ", "-b", "boot/grub/bios.img", "-no-emul-boot",
                        "-boot-load-size", "4", "-boot-info-table", "-o", product, root],
                       check=True)
        # Reuse the large-file checksums only while the same staged files
        # stay unchanged. Building a private image never modifies those files.
        for file, (before, _) in checked.items():
            after = file.lstat()
            if (not os.path.samestat(before, after) or before.st_size != after.st_size
                    or before.st_mtime_ns != after.st_mtime_ns or before.st_ctime_ns != after.st_ctime_ns):
                raise ValueError("Companion changed while packing the CD")
        # Publish only a complete image, without replacing an existing file.
        product.chmod(0o600)
        os.link(product, iso)
    print(json.dumps(meta, indent=2))
    print("Reading back the finished ISO for its SHA-256…", flush=True)
    print(digest(iso), iso.name)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("kernelwiz", "linux", "initrd", "base-iso"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--base-sha256")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--grub-dir", type=Path,
                        default=os.environ.get("GRUB_DIR", "/usr/lib/grub/i386-pc"))
    parser.add_argument("--smoke", action="store_true", help="Use the tiny uncompressed test guest")
    parser.add_argument("--reader", choices=("load", "start"), help="Experimental diskless UEFI lab")
    parser.add_argument("--uefi-probe", type=Path, help="Local pinned firmware folder for the two-slot desktop lab")
    parser.add_argument("--tiny11-iso", type=Path, help="Local regular Tiny11 Builder DVD instead of --windows-iso")
    parser.add_argument("--tiny11-report", type=Path, help="Matching Tiny11 Builder job report.json")
    parser.add_argument("--windows-iso", type=Path)
    parser.add_argument("--windows-sha256")
    parser.add_argument("--image-index", type=int, default=1)
    parser.add_argument("--locale", default="en-US")
    parser.add_argument("--stock", action="store_true", help="Skip optional Windows app removal")
    parser.add_argument("--macos-image", type=Path)
    parser.add_argument("--macos-sha256")
    parser.add_argument("--require-all", action="store_true", help="Fail if either companion is missing")
    try:
        build(parser.parse_args())
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
