"""Compare KernelWiz serial transcripts on WHP and QEMU TCG under WSL."""
import argparse
import hashlib
from pathlib import Path
import shutil
import statistics
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "out/gui/whp"
PROGRAMS = {"linux": "linux.elf", "mac": "macos.macho", "windows": "windows.exe",
            "busybox": "busybox", "hwz": "hwz.tar"}


def invoke(command, code, data=b""):
    start = time.perf_counter()
    result = subprocess.run(command, input=data, capture_output=True, timeout=16)
    elapsed = (time.perf_counter() - start) * 1000
    if result.returncode != code:
        raise RuntimeError((command[0], result.returncode, result.stdout[-240:], result.stderr[-240:]))
    if b"\r\nKERNELWIZ_PASS\r\n" not in result.stdout:
        raise RuntimeError("Kernel self-test failed")
    return result.stdout, elapsed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=5, choices=range(1, 26))
    parser.add_argument("--files", action="store_true", help="use the boot filesystem profile")
    parser.add_argument("--dynamic", action="store_true", help="use packaged HashWiz and glibc")
    parser.add_argument("--graphics", action="store_true", help="use the display-capable host and kernel")
    args = parser.parse_args()
    args.dynamic |= args.graphics
    args.files |= args.dynamic
    base = BASE.with_name("whp-files") if args.files else BASE
    if args.dynamic:
        base = BASE.with_name("whp-graphics" if args.graphics else "whp-dynamic")
    print("KernelWiz image SHA256", hashlib.sha256((base / "kernelwiz.bin").read_bytes()).hexdigest())
    qemu = [args.qemu.resolve(), "-no-user-config", "-nodefaults", "-no-reboot",
            "-display", "none", "-serial", "stdio", "-monitor", "none", "-nic", "none",
            "-m", "64", "-smp", "1", "-accel", "tcg", "-cpu", "Nehalem",
            "-device", "isa-debug-exit,iobase=0xf4,iosize=4", "-kernel", base / "kernelwiz.bin"]
    runner = base / "whpwiz.exe"
    boot, _ = invoke([runner, "selftest"], 33)
    if not (boot.endswith(b"oswiz> poweroff\r\nOSWIZ_DONE\r\n") and
            boot.count(b"MEMORY_GUARD_OK") == 3 and boot.count(b"KERNELWIZ_PASS") == 2 and
            b"tasks=14  syscalls=35" in boot):
        raise RuntimeError(boot)
    print("WHP boot, ring transitions, repeated memory guard, status and shutdown passed")
    commands = ["linux", "windows", "mac", "busybox cal 12 2026", "busybox cal 2 2028",
                "busybox factor 65535 2027", "busybox seq 5 5 50", "busybox seq 200",
                "busybox expr 124 + 55", "busybox printf %08d 1234"]
    if args.files:
        commands += ["hwz hash --jobs 1 message.txt empty.txt",
                     "hwz hash --jobs 1 --algorithm sha256 message.txt empty.txt",
                     "hwz hash --jobs 1 --algorithm sha256 hwz"]
    for cmd in commands:
        program, *rest = cmd.split()
        host = [runner, program, *rest]
        model = [*qemu, "-initrd", " ".join([str(base / PROGRAMS[program]), *rest])]
        if args.dynamic and program == "hwz":
            model[model.index("-m") + 1] = "192"
            model[model.index("-cpu") + 1] = "Nehalem,+rdrand"
        times = [[], []]
        for n in range(args.samples):
            outputs = []
            for index in (n % 2, 1 - n % 2):
                out, elapsed = invoke((host, model)[index], 33)
                times[index].append(elapsed)
                outputs.append(out)
            if outputs[0] != outputs[1] or not outputs[0].endswith(b"MODULE_DONE 0x100\r\n"):
                raise RuntimeError(f"Different guest transcripts for {cmd}")
        print(f"{cmd:<29} matched {args.samples} times. Median process + boot + program + exit "
              f"WHP {statistics.median(times[0]):.1f} ms, TCG {statistics.median(times[1]):.1f} ms")

    # Use a private copy for alternate modules. Never replace the live runner's files.
    with tempfile.TemporaryDirectory(dir=base.parent) as temp:
        target = Path(temp)
        for name in ("whpwiz.exe", "kernelwiz.bin"):
            shutil.copyfile(base / name, target / name)
        test = [target / "whpwiz.exe", "linux"]
        module = target / "linux.elf"
        for name in ("linux.elf", "windows.exe", "macos.macho"):
            module.write_bytes((base / name).read_bytes()[:32])
            if not invoke(test, 35)[0].endswith(b"MODULE_REJECT unsupported executable\r\n"):
                raise RuntimeError(f"Failed to reject truncated {name}")
        print("WHP rejected truncated ELF, PE and Mach-O files")
        for assembly, code, result in (("tests/memory.S", 33, "0x100"),
                                       ("kernelwiz/probes/spin.S", 35, "0x402")):
            obj = target / "program.o"
            subprocess.run(["as", "--64", "-o", obj, ROOT / assembly], check=True)
            subprocess.run(["ld", "-static", "-o", module, obj], check=True)
            for _ in range(3):
                actual = invoke(test, code)[0]
                control = invoke([*qemu, "-initrd", module], code)[0]
                if actual != control or not actual.endswith(f"MODULE_DONE {result}\r\n".encode()):
                    raise RuntimeError((assembly, actual[-220:], control[-220:]))
            print(f"{assembly} matched 3 times on WHP and TCG, result {result}")


if __name__ == "__main__":
    main()
