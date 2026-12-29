"""Host-only state for a single persistent SetupWiz Windows VM."""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat

DISK_BYTES = 64 << 30
FILES = {"test.raw", "vars.fd", "state.json", "lock"}

if os.name == "nt":
    import ctypes as ct
    from ctypes import wintypes as wt

    kernel = ct.WinDLL("kernel32", use_last_error=True)
    security = ct.WinDLL("advapi32", use_last_error=True)
    kernel.CreateFileW.restype = wt.HANDLE
    # Protected owner-rights and SYSTEM ACL. Children inherit both entries.
    DIRECTORY_ACL = "D:P(A;OICI;FA;;;OW)(A;OICI;FA;;;SY)"
    FILE_ACL = "D:(A;ID;FA;;;OW)(A;ID;FA;;;SY)"

    class Attributes(ct.Structure):
        _fields_ = [("size", wt.DWORD), ("descriptor", wt.LPVOID), ("inherit", wt.BOOL)]

    def _mkdir(path):
        descriptor = wt.LPVOID()
        if not security.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                DIRECTORY_ACL, 1, ct.byref(descriptor), None):
            raise ct.WinError(ct.get_last_error())
        try:
            attributes = Attributes(ct.sizeof(Attributes), descriptor, False)
            if not kernel.CreateDirectoryW(str(path), ct.byref(attributes)):
                raise ct.WinError(ct.get_last_error())
        finally:
            kernel.LocalFree(descriptor)

    def _private(path, directory):
        descriptor = wt.LPVOID()
        result = security.GetNamedSecurityInfoW(str(path), 1, 4, None, None, None, None,
                                                ct.byref(descriptor))
        if result:
            raise ct.WinError(result)
        text = wt.LPWSTR()
        try:
            if not security.ConvertSecurityDescriptorToStringSecurityDescriptorW(
                    descriptor, 1, 4, ct.byref(text), None):
                raise ct.WinError(ct.get_last_error())
            return text.value == (DIRECTORY_ACL if directory else FILE_ACL)
        finally:
            kernel.LocalFree(text)
            kernel.LocalFree(descriptor)

    @contextmanager
    def _exclusive(path):
        # OPEN_EXISTING, no sharing. Also catches a surviving QEMU after a host crash.
        handle = kernel.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x00200000, None)
        if handle == wt.HANDLE(-1).value:
            raise ct.WinError(ct.get_last_error())
        try:
            yield
        finally:
            kernel.CloseHandle(wt.HANDLE(handle))

else:
    import fcntl

    def _mkdir(path):
        path.mkdir(mode=0o700)

    def _private(path, directory):
        info = path.lstat()
        return info.st_uid == os.getuid() and not info.st_mode & 0o077

    @contextmanager
    def _exclusive(path):
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield


def _check(path, size=None, *, directory=False, parent=False):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("VM state paths cannot be links or reparse points")
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("Expected a VM state directory")
    elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != size:
        raise ValueError("Unexpected VM state file type, link count or size")
    if not parent and not _private(path, directory):
        raise ValueError("VM state must remain private")
    return [info.st_dev, info.st_ino]


def _write(path, data):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                           0o600), "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _disk(path):
    if os.name == "nt":
        from setup_monitor import sparse_disk
        sparse_disk(path)
    else:
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
            stream.truncate(DISK_BYTES)


@dataclass(frozen=True)
class State:
    disk: Path
    variables: Path
    resumed: bool

    def drive(self, kind):
        """One QEMU -drive argument. Literal commas must be doubled in keyval syntax."""
        if kind == "disk":
            prefix, path = "if=none,id=test,format=raw,file=", self.disk
        elif kind == "variables":
            prefix, path = "if=pflash,unit=1,format=raw,file=", self.variables
        else:
            raise ValueError("Unknown SetupWiz drive")
        return prefix + str(path).replace(",", ",,")


@contextmanager
def session(path, *, resume, variables, iso_sha256, dvd_sha256, code_sha256,
            preview_tools_sha256=None, read_only_preview=False):
    """Hold until QEMU exits. All arguments must come from the trusted host."""
    if read_only_preview and (not resume or preview_tools_sha256 is None):
        raise ValueError("Read-only preview locks require a previously enrolled lab disk")
    path = Path(path)
    if (not path.is_absolute() or not path.name or ".." in path.parts or not str(path).isprintable()
            or (os.name == "nt" and (not re.fullmatch("[A-Za-z]:", path.drive)
                or any(p.endswith((" ", ".")) or ":" in p for p in path.parts[1:])
                or kernel.GetDriveTypeW(path.anchor) != 3))):
        raise ValueError("Choose an absolute state directory on a local fixed drive")
    if type(resume) is not bool or not isinstance(variables, (bytes, bytearray)) or not variables:
        raise ValueError("Expected an explicit resume flag and firmware variable template")
    pins = {"iso_sha256": iso_sha256, "dvd_sha256": dvd_sha256, "code_sha256": code_sha256}
    if preview_tools_sha256 is not None:
        # A first-boot test profile must never open as an ordinary writable
        # installation or with a different tools disc.
        pins["audit_preview_tools_sha256"] = preview_tools_sha256
    if not all(isinstance(v, str) and re.fullmatch("[0-9a-fA-F]{64}", v) for v in pins.values()):
        raise ValueError("Expected ISO, DVD and firmware SHA-256 pins")
    for parent in reversed(path.parents):
        _check(parent, directory=True, parent=True)
    if not resume:
        _mkdir(path)
    _check(path, directory=True)
    lock = path / "lock"
    if not resume:
        _write(lock, b"")
    _check(lock, 0)
    with _exclusive(lock), ExitStack() as held:
        state = State(path / "test.raw", path / "vars.fd", resumed=resume)
        if not resume:
            _disk(state.disk)
            _write(state.variables, variables)
        metadata = {"version": 1, **{k: v.lower() for k, v in pins.items()},
                    "template_sha256": hashlib.sha256(variables).hexdigest(),
                    "disk": _check(state.disk, DISK_BYTES),
                    "variables": _check(state.variables, len(variables))}
        if resume:
            for file in (state.disk, state.variables):
                with _exclusive(file):
                    pass
            if read_only_preview:
                # Check enrollment against the identities held through QEMU exit.
                # Never introduce an open/close gap between this check and launch.
                from preview_locks import locked_file
                for key, file, size in (("disk", state.disk, DISK_BYTES),
                                        ("variables", state.variables, len(variables))):
                    pinned = held.enter_context(locked_file(file))
                    if pinned != file or _check(pinned, size) != metadata[key]:
                        raise ValueError("Unexpected change to the prepared preview file")
        expected = (json.dumps(metadata, sort_keys=True) + "\n").encode()
        record = path / "state.json"
        if not resume and preview_tools_sha256 is not None:
            # Only publish the manifest after the deployment VM shuts down
            # and the caller verifies the resulting disk. A failed deployment
            # leaves an incomplete directory that no launcher can resume.
            yield state
            if ({f.name for f in path.iterdir()} != FILES - {"state.json"}
                    or _check(state.disk, DISK_BYTES) != metadata["disk"]
                    or _check(state.variables, len(variables)) != metadata["variables"]):
                raise ValueError("Unexpected change to the preview base during preparation")
            _write(record, expected)
            return
        if not resume:
            _write(record, expected)
        _check(record, len(expected))
        if {f.name for f in path.iterdir()} != FILES or record.read_bytes() != expected:
            raise ValueError("Unexpected VM state, file identity, firmware or installation media")
        yield state
