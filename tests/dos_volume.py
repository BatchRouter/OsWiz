"""One PE, synthetic file, Linux QEMU TCG and Windows WHP. No host paths in the guest."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile

from bootfs import pack

DATA = b"OSWIZ_GAME_DATA_OK\n"
KEY = "windows/d/SteamLibrary/steamapps/common/OsWiz Test/data.txt"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("qemu", "host", "probe"):
        parser.add_argument("--"+key, required=True, type=Path)
    args = parser.parse_args()
    host = args.host.resolve()
    print("Probe SHA256", hashlib.sha256(args.probe.read_bytes()).hexdigest())
    with tempfile.TemporaryDirectory(dir=host.parent) as temp:
        run = Path(temp)
        for name in ("kernelwiz.bin", "whpwiz.exe"):
            shutil.copyfile(host/name, run/name)
        volume = run/"program.tar"
        volume.write_bytes(pack(args.probe, {KEY: DATA, KEY.replace("/d/", "/c/"): b"WRONG_DRIVE"}))
        qemu = [args.qemu.resolve(), "-no-user-config", "-nodefaults", "-no-reboot",
                "-display", "none", "-serial", "stdio", "-monitor", "none", "-nic", "none",
                "-m", "64", "-smp", "1", "-accel", "tcg", "-cpu", "Nehalem",
                "-device", "isa-debug-exit,iobase=0xf4,iosize=4", "-kernel", "kernelwiz.bin",
                "-initrd", "program.tar paths"]
        for label, cmd in [("TCG", qemu), ("WHP", [run/"whpwiz.exe", "package", "paths"])]:
            proc = subprocess.run(cmd, cwd=run, capture_output=True, timeout=30)
            log = (proc.stdout + proc.stderr).replace(b"\r", b"")
            if (proc.returncode != 33 or DATA not in log or b"MODULE_DONE 0x100" not in log
                    or b"MODULE_START Windows " not in log or b"WRONG_DRIVE" in log):
                raise RuntimeError((label, proc.returncode, log[-500:]))
            print(label, "PE path, drive isolation, handle offsets and EOF passed")


if __name__ == "__main__":
    main()
