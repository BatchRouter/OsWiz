"""Read the limited ISO 9660 profile emitted by make.py. Never mount guest media."""
import argparse
from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat

SECTOR = 2048
MAX_DIRECTORY = 1 << 20
MAX_MANIFEST = 64 << 10


def both(data, pos, size=4):
    a = int.from_bytes(data[pos:pos + size], "little")
    b = int.from_bytes(data[pos + size:pos + 2 * size], "big")
    if a != b:
        raise ValueError("Inconsistent ISO directory record")
    return a


@dataclass(frozen=True)
class Extent:
    start: int
    length: int
    flags: int = 0


def record(data, limit):
    if (len(data) < 34 or data[0] != len(data) or data[1] or data[26] or data[27]
            or data[32] == 0 or data[32] + 33 > len(data) or both(data, 28, 2) != 1):
        raise ValueError("Unsupported ISO record")
    offset = both(data, 2) * SECTOR
    length = both(data, 10)
    if not length or offset < 16 * SECTOR or offset + length > limit:
        raise ValueError("Record is outside the optical volume")
    name = data[33:33 + data[32]].removesuffix(b";1").decode("ascii").lower()
    return name, Extent(offset, length, data[25])


def combine(records):
    # Multi-extent ISO level 3 files can be presented as one QEMU raw slice
    # only when every consecutive record describes adjacent bytes.
    if not records or records[-1].flags != 0:
        raise ValueError("Missing or incomplete file on the OsWiz CD")
    start = end = records[0].start
    for i, part in enumerate(records):
        more = i < len(records) - 1
        if part.start != end or part.flags != (128 if more else 0):
            raise ValueError("Ambiguous or fragmented companion media")
        if more and part.length % SECTOR:
            raise ValueError("Unaligned multi-extent file")
        end += part.length
    return Extent(start, end - start)


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate manifest key")
        result[key] = value
    return result



class Archive(io.RawIOBase):
    """Seek inside a single embedded IPSW without allocating another full image."""
    def __init__(self, stream, region):
        self.stream = stream
        self.region = region
        self.pos = 0

    def seekable(self):
        return True

    def readable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=os.SEEK_SET):
        if whence not in (os.SEEK_SET, os.SEEK_CUR, os.SEEK_END):
            raise ValueError("Invalid archive seek origin")
        pos = (0, self.pos, self.region.length)[whence] + offset
        if pos < 0:
            raise OSError("Seek before restore image")
        self.pos = pos
        return pos

    def read(self, size=-1):
        left = max(0, self.region.length - self.pos)
        count = left if size is None or size < 0 else min(left, size)
        if count > 64 << 20:
            raise ValueError("Oversized ZIP directory or manifest")
        if not count:
            return b""
        offset = self.region.start + self.pos
        if hasattr(self.stream, "read_at"):
            data = self.stream.read_at(offset, count)
        elif hasattr(os, "pread"):
            data = os.pread(self.stream.fileno(), count, offset)
        else:
            # Windows lacks pread. The inspector owns this one stream for
            # the entire synchronous manifest read. Keep its cursor intact.
            saved = self.stream.tell()
            try:
                self.stream.seek(offset)
                data = self.stream.read(count)
            finally:
                self.stream.seek(saved)
        if len(data) != count:
            raise ValueError("Incomplete embedded archive")
        self.pos += count
        return data


class Disc:
    def __init__(self, path, *, allow_probe=False):
        self.path = Path(path).absolute()
        before = self.path.lstat()
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("Use a regular OsWiz ISO file")
        # pycdlib checks for Windows devices via stream.name. Preserve the
        # pathname and the original no-follow checks on the same descriptor.
        def opener(name, flags):
            return os.open(name, flags | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0))

        self.stream = open(self.path, "rb", opener=opener)
        try:
            self.identity = os.fstat(self.stream.fileno())
            if not stat.S_ISREG(self.identity.st_mode) or not os.path.samestat(before, self.identity):
                raise ValueError("Expected an optical image file")
            self._read_volume(allow_probe)
        except BaseException:
            self.stream.close()
            raise

    def _read_volume(self, allow_probe=False):
        """Parse either a pinned ISO or an internally assembled, checked optical stream."""
        pvd = self.read(Extent(16 * SECTOR, SECTOR), SECTOR)
        if (pvd[:7] != b"\x01CD001\x01" or pvd[40:72].rstrip() != b"OSWIZ"
                or both(pvd, 128, 2) != SECTOR):
            raise ValueError("Expected an OsWiz CD")
        self.limit = both(pvd, 80) * SECTOR
        if self.limit > self.identity.st_size:
            raise ValueError("Truncated optical image")
        _, self.root = record(pvd[156:156 + pvd[156]], self.limit)
        manifest = self.read(self.locate("manifest.json"), MAX_MANIFEST)
        self.meta = json.loads(manifest, object_pairs_hook=unique)
        profiles = ("ShellWiz", "ShellWiz-UEFI-probe", "ShellWiz-UEFI-load", "ShellWiz-UEFI-start") if allow_probe else ("ShellWiz",)
        if (not isinstance(self.meta, dict) or self.meta.get("format") != 1
                or self.meta.get("boot") != ["GRUB BIOS", "KernelWiz", "Linux"]
                or self.meta.get("profile") not in profiles or not isinstance(self.meta.get("files"), dict)):
            raise ValueError("Expected an OsWiz desktop manifest")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stream.close()

    def unchanged(self):
        for current in (self.path.lstat(), os.fstat(self.stream.fileno())):
            if (not os.path.samestat(self.identity, current) or current.st_size != self.identity.st_size
                    or current.st_mtime_ns != self.identity.st_mtime_ns):
                raise ValueError("OsWiz CD changed while in use")

    def read(self, section, max_bytes):
        if section.length > max_bytes:
            raise ValueError("Metadata exceeds the permitted size")
        self.stream.seek(section.start)
        result = self.stream.read(section.length)
        if len(result) != section.length:
            raise ValueError("Unexpected end of image")
        return result

    def contents(self, directory):
        if directory.flags != 2:
            raise ValueError("Expected a single directory")
        data = self.read(directory, MAX_DIRECTORY)
        pos = 0
        while pos < len(data):
            size = data[pos]
            if not size:
                pos += SECTOR - pos % SECTOR
                continue
            if pos % SECTOR + size > SECTOR:
                raise ValueError("Invalid directory boundary")
            yield record(data[pos:pos + size], self.limit)
            pos += size

    def locate(self, name):
        parts = name.split("/")
        directory = self.root
        for part in parts[:-1]:
            matches = [r for key, r in self.contents(directory) if key == part]
            if len(matches) != 1:
                raise ValueError("Missing or ambiguous companion directory")
            directory = matches[0]
        return combine([r for key, r in self.contents(directory) if key == parts[-1]])

    def section(self, name):
        data = self.meta["files"].get(name)
        region = self.locate(name)
        if (not isinstance(data, dict) or data.get("bytes") != region.length
                or not isinstance(data.get("sha256"), str)
                or not re.fullmatch("[0-9a-f]{64}", data["sha256"])):
            raise ValueError(f"Bad manifest entry for {name}")
        return region, data["sha256"]

    def verify(self, name, output=None):
        region, expected = self.section(name)
        sha = hashlib.sha256()
        self.stream.seek(region.start)
        left = region.length
        while left:
            buf = self.stream.read(min(left, 1024 * 1024))
            if not buf:
                raise ValueError("Truncated ISO range")
            sha.update(buf)
            if output is not None:
                output.write(buf)
            left -= len(buf)
        self.unchanged()
        if sha.hexdigest() != expected:
            raise ValueError(f"Unexpected digest for {name}")
        return region

    def verify_image(self, report=None):
        """Check each listed payload and the whole ISO in one sequential read."""
        spans = []
        for key in self.meta["files"]:
            region, expected = self.section(key)
            spans.append((region.start, region.length, key, expected))
        total = hashlib.sha256()
        self.stream.seek(0)

        def through(stop, part=None):
            left = stop - self.stream.tell()
            if left < 0:
                raise ValueError("Overlapping ISO payloads")
            while left:
                data = self.stream.read(min(left, 4 << 20))
                if not data:
                    raise ValueError("Truncated ISO range")
                total.update(data)
                if part is not None:
                    part.update(data)
                left -= len(data)

        for start, length, name, expected in sorted(spans):
            through(start)
            if report:
                report(name)
            part = hashlib.sha256()
            through(start + length, part)
            if part.hexdigest() != expected:
                raise ValueError(f"Unexpected digest for {name}")
        through(self.identity.st_size)
        self.unchanged()
        if "macos/restore.ipsw" in self.meta["files"]:
            self._mac_manifest(*self.section("macos/restore.ipsw"))
        if "macos/intel.iso" in self.meta["files"]:
            self.intel(self.section("macos/intel.iso")[1])
        return total.hexdigest()

    def intel(self, expected):
        """Validate an Intel disc inside an already pinned outer image."""
        from macos import intel_media
        region, sha = self.section(intel_media.INTEL)
        if ("macos/restore.ipsw" in self.meta["files"] or not isinstance(expected, str)
                or sha != expected.lower()):
            raise ValueError("Expected one Intel EFI disc and its trusted SHA-256")
        intel_media.check(self.meta.get("macos"), region.length, sha)
        with Archive(self.stream, region) as stream:
            intel_media.probe(stream, region.length)
        self.unchanged()
        return region

    def macos(self, expected, output=None):
        name = "macos/restore.ipsw"
        region, sha = self.section(name)
        if not expected or sha != expected.lower():
            raise ValueError("Supply the expected restore SHA-256")
        self.verify(name, output)
        self._mac_manifest(region, sha)

    def _mac_manifest(self, region, sha):
        from macos.macmedia import manifest
        with Archive(self.stream, region) as stream:
            try:
                version, build = manifest(stream)
            except Exception as exc:
                raise ValueError("Unreadable embedded VirtualMac restore manifest") from exc
        meta = self.meta.get("macos")
        if (not isinstance(meta, dict) or meta.get("version") != version or meta.get("build") != build
                or meta.get("bytes") != region.length or meta.get("sha256") != sha):
            raise ValueError("Restore manifest differs from the CD profile")
        self.unchanged()

    def windows(self, expected):
        opts = self.meta.get("windows")
        if (not isinstance(opts, dict) or opts.get("boot") != "separate-guest"
                or type(opts.get("index")) is not int or not 1 <= opts["index"] <= 65535
                or type(opts.get("slim")) is not bool or not isinstance(opts.get("locale"), str)
                or not re.fullmatch("[a-z]{2}-[A-Z]{2}", opts["locale"])):
            raise ValueError("No supported Windows setup profile on this CD")
        dvd, sha = self.section("windows/setup.iso")
        if not expected or sha != expected.lower() or dvd.length % SECTOR:
            raise ValueError("Expected Windows DVD digest and sector-aligned image")
        if "profile" in opts:
            if (opts["profile"] != "tiny11" or opts["index"] != 1 or opts["slim"]
                    or "windows/answer.img" in self.meta["files"]):
                raise ValueError("Unexpected Windows DVD answer profile")
            self.unchanged()
            return dvd, None, opts
        part, answer_sha = self.section("windows/answer.img")
        answer = self.read(part, 1474560)
        if len(answer) != 1474560 or hashlib.sha256(answer).hexdigest() != answer_sha:
            raise ValueError("Damaged answer media")
        self.unchanged()
        return dvd, answer, opts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("--verify", action="store_true", help="Read and hash all listed payloads")
    parser.add_argument("--export-macos", type=Path, help="New IPSW for the Mac provisioning helper")
    parser.add_argument("--macos-sha256")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        with Disc(args.iso, allow_probe=True) as cd:
            name = "macos/restore.ipsw"
            if args.verify:
                required = ["boot/kernel.bin", "boot/guest.bin", "boot/grub/grub.cfg"]
                if cd.meta.get("windows") is not None:
                    _, packed, _ = cd.windows(cd.section("windows/setup.iso")[1])
                    required.append("windows/setup.iso")
                    if packed is not None:
                        required.append("windows/answer.img")
                for key in dict.fromkeys(required + list(cd.meta["files"])):
                    if key != name:
                        cd.verify(key)
            if args.export_macos:
                out = args.export_macos
                if out.suffix.lower() != ".ipsw" or out.exists() or out.is_symlink():
                    raise ValueError("Choose a new IPSW file")
                import tempfile
                with tempfile.TemporaryDirectory(dir=out.absolute().parent) as tmp:
                    stage = Path(tmp) / "restore.ipsw"
                    with stage.open("xb") as target:
                        cd.macos(args.macos_sha256, target)
                    os.link(stage, out)
            elif args.macos_sha256 is not None:
                cd.macos(args.macos_sha256)
            elif args.verify and "macos/intel.iso" in cd.meta["files"]:
                cd.intel(cd.section("macos/intel.iso")[1])
            elif args.verify and (cd.meta.get("macos") is not None or name in cd.meta["files"]):
                cd.macos(cd.section(name)[1])
            print(json.dumps(cd.meta, indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
