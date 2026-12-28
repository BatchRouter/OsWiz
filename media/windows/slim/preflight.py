"""Verify Windows UDF media and optionally stage a private installation tree."""
import argparse
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
from xml.etree import ElementTree as ET

if __package__:
    from . import stage_udf
else:
    import stage_udf


def digest(stream, length):
    result = hashlib.sha256()
    while length:
        data = stream.read(min(length, 1024 * 1024))
        if not data:
            raise ValueError("Truncated input during hashing")
        result.update(data)
        length -= len(data)
    return result.hexdigest()


def edition(stream, length, index):
    """Read the uncompressed XML resource, never the Windows file payloads."""
    stream.seek(0)
    header = stream.read(208)
    if len(header) != 208 or header[:8] != b"MSWIM\0\0\0" or length < 208:
        raise ValueError("Expected a complete Windows image header")
    header_size = struct.unpack_from("<I", header, 8)[0]
    part, parts, count = struct.unpack_from("<HHI", header, 40)
    packed, offset, size = struct.unpack_from("<QQQ", header, 72)
    stored = packed & ((1 << 56) - 1)
    if (header_size != 208 or part != 1 or parts != 1 or not 1 <= index <= count <= 65535
            or packed >> 56 not in (0, 2) or stored != size or not 0 < size <= 4 << 20
            or offset < header_size or offset + size > length):
        raise ValueError("Unsupported WIM parts, index or XML resource bounds")
    stream.seek(offset)
    raw = stream.read(size)
    if len(raw) != size or not raw.startswith(b"\xff\xfe"):
        raise ValueError("Expected complete UTF-16LE WIM metadata")
    xml = raw[2:].decode("utf-16le")
    if "<!" in xml:
        raise ValueError("Unsupported XML declarations")
    root = ET.fromstring(xml)
    images = root.findall("IMAGE")
    if root.tag != "WIM" or [x.get("INDEX") for x in images] != [str(i + 1) for i in range(count)]:
        raise ValueError("WIM edition list does not match the header")
    image = images[index - 1]
    name = image.findtext("NAME", "")
    build = int(image.findtext("WINDOWS/VERSION/BUILD", "0"))
    language = image.findtext("WINDOWS/LANGUAGES/DEFAULT", "")
    if (not re.match(r"^Windows 11\b", name) or image.findtext("WINDOWS/ARCH") != "9"
            or image.findtext("WINDOWS/INSTALLATIONTYPE") != "Client" or build < 22000
            or not re.fullmatch("[a-z]{2}-[A-Z]{2}", language)
            or language not in [x.text for x in image.findall("WINDOWS/LANGUAGES/LANGUAGE")]):
        raise ValueError("Select an x64 Windows 11 client with a supported default locale")
    return {"edition": name, "display_name": image.findtext("DISPLAYNAME", ""),
            "edition_id": image.findtext("WINDOWS/EDITIONID", ""),
            "build": build, "locale": language, "index": index,
            "image_count": count, "wim_bytes": length}


def setup_paths(disc, *, root_answer_sha256=None):
    if not disc.has_udf():
        raise ValueError("Expected UDF Windows installation media")
    catalog = disc.eltorito_boot_catalog
    if catalog is None:
        raise ValueError("No optical boot catalog")
    entries = [(catalog.validation_entry.platform_id, catalog.initial_entry)]
    entries.extend((section.platform_id, item) for section in catalog.sections
                   for item in section.section_entries)
    if sum(platform == 0xef and entry.boot_indicator == 0x88 and entry.boot_media_type == 0
           for platform, entry in entries) != 1:
        raise ValueError("Expected one bootable EFI no-emulation entry")
    files = {}
    entries_seen = 0
    for folder, dirs, names in disc.walk(udf_path="/"):
        entries_seen += len(dirs) + len(names) + 1
        if entries_seen > 2 * stage_udf.MAX_ENTRIES + 1:
            raise ValueError("Too many UDF entries")
        for name in (*dirs, *names):
            key = name.casefold()
            if (root_answer_sha256 and key == "autounattend.xml" and folder == "/"
                    and name in names and name not in dirs):
                continue
            if key in {"autounattend.xml", "unattend.xml", "pid.txt", "$oem$"} or (
                    key.startswith("install") and key.endswith(".swm")):
                raise ValueError("Unsupported setup customization or split Windows image")
        for name in names:
            path = folder.rstrip("/") + "/" + name
            if path.casefold() in files:
                raise ValueError("Ambiguous setup paths")
            files[path.casefold()] = path
    if root_answer_sha256:
        path = files.get("/autounattend.xml")
        if not path:
            raise ValueError("Missing expected DVD answer file")
        with disc.open_file_from_iso(udf_path=path) as stream:
            if not 0 < stream.length() <= 16384:
                raise ValueError("Unexpected DVD answer length")
            xml = stream.read(stream.length()).decode("utf-8-sig").replace("\r\n", "\n").strip()
            if hashlib.sha256(xml.encode()).hexdigest() != root_answer_sha256:
                raise ValueError("Unexpected DVD answer content")
    for key in ("/setup.exe", "/boot/etfsboot.com", "/efi/microsoft/boot/efisys.bin",
                "/efi/boot/bootx64.efi", "/sources/boot.wim"):
        if key not in files:
            raise ValueError(f"Missing {key}")
    choices = [files[key] for key in ("/sources/install.wim", "/sources/install.esd") if key in files]
    if len(choices) != 1:
        raise ValueError("Expected exactly one install.wim or install.esd")
    return choices[0]


def inspect_dvd(disc, index, wim_sha256=None, *, root_answer_sha256=None):
    path = setup_paths(disc, root_answer_sha256=root_answer_sha256)
    with disc.open_file_from_iso(udf_path=path) as stream:
        result = edition(stream, stream.length(), index)
        result["install_file"] = path
        if wim_sha256 is not None:
            if path.casefold() != "/sources/install.wim" or result["image_count"] != 1 or index != 1:
                raise ValueError("Expected the single exported install.wim at index 1")
            stream.seek(0)
            actual = digest(stream, result["wim_bytes"])
            if actual != wim_sha256.lower():
                raise ValueError("Packaged WIM differs from the offline export")
            result["wim_sha256"] = actual
    return result


def inspect(path, expected, index, wim_sha256=None, *, extract=None, root_answer_sha256=None):
    import pycdlib

    if root_answer_sha256 and (extract is not None or wim_sha256 is not None):
        raise ValueError("A customized DVD cannot be used for original staging or WIM export")
    if extract is not None:
        if wim_sha256 is not None:
            raise ValueError("Choose original staging or final WIM verification")
        stage_udf.local_path(path.absolute())
    if path.suffix.lower() != ".iso" or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Expected a regular local ISO")
    # pycdlib's Windows device check requires a pathname in stream.name.
    def opener(name, flags):
        return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))

    with open(path, "rb", opener=opener) as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("Input changed before opening")
        actual = digest(stream, before.st_size)
        if actual != expected.lower():
            raise ValueError("Windows DVD SHA-256 mismatch")
        stream.seek(0)
        with (stage_udf.staging(extract) if extract is not None else nullcontext()) as root:
            disc = pycdlib.PyCdlib()
            disc.open_fp(stream)
            try:
                result = inspect_dvd(disc, index, wim_sha256, root_answer_sha256=root_answer_sha256)
                if root is not None:
                    result.update(stage_udf.extract(disc, root, result["install_file"]))
                    result["source_dir"] = str(extract / "media")
            finally:
                disc.close()
            after = path.lstat()
            if (not os.path.samestat(before, after) or before.st_size != after.st_size
                    or before.st_mtime_ns != after.st_mtime_ns):
                raise ValueError("ISO changed during verification")
    result["iso_sha256"] = actual
    if wim_sha256 is not None:
        result["builder_args"] = ["--windows", str(path.absolute()), "--windows-sha256", actual,
                                  "--image-index", "1", "--locale", result["locale"], "--stock"]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--iso", type=Path, required=True)
    parser.add_argument("--sha256", required=True, help="trusted SHA-256 of this Windows ISO")
    parser.add_argument("--image-index", type=int, default=1)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--wim-sha256", help="require the single final WIM exported by Offline.ps1")
    mode.add_argument("--extract", type=Path, help="new absolute private workspace for original media")
    opts = parser.parse_args()
    for value in (opts.sha256, opts.wim_sha256):
        if value is not None and not re.fullmatch("[0-9a-fA-F]{64}", value):
            parser.error("Use a full 64-digit SHA-256")
    try:
        import pycdlib.pycdlibexception as errors
    except ImportError:
        parser.error("This optional ISO check requires pycdlib in the current Python environment")
    try:
        result = inspect(opts.iso, opts.sha256, opts.image_index, opts.wim_sha256, extract=opts.extract)
    except (OSError, ValueError, ET.ParseError, errors.PyCdlibException) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
