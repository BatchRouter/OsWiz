"""Refresh the KernelWiz desktop on a trusted combined OsWiz CD into a new ISO."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from disc import Archive, Disc
from macos import intel_media
from make import base_probe
from windows.prepare import answer, volume

BOOT = ("boot/kernel.bin", "boot/guest.bin", "boot/grub/grub.cfg")
WINDOWS = ("windows/setup.iso", "windows/answer.img")
MAC = "macos/restore.ipsw"


def mac_path(mac):
    if not isinstance(mac, dict):
        raise ValueError("Invalid Mac installer metadata")
    if "profile" not in mac:
        return MAC
    if mac["profile"] == "intel-efi":
        return intel_media.INTEL
    raise ValueError("Unknown Mac installer profile")


def pin(cd, expected):
    if not re.fullmatch("[0-9a-fA-F]{64}", expected or ""):
        raise ValueError("Both original CDs require a trusted SHA-256")
    print(f"Checking {cd.path.name} ({cd.identity.st_size:,} bytes)…", flush=True)
    cd.stream.seek(0)
    if hashlib.file_digest(cd.stream, "sha256").hexdigest() != expected.lower():
        raise ValueError("Unexpected source CD SHA-256")
    cd.unchanged()


def layout(meta, desktop):
    files = set(meta["files"])
    required = set(BOOT)
    if meta.get("windows") is not None:
        required.add(WINDOWS[0])
        if not isinstance(meta["windows"], dict):
            raise ValueError("Invalid Windows setup profile")
        if meta["windows"].get("profile") != "tiny11":
            required.add(WINDOWS[1])
    if meta.get("macos") is not None:
        required.add(mac_path(meta["macos"]))
    if files != required or desktop != (files == set(BOOT)):
        raise ValueError("Use a combined source CD and a desktop-only replacement")


def settings(cd):
    if cd.meta.get("windows") is not None:
        _, data, opts = cd.windows(cd.section(WINDOWS[0])[1])
        if data is not None and data != volume(answer(opts["index"], opts["locale"], opts["slim"])):
            raise ValueError("The original Windows answer volume is not reproducible")
    if cd.meta.get("macos") is not None:
        meta = cd.meta["macos"]
        name = mac_path(meta)
        region, sha = cd.section(name)
        if name == intel_media.INTEL:
            intel_media.check(meta, region.length, sha)
            with Archive(cd.stream, region) as stream:
                intel_media.probe(stream, region.length)
        elif meta.get("sha256") != sha or meta.get("bytes") != region.length:
            raise ValueError("Mismatched Apple restore metadata")


def inspect_product(path, meta):
    with Disc(path) as cd:
        if cd.meta != meta:
            raise ValueError("Output manifest differs from the intended desktop and installers")
        layout(cd.meta, False)
        settings(cd)
        return cd.verify_image(lambda key: print(f"Verifying {key}…", flush=True))


def replace_windows(meta, cmd, path, verified):
    # Tiny11 owns its answer file. Do not retain the old setup USB or
    # apply a second cleanup pass to the exported image.
    if WINDOWS[1] in meta["files"]:
        cmd.extend(["-rm", "/" + WINDOWS[1], "--"])
        del meta["files"][WINDOWS[1]]
    cmd.extend(["-map", str(path.absolute()), "/" + WINDOWS[0]])
    meta["files"][WINDOWS[0]] = {"bytes": verified["bytes"], "sha256": verified["iso_sha256"]}
    meta["windows"] = {"boot": "separate-guest", "index": 1, "locale": verified["locale"],
                       "slim": False, "profile": "tiny11"}


def compose(source, base, folder, product, tiny11=None):
    layout(source.meta, False)
    layout(base.meta, True)
    settings(source)
    meta = copy.deepcopy(source.meta)
    # Capabilities belong to the replacement desktop. Do not retain flags
    # from a newer source when installing an older desktop or vice versa.
    for key in ("desktop_mode", "guest_media", "app_media", "fresh_media", "intel_media"):
        meta.pop(key, None)
        if key in base.meta:
            meta[key] = copy.deepcopy(base.meta[key])
    cmd = ["xorriso", "-no_rc", "-abort_on", "FAILURE", "-return_with", "FAILURE", "32",
           "-indev", "stdio:" + str(source.path), "-outdev", "stdio:" + str(product), "-overwrite", "on",
           "-compliance", "iso_9660_level=3", "-stdio_sync", "end"]
    limit = {"boot/kernel.bin": 2 << 20, "boot/guest.bin": 320 << 20, "boot/grub/grub.cfg": 1 << 20}
    for key in BOOT:
        entry = folder / Path(key).name
        section, _ = base.section(key)
        if section.length > limit[key]:
            raise ValueError("Desktop file exceeds lab limits")
        with entry.open("xb") as out:
            base.verify(key, out)
        meta["files"][key] = base.meta["files"][key]
        cmd.extend(["-map", str(entry), "/" + key])
    if base_probe(folder / "kernel.bin", folder / "guest.bin"):
        raise ValueError("Use a standard desktop CD")
    if tiny11:
        replace_windows(meta, cmd, *tiny11)
    manifest = folder / "manifest.json"
    manifest.write_text(json.dumps(meta, indent=2))
    cmd.extend(["-map", str(manifest), "/manifest.json",
                "-boot_image", "any", "replay", "-commit", "-end"])
    print("Writing a new bootable CD" + (" with Tiny11…" if tiny11 else " with the existing installers…"),
          flush=True)
    subprocess.run(cmd, check=True)
    source.unchanged()
    base.unchanged()
    return meta


def refresh(old, old_sha, desktop, desktop_sha, output, *, tiny11_iso=None, tiny11_report=None):
    if (tiny11_iso is None) != (tiny11_report is None):
        raise ValueError("Supply both --tiny11-iso and --tiny11-report")
    output = output.absolute()
    if output.suffix.lower() != ".iso" or output.exists() or output.is_symlink():
        raise ValueError("Choose a new ISO path")
    with Disc(old) as source, Disc(desktop) as base:
        layout(source.meta, False)
        layout(base.meta, True)
        required = source.identity.st_size + 2 * base.identity.st_size + (128 << 20)
        tiny11 = None
        if tiny11_iso:
            from windows.slim.tiny11 import verify
            print("Checking the Tiny11 build report and DVD…", flush=True)
            verified = verify(tiny11_iso, tiny11_report)
            print("Tiny11 DVD SHA-256", verified["iso_sha256"], flush=True)
            for warning in verified["warnings"]:
                print("Builder warning", warning, flush=True)
            tiny11 = tiny11_iso, verified
            original_bytes = source.section(WINDOWS[0])[0].length if WINDOWS[0] in source.meta["files"] else 0
            required += verified["bytes"] - original_bytes
        if shutil.disk_usage(output.parent).free < required:
            raise ValueError("Not enough space for the refreshed ISO and desktop staging files")
        pin(base, desktop_sha)
        pin(source, old_sha)
        with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
            folder = Path(tmp)
            product = folder / "new.iso"
            meta = compose(source, base, folder, product, tiny11)
            product.chmod(0o600)
            digest = inspect_product(product, meta)
            source.unchanged()
            base.unchanged()
            # A late destination collision cannot replace another user's file.
            os.link(product, output)
    print(f"{digest}  {output.name}", flush=True)
    return digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--source-sha256", required=True)
    parser.add_argument("--base-iso", type=Path, required=True)
    parser.add_argument("--base-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--tiny11-iso", type=Path, help="replace the Windows DVD with a local Tiny11 build")
    parser.add_argument("--tiny11-report", type=Path, help="matching Tiny11 Builder job report.json")
    args = parser.parse_args()
    refresh(args.source, args.source_sha256, args.base_iso, args.base_sha256, args.output,
            tiny11_iso=args.tiny11_iso, tiny11_report=args.tiny11_report)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
