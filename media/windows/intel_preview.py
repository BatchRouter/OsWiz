"""Diskless Intel EFI disc test in ShellWiz, optionally alongside Tiny11 Setup."""
import argparse
from contextlib import contextmanager, nullcontext, suppress
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import zlib

import whpx
import mac_console
import setup_host
import setup_state
from disc import Archive, Extent, SECTOR, unique
from integration.macwindows import bridge
from macos import recovery_iso
from refresh import layout


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--iso", type=Path, required=True)
    parser.add_argument("--ovmf", type=Path, required=True)
    for name in ("iso", "dvd", "intel"):
        parser.add_argument("--" + name + "-sha256", required=True)
    parser.add_argument("--with-windows", action="store_true",
                        help="Also boot the read-only Tiny11 DVD and show SetupWiz")
    return parser.parse_args(argv)


def media(cd, args):
    layout(cd.meta, False)
    whpx.verified_desktop(cd, args)
    intel = cd.intel(args.intel_sha256)
    windows, answer, opts = cd.windows(args.dvd_sha256)
    if answer is not None or opts.get("profile") != "tiny11":
        raise ValueError("Select an Intel EFI test build with a verified Tiny11 DVD")
    cd.unchanged()
    return intel, windows


def recovery_volume(cd, intel):
    with Archive(cd.stream, intel) as stream:
        part = recovery_iso.volume(stream, intel.length)
    cd.unchanged()
    if part is not None:
        return Extent(intel.start + part.start, part.length)
    return None


@contextmanager
def recovery_source(base, recovery, dvd_sha256):
    """Keep the combined CD open for the entire desktop and optical guest session."""
    pins = SimpleNamespace(iso_sha256=recovery.iso_sha256, intel_sha256=recovery.intel_sha256,
                           dvd_sha256=dvd_sha256)
    with whpx.Disc(recovery.iso) as cd:
        intel, _ = media(cd, pins)
        if (base.meta.get("desktop_mode") != "kernelwiz-handoff-v1"
                or cd.meta.get("desktop_mode") != base.meta["desktop_mode"]
                or any(cd.meta["files"].get(key) != value for key, value in base.meta["files"].items())):
            raise ValueError("Recovery build must contain the same pinned handoff desktop")
        volume = recovery_volume(cd, intel)
        if volume is None:
            raise ValueError("Expected the verified Sierra recovery volume")
        yield cd, intel, volume
        cd.unchanged()


def disc_command(qemu, outer, region, *, compact=False, recovery=None):
    # No writable disk, network, machine settings or OVMF from the ISO.
    # QEMU opens just this read-only raw extent without auto-detecting its format.
    cmd = whpx.machine(qemu)
    if compact or recovery is not None:
        cmd[cmd.index("-m") + 1] = "2048"
        cmd[cmd.index("-smp") + 1] = "2"
    cmd += whpx.optical(outer, region.start, region.length)
    if recovery is not None:
        if (recovery.length != recovery_iso.DISC_SIZE or recovery.start % SECTOR
                or recovery.start < region.start + 16 * SECTOR
                or recovery.start + recovery.length > region.start + region.length):
            raise ValueError("Invalid nested recovery DVD")
        # The Sierra loader publishes timing for this TCG CPU only.
        cmd[cmd.index("-accel") + 1] = "tcg,thread=multi"
        cmd[cmd.index("-cpu") + 1] = "Penryn"
        raw = {"driver": "raw", "node-name": "recovery", "read-only": True,
               "offset": recovery.start, "size": recovery.length,
               "file": {"driver": "file", "filename": str(outer.absolute()), "read-only": True}}
        cmd += ["-blockdev", json.dumps(raw), "-device", "ide-cd,bus=ide.3,drive=recovery,id=base"]
    return cmd + [
        "-boot", "order=d,strict=on", "-display", "none"]


@contextmanager
def guest(qemu, cd, folder, flash, name, region, *, compact=False, recovery=None):
    folder.mkdir(mode=0o700)
    split = whpx.uefi.READER_FIRMWARE[0][1]
    (folder / "vars.fd").write_bytes(flash[:split])
    (folder / "code.fd").write_bytes(flash[split:])
    command = disc_command(qemu, cd.path, region, compact=compact, recovery=recovery)
    cd.unchanged()
    with whpx.process(command, folder, folder / "unused.log", name) as (session, timer):
        cd.unchanged()
        timer.cancel()
        engine = "TCG (experimental Intel recovery)" if recovery is not None else "WHPX"
        print(f"Booting {name} via {engine} from read-only offset {region.start}, "
              f"{region.length} bytes. No installation disk.", flush=True)
        try:
            yield session
        finally:
            # This context owns diskless previews only. Ask QEMU to release
            # both optical handles. The outer process guard still reaps a
            # stalled child without waiting for a QMP response indefinitely.
            if session.vm.poll() is None:
                try:
                    session.vm.stdin.write(b'{"execute":"quit"}\n')
                    session.vm.stdin.flush()
                    session.vm.wait(timeout=4)
                except (OSError, subprocess.TimeoutExpired):
                    pass


def png(width, height, pixels):
    """Encode the bounded BGRA capture as RGB for SetupWiz without a graphics dependency."""
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data)))

    if not (0 < width <= 960 and 0 < height <= 576 and len(pixels) == width * height * 4):
        raise ValueError("Invalid EFI preview dimensions")
    rgb = bytearray(width * height * 3)
    for channel in range(3):
        rgb[channel::3] = pixels[2-channel::4]
    stride = width * 3
    image = b"".join(b"\0" + rgb[offset:offset+stride] for offset in range(0, len(rgb), stride))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(image, 1)) + chunk(b"IEND", b""))


class Display:
    """One bounded frame in flight. Forward pixels only, never QMP input."""
    def __init__(self, desktop, intel, channel, path, *, cancel=None, beside_apps=False):
        self.cancel = cancel
        self.beside_apps = beside_apps
        self.expanded = False
        self.desktop, self.intel, self.channel = desktop, intel, channel
        self.path, self.waiting = path, False
        self.sequence, self.deadline, self.last = 0, 0, None

    def flush(self, monitor):
        self.tick(monitor)

    def tick(self, monitor=None):
        if self.intel.vm.poll() is not None:
            raise RuntimeError("Intel EFI guest stopped. Check media and firmware compatibility.")
        if self.waiting or time.monotonic() < self.deadline:
            return
        self.deadline = time.monotonic() + 1
        # A first Windows frame confirms the launch actually succeeded.
        # A connection or launch request alone must leave the panel usable.
        expand = (self.beside_apps and not self.expanded
                  and "KWL_SURFACE_FRAME id=" in self.desktop.transcript())
        limits = {}
        if self.beside_apps:
            limits = ({"width_limit": 672} if self.expanded or expand
                      else {"width_limit": 352, "height_limit": 200})
        self.intel.request("screendump", filename=str(self.path))
        try:
            with self.path.open("rb") as f:
                frame = next(mac_console.frames(f, **limits), None)
                if frame is None or f.read(1):
                    raise ValueError("Expected one EFI display frame")
        finally:
            self.path.unlink(missing_ok=True)
        if frame == self.last and not expand:
            return
        w, h, pixels = frame
        self.sequence += 1
        if monitor is not None:
            monitor.send(b"A", png(w, h, pixels))
            self.waiting = True
            self.last = frame
            return
        # Use patches at unchanged resolution so the user can move the window
        # locally without the next frame moving it back to its starting point.
        op = 2 if not expand and self.last and self.last[:2] == frame[:2] else 1
        x, y = (1152-w)//2, (668-h)//2
        if self.beside_apps:
            # Keep the app list, progress and shutdown button visible.
            # Allow for a 52-pixel header and minimum window width of 360.
            self.expanded |= expand
            if self.expanded:
                x, y = 1128 - max(w, 360), (620-h)//2
            else:
                x, y = 24, 608-h
        pid = os.getpid()
        magic = b"WZE1" if self.sequence == 1 else b"WZM1"
        packet = bridge.HEADER.pack(magic, pid, 1, self.sequence, x, y, w, h, 0, 0, w, h, op)
        self.channel.sendall(packet + pixels)
        bridge.wait_for(self.desktop, f"KWL_MAC_WINDOW pid={pid} id=1 seq={self.sequence} op={op} "
                        f"x={x} y={y} width={w} height={h}", 120, cancel=self.cancel)
        self.last = frame


@contextmanager
def app_console(qemu, cd, folder, flash, desktop, intel, volume):
    """Give the diskless recovery VM its own read-only window beside Windows apps."""
    stopping = threading.Event()
    errors = []
    with guest(qemu, cd, folder / "intel", flash, "Sierra recovery", intel, recovery=volume) as vm:
        channel = desktop.mac
        channel.settimeout(30)
        display = Display(desktop, vm, channel, folder / "intel.ppm", cancel=stopping, beside_apps=True)

        def forward():
            try:
                while not stopping.is_set() and not desktop.closed.is_set():
                    display.tick()
                    stopping.wait(.2)
            except (OSError, EOFError, ValueError, RuntimeError) as error:
                if not stopping.is_set() and not desktop.closed.is_set():
                    errors.append(error)
                    print("Sierra display stopped. Windows can still shut down normally.",
                          file=sys.stderr, flush=True)
            finally:
                with suppress(OSError):
                    channel.shutdown(socket.SHUT_RDWR)

        worker = threading.Thread(target=forward, name="Sierra display", daemon=True)
        worker.start()
        try:
            yield
        finally:
            stopping.set()
            with suppress(OSError):
                channel.shutdown(socket.SHUT_RDWR)
            worker.join(2)
            # A stalled QMP screendump can block the reader. Reap only our
            # diskless child before disposing of the temporary capture.
            if worker.is_alive() and vm.vm.poll() is None:
                with suppress(OSError):
                    vm.vm.terminate()
                worker.join(3)
    if errors:
        raise RuntimeError("The Sierra recovery display failed") from errors[0]


def show_both(qemu, cd, folder, flash, region, desktop, intel, *, recovery=None, panel=None):
    with (nullcontext(panel) if panel is not None else setup_host.cable(folder / "windows.sock")) as pipe:
        # Auto-start only a diskless preview. Even a compromised desktop
        # cannot request persistence, a profile or access to the other guest.
        pipe.sendall(b"OWS1\x82")
        request = setup_host.request(pipe, desktop)
        if request is None:
            return
        if json.loads(request, object_pairs_hook=unique) != {"mode": "preview"}:
            raise ValueError("Expected a read-only SetupWiz preview")
        # Both child lifetimes belong to this SetupWiz request. The desktop
        # can start and stop the verified pair, never choose host paths or flags.
        print("SetupWiz requested both read-only guests.", flush=True)
        monitor = setup_host.Monitor(None, pipe)
        monitor.report(1, "Verified both optical images")
        options = SimpleNamespace(control=False, check_profile=False, resume=False, evidence=None,
                                  intel_preview=True)
        with guest(qemu, cd, folder / "intel", flash, "Intel EFI disc", intel,
                   compact=True, recovery=recovery) as vm:
            display = Display(desktop, vm, None, folder / "intel.ppm")
            monitor.report(2, "Starting Sierra recovery with software CPU emulation"
                           if recovery else "Intel EFI disc booting without a disk")
            with guest(qemu, cd, folder / "windows", flash, "Tiny11 DVD", region) as windows:
                monitor.report(3, "Windows DVD booting without a disk")
                setup_host.watch(options, monitor, desktop, windows, folder, display, False)


def run(args):
    if sys.platform != "win32":
        raise ValueError("The local Intel EFI test requires Windows with WHPX")
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64.exe"))
    if not qemu:
        raise ValueError("Select a QEMU installation with WHPX")
    qemu = str(Path(qemu).absolute())
    with whpx.Disc(args.iso) as cd, tempfile.TemporaryDirectory(prefix="ow-efi-") as tmp:
        intel, windows = media(cd, args)
        recovery = recovery_volume(cd, intel)
        flash = whpx.uefi.firmware(args.ovmf, reader="preview")
        folder = Path(tmp) / "vm"
        setup_state._mkdir(folder)
        if not setup_state._private(folder, True) or len(str(folder / "windows.sock").encode()) >= 108:
            raise ValueError("Use a short, private local temporary directory")
        link = Path("windows.sock") if args.with_windows else None
        mac_link = None if args.with_windows else Path("macos.sock")
        handoff = cd.meta.get("desktop_mode") == "kernelwiz-handoff-v1"
        if handoff:
            import direct_desktop
            runtime = direct_desktop.process(qemu, cd, folder, folder / "desktop.log",
                                             mac_apps=bool(mac_link), installer=True)
        else:
            command = whpx.boot.machine(qemu, cd.path, link, mac_link=mac_link, mac_apps=bool(mac_link))
            command[command.index("-serial") + 1] = "file:desktop.log"
            runtime = whpx.process(command, folder, folder / "desktop.log", "desktop")
        with runtime as (desktop, timer):
            if handoff:
                connection = nullcontext(desktop.mac)
            else:
                marker = "KWL_CONSOLE_OPEN windows" if args.with_windows else "KWL_MAC_VIEWER_WZM1"
                bridge.wait_for(desktop, marker, 450)
                text = bridge.wait_for(desktop, "KWL_DESKTOP_DONE", 120)
                whpx.boot.verify(text.splitlines())
                if mac_link:
                    bridge.wait_for(desktop, "KWL_CONSOLE_OPEN macos", 60)
                timer.cancel()
                connection = setup_host.cable(folder / mac_link) if mac_link else nullcontext()
            with connection as channel:
                print("This is an EFI console test. Firmware alone does not confirm macOS boot.\n"
                      "Close the outer OsWiz window to stop the diskless test.", flush=True)
                try:
                    if args.with_windows:
                        show_both(qemu, cd, folder, flash, windows, desktop, intel, recovery=recovery,
                                  panel=desktop.panel if handoff else None)
                    else:
                        channel.settimeout(120)
                        with guest(qemu, cd, folder / "intel", flash, "Intel EFI disc", intel,
                                   recovery=recovery) as vm:
                            display = Display(desktop, vm, channel, folder / "intel.ppm")
                            while desktop.vm.poll() is None:
                                display.tick()
                                time.sleep(.2)
                except (OSError, EOFError, RuntimeError, subprocess.SubprocessError):
                    if desktop.vm.poll() != 0 and not (handoff and desktop.closed.is_set()):
                        raise
                if desktop.vm.poll() not in (0, None) and not (handoff and desktop.closed.is_set()):
                    raise RuntimeError("The OsWiz desktop exited unexpectedly")
                cd.unchanged()
            if args.with_windows:
                setup_host.wait_shell(desktop)


if __name__ == "__main__":
    try:
        run(arguments())
    except (OSError, ValueError, EOFError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(f"Intel EFI preview stopped. {error}")
