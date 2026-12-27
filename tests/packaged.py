"""Run trusted Linux desktop payloads as unmodified KernelWiz processes on WHP and TCG."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

from bootfs import pack
from whp import BASE, invoke

PROGRAMS = ("shellwiz keywiz filewiz termwiz sortwiz startwiz storewiz bootwiz "
            "awz bwiz cwz dwz gwz hwz mwz srw swz twz wwz zwz").split()
EXTRA = {"shellwiz": ["--help"], "keywiz": ["--self-check"],
         "gwz": ["--threads 1 KernelWiz message.txt", "--threads 1 -i hello message.txt"],
         "hwz": ["hash --jobs 1 message.txt empty.txt", "hash --jobs 1 --algorithm sha256 hwz"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--keep", type=Path, help="new directory for private WHP test images")
    args = parser.parse_args()
    if args.keep:
        args.keep.mkdir(mode=0o700)
    stage = args.stage.resolve()
    base = BASE.with_name("whp-graphics" if (stage / "lib/kernelwiz/xeyes.tar").exists() else "whp-dynamic")
    subprocess.run(["sha256sum", "--quiet", "-c", "share/doc/oswiz-suite/SHA256SUMS"],
                   cwd=stage, check=True)
    guest = stage / "lib/kernelwiz"
    with tarfile.open(guest / "hwz.tar", "r:") as archive:
        data = {n: archive.extractfile(n).read() for n in (
            "message.txt", "empty.txt", "ld-linux-x86-64.so.2", "libgcc_s.so.1", "libm.so.6", "libc.so.6")}
    failures = []
    with tempfile.TemporaryDirectory(dir=base.parent) as temp, tempfile.TemporaryDirectory() as work:
        root = Path(temp)
        for name in ("message.txt", "empty.txt"):
            (Path(work) / name).write_bytes(data[name])
        shutil.copyfile(stage / "bin/hwz", Path(work) / "hwz")
        runner = root / "whpwiz.exe"
        shutil.copyfile(base / runner.name, runner)
        kernel = root / "kernelwiz.bin"
        shutil.copyfile(guest / kernel.name, kernel)
        print("KernelWiz", hashlib.sha256(kernel.read_bytes()).hexdigest())
        volume = root / "program.tar"
        qemu = [args.qemu.resolve(), "-no-user-config", "-nodefaults", "-no-reboot",
                "-display", "none", "-serial", "stdio", "-monitor", "none", "-nic", "none",
                "-m", "192", "-smp", "1", "-accel", "tcg", "-cpu", "Nehalem,+rdrand",
                "-device", "isa-debug-exit,iobase=0xf4,iosize=4", "-kernel", kernel]
        for app in PROGRAMS:
            failed_at_start = len(failures)
            program = stage / "bin" / app
            volume.write_bytes(pack(program, data))
            print(app, hashlib.sha256(program.read_bytes()).hexdigest())
            for command in ["--version", *EXTRA.get(app, [])]:
                try:
                    expected = subprocess.check_output([program, *command.split()], env={}, cwd=work,
                                                       stdin=subprocess.DEVNULL, timeout=6)
                    output = f"MODULE_OUTPUT {len(expected)}\r\n".encode() + expected + b"\r\nMODULE_DONE 0x100\r\n"
                    tcg, _ = invoke([*qemu, "-initrd", str(volume) + " " + command], 33)
                    whp, _ = invoke([runner, "package", *command.split()], 33)
                    if whp != tcg or not whp.endswith(output):
                        raise RuntimeError((whp[-140:], tcg[-140:], output[-140:]))
                    print(" ", command, "matched Linux on WHP and TCG,", len(expected), "bytes")
                except (RuntimeError, subprocess.SubprocessError) as error:
                    print(" ", command, "failed", error)
                    failures.append((app, command))
            if args.keep and len(failures) == failed_at_start:
                target = args.keep / app
                target.mkdir(mode=0o700)
                for file in (kernel, runner, volume):
                    shutil.copyfile(file, target / file.name)
    if failures:
        raise RuntimeError(failures)
    if args.keep:
        shutil.copytree(stage / "share/doc", args.keep / "notices")
        with (args.keep / "SHA256SUMS").open("w") as manifest:
            for app in PROGRAMS:
                for path in sorted((args.keep / app).iterdir()):
                    print(hashlib.sha256(path.read_bytes()).hexdigest(), " " + str(path.relative_to(args.keep)),
                          file=manifest)


if __name__ == "__main__":
    main()
