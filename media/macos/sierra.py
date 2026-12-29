"""Convert the one tested local Sierra installer into a temporary Intel disc.

Only the user's selected media and a locally provisioned tool directory are
read. Nothing is mounted or installed. All guest files stay in a private job.
"""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import tempfile

from macos import recovery_iso
from windows import setup_state


INSTALLER = "c793c9aae9b59302b4b01a52aad387d7e4873cf00c48352afc1ffcc826cb0208"
# 7-Zip 26.06 x64. Both files are copied to a clean directory before use.
TOOLS = {
    "7z.exe": (574464, "dc0493429fe28136fcb177a0e77c9875cbb3b0bff5f2f8eeba4df302e98cef76"),
    "7z.dll": (1897984, "500db9eb17f3c21b729ba41dd02ecfe1823da05028c7e4ba129084cc74cc364e"),
    "OpenHfsPlus.efi": (40960, recovery_iso.HFS_SHA),
}
FILES = {
    "InstallOS.dmg": (5007882126, INSTALLER),
    "InstallOS.pkg": (5011164004, "cf4406492ec1d8b6109f6f4c976390eba52718e6c0466eaef2fa752d4dbe9957"),
    "InstallESD.dmg": (4996118951, "15135a01cf4407444dd830d957ad2064268f6f5a9063c6f87debac161f1be1d1"),
    "BaseSystem.dmg": (482075478, "af3bb4ea49ffb330a66bbce511c530afc0df20e490387f08c42b62845a9f729d"),
    "BaseSystem.chunklist": (1948, "6f79d40cecd8015075840a9c34ea24aa5d7d553ef46736931615f728240e1a68"),
    "4.hfs": (recovery_iso.BASE_SIZE, recovery_iso.BASE_SHA),
}
MIN_SPACE = 11 << 30


def configuration(*, console=False):
    path = os.environ.get("OSWIZ_SIERRA_CONSOLE_TOOLS" if console else "OSWIZ_SIERRA_TOOLS", "")
    pin = os.environ.get("OSWIZ_RECOVERY_CONSOLE_SHA256" if console else "OSWIZ_RECOVERY_SHA256", "")
    if (not path or not Path(path).is_absolute() or not Path(path).is_dir()
            or not re.fullmatch(r"[a-fA-F0-9]{64}", pin)):
        if console:
            raise ValueError("Sierra recovery shell needs a configured console loader and digest.")
        raise ValueError("Sierra tools missing. Use a configured local kit or supply an Intel ISO.")
    return Path(path), pin.lower()


def verified(path, spec, *, copy=None):
    """Hash the exact bytes staged for the next step. Never follow input links."""
    size, pin = spec
    before = path.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size != size:
        raise ValueError(f"Unexpected size or linked Sierra input: {path.name}")
    sha = hashlib.sha256()
    with path.open("rb") as src:
        if not os.path.samestat(before, os.fstat(src.fileno())):
            raise ValueError("Sierra input was replaced")
        left = size
        while left:
            buf = src.read(min(left, 4 << 20))
            if not buf:
                raise ValueError("Truncated Sierra input")
            sha.update(buf)
            if copy is not None:
                copy.write(buf)
            left -= len(buf)
        if src.read(1) or sha.hexdigest() != pin:
            raise ValueError(f"Sierra SHA-256 mismatch: {path.name}")


def stage(path, dest, spec):
    with dest.open("xb") as target:
        verified(path, spec, copy=target)


def extract(job, archive, members, options=()):
    # Fixed names only. The HFS container can have resource forks, so use
    # file output rather than concatenating alternate streams via stdout.
    args = [str(job / "7z.exe"), "e", "-aos", "-bsp0", "-bd", *options,
            "-o" + str(job), "--", archive, *members]
    result = subprocess.run(args, cwd=job, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=900,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise ValueError(f"7-Zip could not extract {archive} (exit {result.returncode})")
    for item in members:
        name = item.split("\\")[-1]
        verified(job / name, FILES[name])


def check_chunks(table, stream):
    """Check all chunk digests. This is separate from publisher authentication."""
    if len(table) != 1948 or struct.unpack_from("<4sI4B3Q", table) != (
            b"CNKL", 36, 1, 1, 1, 0, 46, 36, 1692):
        raise ValueError("Unexpected Sierra chunk table")
    for pos in range(36, 1692, 36):
        n, pin = struct.unpack_from("<I32s", table, pos)
        if not 0 < n <= 16 << 20 or recovery_iso.digest(stream, n) != pin.hex():
            raise ValueError("Sierra recovery chunk mismatch")
    if stream.read(1):
        raise ValueError("Unexpected trailing Sierra recovery data")


def convert(dmg, tools, loader_pin, job):
    print("Sierra 1/5 · Verifying private tools and the original installer", flush=True)
    for name, spec in TOOLS.items():
        stage(tools / name, job / name, spec)
    loader = job / "recovery.efi"
    size = (tools / loader.name).lstat().st_size
    if not 0 < size <= 1 << 20:
        raise ValueError("Unexpected EFI loader size")
    stage(tools / loader.name, loader, (size, loader_pin))
    stage(dmg, job / "InstallOS.dmg", FILES["InstallOS.dmg"])

    print("Sierra 2/5 · Reading the installer package", flush=True)
    extract(job, "InstallOS.dmg", ["InstallOS.pkg"], ("-r",))
    (job / "InstallOS.dmg").unlink()
    extract(job, "InstallOS.pkg", ["InstallESD.dmg"], ("-r",))
    (job / "InstallOS.pkg").unlink()

    print("Sierra 3/5 · Checking the restore image and every recovery chunk", flush=True)
    extract(job, "InstallESD.dmg", [r"OS X Install ESD\BaseSystem.dmg",
                                    r"OS X Install ESD\BaseSystem.chunklist"])
    (job / "InstallESD.dmg").unlink()
    with (job / "BaseSystem.dmg").open("rb") as stream:
        check_chunks((job / "BaseSystem.chunklist").read_bytes(), stream)

    print("Sierra 4/5 · Verifying the original HFS+ volume", flush=True)
    extract(job, "BaseSystem.dmg", ["4.hfs"], ("-tdmg",))
    print("Sierra 5/5 · Assembling the read-only Intel recovery disc", flush=True)
    disc = job / "Recovery.iso"
    pin = recovery_iso.build(job / "4.hfs", loader, loader_pin, job / "OpenHfsPlus.efi", disc)
    (job / "4.hfs").unlink()
    return disc, pin


@contextmanager
def prepare(dmg, pin, parent):
    if dmg.suffix.lower() != ".dmg" or not isinstance(pin, str) or pin.lower() != INSTALLER:
        raise ValueError("Only the tested Intel Sierra InstallOS.dmg is supported")
    tools, loader_pin = configuration()
    if shutil.disk_usage(parent).free < MIN_SPACE:
        raise ValueError("Sierra preparation needs 11 GiB free on the output drive")
    with tempfile.TemporaryDirectory(dir=parent, prefix=".oswiz-sierra-") as tmp:
        job = Path(tmp) / "job"
        setup_state._mkdir(job)
        if not setup_state._private(job, True):
            raise ValueError("Choose a private local output directory for Sierra")
        yield convert(dmg, tools, loader_pin, job)
