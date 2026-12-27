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


def machine(qemu, iso, link=None, headless=False):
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
    if link:
        cmd.extend(["-chardev", "socket,id=remote,server=on,wait=off,path=" + str(link),
                    "-device", "virtio-serial-pci,disable-modern=on,max_ports=1",
                    "-device", "virtconsole,chardev=remote,nr=0"])
    return cmd


def verify(lines):
    order = iter(lines)
    for marker in MARKERS:
        if not any(marker in line for line in order):
            raise RuntimeError(f"Missing or out-of-order marker: {marker}")
    if not any("KW_DISPLAY_FRAME bytes=3317760" in x for x in lines):
        raise RuntimeError("KernelWiz did not present a desktop frame")


def run(iso, display, check):
    if display:
        private(display)
    with tempfile.TemporaryDirectory(prefix="oswiz-") as tmp:
        link = Path(tmp) / "link" if display else None
        command = machine(os.environ.get("QEMU", "qemu-system-x86_64"), iso, link, check)
        with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT) as vm:
            # A quiet interactive desktop can remain open indefinitely.
            timeout = threading.Timer(420, vm.kill) if check else None
            if timeout:
                timeout.start()
            lines = []
            connected = False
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
                    if display and not connected and "KWL_CONSOLE_LISTEN" in line:
                        connected = True
                        threading.Thread(target=forward, args=(link, display), daemon=True).start()
                status = vm.wait()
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--windows-socket", type=Path, help="Private companion screen.sock on Linux")
    mode.add_argument("--check", action="store_true", help="Headless boot test with automatic shutdown")
    args = parser.parse_args()
    if args.windows_socket and sys.platform != "linux":
        parser.error("Use a Linux lab for the companion socket")
    if os.name == "posix":
        os.umask(0o077)
    try:
        run(args.iso, args.windows_socket, args.check)
    except (OSError, RuntimeError, ValueError) as exc:
        parser.error(str(exc))
