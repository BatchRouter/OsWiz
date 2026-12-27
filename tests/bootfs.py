"""Differential checks against trusted local Linux programs. No host files enter the VM."""
import argparse
import hashlib
import io
from pathlib import Path
import struct
import subprocess
import tarfile
import tempfile


def pack(program, data):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name, payload in [(program.name, program.read_bytes()), *data.items()]:
            meta = tarfile.TarInfo(name)
            meta.size = len(payload)
            meta.mode = 0o555 if name == program.name else 0o444
            tar.addfile(meta, io.BytesIO(payload))
    return stream.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("qemu", "kernel", "hwz", "busybox", "archive"):
        parser.add_argument("--" + key, required=True, type=Path)
    parser.add_argument("--dynamic", action="store_true", help="test the packaged Linux PIE and loader")
    args = parser.parse_args()
    hwz = args.hwz.resolve()
    box = args.busybox.resolve()
    if hwz.name != "hwz" or box.name != "busybox":
        raise RuntimeError("Supply the local executables under their original names")
    print("HashWiz ELF SHA256", hashlib.sha256(hwz.read_bytes()).hexdigest())
    print("KernelWiz SHA256", hashlib.sha256(args.kernel.read_bytes()).hexdigest())
    qemu = [args.qemu.resolve(), "-no-user-config", "-nodefaults", "-no-reboot",
            "-display", "none", "-serial", "stdio", "-monitor", "none", "-nic", "none",
            "-m", "64", "-smp", "1", "-accel", "tcg", "-cpu", "Nehalem",
            "-device", "isa-debug-exit,iobase=0xf4,iosize=4", "-kernel", args.kernel.resolve()]
    if args.dynamic:
        qemu[qemu.index("-m") + 1] = "192"
        qemu[qemu.index("-cpu") + 1] = "Nehalem,+rdrand"
    with tempfile.TemporaryDirectory() as temp:
        volume = Path(temp) / "volume.tar"

        def run(command, code=33):
            result = subprocess.run([*qemu, "-initrd", str(volume) + " " + command],
                                    timeout=16, stdin=subprocess.DEVNULL, capture_output=True)
            if result.returncode != code or b"\r\nKERNELWIZ_PASS\r\n" not in result.stdout:
                raise RuntimeError((command, result.returncode, result.stdout[-360:], result.stderr[:120]))
            return result.stdout

        data = {"message.txt": b"Hello from KernelWiz\n", "empty.txt": b""}
        for name, payload in data.items():
            (Path(temp) / name).write_bytes(payload)
        (Path(temp) / "hwz").write_bytes(hwz.read_bytes())
        libs = {}
        if args.dynamic:
            for name in ("ld-linux-x86-64.so.2", "libgcc_s.so.1", "libm.so.6", "libc.so.6"):
                libs[name] = (Path("/lib/x86_64-linux-gnu") / name).read_bytes()
                (Path(temp) / name).write_bytes(libs[name])
        with tarfile.open(args.archive, "r:") as archive:
            if archive.getnames() != ["hwz", *data, *libs]:
                raise RuntimeError("Unexpected archive contents")
            for name in archive.getnames():
                if archive.extractfile(name).read() != (Path(temp) / name).read_bytes():
                    raise RuntimeError(f"Different file in staged archive: {name}")

        def compare(program, command):
            expected = subprocess.check_output([program, *command.split()], cwd=temp, env={},
                                               stdin=subprocess.DEVNULL, timeout=5)
            if command.endswith("sha256 hwz"):
                sha = hashlib.sha256(hwz.read_bytes()).hexdigest()
                if expected != f"{sha}  hwz\n".encode():
                    raise RuntimeError("Disagreement with independent digest")
            actual = run(command)
            suffix = f"MODULE_OUTPUT {len(expected)}\r\n".encode() + expected + b"\r\nMODULE_DONE 0x100\r\n"
            if not actual.endswith(suffix):
                raise RuntimeError((command, expected, actual[-300:]))
            print(program.name, command, "matched Linux,", len(expected), "bytes")

        volume.write_bytes(args.archive.read_bytes())
        for cmd in ("--version", "hash --jobs 1 message.txt empty.txt",
                    "hash --jobs 1 --algorithm sha256 message.txt empty.txt",
                    "hash --jobs 1 --algorithm sha256 hwz",
                    "hash --jobs 1 --json message.txt"):
            compare(hwz, cmd)
        missing = run("hash --jobs 1 missing.txt", 35)
        if b"os error 2" not in missing or not missing.endswith(b"MODULE_DONE 0x101\r\n"):
            raise RuntimeError("Missing path test failed")
        print("Missing file returned ENOENT and nonzero app status")
        # A second executable uses the same descriptor table, without a Rust runtime.
        volume.write_bytes(pack(box, data))
        for cmd in ("cat message.txt", "wc -c message.txt", "head -c 5 message.txt", "tail -c 6 message.txt"):
            compare(box, cmd)
        original = args.archive.read_bytes()
        for bad in (original[:512], original[:-1], original[:-1] + b"!", b"x" + original[1:]):
            volume.write_bytes(bad)
            if not run("--version", 35).endswith(b"MODULE_REJECT invalid boot archive\r\n"):
                raise RuntimeError("Invalid archive accepted")
        print("Truncated, misaligned, trailing-data and bad-checksum archives rejected")
        # A corrupt TLS template must be refused before libc sees AT_PHDR.
        elf = hwz.read_bytes()
        start, = struct.unpack_from("<Q", elf, 32)
        count, = struct.unpack_from("<H", elf, 56)
        tls, = [p for p in range(start, start + count * 56, 56)
                if struct.unpack_from("<I", elf, p)[0] == 7]
        for field, value in ((8, 2**64 - 1), (16, 0), (32, 2**64 - 1), (40, 0), (48, 3)):
            bad = bytearray(elf)
            struct.pack_into("<Q", bad, tls + field, value)
            if args.dynamic:
                (Path(temp) / "hwz").write_bytes(bad)
                bad = pack(Path(temp) / "hwz", libs)
            volume.write_bytes(bad)
            if not run("--version", 35).endswith(b"MODULE_REJECT unsupported executable\r\n"):
                raise RuntimeError(f"Bad TLS field accepted at {field}")
        print("Invalid TLS file bounds, mapping, sizes and alignment rejected")
        if args.dynamic:
            # Mutate one valid ELF at a time, keeping the surrounding ustar valid.
            program = Path(temp) / "hwz"
            loader = "ld-linux-x86-64.so.2"
            interp = b"/lib64/ld-linux-x86-64.so.2\0"
            if elf.count(interp) != 1:
                raise RuntimeError("Unexpected PT_INTERP fixture")
            writable_text = bytearray(elf)
            text = next(p for p in range(start, start + count * 56, 56)
                        if struct.unpack_from("<II", elf, p) == (1, 5))
            struct.pack_into("<I", writable_text, text + 4, 7)
            for main, files in ((elf, {}), (elf, dict(libs, **{loader: libs[loader][:64]})),
                                (elf.replace(interp, b"!" + interp[1:]), libs),
                                (writable_text, libs)):
                program.write_bytes(main)
                volume.write_bytes(pack(program, files))
                if not run("--version", 35).endswith(b"MODULE_REJECT unsupported executable\r\n"):
                    raise RuntimeError("Invalid loader or writable executable accepted")
            print("Missing, truncated and wrong interpreters and writable text rejected")
            volume.write_bytes(original)
            cpu = qemu.index("-cpu") + 1
            qemu[cpu] = "Nehalem,-rdrand"
            if not run("--version", 35).endswith(b"MODULE_REJECT CPU entropy unavailable\r\n"):
                raise RuntimeError("Unexpected startup without entropy")
            qemu[cpu] = "Nehalem,+rdrand"
            print("No CPU entropy refused before launch")
        probe = Path(temp) / "probe"
        obj = probe.with_suffix(".o")
        subprocess.run(["as", "--64", "-o", obj, Path(__file__).with_name("files.S")], check=True)
        subprocess.run(["ld", "-static", "-o", probe, obj], check=True)
        volume.write_bytes(pack(probe, data))
        if not run("", 33).endswith(b"MODULE_DONE 0x100\r\n"):
            raise RuntimeError("Descriptor integrity probe failed")
        print("Read-only access, invalid pointers, offsets, stat, EOF and close verified")


if __name__ == "__main__":
    main()
