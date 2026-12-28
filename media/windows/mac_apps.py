"""View selected Mac windows in a diskless ShellWiz desktop on Windows."""
import argparse
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import threading

import whpx
import setup_state
from integration.macwindows import bridge
from setup_host import cable

PORT = Path("macos.sock")


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--iso", type=Path, required=True)
    parser.add_argument("--iso-sha256", required=True)
    parser.add_argument("--inside-oswiz", action="store_true", required=True)
    parser.add_argument("--mac-apps", action="store_true", required=True)
    return parser.parse_args(argv)


def desktop_command(qemu, iso, display="gtk"):
    cmd = whpx.boot.machine(qemu, iso, mac_link=PORT, mac_apps=True)
    cmd[cmd.index("-serial") + 1] = "file:desktop.log"
    return [*cmd, "-display", display]


def display(desktop, channel, source):
    # Validate even a direct pipe without receive.py. An EOF between complete
    # records is only a clean shutdown if every window was retired.
    active = set()
    for data, marker in bridge.records(source):
        header = bridge.HEADER.unpack_from(data)
        if header[-1] == 4:
            active.remove(header[2])
        else:
            active.add(header[2])
        channel.sendall(data)
        bridge.wait_for(desktop, marker, 120)
    if active:
        raise EOFError("Mac feed ended before all windows closed")


def watch(desktop, channel, source):
    # A quiet provider must not keep the process alive after the user closes
    # the desktop. Keep the blocking read off the interpreter's stdin buffer.
    reader = os.fdopen(os.dup(source.fileno()), "rb")
    errors = []

    def forward():
        try:
            with reader:
                display(desktop, channel, reader)
        except Exception as error:
            errors.append(error)

    worker = threading.Thread(target=forward, name="Mac app windows", daemon=True)
    worker.start()
    while worker.is_alive() and desktop.vm.poll() is None:
        worker.join(.25)
    status = desktop.vm.poll()
    if status:
        raise RuntimeError(f"ShellWiz desktop exited with status {status}")
    if status is None and errors:
        raise errors[0]


def run(args, source):
    if sys.platform != "win32" or not stat.S_ISFIFO(os.fstat(source.fileno()).st_mode):
        raise ValueError("Use a dedicated WZM1 binary pipe on Windows")
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64.exe"))
    if not qemu:
        raise ValueError("Set QEMU to the Windows executable")
    with whpx.Disc(args.iso) as cd, tempfile.TemporaryDirectory(prefix="ow-mac-") as tmp:
        whpx.verified_desktop(cd, args)
        files = {"boot/kernel.bin", "boot/guest.bin", "boot/grub/grub.cfg"}
        if (cd.meta["profile"] != "ShellWiz" or set(cd.meta["files"]) != files
                or cd.meta.get("windows") is not None or cd.meta.get("macos") is not None):
            raise ValueError("Expected the standalone ShellWiz desktop CD")
        folder = Path(tmp) / "vm"
        setup_state._mkdir(folder)
        if not setup_state._private(folder, True):
            raise ValueError("Expected a private socket directory")
        if len(str(folder / PORT).encode("utf-8")) >= 108:
            raise ValueError("Choose a shorter local temporary directory")
        cmd = desktop_command(str(Path(qemu).absolute()), cd.path)
        with whpx.process(cmd, folder, folder / "desktop.log", "desktop") as (desktop, timer):
            text = bridge.wait_for(desktop, "KWL_MAC_VIEWER_WZM1", 450)
            whpx.boot.verify(text.splitlines())
            bridge.wait_for(desktop, "KWL_CONSOLE_OPEN macos", 60)
            cd.unchanged()
            timer.cancel()
            with cable(folder / PORT) as channel:
                channel.settimeout(120)
                print("WZM1 viewer ready. Close the ShellWiz desktop to stop viewing.", flush=True)
                watch(desktop, channel, source)


if __name__ == "__main__":
    try:
        run(arguments(), sys.stdin.buffer)
    except (OSError, EOFError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(f"Mac app viewer stopped. {exc}")
