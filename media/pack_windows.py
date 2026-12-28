"""Assemble a verified private Tiny11 CD on Windows using WSL only for ISO layout."""
import argparse
from contextlib import ExitStack
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from builder import translate, WSL
from disc import Disc
from macos.macmedia import inspect
from refresh import layout, settings, pin, MAC, WINDOWS, replace_windows, inspect_product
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
        if MAC in source.meta["files"]:
            if mac:
                raise ValueError("Choose either an existing combined image or an IPSW")
            meta["macos"] = copy.deepcopy(source.meta["macos"])
            meta["files"][MAC] = copy.deepcopy(source.meta["files"][MAC])
    if mac:
        meta["macos"] = mac
        meta["files"][MAC] = {"bytes": mac["bytes"], "sha256": mac["sha256"]}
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


def assemble(args):
    out = args.output.absolute()
    if out.exists() or out.is_symlink() or out.suffix.casefold() != ".iso" or not out.parent.is_dir():
        raise ValueError("Choose a new ISO in an existing folder")
    if (bool(args.source) != bool(args.source_sha256) or
            bool(args.macos_image) != bool(args.macos_sha256) or (args.source and args.macos_image)):
        raise ValueError("Select one optional IPSW or existing image with its SHA-256")
    with ExitStack() as stack:
        base = stack.enter_context(Disc(args.base_iso))
        pin(base, args.base_sha256)
        layout(base.meta, True)
        source = None
        if args.source:
            source = stack.enter_context(Disc(args.source))
            pin(source, args.source_sha256)
        print("Checking the Tiny11 build report and DVD", flush=True)
        verified = verify(args.tiny11_iso, args.tiny11_report)
        for warning in verified["warnings"]:
            print("Builder warning", warning, flush=True)
        print("Tiny11 DVD SHA-256", verified["iso_sha256"], flush=True)
        mac = inspect(args.macos_image, args.macos_sha256) if args.macos_image else None
        meta = plan(base, source, args.tiny11_iso, verified, mac)
        mac_len = meta["files"].get(MAC, {}).get("bytes", 0)
        if args.require_all and not mac_len:
            raise ValueError("An Apple restore image is required")
        if shutil.disk_usage(out.parent).free < base.identity.st_size + mac_len + verified["bytes"] + (64 << 20):
            raise ValueError("Insufficient space for the new ISO")
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=out.parent)))
        (tmp / "manifest.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        temp_image = tmp / "image.iso"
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
        if source:
            source.unchanged()
        base.unchanged()
        digest = inspect_product(temp_image, meta)
        os.link(temp_image, out)
        print(digest, out, flush=True)
        if getattr(args, "vm_library", None):
            from vm_library import record_product
            try:
                record_product(args.vm_library, out, digest, verified_manifest=meta)
            except (ValueError, OSError) as exc:
                raise ValueError(f"ISO saved. VM registration failed: {exc}") from exc
            print("Ready for Test in VM. No guest has been started.", flush=True)
        return digest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("base-iso", "tiny11-iso", "tiny11-report", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--base-sha256", required=True)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--source-sha256")
    parser.add_argument("--macos-image", type=Path)
    parser.add_argument("--macos-sha256")
    parser.add_argument("--require-all", action="store_true")
    parser.add_argument("--vm-library", type=Path)
    try:
        assemble(parser.parse_args())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
