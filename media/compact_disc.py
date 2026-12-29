"""Author a transient read-only optical view without a second copy of guest media.

Runs exist only in this process. No descriptor or mapping supplied by a user
is parsed. The Windows launcher holds read locks until QEMU exits.
"""
from contextlib import ExitStack, contextmanager
import hashlib
import io
import os
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace

from disc import Disc, SECTOR
from pack_windows import master_layout, publish
from refresh import inspect_product, layout, settings


MAX_LITERAL = 16 << 20
MAX_SIZE = 64 << 30


def _position(position, size, offset, whence):
    if whence not in (os.SEEK_SET, os.SEEK_CUR, os.SEEK_END):
        raise ValueError("Invalid seek origin")
    result = (0, position, size)[whence] + offset
    if not 0 <= result <= MAX_SIZE:
        raise ValueError("Seek outside optical address range")
    return result


def _parts(runs, start, size):
    """Split a logical request into exact contiguous source reads or writes."""
    for path, offset, length in runs:
        if not size:
            break
        if start >= length:
            start -= length
            continue
        count = min(size, length - start)
        yield path, offset + start, count
        size -= count
        start = 0
    if size:
        raise ValueError("Truncated optical map")


def _runs(total, references, literal):
    if not 0 < total <= MAX_SIZE or total % SECTOR or not 1 <= len(references) <= 3:
        raise ValueError("Invalid optical dimensions")
    pos = used = 0
    runs = []
    for start, path, offset, length in sorted(references):
        if (start < pos or offset < 0 or length <= 0 or length > total - start
                or path == literal or any(n % SECTOR for n in (start, offset, length))
                or length > path.stat().st_size - offset):
            raise ValueError("Invalid or overlapping optical source")
        if start > pos:
            runs.append((literal, used, start - pos))
            used += start - pos
        runs.append((path, offset, length))
        pos = start + length
    if pos < total:
        runs.append((literal, used, total - pos))
        used += total - pos
    if not 0 < used <= MAX_LITERAL:
        raise ValueError("Optical metadata exceeds the preview budget")
    return tuple(runs), used


def _read(stream, offset, size):
    stream.seek(offset)
    data = stream.read(size)
    if len(data) != size:
        raise ValueError("Incomplete optical input")
    return data


class Writer:
    """Accept pycdlib seeks and patches. Only identical full sectors can be reused."""
    def __init__(self, total, references, literal, streams):
        self.runs, used = _runs(total, references, literal)
        self.total = total
        self.position = self.end = 0
        self.literal = literal
        self.data = bytearray(used)
        self.streams = streams
        self.missing = [(start, start + length) for start, _, _, length in references]

    def seek(self, offset, whence=os.SEEK_SET):
        self.position = _position(self.position, self.end, offset, whence)
        return self.position

    def tell(self):
        return self.position

    def write(self, data):
        if len(data) > self.total - self.position:
            raise ValueError("Optical author exceeded the declared volume")
        pos = 0
        for path, offset, length in _parts(self.runs, self.position, len(data)):
            # Keep full chunks as bytes for a native comparison on the hot path.
            block = data if length == len(data) else data[pos:pos + length]
            if path == self.literal:
                self.data[offset:offset + length] = block
            elif _read(self.streams[path], offset, length) != block:
                raise ValueError("Authored payload differs from the pinned input")
            pos += length
        start, stop = self.position, self.position + len(data)
        # A writer may revisit an earlier block. Do not count it twice or
        # accept an input which silently stopped before writing its last block.
        if data:
            missing = []
            for left, right in self.missing:
                if left < start:
                    missing.append((left, min(start, right)))
                if right > stop:
                    missing.append((max(stop, left), right))
            if len(missing) > 64:
                raise ValueError("Excessive optical fragmentation")
            self.missing = missing
            self.end = max(stop, self.end)
            self.position = stop
        return len(data)

    def seal(self):
        if self.end != self.total or self.missing:
            raise ValueError("Author did not write the complete payload")
        with self.literal.open("xb") as target:
            target.write(self.data)
            target.flush()
            os.fsync(target.fileno())
        return hashlib.sha256(self.data).digest()


class Reader(io.RawIOBase):
    def __init__(self, runs):
        self.runs = runs
        self.size = sum(length for _, _, length in runs)
        self.position = 0
        self.files = {}
        self.stack = ExitStack()
        try:
            for path, offset, length in runs:
                if path not in self.files:
                    source = self.stack.enter_context(path.open("rb"))
                    self.files[path] = source, os.fstat(source.fileno())
                if length > self.files[path][1].st_size - offset:
                    raise ValueError("Source truncated before optical verification")
            self.unchanged()
        except BaseException:
            self.close()
            raise

    def close(self):
        self.stack.close()
        super().close()

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=os.SEEK_SET):
        self.position = _position(self.position, self.size, offset, whence)
        return self.position

    def read_at(self, offset, count):
        if offset < 0 or not 0 <= count <= 64 << 20:
            raise ValueError("Invalid optical read")
        return b"".join(_read(self.files[path][0], pos, length)
                        for path, pos, length in _parts(self.runs, offset, count))

    def read(self, size=-1):
        remaining = max(0, self.size - self.position)
        count = remaining if size is None or size < 0 else min(remaining, size)
        data = self.read_at(self.position, count)
        self.position += count
        return data

    def unchanged(self):
        for path, (stream, before) in self.files.items():
            for current in (path.lstat(), os.fstat(stream.fileno())):
                if (not os.path.samestat(before, current) or current.st_size != before.st_size
                        or current.st_mtime_ns != before.st_mtime_ns):
                    raise ValueError("An optical source changed during preview")


class LogicalDisc(Disc):
    """Use the ordinary ISO parser, without representing this view as a physical file."""
    def __init__(self, runs):
        self.runs = runs
        self.stream = Reader(runs)
        self.identity = SimpleNamespace(st_size=self.stream.size)
        try:
            self._read_volume()
            if self.limit != self.stream.size:
                raise ValueError("Unexpected compact volume size")
        except BaseException:
            self.stream.close()
            raise

    def unchanged(self):
        self.stream.unchanged()


def check_destination(output, size):
    """Reserve no space and never open the requested final path for writing."""
    if (not output.is_absolute() or output.suffix.lower() != ".iso"
            or ".." in output.parts or ":" in output.name
            or not output.parent.is_dir() or os.path.lexists(output)):
        raise ValueError("Choose a new .iso in an existing local directory")
    if not 0 < size <= MAX_SIZE or size % SECTOR:
        raise ValueError("Invalid preview size")
    required = size + (64 << 20)
    if shutil.disk_usage(output.parent).free < required:
        raise ValueError(f"Saving this preview needs {required:,} free bytes. "
                         "Choose another folder or preview without saving.")


@contextmanager
def staged_preview(view, expected, output):
    """Copy the exact locked sectors, then reparse the new file before publication.

    The caller must finish all source/lock checks before invoking commit().
    Never remaster the filesystem, boot catalog or installer payloads.
    """
    size = view.stream.size
    check_destination(output, size)
    with tempfile.TemporaryDirectory(prefix=".oswiz-", dir=output.parent) as tmp:
        pending = Path(tmp) / "preview.iso"
        view.unchanged()
        view.stream.seek(0)
        with os.fdopen(os.open(pending, os.O_CREAT | os.O_EXCL | os.O_WRONLY
                              | getattr(os, "O_BINARY", 0), 0o600), "wb") as target:
            left = size
            while left:
                data = view.stream.read(min(4 << 20, left))
                if not data or len(data) > left or target.write(data) != len(data):
                    raise ValueError("Incomplete optical copy")
                left -= len(data)
            target.flush()
            os.fsync(target.fileno())
        view.unchanged()
        before = pending.lstat()
        if before.st_size != size or inspect_product(pending, view.meta) != expected:
            raise ValueError("Saved ISO differs from the verified preview")

        def commit():
            now = pending.lstat()
            if (not os.path.samestat(before, now) or now.st_size != size or now.st_nlink != 1
                    or now.st_mtime_ns != before.st_mtime_ns):
                raise ValueError("Staged ISO changed before publication")
            publish(pending, output)

        yield commit


def author(base, meta, dvd, intel, sources, literal, seal, report=None, *, recovery_region=None):
    """Consume only sources selected by the trusted caller, never manifest paths.

    seal acquires a read-only lock before the metadata is reopened.
    """
    def write(image):
        nonlocal runs
        image.force_consistency()
        total = image.pvd.space_size * SECTOR
        refs = []
        with ExitStack() as stack:
            streams = {}
            for key, (path, offset) in sources.items():
                record = image.get_record(rr_path="/" + key)
                start = record.extent_location() * SECTOR
                size = meta["files"][key]["bytes"] // SECTOR * SECTOR
                if key == "macos/intel.iso" and recovery_region is not None:
                    # The verified GPT is the only region reused from this
                    # installer. Write the new OsWiz boot files into layout.bin.
                    if (recovery_region.start < 16 * SECTOR or recovery_region.flags
                            or recovery_region.start + recovery_region.length > size):
                        raise ValueError("Recovery reference outside the Intel DVD")
                    start += recovery_region.start
                    size = recovery_region.length
                if size:
                    refs.append((start, path, offset, size))
                    if path not in streams:
                        streams[path] = stack.enter_context(path.open("rb"))
            target = Writer(total, refs, literal, streams)
            image.write_fp(target, blocksize=4 << 20)
            digest = target.seal()
            runs = target.runs
        seal(literal)
        with literal.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").digest() != digest:
                raise ValueError("Optical metadata changed while sealing")
        return LogicalDisc(runs)

    runs = ()
    master_layout(base, meta, dvd, intel, write)
    if report:
        report("Optical layout and GRUB checked")
    with LogicalDisc(runs) as product:
        if product.meta != meta:
            raise ValueError("Preview manifest differs from the selected inputs")
        layout(product.meta, False)
        settings(product)
        digest = product.verify_image()
    return runs, digest
