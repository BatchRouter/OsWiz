"""Launch the diskless KernelWiz SVM lab, using only existing local files."""
import argparse
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import time

CPU = "max,svm=on,npt=on,la57=off"
PROBE = b"OSWIZL2\0"
IO_OK = b"SVM_IO_OK exits=4 reply=42 halt=1"
GUARD_OK = b"SVM_GUARD_OK nested_page_fault=0x10000000"
LINUX_OK = (b"SVM_LINUX_ENTER ram_mib=256 entry=0x1000200", b"kernel=",
            b"OSWIZ_ELF_OK uid=1000 exit=0", b"OSWIZ_READY", b"OSWIZ_DONE",
            b"SVM_LINUX_OK io_exits=")


def make_module(kernel, initrd, mode="linux"):
    for path in (kernel, initrd):
        if not path.is_file():
            raise ValueError(f"Expected an existing regular file: {path}")
    n, r = kernel.stat().st_size, initrd.stat().st_size
    if n < 4096 or not 110 <= r <= 32 << 20 or n + r + 16 > 80 << 20:
        raise ValueError("Kernel or initramfs size outside the lab profile")
    bz, ram = kernel.read_bytes(), initrd.read_bytes()
    if len(bz) != n or len(ram) != r or bz[514:518] != b"HdrS" or not ram.startswith(b"070701"):
        raise ValueError("Expected a Linux bzImage and an uncompressed newc archive")
    return struct.pack("<7sBII", b"OSWIZL2", {"linux": 1, "console": 2, "storage": 3}[mode], n, r) + bz + ram


def machine(qemu, monitor, payload, cpu=CPU, memory=1792):
    # The outer -kernel is always KernelWiz. Linux is opaque module data to QEMU.
    return [qemu, "-no-user-config", "-nodefaults", "-no-reboot", "-display", "none",
            "-monitor", "none", "-serial", "stdio", "-nic", "none", "-smp", "1",
            "-accel", "tcg", "-cpu", cpu, "-m", str(memory),
            "-device", "isa-debug-exit,iobase=0xf4,iosize=4",
            "-kernel", str(monitor), "-initrd", str(payload)]


def check(cmd, markers, status=33):
    result = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=100)
    output = result.stdout.replace(b"\r", b"")
    sys.stdout.buffer.write(output)
    sys.stdout.buffer.flush()
    if result.returncode != status or any(m in output for m in
            (b"KERNELWIZ_PANIC", b"Kernel panic", b"OSWIZ_FAIL", b"BUG:", b"Oops:")):
        raise RuntimeError(f"Unexpected result {result.returncode}, expected {status}")
    start = 0
    for marker in markers:
        where = output.find(marker, start)
        if where < 0:
            raise RuntimeError(f"Missing or out-of-order marker {marker!r}")
        start = where + len(marker)
    if status != 33 and b"SVM_LINUX_ENTER" in output:
        raise RuntimeError("Rejected input reached the Linux entry point")


def console(cmd):
    if sys.platform != "win32":
        return subprocess.run(cmd, timeout=1800).returncode

    # An entire line arriving in one Windows pipe write could overrun the
    # virtual UART during testing. Pace only this VM's stdin. The daemon
    # exits with this short-lived launcher if the VM goes away first.
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, bufsize=0) as vm:
        def relay():
            try:
                while vm.poll() is None:
                    chunk = os.read(0, 256)
                    if not chunk:
                        return
                    for char in chunk.replace(b"\r\n", b"\n"):
                        vm.stdin.write(bytes([char]))
                        time.sleep(.075)
            except (OSError, ValueError):
                return

        threading.Thread(target=relay, daemon=True).start()
        try:
            return vm.wait(timeout=1800)
        finally:
            if vm.poll() is None:
                vm.kill()
                vm.wait(timeout=10)


def main():
    out = Path(os.environ.get("OUT", "out"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["probe", "linux", "console", "storage", "reject"])
    parser.add_argument("--monitor", type=Path, default=out / "monitor/kernelwiz-svm.bin")
    parser.add_argument("--kernel", type=Path, default=os.environ.get("KERNEL"))
    parser.add_argument("--initrd", type=Path, default=out / "oswiz.cpio")
    args = parser.parse_args()
    if not args.monitor.is_file():
        parser.error("Build the monitor first with bash scripts/build-monitor.sh")
    qemu = os.environ.get("QEMU", "qemu-system-x86_64")
    with tempfile.TemporaryDirectory(prefix="oswiz-monitor-") as directory:
        module = Path(directory) / "boot.bin"
        cmd = machine(qemu, args.monitor, module)
        if args.mode == "reject":
            module.write_bytes(PROBE)
            check(machine(qemu, args.monitor, module, cpu="Nehalem"), [b"SVM_UNAVAILABLE"], 35)
            check(machine(qemu, args.monitor, module, memory=512), [b"SVM_REJECT ram_or_format"], 35)
            module.write_bytes(b"WRONGIMG")
            check(cmd, [b"SVM_REJECT ram_or_format"], 35)
            for data in [b"OSWIZL2\1", b"OSWIZL2\1" + b"\xff" * 8,
                         struct.pack("<7sBII", b"OSWIZL2", 1, 4096, 110) + bytes(4206)]:
                module.write_bytes(data)
                check(cmd, [IO_OK, GUARD_OK, b"SVM_REJECT linux image"], 35)
            print("Six negative cases passed")
            return
        if args.mode == "probe":
            module.write_bytes(PROBE)
            check(cmd, [IO_OK, GUARD_OK])
            return
        if args.kernel is None:
            parser.error("Use --kernel or set KERNEL to a trusted local Linux bzImage")
        module.write_bytes(make_module(args.kernel, args.initrd, args.mode))
        if args.mode == "console":
            print("Nested Linux console. Try status, native, poweroff.", flush=True)
            status = console(cmd)
            if status != 33:
                raise RuntimeError(f"Unexpected VM exit {status}")
        else:
            extra = [b"OSWIZ_FOLDER_OK notes=21 pattern=1537 reader=mtype",
                     b"OSWIZ_STORAGE_OK ext4=linux ntfs=windows uid=1000"] if args.mode == "storage" else []
            check(cmd, [IO_OK, GUARD_OK, LINUX_OK[0], *extra, *LINUX_OK[1:]])


if __name__ == "__main__":
    main()
