"""Preview a verified Windows DVD inside ShellWiz on a Windows WHPX host."""
import argparse
from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import boot
import uefi
from disc import Disc
from integration.native_windows import Session, pinned


def machine(qemu):
    """Firmware and guest hardware shared by the installer and installed VM."""
    return [qemu, "-no-user-config", "-nodefaults", "-no-reboot", "-nic", "none",
            "-monitor", "none", "-serial", "none", "-machine", "q35", "-accel", "whpx",
            "-cpu", "host", "-smp", "4", "-m", "4096", "-device", "VGA",
            "-drive", "if=pflash,unit=0,format=raw,readonly=on,file=code.fd",
            "-drive", "if=pflash,unit=1,format=raw,file=vars.fd"]


def optical(dvd, offset, length):
    raw = {"driver": "raw", "node-name": "dvd", "read-only": True, "offset": offset, "size": length,
           "file": {"driver": "file", "filename": str(dvd.absolute()), "read-only": True}}
    return ["-blockdev", json.dumps(raw), "-device", "ide-cd,bus=ide.2,drive=dvd,id=setup"]


def setup(qemu, dvd, offset, length):
    """Diskless DVD boot. QEMU connects directly to the desktop's private socket."""
    return machine(qemu) + optical(dvd, offset, length) + [
        "-boot", "order=d", "-display", "none", "-vnc", "unix:windows.sock,reverse=on"]


@contextmanager
def process(command, folder, serial, name, *, interactive=False):
    flags = 0
    if interactive and os.name == "nt" and (os.cpu_count() or 1) >= 8:
        # A four-vCPU test VM can otherwise starve behind parallel builds.
        # Only the new child gets this priority, never an existing process.
        flags = subprocess.ABOVE_NORMAL_PRIORITY_CLASS
    # Windows can leave QEMU's anonymous snapshot files behind after a
    # forced exit. Scope temporary storage to this child and reap it before
    # cleaning the directory. Never search or clean the host temp folder.
    with tempfile.TemporaryDirectory(prefix="qemu-", dir=Path(folder).absolute()) as scratch, \
            subprocess.Popen([*command, "-qmp", "stdio"], cwd=folder, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, creationflags=flags,
                             env=dict(os.environ, TMPDIR=scratch, TEMP=scratch, TMP=scratch)) as vm:
        watchdog = threading.Timer(650, vm.kill)
        watchdog.start()
        try:
            hello = vm.stdout.readline()
            if not hello or "QMP" not in json.loads(hello):
                raise RuntimeError(f"Unable to start {name}")
            session = Session(vm, serial)
            session.request("qmp_capabilities")
            yield session, watchdog
        finally:
            watchdog.cancel()
            if vm.poll() is None:
                vm.terminate()
                try:
                    vm.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    vm.kill()
                    vm.wait()
            # BufferedWriter.close retries any interrupted QMP flush. Once
            # the child is reaped that retry can only hit the closed pipe.
            # Do not let Popen.__exit__ mask the actual VM exit status.
            try:
                vm.stdin.close()
            except OSError as exc:
                if vm.returncode is None or exc.errno not in (errno.EPIPE, errno.EINVAL):
                    raise


def verified_desktop(cd, args):
    """Verify every byte of the boot CD. Return the original enrollment digest."""
    digest = cd.verify_image(lambda k: print(f"Checking {k}", flush=True))
    if args.iso_sha256.lower() != digest:
        raise ValueError("Unexpected OsWiz ISO digest")
    original = getattr(args, "install_sha256", None)
    if original is None:
        return digest
    files = {"boot/kernel.bin", "boot/guest.bin", "boot/grub/grub.cfg"}
    if (cd.meta["profile"] != "ShellWiz" or set(cd.meta["files"]) != files
            or cd.meta.get("windows") is not None or cd.meta.get("macos") is not None):
        raise ValueError("Expected the standalone ShellWiz desktop CD")
    if not re.fullmatch("[0-9a-fA-F]{64}", original) or digest == original.lower():
        raise ValueError("Expected the original combined installation ISO digest")
    return original.lower()


def run(args):
    if getattr(args, "setupwiz", False):
        from setup_host import validate_options
        validate_options(args)
    elif any(getattr(args, name, False) for name in
             ("state", "resume", "control", "mac_feed", "check_profile", "deploy_new",
              "disk_only", "install_sha256", "helper", "helper_sha256", "driver")):
        raise ValueError("Guest session options require --setupwiz")
    if sys.platform != "win32":
        raise ValueError("This preview requires a Windows WHPX host")
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64.exe"))
    if not qemu:
        raise ValueError("Set QEMU to a Windows build with WHPX and VNC")
    if args.evidence:
        args.evidence = args.evidence.absolute()
        args.evidence.mkdir(mode=0o700)
    print("Checking OsWiz boot media…", flush=True)
    with Disc(args.iso) as cd, tempfile.TemporaryDirectory(prefix="oswiz-whpx-") as tmp:
        verified_desktop(cd, args)
        standalone = getattr(args, "install_sha256", None) is not None
        opts = None
        if standalone:
            dvd, offset, length = None, 0, 0
            print("Verified standalone desktop. Windows uses its saved disk.", flush=True)
        elif args.dvd:
            dvd = pinned(args.dvd, args.dvd_sha256)
            offset, length = 0, dvd.stat().st_size
            print("External DVD control", flush=True)
        else:
            region, answer, opts = cd.windows(args.dvd_sha256)
            if answer is not None or opts.get("profile") != "tiny11":
                raise ValueError("Expected the combined Tiny11 profile")
            dvd, offset, length = cd.path, region.start, region.length
            print(f"Embedded Tiny11 DVD offset={offset} length={length}", flush=True)
        if not standalone and (not length or length % 2048):
            raise ValueError("Expected an optical image")
        folder = Path(tmp)
        handoff = cd.meta.get("desktop_mode") == "kernelwiz-handoff-v1"
        if handoff:
            if not getattr(args, "setupwiz", False) or args.evidence:
                raise ValueError("Use the interactive SetupWiz launcher for a handoff CD")
            import setup_state
            folder = folder / "vm"
            setup_state._mkdir(folder)
            if not setup_state._private(folder, True) or len(str(folder / "windows.sock").encode()) >= 108:
                raise ValueError("Use a short, private local temporary directory")
        flash = uefi.firmware(args.ovmf, reader="preview")
        split = uefi.READER_FIRMWARE[0][1]
        (folder / "vars.fd").write_bytes(flash[:split])
        (folder / "code.fd").write_bytes(flash[split:])
        serial = folder / "desktop.log"
        if handoff:
            import direct_desktop
            from setup_host import serve
            with direct_desktop.process(str(Path(qemu).absolute()), cd, folder, serial,
                                        installer=True) as (desktop, _):
                serve(args, desktop, None, folder, serial, qemu, dvd, offset, length,
                      opts, panel=desktop.panel)
            # Closing the viewer can interrupt a pending SetupWiz request.
            # Always finish here, even if the context handled a pipe reset.
            return
        cmd = boot.machine(qemu, cd.path, Path("windows.sock"), headless=args.evidence is not None)
        cmd[cmd.index("-serial") + 1] = "file:desktop.log"
        with process(cmd, folder, serial, "desktop") as (desktop, desktop_timer):
            text = desktop.wait(lambda s: "KWL_CONSOLE_OPEN windows" in s, 450)
            boot.verify(text.splitlines())
            cd.unchanged()
            if getattr(args, "setupwiz", False):
                from setup_host import serve
                return serve(args, desktop, desktop_timer, folder, serial, qemu, dvd, offset,
                             length, opts)
            print("Desktop ready under KernelWiz (TCG). Starting diskless Windows (WHPX).", flush=True)
            with process(setup(qemu, dvd, offset, length), folder, serial, "Windows") as (windows, win_timer):
                start = time.monotonic()
                for second in range(1, 106):
                    if desktop.vm.poll() is not None:
                        if args.evidence:
                            raise RuntimeError("Desktop ended early")
                        return
                    if windows.vm.poll() is not None:
                        raise RuntimeError("Windows stopped before preview finished")
                    time.sleep(max(0, start + second - time.monotonic()))
                    if second <= 15:
                        # UEFI's optical boot prompt. Never send an approval or account key.
                        windows.request("send-key", keys=[{"type": "qcode", "data": "f9"}])
                    if second in (15, 35, 65, 105):
                        reads = sum(x["stats"]["rd_bytes"] for x in windows.request("query-blockstats"))
                        print(f"WHPX seconds={second} reads={reads}", flush=True)
                        if args.evidence:
                            for name, guest in (("windows", windows), ("desktop", desktop)):
                                path = args.evidence / f"{name}-{second}.png"
                                guest.request("screendump", filename=str(path), format="png")
                    if not args.evidence and second >= 15:
                        break
                if args.evidence:
                    transcript = desktop.transcript()
                    shutil.copyfile(serial, args.evidence / "desktop.log")
                    if "KWL_CONSOLE_RX windows" not in transcript or reads < 1 << 20:
                        raise RuntimeError("No Windows display data or DVD reads")
                    print("Display traffic confirmed. Inspect both frames to identify the Setup screen.")
                    return
                desktop_timer.cancel()
                win_timer.cancel()
                while desktop.vm.poll() is None and windows.vm.poll() is None:
                    time.sleep(.5)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--iso", type=Path, required=True, help="trusted desktop or combined Tiny11 ISO")
    parser.add_argument("--iso-sha256", required=True, help="whole OsWiz ISO digest")
    parser.add_argument("--dvd", type=Path, help="explicit external DVD control instead of the embedded Tiny11 DVD")
    parser.add_argument("--dvd-sha256", required=True)
    parser.add_argument("--ovmf", type=Path, required=True)
    parser.add_argument("--setupwiz", action="store_true", help="use the SetupWiz guest CD and private preview channel")
    parser.add_argument("--state", type=Path, help="host-selected private directory for a new saved Windows VM")
    parser.add_argument("--resume", action="store_true", help="reuse --state without attaching an answer USB")
    parser.add_argument("--deploy-new", action="store_true",
                        help="Apply Tiny11 inside WinPE only after Install is chosen in SetupWiz")
    parser.add_argument("--helper", type=Path, help="private Windows PE deployment helper")
    parser.add_argument("--helper-sha256", help="trusted SHA-256 of that deployment helper")
    parser.add_argument("--driver", type=Path, help="directory with the pinned vioserial driver files")
    parser.add_argument("--disk-only", action="store_true", help="resume without any Windows setup media")
    parser.add_argument("--install-sha256", help="original combined ISO digest for disk-only resume from a standalone desktop CD")
    parser.add_argument("--control", action="store_true", help="let the user open Windows controls inside SetupWiz")
    parser.add_argument("--mac-feed", action="store_true", help="read the Mac installer's private feed from standard input")
    parser.add_argument("--check-profile", action="store_true", help="disposable test profile with evidence and no approvals")
    parser.add_argument("--evidence", type=Path, help="capture both displays headlessly to a new directory and exit")
    try:
        run(parser.parse_args())
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
