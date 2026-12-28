"""Boot the pinned handoff CD under WHPX and connect its private virtio ports."""
from contextlib import contextmanager, ExitStack, suppress
import os
from pathlib import Path
import socket
import threading
import time

import whpx
import fast_desktop
import setup_host


class Desktop(fast_desktop.Desktop):
    ready_marker = "OW_DIRECT_READY"
    viewer_option = "--handoff-stdio"

    def read_log(self, source):
        try:
            super().read_log(source)
        except OSError as exc:
            # QEMU closes AF_UNIX with a reset on Windows when the viewer exits.
            if not self.closed.is_set():
                self.error = exc
                self.stop()

    def stop(self):
        # The desktop has no writable disk. The Windows preview has a separate
        # lifecycle and private snapshot, managed by installed_apps.
        self.closed.set()
        if self.vm.poll() is None:
            with suppress(OSError):
                self.vm.terminate()


CHANNELS = ("display", "windows", "surfaces", "macos")


def command(qemu, cd, *, mac_apps=False, installer=False):
    # Caller has already verified the full CD and original enrollment digest.
    if cd.meta.get("desktop_mode") != "kernelwiz-handoff-v1":
        raise ValueError("Expected a KernelWiz handoff CD")
    region, _ = cd.section("boot/guest.bin")
    cd.stream.seek(region.start)
    if region.length < 16 or cd.stream.read(8) != b"OSWIZL2\x08":
        raise ValueError("The handoff CD has the wrong payload mode")
    # Optical tests never expose the Windows app bridge. For a single
    # Intel EFI disc the only second channel is its read-only viewer.
    names = ["display"] if installer and mac_apps else ["display", "windows"]
    if not installer:
        names.append("surfaces")
    if mac_apps:
        names.append("macos")
    cmd = [qemu, "-no-user-config", "-nodefaults", "-no-reboot", "-machine", "q35",
           "-accel", "whpx", "-cpu", "host", "-smp", "4", "-m", "2560", "-nic", "none",
           "-display", "none", "-monitor", "none", "-S", "-device", "VGA",
           "-chardev", "socket,id=log,server=on,wait=off,path=log.sock", "-serial", "chardev:log",
           "-boot", "order=d,strict=on", "-drive",
           "media=cdrom,format=raw,if=ide,index=2,readonly=on,file=" + str(cd.path.absolute()).replace(",", ",,"),
           "-device", "virtio-serial-pci,id=wiz,addr=0xa"]
    for name in names:
        i = CHANNELS.index(name) + 1
        cmd.extend(["-chardev", f"socket,id={name},server=on,wait=off,path={name}.sock",
                    "-device", f"virtserialport,bus=wiz.0,chardev={name},name=org.oswiz.{name},nr={i}"])
    return cmd, names


def verify(text, mac_apps, *, installer=False):
    lines = iter(text.splitlines())
    markers = ["Entering KernelWiz", "OsWiz  /  KernelWiz ", "KW_MEDIA bytes=",
               "KW_HANDOFF_LINUX entry=", "KWL_DESKTOP_INIT", "KWL_X11_READY",
               "KWL_MAPPED ShellWiz Desktop", "KWL_MAPPED ShellWiz Taskbar",
               "KWL_DESKTOP_READY"]
    if not installer:
        markers.append("KWL_SURFACE_STARTED")
    if mac_apps:
        markers.append("OW_DIRECT_MAC_READY")
    if not (installer and mac_apps):
        markers.append("OW_DIRECT_PANEL_READY")
    markers.append(Desktop.ready_marker)
    for marker in markers:
        if not any(line.startswith(marker) for line in lines):
            raise RuntimeError(f"Missing handoff milestone or wrong order at {marker}")


@contextmanager
def process(qemu, cd, folder, serial, *, mac_apps=False, installer=False):
    cmd, names = command(qemu, cd, mac_apps=mac_apps, installer=installer)
    viewer = whpx.pinned(Path(__file__).resolve().parents[2] / "Advanced/vmwiz.exe",
                         os.environ.get("OSWIZ_VIEWER_SHA256", ""))
    print("Booting KernelWiz. Linux takes over the VM. WHPX accelerates guest CPUs. "
          "The desktop uses software rendering.", flush=True)
    with whpx.process(cmd, folder, serial, "KernelWiz handoff", interactive=True) as (session, timer), ExitStack() as stack:
        # Attach all streams before the first instruction, including the serial
        # log. No host listener or shared directory is exposed to either VM.
        peers = [stack.enter_context(setup_host.cable(folder / (name + ".sock")))
                 if name in names else None for name in CHANNELS]
        log = stack.enter_context(setup_host.cable(folder / "log.sock"))
        source = stack.enter_context(log.makefile("rb"))
        desktop = Desktop(session.vm, peers)
        reader = threading.Thread(target=desktop.read_log, args=(source,), daemon=True)
        view = threading.Thread(target=desktop.view, args=(viewer,), daemon=True)
        reader.start()
        try:
            session.request("cont")
            end = time.monotonic() + 90
            while not desktop.ready.wait(.1):
                data = desktop.transcript()
                if (time.monotonic() >= end or not reader.is_alive() or session.vm.poll() is not None
                        or any(s in data for s in ("KW_HANDOFF_REJECT", "KERNELWIZ_PANIC", "KWL_DESKTOP_FAIL"))):
                    raise RuntimeError("KernelWiz handoff failed. " + data[-1200:])
            verify(desktop.transcript(), mac_apps, installer=installer)
            cd.unchanged()
            timer.cancel()
            view.start()
            try:
                yield desktop, None
            except ConnectionError:
                if not desktop.closed.is_set():
                    raise
            if desktop.error:
                raise desktop.error
        finally:
            desktop.stop()
            with suppress(OSError):
                log.shutdown(socket.SHUT_RDWR)
            reader.join(2)
            if view.ident is not None:
                view.join(3)
