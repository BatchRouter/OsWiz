#!/usr/bin/env python3
"""Boot one diskless OsWiz guest and carry its raw RFB stream over binary stdio."""

import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import tempfile
import time


def relay(display, vm):
    """Bound each direction independently so a slow frame can't block input."""
    display.setblocking(False)
    os.set_blocking(1, False)
    to_guest = bytearray()
    to_viewer = bytearray()
    limit = 256 * 1024
    while vm.poll() is None:
        readers = []
        writers = []
        if len(to_guest) < limit:
            readers.append(0)
        if len(to_viewer) < limit:
            readers.append(display)
        if to_guest:
            writers.append(display)
        if to_viewer:
            writers.append(1)
        readable, writable, _ = select.select(readers, writers, [], 0.3)
        if 0 in readable:
            data = os.read(0, 16384)
            if not data:
                return
            to_guest.extend(data)
        if display in writable:
            sent = display.send(to_guest)
            del to_guest[:sent]
        if display in readable:
            data = display.recv(65536)
            if not data:
                return
            to_viewer.extend(data)
        if 1 in writable:
            sent = os.write(1, to_viewer)
            del to_viewer[:sent]


def wait_ready(vm, serial):
    """Defer the RFB handshake until the guest sets its graphics mode."""
    deadline = time.monotonic() + 45
    closed = select.poll()
    # Observe a disconnected viewer without consuming pipelined protocol bytes.
    closed.register(0, 0)
    while time.monotonic() < deadline:
        if vm.poll() is not None:
            raise RuntimeError(f"QEMU exited during boot ({vm.returncode})")
        log = serial.read_bytes() if serial.exists() else b""
        if b"SHELLWIZ_READY" in log:
            return True
        if b"KERNELWIZ_FAIL" in log or b"KERNELWIZ_PANIC" in log:
            raise RuntimeError("KernelWiz failed during boot")
        # A closed input pipe can arrive before the first desktop frame.
        if closed.poll(50):
            return False
    raise TimeoutError("Timed out waiting for SHELLWIZ_READY")


def main():
    image = Path(os.environ.get("OUT", "out")) / "oswiz.bin"
    if not image.is_file():
        raise FileNotFoundError("Build the desktop with bash scripts/build-desktop.sh")
    accel = os.environ.get("ACCEL", "tcg")
    if accel not in ("tcg", "kvm"):
        raise ValueError("Use ACCEL=tcg or ACCEL=kvm")
    # Keep unauthenticated RFB private to this process's Linux user. No TCP listener.
    with tempfile.TemporaryDirectory(prefix="oswiz-", dir="/tmp") as work:
        serial = Path(work) / "serial.log"
        endpoint = Path(work) / "display.sock"
        diagnostics = Path(work) / "qemu.log"
        cmd = [os.environ.get("QEMU", "qemu-system-x86_64"),
               "-no-user-config", "-nodefaults", "-no-reboot",
               "-name", "OsWiz - KernelWiz - Native apps",
               "-display", "none", "-vnc", f"unix:{endpoint}",
               "-serial", f"file:{serial}", "-monitor", "none", "-nic", "none",
               "-m", "64", "-smp", "1", "-accel", accel,
               "-cpu", "host" if accel == "kvm" else "Nehalem",
               "-device", "VGA", "-device", "virtio-tablet-pci,disable-legacy=on",
               "-device", "isa-debug-exit,iobase=0xf4,iosize=4", "-kernel", str(image)]
        with diagnostics.open("wb") as errors, subprocess.Popen(
                cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors) as vm:
            try:
                if wait_ready(vm, serial):
                    with socket.socket(socket.AF_UNIX) as display:
                        display.connect(str(endpoint))
                        relay(display, vm)
                    if vm.poll() is not None and vm.returncode not in (0, 33):
                        raise RuntimeError(f"Unexpected QEMU exit {vm.returncode}")
            except (OSError, RuntimeError):
                for path in (serial, diagnostics):
                    if path.exists():
                        print(path.read_text(errors="replace")[-1400:], file=sys.stderr)
                raise
            finally:
                if vm.poll() is None:
                    vm.terminate()
                    try:
                        vm.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        vm.kill()
                        vm.wait()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as error:
        print(f"OsWiz viewer: {error}", file=sys.stderr)
        sys.exit(1)
