"""Run an installed Windows lab VM and publish guest app windows to the OsWiz desktop."""
import argparse
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time

import whpx
import setup_state
from integration.guest_bridge import exchange
from integration.macwindows import bridge as mac
from setup_host import cable


def tools_image(path, digest):
    if path is None and digest is None:
        return None
    if not path or not digest or path.suffix.lower() != ".iso":
        raise ValueError("Provide both --tools and --tools-sha256 for the optional tools ISO")
    image = whpx.pinned(path, digest)
    if image.stat().st_size % 2048:
        raise ValueError("Expected a sector-aligned tools ISO")
    with image.open("rb") as stream:
        stream.seek(16 * 2048)
        pvd = stream.read(2048)
    if pvd[:7] != b"\x01CD001\x01" or pvd[40:72].rstrip() != b"OSWIZTOOLS":
        raise ValueError("Expected the private OSWIZTOOLS CD")
    return image


def windows_command(qemu, state, tools, display="gtk"):
    # Reuse the installer VM's hardware and firmware layout, stopping before
    # its DVD, boot order, headless display and reverse VNC connection.
    base = whpx.setup(qemu, tools or state.disk, 0, tools.stat().st_size if tools else 0)
    dvd = base.index("-blockdev")
    cmd = base[:dvd]
    cmd.remove("-no-reboot")
    cmd[cmd.index("if=pflash,unit=1,format=raw,file=vars.fd")] = state.drive("variables")
    cmd.extend(["-S", "-display", display, "-name", "OsWiz - Windows lab VM", "-boot", "order=c,strict=on",
                "-drive", state.drive("disk"), "-device", "ide-hd,bus=ide.0,drive=test",
                "-device", "qemu-xhci",
                "-device", "virtio-serial-pci,id=wzfbus",
                "-chardev", "socket,id=wzf,path=provider.sock,server=on,wait=off",
                "-device", "virtserialport,bus=wzfbus.0,chardev=wzf,name=org.oswiz.windows.0"])
    if tools:
        # Only the explicitly pinned tools CD. No Setup media or answer USB.
        cmd.extend(base[dvd:base.index("-boot")])
    return cmd


def desktop_command(qemu, iso, display="gtk", *, mac_apps=False):
    cmd = whpx.boot.machine(qemu, iso, Path("windows.sock"), windows_apps=True,
                            mac_link=Path("macos.sock") if mac_apps else None, mac_apps=mac_apps)
    cmd.extend(["-display", display])
    cmd[cmd.index("-serial") + 1] = "file:desktop.log"
    return cmd


def mac_ready(desktop):
    mac.wait_for(desktop, "KWL_MAC_VIEWER_WZM1", 45)
    mac.wait_for(desktop, "KWL_CONSOLE_OPEN macos", 45)


@contextmanager
def mac_view(desktop, folder, source):
    """A trusted, view-only WZM1 pipe can coexist with Windows app windows."""
    if source is None:
        yield
        return
    mac_ready(desktop)
    stopping = threading.Event()
    errors = []
    with cable(folder / "macos.sock") as peer:
        peer.settimeout(120)

        def display():
            try:
                with source:
                    mac.stream(desktop, peer, source, check=False, evidence=None)
                print("Mac app stream ended.", flush=True)
            except (OSError, EOFError, ValueError, RuntimeError) as error:
                if not stopping.is_set():
                    errors.append(error)
                    print("Mac app stream failed. Shut down the Windows guest normally.",
                          file=sys.stderr, flush=True)
            finally:
                try:
                    peer.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

        # A silent writer can block a read. Use a dedicated pipe handle,
        # never the interpreter's shared stdin buffer. The process owns the
        # reader for one VM session. Closing the reader cannot end Windows.
        worker = threading.Thread(target=display, daemon=True)
        worker.start()
        try:
            yield
        finally:
            stopping.set()
            try:
                peer.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            worker.join(1)
        if errors:
            raise RuntimeError("The Mac application pipe failed") from errors[0]


def mac_source(enabled):
    if not enabled:
        return None
    if not stat.S_ISFIFO(os.fstat(0).st_mode):
        raise ValueError("--mac-apps requires a dedicated binary WZM1 pipe on stdin")
    return os.fdopen(os.dup(0), "rb")


def serve(desktop, windows, folder):
    # Both servers belong to our child processes in a fresh private directory.
    # No externally supplied socket path or TCP fallback.
    with cable(folder / "windows.sock") as linux, cable(folder / "provider.sock") as provider:
        failures = []

        def relay():
            try:
                exchange(linux, provider)
            except Exception as exc:
                failures.append(exc)

        worker = threading.Thread(target=relay, daemon=True)
        paused = False
        try:
            # The disk stays paused until both private pipes are connected.
            # Once resumed, keep the state lock even on a bridge failure.
            try:
                windows.request("cont")
            except RuntimeError:
                # A rejected QMP command leaves this -S guest paused. It
                # cannot respond to a manual guest shutdown in that state.
                paused = True
                raise
            worker.start()
            print("WZF1_BRIDGE_READY", flush=True)
            print("Inside the Windows lab VM, run OSWIZ.EXE --guest-notepad for one editor "
                  "or --guest-notepads for two with the matching multi-window ISO and tools. "
                  "Use temporary test text only.", flush=True)
            while worker.is_alive():
                if windows.vm.poll() is not None or desktop.vm.poll() is not None:
                    raise RuntimeError("A VM stopped before the app channel closed")
                worker.join(.5)
            if failures:
                raise RuntimeError("Private Windows app stream failed") from failures[0]
            print("WZF1_BRIDGE_CLOSED", flush=True)
        finally:
            for peer in (linux, provider):
                try:
                    peer.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            if worker.ident is not None:
                worker.join(3)
            if not paused:
                wait_shutdown(windows)


def wait_shutdown(windows):
    # whpx.process normally terminates a preview on context exit. Hold the
    # state lock until the writable guest has actually finished instead.
    if windows.vm.poll() is None:
        print("Shut down Windows from its VM window to finish and release the state lock.", flush=True)
    while windows.vm.poll() is None:
        try:
            time.sleep(.5)
        except KeyboardInterrupt:
            print("Waiting for Windows shutdown to protect the installed disk.", flush=True)
    if windows.vm.returncode:
        raise RuntimeError(f"Windows VM exited with status {windows.vm.returncode}")


def run(args):
    if sys.platform != "win32":
        raise ValueError("Use a Windows WHPX host")
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64.exe"))
    if not qemu:
        raise ValueError("Set QEMU to a Windows build with WHPX and a local display")
    qemu = str(Path(qemu).absolute())
    tools = tools_image(args.tools, args.tools_sha256)
    with whpx.Disc(args.iso) as cd, tempfile.TemporaryDirectory(prefix="ow-app-") as tmp:
        if cd.verify_image(lambda key: print(f"Checking {key}", flush=True)) != args.iso_sha256.lower():
            raise ValueError("Unexpected OsWiz ISO digest")
        _, answer, opts = cd.windows(args.dvd_sha256)
        if answer is not None or opts.get("profile") != "tiny11":
            raise ValueError("Expected the combined Tiny11 profile")
        flash = whpx.uefi.firmware(args.ovmf, reader="preview")
        split = whpx.uefi.READER_FIRMWARE[0][1]
        folder = Path(tmp) / "vm"
        setup_state._mkdir(folder)
        if not setup_state._private(folder, True):
            raise ValueError("Expected a private socket directory")
        if len(str(folder / "provider.sock").encode("utf-8")) >= 108:
            raise ValueError("Choose a shorter local temporary directory")
        code = flash[split:]
        (folder / "code.fd").write_bytes(code)
        serial = folder / "desktop.log"
        with setup_state.session(args.state, resume=True, variables=bytes(flash[:split]),
                                 iso_sha256=args.iso_sha256.lower(),
                                 dvd_sha256=args.dvd_sha256.lower(),
                                 code_sha256=hashlib.sha256(code).hexdigest()) as state:
            cmd = desktop_command(qemu, cd.path, args.display, mac_apps=args.mac_apps)
            with whpx.process(cmd, folder, serial, "desktop") as (desktop, desktop_timer):
                text = desktop.wait(lambda s: "KWL_CONSOLE_OPEN windows" in s and
                                    "KWL_SURFACE_STARTED" in s, 450)
                whpx.boot.verify(text.splitlines())
                cd.unchanged()
                desktop_timer.cancel()
                if tools:
                    tools_image(tools, args.tools_sha256)
                command = windows_command(qemu, state, tools, args.display)
                with mac_view(desktop, folder, mac_source(args.mac_apps)):
                    with whpx.process(command, folder, serial, "installed Windows") as (windows, timer):
                        timer.cancel()
                        serve(desktop, windows, folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--iso", type=Path, required=True, help="combined OsWiz ISO")
    parser.add_argument("--iso-sha256", required=True)
    parser.add_argument("--dvd-sha256", required=True, help="embedded Windows DVD digest")
    parser.add_argument("--ovmf", type=Path, required=True, help="pinned firmware directory")
    parser.add_argument("--state", type=Path, required=True, help="existing installed SetupWiz state directory")
    parser.add_argument("--tools", type=Path, help="optional read-only guest tools CD")
    parser.add_argument("--tools-sha256")
    parser.add_argument("--mac-apps", action="store_true",
                        help="Also show approved Mac app windows from a private WZM1 stdin pipe")
    parser.add_argument("--display", choices=["sdl", "gtk"], default="gtk",
                        help="local QEMU windows only (default: gtk)")
    try:
        run(parser.parse_args())
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
