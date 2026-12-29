"""Assemble a verified private Tiny11 CD on Windows."""
import argparse
from contextlib import ExitStack
import copy
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from builder import translate, WSL
from disc import Archive, Disc, SECTOR
from macos import intel_media, sierra
from macos.macmedia import inspect
from refresh import layout, settings, pin, MAC, WINDOWS, mac_path, replace_windows, inspect_product
from windows.slim.tiny11 import verify


LAYOUT = r"""
set -euo pipefail
umask 077
cd "$1"
if [[ -n "$5" ]]; then
    export PATH="$5/usr/bin:/usr/bin:/bin"
    export LD_LIBRARY_PATH="$5/usr/lib/x86_64-linux-gnu:$5/lib/x86_64-linux-gnu"
fi
scratch=$(mktemp -d -p /tmp oswiz-layout-XXXXXXXX)
[[ "$scratch" == /tmp/oswiz-layout-???????? ]] || exit 1
trap 'rm -f -- "$scratch/restore" "$scratch/windows"; rmdir "$scratch"' EXIT
extra=()
if [[ "$3" != 0 ]]; then
    truncate -s "$3" "$scratch/restore"
    extra=(-map "$scratch/restore" /macos/restore.ipsw)
fi
truncate -s "$4" "$scratch/windows"
xorriso -no_rc -abort_on FAILURE -return_with FAILURE 32 -indev "stdio:$2" \
    -outdev stdio:/dev/fd/1 -overwrite on -compliance iso_9660_level=3 \
    -map "$PWD/manifest.json" /manifest.json "${extra[@]}" -map "$scratch/windows" /windows/setup.iso \
    -boot_image any replay -commit -end | dd of=image.iso bs=1M iflag=fullblock conv=sparse,excl status=none
"""


def plan(base, source, tiny, verified, mac=None):
    layout(base.meta, True)
    meta = copy.deepcopy(base.meta)
    if source:
        layout(source.meta, False)
        settings(source)
        if mac is not None:
            raise ValueError("Choose either an existing combined image or a Mac installer")
        mac = copy.deepcopy(source.meta.get("macos"))
    if mac is not None:
        meta["macos"] = mac
        meta["files"][mac_path(mac)] = {"bytes": mac["bytes"], "sha256": mac["sha256"]}
    if verified is None:
        if source is None or tiny is not None or WINDOWS[0] not in source.meta["files"]:
            raise ValueError("A combined Tiny11 source is required")
        _, answer, profile = source.windows(source.section(WINDOWS[0])[1])
        if answer is not None or profile.get("profile") != "tiny11":
            raise ValueError("Only a combined Tiny11 build can reuse the embedded DVD")
        meta["windows"] = copy.deepcopy(profile)
        meta["files"][WINDOWS[0]] = copy.deepcopy(source.meta["files"][WINDOWS[0]])
    else:
        replace_windows(meta, [], tiny, verified)
    layout(meta, False)
    return meta


def transfer(stream, offset, target, region):
    stream.seek(offset)
    target.seek(region.start)
    left = region.length
    while left:
        block = stream.read(min(left, 8 << 20))
        if not block:
            raise ValueError("Truncated input during native copy")
        target.write(block)
        left -= len(block)


def native_layout(base, meta, dvd, restore, output):
    """Rebuild the BIOS desktop CD with contiguous level 3 installer extents."""
    def write(image):
        with output.open("xb") as target:
            image.write_fp(target, blocksize=4 << 20)
            target.flush()
            os.fsync(target.fileno())
        return Disc(output)

    master_layout(base, meta, dvd, restore, write)


def master_layout(base, meta, dvd, restore, write):
    """Share one layout and GRUB validation between export and the private VM preview."""
    import pycdlib
    from pycdlib.pycdlibexception import PyCdlibException

    def bios(cd, image):
        boot = cd.locate("boot/grub/bios.img")
        catalog = image.eltorito_boot_catalog
        if (catalog is None or catalog.initial_entry is None or
                catalog.initial_entry.load_rba * SECTOR != boot.start):
            raise ValueError("Expected the desktop's GRUB BIOS boot image")
        data = cd.read(boot, 4 << 20)
        if (int.from_bytes(data[8:12], "little") != 16 or
                int.from_bytes(data[12:16], "little") * SECTOR != boot.start or
                int.from_bytes(data[16:20], "little") != boot.length):
            raise ValueError("Invalid GRUB boot information table")
        # Only the boot image's own address moves with the optical layout.
        return data[:12], data[16:]

    image = pycdlib.PyCdlib()
    try:
        base.stream.seek(0)
        image.open_fp(base.stream)
        try:
            original = bios(base, image)
            entry = image.get_record(rr_path="/manifest.json")
            image.rm_file(iso_path="/" + entry.file_identifier().decode("ascii"))
            manifest = json.dumps(meta, indent=2).encode()
            image.add_fp(io.BytesIO(manifest), len(manifest), iso_path="/MANIFEST.JSON;1", rr_name="manifest.json")
            mac_name = intel_media.INTEL if intel_media.INTEL in meta["files"] else MAC
            for name, stream in ((WINDOWS[0], dvd), (mac_name, restore)):
                if stream is None:
                    continue
                folder, filename = name.split("/")
                image.add_directory(iso_path="/" + folder.upper(), rr_name=folder)
                image.add_fp(stream, meta["files"][name]["bytes"],
                             iso_path="/" + name.upper() + ";1", rr_name=filename)
            product_context = write(image)
        finally:
            image.close()
        with product_context as product:
            check = pycdlib.PyCdlib()
            product.stream.seek(0)
            check.open_fp(product.stream)
            try:
                if bios(product, check) != original:
                    raise ValueError("The GRUB boot image changed during assembly")
            finally:
                check.close()
    except PyCdlibException as exc:
        raise ValueError(f"Unable to build the desktop optical layout. {exc}") from exc


def publish(image, output):
    """Publish a verified file from a temporary directory on the same volume."""
    if sys.platform == "win32":
        # Windows rename fails if the destination appeared during assembly.
        # It also works on local volumes without hard-link support.
        os.rename(image, output)
    else:
        # POSIX rename can overwrite an existing destination.
        os.link(image, output)


def assemble(args):
    out = args.output.absolute()
    if out.exists() or out.is_symlink() or out.suffix.casefold() != ".iso" or not out.parent.is_dir():
        raise ValueError("Choose a new ISO in an existing folder")
    intel = getattr(args, "intel_iso", None)
    intel_sha = getattr(args, "intel_sha256", None)
    dmg = getattr(args, "sierra_dmg", None)
    dmg_sha = getattr(args, "sierra_sha256", None)
    choices = ((args.source, args.source_sha256), (args.macos_image, args.macos_sha256),
               (intel, intel_sha), (dmg, dmg_sha))
    if (sum(bool(path) for path, _ in choices) > 1 or
            any(bool(path) != bool(sha) for path, sha in choices)):
        raise ValueError("Select one optional IPSW, Intel EFI ISO, Sierra DMG or existing image with its SHA-256")
    native = os.environ.get("OSWIZ_OPTICAL_LAYOUT") == "python"
    if (intel or dmg) and not native:
        raise ValueError("Intel EFI media requires OSWIZ_OPTICAL_LAYOUT=python")
    reuse = getattr(args, "reuse_tiny11", False)
    if reuse:
        if not native or not args.source or args.tiny11_iso or args.tiny11_report:
            raise ValueError("Reusing Tiny11 requires only a pinned source and the native Python layout")
    elif not args.tiny11_iso or not args.tiny11_report:
        raise ValueError("Supply the Tiny11 DVD and its matching report")
    with ExitStack() as stack:
        base = stack.enter_context(Disc(args.base_iso))
        pin(base, args.base_sha256)
        layout(base.meta, True)
        source = None
        if args.source:
            source = stack.enter_context(Disc(args.source))
            pin(source, args.source_sha256)
            if intel_media.INTEL in source.meta["files"] and not native:
                raise ValueError("Intel EFI media requires OSWIZ_OPTICAL_LAYOUT=python")
        verified = None
        if reuse:
            print("Keeping the embedded Tiny11 DVD from the verified source", flush=True)
        else:
            print("Checking the Tiny11 build report and DVD", flush=True)
            verified = verify(args.tiny11_iso, args.tiny11_report)
            for warning in verified["warnings"]:
                print("Builder warning", warning, flush=True)
        if dmg:
            intel, intel_sha = stack.enter_context(sierra.prepare(dmg, dmg_sha, out.parent))
        mac = None
        if intel:
            mac = intel_media.inspect(intel, intel_sha)
        elif args.macos_image:
            mac = inspect(args.macos_image, args.macos_sha256)
        meta = plan(base, source, args.tiny11_iso, verified, mac)
        mac_name = intel_media.INTEL if intel_media.INTEL in meta["files"] else MAC
        mac_len = meta["files"].get(mac_name, {}).get("bytes", 0)
        if args.require_all and not mac_len:
            raise ValueError("An Apple restore image or Intel EFI ISO is required")
        windows = meta["files"][WINDOWS[0]]
        print("Tiny11 DVD SHA-256", windows["sha256"], flush=True)
        if shutil.disk_usage(out.parent).free < base.identity.st_size + mac_len + windows["bytes"] + (64 << 20):
            raise ValueError("Insufficient space for the new ISO")
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=out.parent)))
        (tmp / "manifest.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        temp_image = tmp / "image.iso"
        if native:
            print("Writing the GRUB desktop and verified installers directly on Windows", flush=True)
            with ExitStack() as inputs:
                dvd = inputs.enter_context(Archive(source.stream, source.section(WINDOWS[0])[0])
                                           if reuse else args.tiny11_iso.open("rb"))
                restore = None
                if mac_len:
                    restore = inputs.enter_context(Archive(source.stream, source.section(mac_name)[0])
                                                   if source else (intel or args.macos_image).open("rb"))
                native_layout(base, meta, dvd, restore, temp_image)
        else:
            wsl_layout(tmp, temp_image, base, meta, source, args, mac_len, verified)
        if source:
            source.unchanged()
        base.unchanged()
        digest = inspect_product(temp_image, meta)
        publish(temp_image, out)
        print(digest, out, flush=True)
        if getattr(args, "vm_library", None):
            from vm_library import record_product
            try:
                record_product(args.vm_library, out, digest, verified_manifest=meta)
            except (ValueError, OSError) as exc:
                raise ValueError(f"ISO saved. VM registration failed: {exc}") from exc
            print("Ready for Test in VM. No guest has been started.", flush=True)
        return digest


def wsl_layout(tmp, temp_image, base, meta, source, args, mac_len, verified):
    print("Generating the bootable ISO layout", flush=True)
    subprocess.run(WSL + ["bash", "-s", "--", translate(tmp), translate(base.path), str(mac_len),
                          str(verified["bytes"]), os.environ.get("OSWIZ_BUILD_TOOLS", "") or ""],
                   input=LAYOUT.replace("\r\n", "\n").encode(), check=True)
    # Read only the extent map here. Every payload and the whole image
    # are verified after filling the two reserved regions and before publish.
    with Disc(temp_image) as skeleton:
        if skeleton.meta != meta:
            raise ValueError("Unexpected ISO layout")
        win_region = skeleton.section(WINDOWS[0])[0]
        mac_region = skeleton.section(MAC)[0] if mac_len else None
    with temp_image.open("r+b") as output, args.tiny11_iso.open("rb") as dvd:
        print("Copying the verified Windows image", flush=True)
        transfer(dvd, 0, output, win_region)
        if mac_region:
            print("Copying the Apple restore image", flush=True)
            if source:
                transfer(source.stream, source.section(MAC)[0].start, output, mac_region)
            else:
                with args.macos_image.open("rb") as restore:
                    transfer(restore, 0, output, mac_region)
        output.flush()
        os.fsync(output.fileno())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("base-iso", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--tiny11-iso", type=Path)
    parser.add_argument("--tiny11-report", type=Path)
    parser.add_argument("--reuse-tiny11", action="store_true",
                        help="Keep the embedded Tiny11 DVD from a pinned combined source")
    parser.add_argument("--base-sha256", required=True)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--source-sha256")
    parser.add_argument("--macos-image", type=Path)
    parser.add_argument("--macos-sha256")
    parser.add_argument("--intel-iso", type=Path, help="Local Intel EFI installer ISO for the native layout")
    parser.add_argument("--intel-sha256", help="Trusted SHA-256 of the Intel EFI installer ISO")
    parser.add_argument("--sierra-dmg", type=Path, help="Local Intel Sierra InstallOS.dmg")
    parser.add_argument("--sierra-sha256", help="Pinned SHA-256 of the Sierra installer")
    parser.add_argument("--require-all", action="store_true")
    parser.add_argument("--vm-library", type=Path)
    try:
        assemble(parser.parse_args())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
