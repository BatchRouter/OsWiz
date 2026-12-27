"""Trusted firmware fixture shared by the diskless CPU discovery tests."""
import hashlib
import re
import stat

# Ubuntu's ovmf 2024.02-2ubuntu0.10. The early memory layout and entry
# checkpoints are specific to this build. Never silently substitute firmware.
FIRMWARE = [
    ("OVMF_VARS_4M.ms.fd", 540672, "a9b2b13aba3d4629593913471af7545bd8eef1d414f33cab4c86fff7d5bc09b9"),
    ("OVMF_CODE_4M.secboot.fd", 3653632, "1286f2a3217d09b374d05951355d7a561c8bacecd74845c8a1fbb71a48c0de8d"),
]


def require_backend(version):
    if not re.match(r"^QEMU emulator version 11\.2\.0(?:\s|$)", version):
        raise ValueError("This reset-vector probe requires the tested QEMU 11.2.0 TCG profile")


def firmware(folder):
    result = bytearray()
    for name, length, expected in FIRMWARE:
        path = folder / name
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size != length:
            raise ValueError(f"Expected the pinned regular file {name}")
        blob = path.read_bytes()
        if hashlib.sha256(blob).hexdigest() != expected:
            raise ValueError(f"Unexpected firmware SHA-256 for {name}")
        result.extend(blob)
    return result
