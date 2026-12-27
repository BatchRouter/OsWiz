"""Run a KernelWiz ISO with no writable disks, network adapters or host shares."""
import argparse
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading

from relay import forward, private

CPU = "max,svm=on,npt=on,la57=off,xsave=off"
MARKERS = ["Entering KernelWiz", "SVM_CAPS", "KW_MEDIA", "SVM_IO_OK", "SVM_GUARD_OK",
           "KW_DISPLAY 1152x720", "SVM_LINUX_ENTER ram_mib=1472", "KWL_DESKTOP_INIT",
           "KWL_X11_READY", "KWL_MAPPED ShellWiz Desktop", "KWL_MAPPED ShellWiz Taskbar",
           "KWL_DESKTOP_READY", "KWL_DESKTOP_DONE"]


def machine(qemu, iso, link=None, headless=False, mac_link=None):
    if not stat.S_ISREG(iso.lstat().st_mode):
        raise ValueError("Use a regular OsWiz ISO file")
    cmd = [qemu, "-no-user-config", "-nodefaults", "-no-reboot", "-nic", "none",
           "-name", "OsWiz - KernelWiz - ShellWiz", "-monitor", "none", "-serial", "stdio",
           "-smp", "1", "-m", "2048", "-cpu", CPU, "-accel", "tcg", "-device", "VGA",
           "-device", "virtio-tablet-pci,disable-legacy=on",
           "-device", "isa-debug-exit,iobase=0xf4,iosize=4",
           "-boot", "order=d,strict=on", "-drive",
           "media=cdrom,format=raw,readonly=on,file=" + str(iso.absolute()).replace(",", ",,")]
    if headless:
        cmd.extend(["-display", "none"])
    for name, addr, path in (("windows", 10, link), ("macos", 11, mac_link)):
        if not path:
            continue
        endpoint = str(path).replace(",", ",,")
        cmd.extend(["-chardev", f"socket,id={name},server=on,wait=off,path={endpoint}",
                    "-device", f"virtio-serial-pci,id={name}bus,addr={addr:#x},disable-modern=on,max_ports=1",
                    "-device", f"virtconsole,bus={name}bus.0,chardev={name},nr=0"])
    return cmd


def verify(lines):
    order = iter(lines)
    for marker in MARKERS:
        if not any(marker in line for line in order):
            raise RuntimeError(f"Missing or out-of-order marker: {marker}")
    if not any("KW_DISPLAY_FRAME bytes=3317760" in x for x in lines):
        raise RuntimeError("KernelWiz did not present a desktop frame")


def attach(vm, name, link, display, preview, failures):
    try:
        if preview is not None:
            preview.wait_ready()
        forward(link, display)
        print(f"OSWIZ_DISCONNECTED {name}", flush=True)
    except (OSError, RuntimeError, ValueError) as exc:
        if vm.poll() is None:
            failures.append(f"{name} display failed: {exc}")
            print(failures[-1], file=sys.stderr, flush=True)
            if preview is not None:
                vm.terminate()


def run(iso, display=None, check=False, mac=None, setup=None):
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
                          check, links["macos"])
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
                    if check and "KWL_DESKTOP_DONE" in line:
                        verify(lines)
                        print("Verified the KernelWiz boot order, display, desktop and taskbar.")
                        return
                    if preview and line == "KWL_DESKTOP_INIT":
                        if not any("SVM_LINUX_ENTER" in x for x in lines):
                            raise RuntimeError("Windows preview requested before KernelWiz handoff")
                        preview.start()
                    # Older CDs announce only the Windows listener. Newer CDs
                    # request a connection once the specific viewer has opened.
                    target = {"KWL_CONSOLE_LISTEN": "windows", "KWL_CONSOLE_OPEN windows": "windows",
                              "KWL_CONSOLE_OPEN macos": "macos"}.get(line)
                    if target and links[target] and target not in connected:
                        connected.add(target)
                        owner = preview if target == "windows" else None
                        threading.Thread(target=attach, daemon=True,
                                         args=(vm, target, links[target], sources[target], owner, failures)).start()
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
    mode.add_argument("--setup-preview", action="store_true", help="Inspect the embedded Windows installer in a disposable VM")
    mode.add_argument("--check", action="store_true", help="Headless desktop boot test with automatic shutdown")
    mac = parser.add_mutually_exclusive_group()
    mac.add_argument("--macos-ssh", nargs=2, metavar=("USER@MAC", "GUEST_IPV4"),
                     help="Forward the running guest from a trusted Mac host")
    mac.add_argument("--macos-socket", type=Path, help="Private SSH-forwarded VNC socket for the Mac guest")
    parser.add_argument("--windows-sha256", help="Expected digest of the original Windows ISO")
    parser.add_argument("--ovmf", type=Path, help="Directory holding the OVMF firmware pair")
    args = parser.parse_args()
    if args.setup_preview != bool(args.windows_sha256) or args.setup_preview != bool(args.ovmf):
        parser.error("Use --setup-preview, --windows-sha256 and --ovmf together")
    if os.name == "posix":
        os.umask(0o077)
    try:
        config = (args.windows_sha256, args.ovmf) if args.setup_preview else None
        if args.macos_ssh:
            if sys.platform != "linux" or args.check:
                parser.error("--macos-ssh requires an interactive Linux launch")
            from macos.macmedia import forward_screen
            with forward_screen(*args.macos_ssh) as (sock, _):
                run(args.iso, args.windows_socket, False, sock, config)
        else:
            run(args.iso, args.windows_socket, args.check, args.macos_socket, config)
    except (OSError, RuntimeError, ValueError) as exc:
        parser.error(str(exc))
