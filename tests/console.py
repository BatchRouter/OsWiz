"""Drive a real serial console. A triple fault or an early exit must fail."""
import subprocess
import sys


def expect(guest, marker):
    data = bytearray()
    while not data.endswith(marker):
        byte = guest.stdout.read(1)
        if not byte or len(data) >= 8192:
            raise RuntimeError(f"missing guest marker {marker!r}")
        sys.stdout.buffer.write(byte)
        data.extend(byte)
    return bytes(data)


def check(guest):
    prompt = b"oswiz> "
    boot = expect(guest, prompt)
    if (b"KernelWiz" not in boot or boot.count(b"LINUX_ELF_OK ring=3") != 2
            or b"DARWIN_ABI_OK ring=3" not in boot or b"MEMORY_GUARD_OK" not in boot
            or b"KERNELWIZ_PASS" not in boot):
        raise RuntimeError("boot self-tests incomplete")
    for command, marker in [(b"status", b"tasks=5  syscalls=13"), (b"guard", b"MEMORY_GUARD_OK"), (b"win64", b"WIN64_ABI_OK"),
                            (b"darwin", b"DARWIN_ABI_OK"), (b"linux", b"LINUX_ELF_OK"),
                            (b"invalid", b"Commands:"), (b"test", b"KERNELWIZ_PASS"),
                            (b"status", b"tasks=14  syscalls=35")]:
        guest.stdin.write(command + b"\n")
        guest.stdin.flush()
        if marker not in expect(guest, prompt):
            raise RuntimeError(f"unexpected response to {command!r}")
    guest.stdin.write(b"poweroff\n")
    guest.stdin.flush()
    expect(guest, b"OSWIZ_DONE")
    print()
    # isa-debug-exit returns (value << 1) | 1
    if guest.wait(timeout=5) != 33:
        raise RuntimeError("guest failed to power down normally")


if __name__ == "__main__":
    with subprocess.Popen(sys.argv[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as vm:
        try:
            check(vm)
        finally:
            if vm.poll() is None:
                vm.kill()
