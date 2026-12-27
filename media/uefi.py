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


# Separate development profile without SMM. Use the same package version.
READER_FIRMWARE = [
    ("OVMF_VARS_4M.fd", 540672, "5d2ac383371b408398accee7ec27c8c09ea5b74a0de0ceea6513388b15be5d1e"),
    ("OVMF_CODE_4M.fd", 3653632, "ad23261d43116abc3747d59a7837fbf578c9586a8993f4eeba064cd07eccb083"),
]


def check_reader(binary, mode):
    variants = {"load": b"KW_EFI_READER", "start": b"KW_EFI_HANDOFF", "manager": b"KW_EFI_MANAGER",
                "wim": b"KW_EFI_FULL", "board": b"KW_EFI_BOARD", "nt": b"KW_EFI_NT",
                "hpet": b"KW_EFI_HPET"}
    found = [name for name, tag in variants.items() if tag in binary]
    if found != ([mode] if mode is not None else []):
        raise ValueError("Pair --reader with the matching EFI_LAB build")


def require_backend(version):
    if not re.match(r"^QEMU emulator version 11\.2\.0(?:\s|$)", version):
        raise ValueError("This reset-vector probe requires the tested QEMU 11.2.0 TCG profile")


def firmware(folder, reader=None):
    result = bytearray()
    for name, length, expected in (READER_FIRMWARE if reader else FIRMWARE):
        path = folder / name
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size != length:
            raise ValueError(f"Expected the pinned regular file {name}")
        blob = path.read_bytes()
        if hashlib.sha256(blob).hexdigest() != expected:
            raise ValueError(f"Unexpected firmware SHA-256 for {name}")
        result.extend(blob)
    return result
