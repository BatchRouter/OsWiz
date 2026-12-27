"""Read-only Windows media control in QEMU UEFI, independent of KernelWiz.

Capture only the disposable VM. No writable OS disk, networking, installer
automation, profile or host shares. Requires explicit local media and firmware.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time


def request(stream, name, **args):
    message = json.dumps({"execute": name, "arguments": args}).encode() + b"\n"
    stream.write(message)
    stream.flush()
    while True:
        reply = json.loads(stream.readline())
        if "error" in reply:
            raise RuntimeError(reply["error"])
        if "return" in reply:
            return reply["return"]


def run(cmd, base, out, seconds):
    with subprocess.Popen(cmd, cwd=base, stdin=subprocess.DEVNULL) as vm:
        try:
            with socket.socket(socket.AF_UNIX) as ctl:
                ctl.settimeout(45)
                for _ in range(150):
                    if vm.poll() is not None:
                        raise RuntimeError(f"VM stopped at startup ({vm.returncode})")
                    if (base / "control").exists():
                        break
                    time.sleep(.1)
                ctl.connect(str(base / "control"))
                with ctl.makefile("rwb") as stream:
                    version = json.loads(stream.readline())["QMP"]["version"]["qemu"]
                    print("QEMU TCG / independent Windows control", version, flush=True)
                    request(stream, "qmp_capabilities")
                    start = time.monotonic()
                    captured = 0
                    for i in range(1, seconds + 1):
                        time.sleep(max(0, start + i - time.monotonic()))
                        if vm.poll() is not None:
                            raise RuntimeError(f"VM stopped at {i}s")
                        if (out / "stop").exists():
                            break
                        # UEFI optical boot prompt. No keys after the initial boot interval.
                        if i <= 25 and time.monotonic() - start <= 25:
                            request(stream, "send-key", keys=[{"type": "qcode", "data": "spc"}])
                        if i in (5, 12, 24, 45, 70, 100) or i % 60 == 0 or i == seconds:
                            request(stream, "screendump", filename="frame.ppm")
                            dest = out / f"boot-{i:04}.ppm"
                            shutil.copyfile(base / "frame.ppm", dest)
                            if dest.stat().st_size < 1024:
                                raise RuntimeError("Missing framebuffer data")
                            captured += 1
                            print(dest.name, request(stream, "query-status")["status"], flush=True)
                    request(stream, "quit")
                    vm.wait(timeout=15)
                    print("Captures", captured, "Inspect them to determine the boot stage.")
        finally:
            if vm.poll() is None:
                vm.kill()
                vm.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iso", type=Path, required=True)
    parser.add_argument("--ovmf", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seconds", type=int, default=900)
    opts = parser.parse_args()
    iso = opts.iso.resolve(strict=True)
    if not iso.is_file() or iso.suffix.lower() != ".iso" or not 30 <= opts.seconds <= 2400:
        parser.error("Use a regular .iso file and a timeout from 30 to 2400 seconds")
    code = (opts.ovmf / "OVMF_CODE_4M.secboot.fd").resolve(strict=True)
    template = (opts.ovmf / "OVMF_VARS_4M.ms.fd").resolve(strict=True)
    opts.out.mkdir(mode=0o700)
    out = opts.out.resolve()
    with iso.open("rb") as f:
        print("ISO SHA256", hashlib.file_digest(f, "sha256").hexdigest(), flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        # Fixed names avoid interpreting arbitrary media names as QEMU options.
        (base / "media.iso").symlink_to(iso)
        (base / "code.fd").symlink_to(code)
        shutil.copyfile(template, base / "vars.fd")
        cmd = [os.environ.get("QEMU", "qemu-system-x86_64"),
               "-no-user-config", "-nodefaults", "-no-reboot", "-display", "none",
               "-machine", "q35,smm=on", "-accel", "tcg,thread=single", "-cpu", "Nehalem",
               "-m", "4096", "-smp", "2", "-nic", "none",
               "-global", "driver=cfi.pflash01,property=secure,value=on",
               "-drive", "if=pflash,unit=0,format=raw,readonly=on,file=code.fd",
               "-drive", "if=pflash,unit=1,format=raw,file=vars.fd",
               "-device", "VGA", "-drive", "file=media.iso,format=raw,media=cdrom,readonly=on",
               "-boot", "order=d", "-qmp", "unix:control,server=on,wait=off"]
        run(cmd, base, out, opts.seconds)


if __name__ == "__main__":
    main()
