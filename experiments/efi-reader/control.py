"""Synthetic, disposable read-only FAT12 media for the stock OVMF control."""
import argparse
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import zlib


def fat(payload, serial, name=b"BOOTX64 EFI"):
    # Standard 1.44 MB superfloppy layout. No partition, no boot code.
    sector = 512
    data = bytearray(2880 * sector)
    data[:11] = b"\xeb\x3c\x90KWLAB   "
    struct.pack_into("<HBHBHHBHHHII", data, 11, 512, 1, 1, 2, 224, 2880, 0xf0, 9, 18, 2, 0, 0)
    struct.pack_into("<BBBI11s8s", data, 36, 0, 0, 0x29, serial, b"KW LAB     ", b"FAT12   ")
    data[510:512] = b"\x55\xaa"
    table = bytearray(9 * sector)
    table[:3] = b"\xf0\xff\xff"

    def link(cluster, target):
        off = 3 * cluster // 2
        old, = struct.unpack_from("<H", table, off)
        shift = 4 * (cluster & 1)
        struct.pack_into("<H", table, off, (old & ~(0xfff << shift)) | target << shift)

    def entry(block, slot, label, cluster, size=0):
        struct.pack_into("<11sB14xHI", data, block * sector + slot * 32,
                         label, 0x20 if size else 0x10, cluster, size)

    entry(19, 0, b"EFI        ", 2)
    entry(33, 0, b".          ", 2)
    entry(33, 1, b"..         ", 0)
    entry(33, 2, b"BOOT       ", 3)
    entry(34, 0, b".          ", 3)
    entry(34, 1, b"..         ", 2)
    entry(34, 2, name, 4, len(payload))
    link(2, 0xfff)
    link(3, 0xfff)
    if not 0 < len(payload) <= (2880 - 35) * sector:
        raise ValueError("Invalid fixture size")
    last = 3 + (len(payload) + sector - 1) // sector
    for cluster in range(4, last + 1):
        link(cluster, cluster + 1 if cluster < last else 0xfff)
    for start in (sector, 10 * sector):
        data[start:start + len(table)] = table
    data[35 * sector:35 * sector + len(payload)] = payload
    return bytes(data)


def run(args, work, case, second, expected):
    trace = work / f"{case}.txt"
    command = [args.qemu, "-no-user-config", "-nodefaults", "-no-reboot", "-nic", "none",
               "-machine", "q35", "-accel", "tcg", "-cpu", "Nehalem", "-smp", "1",
               "-m", "256", "-display", "none", "-monitor", "none", "-serial", "none",
               "-bios", args.ovmf, "-device", "isa-debug-exit,iobase=0xf4,iosize=4",
               "-debugcon", f"file:{trace}", "-global", "isa-debugcon.iobase=0xe9"]
    if args.firmware:
        command.extend(["-L", args.firmware])
    for n, data in enumerate((args.boot, second), 1):
        disk = work / f"{case}-{n}.img"
        disk.write_bytes(data)
        disk.chmod(0o400)
        command.extend(["-drive", f"if=none,id=d{n},file={disk},format=raw,readonly=on",
                        "-device", f"virtio-blk-pci,drive=d{n},bootindex={n}"])
    process = subprocess.run(command, stdin=subprocess.DEVNULL, timeout=90)
    log = trace.read_text()
    print(case, log, sep="\n", flush=True)
    counts = re.search(r"^EFI_READER_HANDLES block=(\d+) fs=(\d+)$", log, re.M)
    if (not counts or min(map(int, counts.groups())) < 2 or log.splitlines()[-1] != expected
            or process.returncode != (33 if case == "present" else 35)):
        raise SystemExit(f"{case} failed, QEMU exit {process.returncode}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("ovmf", type=Path, help="stock combined x64 OVMF.fd")
    parser.add_argument("--qemu", default="qemu-system-x86_64")
    parser.add_argument("--firmware", help="optional directory for QEMU's -L")
    args = parser.parse_args()
    args.boot = fat(args.app.read_bytes(), 1)
    payload = bytes((i * 13 + 19) & 255 for i in range(131119))
    with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR", "/var/tmp")) as scratch:
        run(args, Path(scratch), "present", fat(payload, 2),
            f"EFI_READER_OK bytes={len(payload)} crc32=0x{zlib.crc32(payload):08x}")
        run(args, Path(scratch), "missing", fat(payload, 3, b"OTHER   BIN"), "EFI_READER_MISSING")
