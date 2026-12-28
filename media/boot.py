"""Run a KernelWiz ISO with no writable disks, network adapters or host shares."""
import argparse
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading

import optical_probe
from relay import forward, private

CPU = "max,svm=on,npt=on,la57=off,xsave=off"
MARKERS = ["Entering KernelWiz", "SVM_CAPS", "KW_MEDIA", "SVM_IO_OK", "SVM_GUARD_OK",
           "KW_DISPLAY 1152x720", "SVM_LINUX_ENTER ram_mib=1472", "KWL_DESKTOP_INIT",
           "KWL_X11_READY", "KWL_MAPPED ShellWiz Desktop", "KWL_MAPPED ShellWiz Taskbar",
           "KWL_DESKTOP_READY", "KWL_DESKTOP_DONE"]


def machine(qemu, iso, link=None, headless=False, mac_link=None, *, windows_apps=False, mac_apps=False,
            surface_link=None):
    if surface_link and (not link or windows_apps or str(surface_link) in (str(link), str(mac_link))):
        raise ValueError("A separate app link requires a dedicated Windows console and distinct sockets")
    if not stat.S_ISREG(iso.lstat().st_mode):
        raise ValueError("Use a regular OsWiz ISO file")
    cmd = [qemu, "-no-user-config", "-nodefaults", "-no-reboot", "-nic", "none",
           "-name", "OsWiz - KernelWiz - ShellWiz", "-monitor", "none", "-serial", "stdio",
           "-smp", "1", "-m", "2048", "-cpu", CPU, "-accel", "tcg", "-device", "VGA",
           "-device", "virtio-tablet-pci,disable-legacy=on",
           "-device", "isa-debug-exit,iobase=0xf4,iosize=4",
           "-boot", "order=d,strict=on", "-drive",
           "if=ide,index=0,media=cdrom,format=raw,readonly=on,file=" + str(iso.absolute()).replace(",", ",,")]
    if headless:
        cmd.extend(["-display", "none"])
    for name, addr, path in (("windows", 12 if windows_apps else 10, link),
                             ("macos", 13 if mac_apps else 11, mac_link),
                             ("surfaces", 14, surface_link)):
        if not path:
            continue
        endpoint = str(path).replace(",", ",,")
        cmd.extend(["-chardev", f"socket,id={name},server=on,wait=off,path={endpoint}",
                    "-device", f"virtio-serial-pci,id={name}bus,addr={addr:#x},disable-modern=on,max_ports=1",
                    "-device", f"virtconsole,bus={name}bus.0,chardev={name},nr=0"])
    return cmd


HANDOFF = [
    "KW_DISPLAY_FRAME bytes=3317760",
    "KW_DESKTOP_UEFI_START",
    "KW_OVMF_RESET slot=2 cs=f000 rip=fff0 bytes=4194304",
    "KW_OVMF_PROTECTED first_write=0x80b000",
    "KW_OVMF_LONG cr3=0x800000",
    "KW_OVMF_PLATFORM pci=0x29c0 pic=masked apic=0xfee000f0",
    "KW_OVMF_CONFIG signature=QEMU revision=1 files=0 cpus=1",
    "KW_OVMF_CPU present=0 next_selector=1",
    "KW_OVMF_TSEG mib=8 npt=absent",
    "KW_OVMF_TPM absent=1",
    "KW_OVMF_ECAM base=0xe0000000 access=read-only",
    "KW_OVMF_DXE crc=system,boot,runtime tables=6 stop=smi-enable-read",
    "KW_DESKTOP_UEFI_RESUME",
]


def verify(lines, probe=False, optical=None, reader=None):
    if probe:
        handoff = [line for line in lines if line.startswith(("KW_DISPLAY_FRAME", "KW_OVMF_", "KW_OPTICAL_", "KW_DESKTOP_UEFI", "KW_EFI_", "EFI_"))]
        expected = HANDOFF[:-1] + ([optical] if optical else []) + HANDOFF[-1:]
        if reader:
            expected = optical_probe.reader_events(reader, optical, expected, handoff)
        if handoff != expected:
            raise RuntimeError("Unexpected or incomplete firmware handoff")
        desktop = next((i for i, line in enumerate(lines) if "KWL_MAPPED ShellWiz Desktop" in line), -1)
        if lines.index(HANDOFF[-1]) >= desktop:
            raise RuntimeError("Expected the firmware handoff before the desktop mapped")
    order = iter(lines)
    for marker in MARKERS:
        if not any(marker in line for line in order):
            raise RuntimeError(f"Missing or out-of-order marker: {marker}")
    if not any("KW_DISPLAY_FRAME bytes=3317760" in x for x in lines):
        raise RuntimeError("KernelWiz did not present a desktop frame")


def attach(vm, name, link, display, preview, failures, app_stream=False):
    try:
        if preview is not None:
            preview.wait_ready()
        if app_stream:
            from integration.guest_bridge import bridge
            bridge(link, display)
        else:
            forward(link, display)
        print(f"OSWIZ_DISCONNECTED {name}", flush=True)
    except (EOFError, OSError, RuntimeError, ValueError) as exc:
        if vm.poll() is None:
            failures.append(f"{name} display failed: {exc}")
            print(failures[-1], file=sys.stderr, flush=True)
            if preview is not None:
                vm.terminate()


def run(iso, display=None, check=False, mac=None, setup=None, probe=False, dvd=((), None), reader=None,
        *, app_stream=False):
    extra, optical = dvd
    if app_stream and (not display or setup or probe):
        raise ValueError("The app stream needs a private Windows guest socket and a surfaces desktop")
    if probe:
        if display or mac or setup:
            raise ValueError("The UEFI discovery lab has no companion guests")
        from uefi import require_backend
        require_backend(subprocess.check_output([os.environ.get("QEMU", "qemu-system-x86_64"), "--version"],
                                                text=True, timeout=15))
    if (display or mac or setup) and sys.platform != "linux":
        raise ValueError("Use Linux for the companion sockets")
    if (display and setup) or (check and (display or mac or setup)):
        raise ValueError("Use one Windows source. --check is desktop only")
    for path in (display, mac):
        if path:
            private(path)
    with tempfile.TemporaryDirectory(prefix="oswiz-") as tmp:
        folder = Path(tmp)
        preview = None
        if setup:
            from companion import WindowsPreview
            preview = WindowsPreview(iso, setup[0], setup[1], folder)
            display = preview.socket
        sources = {"windows": display, "macos": mac}
        links = {key: folder / key if value else None for key, value in sources.items()}
        command = machine(os.environ.get("QEMU", "qemu-system-x86_64"), iso, links["windows"],
                          check, links["macos"], windows_apps=app_stream)
        command.extend(extra)
        with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT) as vm:
            timeout = threading.Timer(420, vm.kill) if check else None
            if timeout:
                timeout.start()
            lines = []
            connected = set()
            failures = []
            try:
                for raw in vm.stdout:
                    line = raw.decode(errors="replace").strip()
                    print(line, flush=True)
                    if len(lines) < 2048:
                        lines.append(line)
                    if any(m in line for m in ("KW_DISPLAY_INVALID", "KWL_DESKTOP_FAIL",
                                               "KERNELWIZ_PANIC", "Kernel panic", "SVM_REJECT")):
                        raise RuntimeError("Guest failed during startup")
                    if (check or probe) and "KWL_DESKTOP_DONE" in line:
                        verify(lines, probe, optical, reader)
                        print("Verified the KernelWiz boot order, display, desktop and taskbar.", flush=True)
                        if check:
                            return
                    if preview and line == "KWL_DESKTOP_INIT":
                        if not any("SVM_LINUX_ENTER" in x for x in lines):
                            raise RuntimeError("Windows preview requested before KernelWiz handoff")
                        preview.start()
                    # Older CDs announce only the Windows listener. Newer CDs
                    # request a connection once the specific viewer has opened.
                    target = {"KWL_CONSOLE_LISTEN": "windows", "KWL_CONSOLE_OPEN windows": "windows",
                              "KWL_CONSOLE_OPEN macos": "macos"}.get(line)
                    if app_stream:
                        if line == "KWL_WINDOWS_VIEWER_STARTED":
                            raise RuntimeError("Use an OSWIZ_SURFACES=1 desktop for Windows app windows")
                        if target == "windows":
                            continue
                        if line == "KWL_SURFACE_STARTED":
                            target = "windows"
                    if target and links[target] and target not in connected:
                        connected.add(target)
                        owner = preview if target == "windows" else None
                        threading.Thread(target=attach, daemon=True,
                                         args=(vm, target, links[target], sources[target], owner, failures,
                                               app_stream and target == "windows")).start()
                status = vm.wait()
                if failures:
                    raise RuntimeError(failures[0])
                if check or status != 0:
                    raise RuntimeError(f"Guest stopped with status {status}")
            finally:
                if timeout:
                    timeout.cancel()
                if vm.poll() is None:
                    vm.terminate()
                    try:
                        vm.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        vm.kill()
                        vm.wait()
                if preview:
                    preview.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--windows-socket", type=Path, help="Private companion screen.sock on Linux")
    mode.add_argument("--windows-app-socket", type=Path, help="Private guest app port for an OSWIZ_SURFACES=1 CD")
    mode.add_argument("--setup-preview", action="store_true", help="Inspect the embedded Windows installer in a disposable VM")
    mode.add_argument("--check", action="store_true", help="Headless desktop boot test with automatic shutdown")
    mac = parser.add_mutually_exclusive_group()
    mac.add_argument("--macos-ssh", nargs=2, metavar=("USER@MAC", "GUEST_IPV4"),
                     help="Forward the running guest from a trusted Mac host")
    mac.add_argument("--macos-socket", type=Path, help="Private SSH-forwarded VNC socket for the Mac guest")
    parser.add_argument("--windows-sha256", help="Expected digest of the original Windows ISO")
    parser.add_argument("--ovmf", type=Path, help="Directory holding the OVMF firmware pair")
    parser.add_argument("--uefi-probe", action="store_true", help="Require the two-slot desktop firmware probe")
    optical_probe.options(parser)
    args = parser.parse_args()
    app_stream = bool(args.windows_app_socket)
    if app_stream:
        args.windows_socket = args.windows_app_socket
    if args.uefi_probe and (args.macos_ssh or args.windows_socket or args.setup_preview or args.macos_socket):
        parser.error("Use --uefi-probe alone or with --check")
    if args.setup_preview != bool(args.windows_sha256) or args.setup_preview != bool(args.ovmf):
        parser.error("Use --setup-preview, --windows-sha256 and --ovmf together")
    if os.name == "posix":
        os.umask(0o077)
    try:
        if args.uefi_probe:
            from disc import Disc
            from uefi import check_reader
            with Disc(args.iso, allow_probe=True) as boot:
                if boot.meta["profile"] != "ShellWiz-UEFI-" + (args.reader or "probe"):
                    raise ValueError("Wrong firmware boot CD profile")
                check_reader(boot.read(boot.verify("boot/kernel.bin"), 2 << 20), args.reader)
        dvd = optical_probe.prepare(args, args.uefi_probe)
        config = (args.windows_sha256, args.ovmf) if args.setup_preview else None
        if args.macos_ssh:
            if sys.platform != "linux" or args.check:
                parser.error("--macos-ssh requires an interactive Linux launch")
            from macos.macmedia import forward_screen
            with forward_screen(*args.macos_ssh) as (sock, _):
                run(args.iso, args.windows_socket, False, sock, config, app_stream=app_stream)
        else:
            run(args.iso, args.windows_socket, args.check, args.macos_socket, config, args.uefi_probe, dvd, args.reader,
                app_stream=app_stream)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
