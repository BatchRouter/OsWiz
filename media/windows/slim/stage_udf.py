"""Stage ordinary UDF files in a private, new directory. No mounts or execution."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import unicodedata

MAX_ENTRIES = 65536
MAX_BYTES = 16 << 30
RESERVE = 512 << 20


def component(name):
    if (not name or name.endswith((".", " ")) or len(name.encode("utf-16le")) > 510
            or re.search(r'[\x00-\x1f<>:"/\\|?*]', name)
            or re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]",
                            name.split(".", 1)[0].rstrip().upper())):
        raise ValueError(f"Unsafe UDF name {name!r}")
    return unicodedata.normalize("NFC", name).casefold()


def local_path(path):
    if not path.is_absolute() or ".." in path.parts or path.anchor.startswith(("\\\\", "//")):
        raise ValueError("Use an absolute local path without traversal")
    if os.name == "nt":
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) != 3:
            raise ValueError("Use a fixed local drive")
        for part in path.parts[1:]:
            component(part)
    for folder in reversed(path.parents):
        info = folder.lstat()
        if (not stat.S_ISDIR(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("Use local directories without symlinks or reparse points")


@contextmanager
def staging(destination):
    local_path(destination)
    if os.name == "nt" and any(c in str(destination) for c in "[]#"):
        raise ValueError("Use a builder path without brackets or #")
    if os.name != "nt":
        parent = destination.parent.stat()
        if parent.st_uid != os.getuid() or parent.st_mode & 0o077:
            raise ValueError("Use a private parent directory owned by you (mode 0700)")
    destination.mkdir(mode=0o700)  # Atomic, never reuse or clean a previous workspace.
    try:
        with tempfile.TemporaryDirectory(prefix=".stage-", dir=destination) as tmp:
            root = Path(tmp) / "media"
            root.mkdir(mode=0o700)
            yield root
            root.rename(destination / "media")
    except BaseException:
        # Only the temporary directory above is ours to clean recursively.
        if not any(destination.iterdir()):
            destination.rmdir()
        raise


def check_extents(record, length):
    # PyCdlibIO reads one contiguous byte range, even for multi-extent files.
    # Windows DVDs routinely split a large WIM into adjacent short descriptors.
    start = None
    size = 0
    for desc in record.alloc_descs:
        if (getattr(desc, "extent_type", None) != 0 or getattr(desc, "offset", None) != 0
                or not hasattr(desc, "log_block_num") or desc.extent_length <= 0):
            raise ValueError("Unsupported UDF allocation descriptor")
        offset = desc.log_block_num * 2048
        if start is None:
            start = offset
        if start + size != offset:
            raise ValueError("Fragmented UDF file")
        size += desc.extent_length
    if size != length:
        raise ValueError("Inconsistent UDF extent lengths")


def inventory(disc):
    if disc.logical_block_size != 2048:
        raise ValueError("Expected 2048-byte DVD blocks")
    pending = {"/": Path()}
    files = []
    directories = []
    total = 0
    for folder, dirs, names in disc.walk(udf_path="/"):
        parent = pending.pop(folder, None)
        if parent is None:
            raise ValueError("Unexpected or duplicate UDF directory")
        if len(files) + len(directories) + len(dirs) + len(names) > MAX_ENTRIES:
            raise ValueError("Too many UDF entries")
        seen = set()
        for directory, entries in ((True, dirs), (False, names)):
            for name in entries:
                key = component(name)
                if key in seen:
                    raise ValueError("Ambiguous UDF names")
                seen.add(key)
                relative = parent / name
                if len(relative.parts) > 32 or len(str(relative)) > 1024:
                    raise ValueError("Excessive UDF path length")
                path = "/" + relative.as_posix()
                record = disc.get_record(udf_path=path)
                if record.is_symlink() or not (record.is_dir() if directory else record.is_file()):
                    raise ValueError("Expected ordinary UDF directories and files")
                if directory:
                    pending[path] = relative
                    directories.append(relative)
                else:
                    length = record.get_data_length()
                    if not 0 <= length <= MAX_BYTES - total:
                        raise ValueError("Excessive UDF data size")
                    check_extents(record, length)
                    total += length
                    files.append((path, relative, length))
    if pending:
        raise ValueError("Incomplete UDF directory listing")
    return directories, files, total


def extract(disc, root, install):
    directories, files, total = inventory(disc)
    if shutil.disk_usage(root).free < total + RESERVE + 4096 * (len(files) + len(directories)):
        raise ValueError("Insufficient space for private media and 512 MiB reserve")
    for folder in directories:
        (root / folder).mkdir(mode=0o700)
    verified = None
    for path, relative, length in files:
        target = root / relative
        if not length:
            # pycdlib does not expose a stream for an empty UDF record.
            target.touch(exist_ok=False)
            continue
        source_hash = hashlib.sha256()
        with disc.open_file_from_iso(udf_path=path) as source, target.open("xb") as output:
            remaining = length
            while remaining:
                block = source.read(min(remaining, 1 << 20))
                if not block or len(block) > remaining or output.write(block) != len(block):
                    raise ValueError("Short or oversized UDF copy")
                if path == install:
                    source_hash.update(block)
                remaining -= len(block)
            if source.read(1):
                raise ValueError("Extra UDF data")
        if target.stat().st_size != length:
            raise ValueError("Staged file length differs from UDF")
        if path == install:
            copied = hashlib.sha256()
            with target.open("rb") as stream:
                for block in iter(lambda: stream.read(1 << 20), b""):
                    copied.update(block)
            if copied.digest() != source_hash.digest():
                raise ValueError("Staged installation image differs from UDF")
            verified = copied.hexdigest()
    if not verified:
        raise ValueError("Installation image missing during staging")
    return {"install_sha256": verified, "staged_files": len(files), "staged_bytes": total}
