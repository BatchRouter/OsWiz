"""Pin private preview inputs for read-only consumers on Windows."""
from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import re
import stat

if os.name == "nt":
    import ctypes as ct
    from ctypes import wintypes as wt

    class _Info(ct.Structure):
        _fields_ = [
            ("attributes", wt.DWORD), ("created", wt.FILETIME),
            ("accessed", wt.FILETIME), ("written", wt.FILETIME),
            ("volume", wt.DWORD), ("size_high", wt.DWORD), ("size_low", wt.DWORD),
            ("links", wt.DWORD), ("id_high", wt.DWORD), ("id_low", wt.DWORD),
        ]

    _win = ct.WinDLL("kernel32", use_last_error=True)
    _win.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID,
                                wt.DWORD, wt.DWORD, wt.HANDLE]
    _win.CreateFileW.restype = wt.HANDLE
    _win.CloseHandle.argtypes = [wt.HANDLE]
    _win.GetFileInformationByHandle.argtypes = [wt.HANDLE, ct.POINTER(_Info)]
    _win.GetFinalPathNameByHandleW.argtypes = [wt.HANDLE, wt.LPWSTR, wt.DWORD, wt.DWORD]
    _win.GetDriveTypeW.argtypes = [wt.LPCWSTR]
    _win.QueryDosDeviceW.argtypes = [wt.LPCWSTR, wt.LPWSTR, wt.DWORD]


def _validate(path):
    if (not path.is_absolute() or not re.fullmatch("[A-Za-z]:", path.drive)
            or not path.name or len(path.parts) > 64
            or len(str(path).encode("utf-16le")) >= 520):
        raise ValueError("Expected a bounded absolute local file path")
    for part in path.parts[1:]:
        if (not part.isprintable() or part.endswith((" ", "."))
                or re.search(r'[<>:"|?*]', part)
                or re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]",
                                part.split(".", 1)[0].rstrip().upper())):
            raise ValueError("Invalid local file name")
    # Reject redirected drive letters (including SUBST) before walking the path.
    target = ct.create_unicode_buffer(512)
    if (not _win.QueryDosDeviceW(path.drive, target, len(target))
            or not re.fullmatch(r"\\Device\\HarddiskVolume[0-9]+", target.value)
            or _win.GetDriveTypeW(path.anchor) != 3):
        raise ValueError("Expected a fixed local volume")


def _identity(handle, directory):
    info = _Info()
    if not _win.GetFileInformationByHandle(handle, ct.byref(info)):
        raise ct.WinError(ct.get_last_error())
    if (info.attributes & (stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_DEVICE)
            or bool(info.attributes & stat.FILE_ATTRIBUTE_DIRECTORY) != directory
            or (not directory and info.links != 1)
            or not (info.id_high or info.id_low)):
        raise ValueError("Expected ordinary directories and a single-link file")
    return info.volume, info.id_high, info.id_low


@contextmanager
def _pin(path, directory):
    # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING, OPEN_REPARSE_POINT.
    # BACKUP_SEMANTICS enables opening directories without following their links.
    flags = 0x00200000 | (0x02000000 if directory else 0)
    handle = _win.CreateFileW(str(path), 0x80000000, 1, None, 3, flags, None)
    if handle == wt.HANDLE(-1).value:
        raise ct.WinError(ct.get_last_error())
    try:
        identity = _identity(handle, directory)
        name = ct.create_unicode_buffer(264)
        length = _win.GetFinalPathNameByHandleW(handle, name, len(name), 0)
        if not 0 < length < len(name) or not name.value.startswith("\\\\?\\"):
            raise ValueError("Cannot establish a canonical local path")
        canonical = Path(name.value[4:])
        if canonical != path:
            raise ValueError("Unexpected local path alias")
        yield canonical, identity
    finally:
        if not _win.CloseHandle(handle):
            raise ct.WinError(ct.get_last_error())


@contextmanager
def locked_file(path):
    """Yield the canonical Path while allowing other readers until context exit."""
    if os.name != "nt":
        raise OSError("Preview file locking requires Windows")
    path = Path(path)
    _validate(path)
    with ExitStack() as stack:
        # Acquire root first so each subsequent lookup has pinned ancestors.
        for parent in reversed(path.parents):
            stack.enter_context(_pin(parent, True))
        canonical, identity = stack.enter_context(_pin(path, False))
        try:
            yield canonical
        finally:
            # Reopen by the consumer's name while every original handle is held.
            with _pin(canonical, False) as (_, current):
                if current != identity:
                    raise ValueError("Preview input identity changed")
