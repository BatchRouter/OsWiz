"""Install Tiny11 automatically in RAM inside OsWiz, then start the offline app preview."""
import argparse
from contextlib import nullcontext
import ctypes
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace

import deploy_new
import direct_desktop
import installed_apps
import optical
import setup_host
import whpx
from refresh import layout


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--install-in-ram", required=True, action="store_true",
                        help="Create a disposable installation with automatic Audit Mode administrator sign-in")
    for key in ("iso", "tools", "helper"):
        parser.add_argument("--" + key, required=True, type=Path)
        parser.add_argument("--" + key + "-sha256", required=True)
    parser.add_argument("--driver", required=True, type=Path)
    parser.add_argument("--dvd-sha256", required=True)
    parser.add_argument("--desktop-iso", type=Path)
    parser.add_argument("--desktop-sha256")
    args = parser.parse_args(argv)
    if bool(args.desktop_iso) != bool(args.desktop_sha256):
        parser.error("Provide both the separate desktop and its SHA-256, or neither")
    return args


def memory():
    status = (ctypes.c_ulonglong * 8)()
    status[0] = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise OSError("Cannot check available memory")
    if min(status[2], status[4]) < (direct_desktop.FRESH_MIB + 2560) << 20:
        raise ValueError("Allow 19 GiB of available RAM and commit capacity before testing")


def verify_source(cd, args):
    whpx.verified_desktop(cd, args)
    layout(cd.meta, False)
    region, answer, opts = cd.windows(args.dvd_sha256)
    if (answer or cd.meta.get("macos", {}).get("profile") != "intel-efi"
            or cd.meta.get("desktop_mode") != "kernelwiz-handoff-v1"):
        raise ValueError("Use the combined Tiny11 and Intel EFI handoff DVD without extra answer files")
    deploy_new.verify_profile(opts)
    optical.inventory(cd.stream, region, require_bios=True)


def run(args):
    if sys.platform != "win32" or not args.install_in_ram:
        raise ValueError("Select --install-in-ram on a WHPX host")
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64.exe"))
    if not qemu:
        raise ValueError("Select a trusted QEMU with WHPX")
    memory()
    tools = installed_apps.tools_image(args.tools, args.tools_sha256)
    print("New offline Tiny11 installation in RAM. Automatic temporary Administrator sign-in. "
          "Test data only. Closing the VM discards the entire installation.", flush=True)
    with whpx.Disc(args.iso) as cd, tempfile.TemporaryDirectory(prefix="ow-ram-") as tmp:
        verify_source(cd, args)
        with (whpx.Disc(args.desktop_iso) if args.desktop_iso else nullcontext(cd)) as boot:
            if boot is not cd:
                layout(boot.meta, True)
                whpx.verified_desktop(boot, SimpleNamespace(iso_sha256=args.desktop_sha256))
                if any(boot.meta["files"][k] != cd.meta["files"][k]
                       for k in ("boot/kernel.bin", "boot/grub/grub.cfg")):
                    raise ValueError("The boot CD must use the same KernelWiz and GRUB configuration")
            folder = Path(tmp) / "vm"
            data = dict(name="OsWiz Lab", locale="en-US", keyboard="en-US", timezone="UTC")
            marker = deploy_new.stage_files(folder, args, data, None, preview=True)
            if len(marker) != 32 or not all(b in b"0123456789abcdef" for b in marker):
                raise ValueError("Invalid one-time disk marker")
            with (folder / "once.bin").open("xb") as file:
                file.write(marker + bytes(4096 - len(marker)))
            cd.unchanged()
            boot.unchanged()
            memory()
            with direct_desktop.process(qemu, boot, folder, folder / "desktop.log",
                                        local_display=True, fresh=(cd, folder, tools)) as (desktop, _):
                setup_host.wait_shell(desktop)
                cd.unchanged()
                if any(error in desktop.transcript() for error in (
                        "OW_LINUX_SESSION_ERROR", "OW_LINUX_CONTROL_ERROR", "OW_LINUX_MANAGER_FAILED")):
                    raise RuntimeError("The RAM installation or app session failed")


if __name__ == "__main__":
    try:
        run(arguments())
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(str(error))
