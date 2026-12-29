"""Make a separate synthetic lab base, leaving the original app preview unchanged."""
import argparse
import hashlib
from pathlib import Path
import shutil
import sys

MEDIA = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(MEDIA), str(MEDIA / "windows")]
import installed_apps
from preview_locks import locked_file
import setup_state
import vm_library
import warm_preview
import whpx


def prepare(args):
    build = vm_library.read(args.library, args.build)
    original = vm_library.kit_pin("TOOLS")
    if original == args.video_tools_sha256:
        raise ValueError("Expected the dedicated playback bootstrap")
    ready = args.library / f"Ready-Preview-{build.iso}-{original}"
    flash = whpx.uefi.firmware(args.kit / "firmware", reader="preview")
    split = whpx.uefi.READER_FIRMWARE[0][1]
    pins = dict(iso_sha256=build.iso, dvd_sha256=build.dvd, variables=bytes(flash[:split]),
                code_sha256=hashlib.sha256(flash[split:]).hexdigest())
    # Both tool identities are explicit. Only the dedicated ready Audit
    # fixture can be a source. The new lab never replaces a library entry.
    if (args.destination.exists() or args.destination.is_symlink() or
            not setup_state._private(args.destination.parent, True) or
            args.library in args.destination.parents):
        raise ValueError("Use a new private destination outside the VM library")
    with locked_file(args.kit / "Advanced/OsWiz-Tools.iso") as old, \
            locked_file(args.video_tools) as new, \
            setup_state.session(ready, resume=True, read_only_preview=True,
                                preview_tools_sha256=original, **pins) as source:
        installed_apps.tools_image(old, original)
        installed_apps.tools_image(new, args.video_tools_sha256)
        with source.disk.open("rb") as f:
            size = sum(n for _, n in warm_preview.ranges(f))
        if not size or shutil.disk_usage(args.destination.parent).free < size + (8 << 30):
            raise ValueError("Insufficient space for a separate offline lab and its overlay")
        print("Copying the populated ranges of the read-only lab.", flush=True)
        with setup_state.session(args.destination, resume=False,
                                 preview_tools_sha256=args.video_tools_sha256, **pins) as target:
            warm_preview.copy_allocated(source.disk, target.disk)
            target.variables.write_bytes(source.variables.read_bytes())
            with source.disk.open("rb") as src, target.disk.open("rb") as dst:
                if list(warm_preview.ranges(src)) != list(warm_preview.ranges(dst)):
                    raise ValueError("Unexpected allocated ranges after copy")
                for offset, length in warm_preview.ranges(src):
                    src.seek(offset)
                    dst.seek(offset)
                    while length:
                        n = min(length, 4 << 20)
                        chunk = src.read(n)
                        if len(chunk) != n or chunk != dst.read(n):
                            raise ValueError("Unexpected change to the copied disk")
                        length -= n
            if target.variables.read_bytes() != source.variables.read_bytes():
                raise ValueError("Unexpected firmware copy")
    print("Verified independent playback lab.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("library", "kit", "video-tools", "destination"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--build", required=True)
    parser.add_argument("--video-tools-sha256", required=True)
    parser.add_argument("--clone-ready-audit-lab", action="store_true", required=True)
    prepare(parser.parse_args())
