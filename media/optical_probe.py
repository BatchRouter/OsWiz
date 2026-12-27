"""Expose only the embedded Windows ISO to an explicit, read-only KernelWiz probe."""
import json
from pathlib import Path


def options(parser):
    parser.add_argument("--optical-iso", type=Path, help="Local OsWiz ISO containing windows/setup.iso")
    parser.add_argument("--loader-sha256", help="Trusted digest of the x64 EFI file on that DVD")


def prepare(args, probe):
    if args.optical_iso is None and args.loader_sha256 is None:
        return [], None
    if not probe or not (args.optical_iso and args.loader_sha256):
        raise ValueError("Pair --optical-iso with --loader-sha256 in a firmware probe")
    from disc import Disc
    from windows.optical import inventory
    with Disc(args.optical_iso, allow_probe=True) as cd:
        region, _ = cd.section("windows/setup.iso")
        info = inventory(cd.stream, region)
        if region.length % 2048 or info["fat_bytes"] > 1_474_560:
            raise ValueError("DVD exceeds the KernelWiz optical profile")
        if info["sha256"] != args.loader_sha256.lower():
            raise ValueError("Unexpected x64 EFI loader SHA-256")
        cd.unchanged()
        drive = {"driver": "raw", "node-name": "kwdvd", "read-only": True,
                 "offset": region.start, "size": region.length,
                 "file": {"driver": "file", "filename": str(cd.path), "read-only": True}}
    expected = ("KW_OPTICAL_OK catalog={catalog_lba} lba={efi_lba} bytes={bytes} crc32={crc32}").format(**info)
    return ["-blockdev", json.dumps(drive, separators=(",", ":")),
            "-device", "ide-cd,drive=kwdvd,bus=ide.1,unit=1",
            "-fw_cfg", "name=opt/oswiz/cdprobe,string=OSWIZDVD"], expected
