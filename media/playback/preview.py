"""Run the pinned Linux VLC disc without any guest disk, share or network."""
import argparse
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time

MEDIA = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(MEDIA), str(MEDIA / "windows")]
import direct
import preview_locks
import whpx


def command(qemu, cd):
    return [qemu, "-no-user-config", "-nodefaults", "-no-reboot", "-machine", "q35",
            "-accel", "whpx", "-cpu", "host", "-smp", "6", "-m", "4096", "-nic", "none",
            "-display", "sdl", "-name", "OsWiz 1080p - VLC", "-monitor", "none", "-S",
            "-device", "VGA", "-serial", "file:desktop.log", "-boot", "order=d,strict=on",
            *whpx.optical(cd.path, 0, cd.identity.st_size)]


def events(log):
    with log.open("rb") as stream:
        lines = stream.read(1 << 20).decode("ascii", "ignore").splitlines()
    return [line for line in lines if re.fullmatch(
        r"(?:KW_HANDOFF_LINUX entry=0x[0-9a-f]+ initrd=\d+ e820=\d+|KWL_MAPPED ShellWiz Desktop|"
        r"OW_DIRECT_DISPLAY 1920x1080|OW_DIRECT_READY|"
        r"OW_VLC_[A-Z_]+(?: status=\d+)?|KWL_DESKTOP_FAIL|"
        r"(?:DONE|FAIL reason=[a-z_]+) decoded=\d+ displayed=\d+ lost=\d+ elapsed_ms=\d+)", line)]


def preview(path, digest):
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64.exe"))
    if not qemu or os.name != "nt":
        raise RuntimeError("Set QEMU to a Windows build with WHPX and SDL")
    with preview_locks.locked_file(path.absolute()) as pinned, direct.Disc(pinned) as cd, \
            tempfile.TemporaryDirectory(prefix="owvlc-") as tmp:
        print("Verifying the read-only playback ISO...", flush=True)
        if (cd.verify_image() != digest or cd.meta["profile"] != "ShellWiz"
                or cd.meta.get("desktop_mode") != direct.MODE
                or set(cd.meta["files"]) != {direct.KERNEL, direct.GUEST, direct.CONFIG}):
            raise ValueError("Unexpected ShellWiz playback ISO")
        folder, log = Path(tmp), Path(tmp) / "desktop.log"
        with whpx.process(command(qemu, cd), folder, log, "VLC desktop", interactive=True) as (session, timer):
            devices = [d for d in session.request("query-block") if d.get("inserted")]
            if (len(devices) != 1 or not devices[0]["inserted"]["ro"]
                    or devices[0]["inserted"]["image"]["virtual-size"] != cd.identity.st_size):
                raise ValueError("Expected one read-only CD")
            session.request("cont")
            timer.cancel()
            print("Booting OsWiz. VLC will play once. Close the VM window to exit.", flush=True)
            count = 0
            while session.vm.poll() is None:
                if log.is_file():
                    seen = events(log)
                    for line in seen[count:]:
                        print(line, flush=True)
                    count = len(seen)
                time.sleep(.25)
            if session.vm.returncode:
                raise RuntimeError("Playback VM exited unexpectedly")
        cd.unchanged()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("iso", type=Path)
    parser.add_argument("sha256")
    args = parser.parse_args()
    preview(args.iso, args.sha256)
