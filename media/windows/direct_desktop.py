"""Boot the pinned handoff CD under WHPX and connect its private virtio ports."""
from contextlib import contextmanager, ExitStack, suppress
import ctypes
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time

import whpx
import fast_desktop
import setup_host


def preview_error(transcript):
    """A guest reset can precede a normal exit of its QEMU process."""
    for line in transcript.splitlines():
        if line.startswith(("OW_LINUX_MANAGER_FAILED", "OW_LINUX_SESSION_ERROR")):
            return "The Linux guest manager did not finish normally"
        if line.startswith(("OW_LINUX_PREVIEW_LOST", "OW_LINUX_GUEST_PANIC", "OW_LINUX_GUEST_SHUTDOWN")):
            fields = line.split()
            name = {"Windows": "Windows", "Sierra": "Sierra", "IntelEfi": "Intel EFI"}.get(
                fields[1] if len(fields) > 1 else "", "An installer")
            return f"{name} stopped unexpectedly during the diskless preview"
    return None


def check_memory(*, apps=False):
    """Keep 2.5 GiB free on the host. Each diskless installer uses 2 GiB."""
    status = (ctypes.c_ulonglong * 8)()
    status[0] = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise OSError("Cannot check available memory")
    available = min(status[2], status[4]) >> 20
    # Keep the qualified size even when other workloads use host memory.
    # A reduced 6 GiB trial reached Sierra but lost Windows to a guest reset.
    mib = 9728 if apps else 7680
    if available >= mib + 2560:
        return mib
    required = (mib + 2560) // 1024
    raise ValueError(f"Allow {required:g} GiB of available RAM and commit capacity for the compact preview. "
                     f"Available RAM {status[2] / (1 << 30):.2f} GiB, commit {status[4] / (1 << 30):.2f} GiB. "
                     "Close another preview or free memory before retrying.")


class Desktop(fast_desktop.Desktop):
    ready_marker = "OW_DIRECT_READY"
    viewer_option = "--handoff-stdio"

    def read_log(self, source):
        try:
            super().read_log(source)
        except OSError as exc:
            # QEMU closes AF_UNIX with a reset on Windows when the viewer exits.
            if self.display is None and isinstance(exc, ConnectionResetError):
                # The local QEMU window can close the log just before the
                # process handle is signalled. Accept only a clean exit.
                with suppress(subprocess.TimeoutExpired):
                    if self.vm.wait(timeout=2) == 0:
                        return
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


def optical_views(cd, regions, *, beside_apps=False):
    """Expose verified read-only optical slices to Linux in fixed PCI order."""
    if beside_apps:
        intel, recovery = regions
        drives = ("ow-sierra", "ow-base")
        address = 14
    else:
        windows, intel, recovery = regions
        drives = ("ow-tiny11", "ow-sierra", "ow-base")
        address = 11
        if (windows.start + windows.length > intel.start
                and intel.start + intel.length > windows.start):
            raise ValueError("Invalid Linux optical layout")
    if (recovery is None or recovery.start < intel.start + 16 * 2048
            or recovery.start + recovery.length > intel.start + intel.length):
        raise ValueError("Invalid Linux optical layout")
    args = []
    for i, (serial, extent) in enumerate(zip(drives, regions)):
        if (min(extent.start, extent.length) < 16 * 2048 or extent.start % 2048 or extent.length % 2048
                or extent.start + extent.length > cd.identity.st_size):
            raise ValueError("Invalid Linux optical extent")
        node = {"driver": "raw", "node-name": serial, "read-only": True,
                "offset": extent.start, "size": extent.length,
                "file": {"driver": "file", "filename": str(cd.path.absolute()), "read-only": True}}
        args.extend(["-blockdev", json.dumps(node), "-device",
                     f"virtio-blk-pci,drive={serial},serial={serial},addr=0x{address+i:x}"])
    return args


FRESH_MIB = 16896


def readonly_inputs(inputs):
    args = []
    for i, (serial, path) in enumerate(inputs):
        node = {"driver": "raw", "node-name": serial, "read-only": True,
                "file": {"driver": "file", "filename": str(path.absolute()), "read-only": True}}
        args.extend(["-blockdev", json.dumps(node), "-device",
                     f"virtio-blk-pci,drive={serial},serial={serial},addr=0x{11+i:x}"])
    return args


def app_views(state, tools, *, dvd=None):
    """Only for an enrolled preview held under setup_state.session's lock."""
    if not state.resumed or state.disk.stat().st_size != (64 << 30) or state.variables.stat().st_size != 540672:
        raise ValueError("Expected the existing 64 GiB Tiny11 preview and its UEFI variables")
    if dvd not in (None, 0, 1):
        raise ValueError("Invalid recovery disc index")
    variables = "ow-win-vars" if dvd is None else f"ow-vars-dvd{dvd}"
    return readonly_inputs((("ow-win-preview", state.disk), ("ow-win-tools", tools),
                            (variables, state.variables)))


def fresh_views(cd, source, folder, tools):
    """Four small read-only inputs. GuestWiz creates the entire target inside Linux."""
    if (cd.meta.get("fresh_media") != "tiny11-ram-v2" or cd.meta.get("guest_media") != "ahci-v1"
            or source.meta.get("guest_media") != "ahci-v1"):
        raise ValueError("RAM installation requires a compatible SeaBIOS setup desktop and Tiny11 DVD")
    ticket, helper, usb = (folder / name for name in ("once.bin", "stage.iso", "diagnostic.img"))
    if ticket.stat().st_size != 4096 or usb.stat().st_size != 2880 * 512 or any(
            not 65536 <= p.stat().st_size <= 64 << 20 or p.stat().st_size % 2048 for p in (helper, tools)):
        raise ValueError("Unexpected RAM deployment input size")
    index = int(source is not cd)
    args = readonly_inputs(((f"ow-new-dvd{index}", ticket), ("ow-win-tools", tools),
                            ("ow-new-helper", helper), ("ow-new-usb", usb)))
    if index:
        args.extend(["-drive", optical_drive(source, 3)])
    return args


def recovery_disc(cd, local_sierra):
    """Use a verified combined DVD only when the boot desktop can read it."""
    if local_sierra is None:
        return None
    source, _, volume = local_sierra
    if volume is None and (cd.meta.get("intel_media") != "efi-dvd-v1"
                           or cd.meta.get("app_media") != "sierra-dvd-v1"
                           or source.meta.get("guest_media") != "ahci-v1"):
        raise ValueError("Generic Intel EFI requires a compatible GuestWiz desktop and AHCI DVD")
    if cd.meta.get("app_media") != "sierra-dvd-v1":
        return None
    if cd.meta.get("guest_media") != "ahci-v1":
        raise ValueError("Sierra DVD support requires the AHCI desktop")
    if source.meta.get("guest_media") != "ahci-v1":
        return None
    return 0 if source is cd else 1


def optical_drive(cd, index):
    path = str(cd.path.absolute()).replace(",", ",,")
    return f"media=cdrom,format=raw,if=ide,index={index},readonly=on,file={path}"


def command(qemu, cd, *, mac_apps=False, installer=False, local_pair=None, local_apps=None,
            local_sierra=None, boot_disc=False, local_display=False, fresh=None, preview_drive=None):
    # Caller has already verified the full CD and original enrollment digest.
    if cd.meta.get("desktop_mode") != "kernelwiz-handoff-v1":
        raise ValueError("Expected a KernelWiz handoff CD")
    if preview_drive is not None:
        from compact_disc import LogicalDisc
        diskless = installer and boot_disc and local_apps is None and local_sierra is None
        prepared = (not installer and not boot_disc and isinstance(local_apps, tuple)
                    and len(local_apps) == 2 and isinstance(local_sierra, tuple) and len(local_sierra) == 3
                    and local_sierra[0] is cd and recovery_disc(cd, local_sierra) == 0)
        if (not isinstance(cd, LogicalDisc) or not (diskless or prepared) or not local_display
                or mac_apps or fresh is not None or local_pair is not None
                or preview_drive.name != "preview.vmdk" or not preview_drive.is_absolute()
                or "," in str(preview_drive)):
            raise ValueError("Compact storage requires a diskless preview or prepared apps on the same DVD")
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
    if boot_disc and (local_pair is not None or cd.meta.get("guest_media") != "ahci-v1"):
        raise ValueError("DVD discovery requires a compatible combined disc and no external media")
    if boot_disc or local_pair is not None:
        if mac_apps or not installer:
            raise ValueError("Linux guest management uses only the display port")
        names = ["display"]
    if local_apps is not None:
        if installer or local_pair is not None:
            raise ValueError("The Linux app preview requires its own isolated desktop")
        if mac_apps and local_sierra is not None:
            raise ValueError("Choose either local Sierra or a Mac window link")
        # Only the companion Mac uses a host link. Windows stays behind the
        # Linux boundary and cannot receive the Mac stream through its ports.
        names = ["display", "macos"] if mac_apps else ["display"]
    elif local_sierra is not None:
        raise ValueError("The local Sierra console requires a Linux app preview")
    if local_display:
        if fresh is not None:
            if (installer or mac_apps or boot_disc or local_pair is not None or local_apps is not None
                    or local_sierra is not None):
                raise ValueError("RAM installation must run alone")
            names = ["display"]
        if names != ["display"] and not (local_apps is not None and names == ["display", "macos"]):
            raise ValueError("Local VGA requires Linux-managed guests")
        names.remove("display")
    elif fresh is not None:
        raise ValueError("RAM installation requires a local display")
    cmd = [qemu, "-no-user-config", "-nodefaults", "-no-reboot", "-machine", "q35",
           "-accel", "whpx", "-cpu", "host", "-smp", "4", "-m", "2560", "-nic", "none",
           "-display", "sdl" if local_display else "none", "-monitor", "none", "-S", "-device", "VGA",
           "-chardev", "socket,id=log,server=on,wait=off,path=log.sock", "-serial", "chardev:log",
           "-boot", "order=d,strict=on", "-drive",
           optical_drive(cd, 2) if preview_drive is None else
           f"media=cdrom,format=vmdk,if=ide,index=2,readonly=on,file={preview_drive}"]
    if local_display:
        cmd += ["-name", "OsWiz 1080p"]
    if names:
        cmd += ["-device", "virtio-serial-pci,id=wiz,addr=0xa"]
    if boot_disc or local_pair is not None or local_apps is not None:
        cmd[cmd.index("-m") + 1] = "7680"
        cmd[cmd.index("-smp") + 1] = "6"
    dvd = recovery_disc(cd, local_sierra)
    if fresh is not None:
        cmd[cmd.index("-m") + 1] = str(FRESH_MIB)
        cmd[cmd.index("-smp") + 1] = "6"
        cmd += fresh_views(cd, *fresh)
    if local_apps is not None:
        cmd += app_views(*local_apps, dvd=dvd)
    if local_sierra is not None:
        cmd[cmd.index("-m") + 1] = "9728"
        source, intel, recovery = local_sierra
        if dvd is None:
            cmd += optical_views(source, (intel, recovery), beside_apps=True)
        elif dvd == 1:
            cmd += ["-drive", optical_drive(source, 3)]
    if local_pair is not None:
        source, windows, intel, recovery = local_pair
        cmd += optical_views(source, (windows, intel, recovery))
    for name in names:
        i = CHANNELS.index(name) + 1
        cmd.extend(["-chardev", f"socket,id={name},server=on,wait=off,path={name}.sock",
                    "-device", f"virtserialport,bus=wiz.0,chardev={name},name=org.oswiz.{name},nr={i}"])
    return cmd, names


def verify(text, mac_apps, *, installer=False, local_pair=False, local_display=False, external_mac=False):
    lines = iter(text.splitlines())
    markers = ["Entering KernelWiz", "OsWiz  /  KernelWiz ", "KW_MEDIA bytes=",
               "KW_HANDOFF_LINUX entry=", "KWL_DESKTOP_INIT"]
    if local_display:
        ports = [line for line in text.splitlines() if line.startswith("OW_DIRECT_PORT ")]
        if ports != (["OW_DIRECT_PORT macos"] if external_mac else []):
            raise RuntimeError("Unexpected host display or app ports during local VGA boot")
        markers.append("OW_VGA_DEVICES_READY")
        if external_mac:
            markers.extend(["OW_LINUX_MAC_LINK", "OW_VGA_MAC_LINK"])
        elif "OW_VGA_MAC_LINK" in text.splitlines():
            raise RuntimeError("Unexpected external Mac link during local VGA boot")
        markers.append("OW_DIRECT_DISPLAY 1920x1080")
    markers.append("KWL_X11_READY")
    if local_display:
        markers.append("OW_VGA_READY")
    markers += ["KWL_MAPPED ShellWiz Desktop", "KWL_MAPPED ShellWiz Taskbar", "KWL_DESKTOP_READY"]
    if not installer:
        markers.append("KWL_SURFACE_STARTED")
    if mac_apps:
        markers.append("OW_DIRECT_MAC_READY")
    if local_pair and "OW_LINUX_MANAGER_READY" not in text.splitlines():
        raise RuntimeError("The handoff CD has no active Linux guest manager")
    if not (installer and mac_apps):
        markers.append("OW_DIRECT_PANEL_READY")
    markers.append(Desktop.ready_marker)
    for marker in markers:
        if not any(line.startswith(marker) for line in lines):
            raise RuntimeError(f"Missing handoff milestone or wrong order at {marker}")


@contextmanager
def process(qemu, cd, folder, serial, *, mac_apps=False, installer=False, local_pair=None, local_apps=None,
            local_sierra=None, boot_disc=False, local_display=False, fresh=None, preview_drive=None):
    cmd, names = command(qemu, cd, mac_apps=mac_apps, installer=installer, local_pair=local_pair,
                         local_apps=local_apps, local_sierra=local_sierra, boot_disc=boot_disc,
                         local_display=local_display, fresh=fresh, preview_drive=preview_drive)
    if boot_disc and local_display:
        # Recheck just before launch for both compact layouts and saved DVDs.
        mib = check_memory()
        cmd[cmd.index("-m") + 1] = str(mib)
        print(f"Diskless installer VM memory {mib} MiB.", flush=True)
    dvd = recovery_disc(cd, local_sierra)
    if dvd is not None:
        title = "Intel EFI media" if local_sierra[2] is None else "Sierra"
        print(f"GuestWiz will read {title} from the " +
              ("boot DVD." if dvd == 0 else "second read-only DVD."), flush=True)
    if local_display:
        print("Using QEMU's local display. Click for input. Ctrl+Alt+G releases the mouse.", flush=True)
    else:
        viewer = whpx.pinned(Path(__file__).resolve().parents[2] / "Advanced/vmwiz.exe",
                             os.environ.get("OSWIZ_VIEWER_SHA256", ""))
    print("Booting KernelWiz. Linux takes over the VM. WHPX accelerates the Linux CPUs. "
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
        view = None if local_display else threading.Thread(target=desktop.view, args=(viewer,), daemon=True)
        reader.start()
        try:
            if preview_drive is not None:
                from preview_drive import check_drive
                views = None if local_apps is None else app_views(*local_apps, dvd=0)
                check_drive(session, preview_drive, cd.stream.size, cd.runs, app_views=views)
                cd.unchanged()
                print("Verified one read-only compact DVD before CPU start.", flush=True)
                if views is not None:
                    print("Verified the three read-only Windows app inputs.", flush=True)
            session.request("cont")
            end = time.monotonic() + 90
            while not desktop.ready.wait(.1):
                data = desktop.transcript()
                if (time.monotonic() >= end or not reader.is_alive() or session.vm.poll() is not None
                        or any(s in data for s in ("KW_HANDOFF_REJECT", "KERNELWIZ_PANIC", "KWL_DESKTOP_FAIL"))):
                    raise RuntimeError("KernelWiz handoff failed. " + data[-1200:])
            if fresh is not None and "OW_LINUX_FRESH_READY" not in desktop.transcript().splitlines():
                raise RuntimeError("The handoff CD has no active Linux RAM installer")
            if local_sierra is not None and "OW_LINUX_SIERRA_READY" not in desktop.transcript().splitlines():
                raise RuntimeError("The handoff CD has no active Linux Intel EFI console")
            if dvd is not None and f"OW_LINUX_SIERRA_DVD sr{dvd}" not in desktop.transcript().splitlines():
                raise RuntimeError("GuestWiz did not select the expected Intel EFI DVD")
            if local_apps is not None and mac_apps and "OW_LINUX_MAC_LINK" not in desktop.transcript().splitlines():
                raise RuntimeError("The handoff CD does not support Mac windows alongside Linux-managed Windows")
            if boot_disc and "OW_LINUX_DVD_READY" not in desktop.transcript().splitlines():
                raise RuntimeError("The handoff CD has no active boot DVD reader")
            verify(desktop.transcript(), mac_apps or local_sierra is not None, installer=installer,
                   local_pair=boot_disc or local_pair is not None or local_apps is not None or fresh is not None,
                   local_display=local_display, external_mac=mac_apps)
            cd.unchanged()
            timer.cancel()
            if view is not None:
                view.start()
            try:
                yield desktop, None
            except ConnectionError:
                if not desktop.closed.is_set():
                    raise
            if desktop.error:
                raise desktop.error
            if local_display and session.vm.poll() not in (0, None):
                raise RuntimeError("The QEMU display stopped unexpectedly")
        finally:
            desktop.stop()
            with suppress(OSError):
                log.shutdown(socket.SHUT_RDWR)
            reader.join(2)
            if view is not None and view.ident is not None:
                view.join(3)
