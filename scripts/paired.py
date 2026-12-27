"""Run the trusted, diskless KernelWiz two-guest experiments in QEMU TCG."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "media"))
import optical_probe
from uefi import check_reader, firmware, require_backend

if __package__:
    from . import nested
else:
    import nested

CPU = nested.CPU + ",xsave=off"
START = "KW_PAIR_START ctl=0x6000000/0x6100000 ram=0x8000000/0x20000000 mib=256 asids=1/2"
READY = ["OSWIZ_ELF_OK uid=1000 exit=0", "OSWIZ_READY"]


def pack(kernel, initrd, folder=None, reader=None):
    data = bytearray(nested.make_module(kernel, initrd))
    data[7] = 5 if folder is None else 6
    if folder is not None:
        data.extend(firmware(folder, reader))
    if len(data) > 80 << 20:
        raise ValueError("Paired module exceeds the lab limit")
    return data


def markers(uefi, optical=None):
    start = [nested.IO_OK.decode(), nested.GUARD_OK.decode(), START, *READY]
    if uefi:
        return start + [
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
            *([optical] if optical else []),
            "OSWIZ_FIRMWARE_OK slot=1 first_write=0x80b000",
            "OSWIZ_DONE", "KW_OVMF_OK linux_resumed=1",
        ]
    words = [f"KW_PAIR_RPC round={n} request={0x5aa50000 | n:#x} reply={0xcafe0000 | n*n:#x}"
             for n in range(1, 9)]
    end = []
    for slot in (2, 1):
        end.extend([f"OSWIZ_PAIR_OK slot={slot} rounds=8", "OSWIZ_DONE", f"KW_PAIR_EXIT slot={slot}"])
    return start + READY + words + end + ["KW_PAIR_OK guests=2 rounds=8"]


def validate(output, status, uefi, optical=None, reader=None):
    if status != 33 or any(word in output for word in
                          ("PANIC", "Kernel panic", "OSWIZ_FAIL", "BUG:", "Oops:", "SVM_REJECT")):
        raise RuntimeError(f"Failed guest or unexpected QEMU status {status}")
    transcript = [line for line in output.splitlines() if
                  line.startswith(("SVM_IO_", "SVM_GUARD_", "OSWIZ_", "KW_PAIR_", "KW_OVMF_", "KW_OPTICAL_", "KW_EFI_", "KW_NT_", "EFI_"))]
    expected = markers(uefi, optical)
    if reader:
        expected = optical_probe.reader_events(reader, optical, expected, transcript)
    if transcript != expected:
        for i, marker in enumerate(expected):
            if i >= len(transcript) or transcript[i] != marker:
                raise RuntimeError(f"Expected ordered event {i+1}: {marker}")
        raise RuntimeError("Unexpected trailing events")


def main():
    out = Path(os.environ.get("OUT", "out"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["pair", "firmware", "reject"])
    parser.add_argument("--kernel", type=Path, default=os.environ.get("KERNEL"))
    parser.add_argument("--initrd", type=Path, default=out / "oswiz.cpio")
    parser.add_argument("--monitor", type=Path, default=out / "monitor/kernelwiz-svm.bin")
    parser.add_argument("--ovmf", type=Path)
    optical_probe.options(parser, manager=True)
    parser.add_argument("--show", action="store_true", help="Display the board, nt or hpet test in a QEMU window")
    parser.add_argument("--stage-dvd", action="store_true",
                        help="Cache the pinned DVD in temporary storage while verifying its digest")
    args = parser.parse_args()
    if args.stage_dvd and not args.reader:
        parser.error("--stage-dvd requires a pinned --reader")
    if args.show and args.reader not in optical_probe.GRAPHICAL:
        parser.error("--show requires --reader board, nt or hpet")
    uefi = args.mode == "firmware"
    if uefi != bool(args.ovmf):
        parser.error("Use --ovmf DIRECTORY only and always with firmware")
    if not args.monitor.is_file() or not args.kernel:
        parser.error("Build the monitor and provide a trusted --kernel or KERNEL")
    qemu = os.environ.get("QEMU", "qemu-system-x86_64")
    version = subprocess.check_output([qemu, "--version"], text=True, timeout=15)
    print(version.splitlines()[0], "accelerator=TCG", flush=True)
    if uefi:
        require_backend(version)
    if args.monitor.stat().st_size > 2 << 20:
        raise ValueError("Unexpected monitor size")
    check_reader(args.monitor.read_bytes(), args.reader)
    with tempfile.TemporaryDirectory(prefix="oswiz-pair-") as directory:
        if args.reader:
            print("Checking the original Windows DVD and startup file. This can take several minutes.", flush=True)
        extra, optical = optical_probe.prepare(args, uefi, Path(directory) if args.stage_dvd else None)
        payload = Path(directory) / "boot.bin"
        payload.write_bytes(pack(args.kernel, args.initrd, args.ovmf, args.reader))
        if args.mode == "reject":
            nested.check(nested.machine(qemu, args.monitor, payload, nested.CPU + ",xsave=on"),
                         [nested.GUARD_OK, b"KW_PAIR_REJECT require=xsave-off,two-asids"], 35)
            return
        timeout = 1800 if args.reader in ("wim", *optical_probe.GRAPHICAL) else 180
        cmd = nested.machine(qemu, args.monitor, payload, CPU) + extra
        if args.reader in optical_probe.GRAPHICAL:
            title = {"board": "Windows loader", "nt": "Windows kernel probe",
                     "hpet": "Windows timer probe"}[args.reader]
            cmd += ["-device", "ramfb", "-name", "OsWiz - KernelWiz - " + title]
            if args.show:
                cmd[cmd.index("-display") + 1] = "sdl"
        if args.reader in optical_probe.KERNEL:
            # Keep QEMU serial output independent of host console buffering.
            serial = Path(directory) / "guest.log"
            cmd[cmd.index("-serial") + 1] = "file:" + str(serial)
        result = subprocess.run(cmd, timeout=timeout,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        output = result.stdout.decode(errors="replace").replace("\r", "")
        if args.reader in optical_probe.KERNEL and serial.is_file():
            output += serial.read_text(errors="replace")
        print(output, end="", flush=True)
        validate(output, result.returncode, uefi, optical, args.reader)
        print("Verified ordered guest events and clean QEMU exit.")
        if args.reader == "hpet":
            print("Observed NT rearm timer 0, acknowledge the interrupt and return control to Linux.")
            print("Stopped at the first acknowledgement. Windows PE userspace and Setup remain unverified.")
        if args.reader == "board":
            print("Observed the Windows loader's ExitBootServices notification and Linux resume.")
            print("Windows kernel entry and Setup are unverified.")
        if args.reader == "nt":
            print("Observed ntoskrnl.exe, I/O APIC access, a decreasing local timer and Linux resume.")
            print("Stopped during hardware discovery. Windows PE startup and Setup remain unverified.")
        if args.reader == "wim":
            print("Verified the complete boot.wim transfer and Linux resume. Stopped before Windows PE startup.")
        if args.reader == "manager":
            print("Verified the first 16 MiB of boot.wim reads and resumed Linux. Windows PE boot remains unverified.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
