"""Read-only QEMU optical adapter for pinned, local preview files.

Keep the descriptor and all sources locked for the lifetime of QEMU. VMDK's
RW extent syntax describes the layout. Enforce read-only access on every
node separately before the guest starts.
"""
from pathlib import Path
import re

SECTOR = 2048
MAX_EXTENT = 1 << 30
MAX_DESCRIPTOR = 64 << 10
CREATE_TYPE = "twoGbMaxExtentFlat"


def _file_size(path):
    if (not isinstance(path, Path) or not path.is_absolute()
            or (path.drive and not re.fullmatch("[a-zA-Z]:", path.drive))
            or path.anchor == "//" or len(str(path)) >= 260):
        raise ValueError("Expected an absolute local path")
    for part in path.parts[1:]:
        if (not part.isascii() or not part.isprintable() or part.endswith((" ", "."))
                or re.search(r'[\\<>:",|?*]', part)
                or re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9]",
                                part.split(".", 1)[0].rstrip().upper())):
            raise ValueError("Unsafe optical file name")
    if not path.is_file() or path.resolve(strict=True) != path:
        raise ValueError("Expected an ordinary optical file")
    return path.stat().st_size


def _layout(runs):
    lines = ['# Disk DescriptorFile', 'version=1', 'CID=abcdef07', 'parentCID=ffffffff',
             f'createType="{CREATE_TYPE}"', '', '# Extent description']
    extents = []
    total = 0
    for source, offset, length in runs:
        if (type(offset) is not int or type(length) is not int or offset < 0 or length <= 0
                or offset % SECTOR or length % SECTOR or offset + length > _file_size(source)):
            raise ValueError("Invalid optical extent")
        total += length
        while length:
            count = min(length, MAX_EXTENT)
            lines.append(f'RW {count // 512} FLAT "{source.as_posix()}" {offset // 512}')
            extents.append((source, count))
            offset += count
            length -= count
    if not extents:
        raise ValueError("Empty optical layout")
    lines.extend(['', '# The Disk Data Base', '#DDB', 'ddb.virtualHWVersion = "4"',
                  'ddb.adapterType = "ide"', 'ddb.geometry.heads = "16"',
                  'ddb.geometry.sectors = "63"',
                  f'ddb.geometry.cylinders = "{max(1, total // (512 * 16 * 63))}"', ''])
    data = '\n'.join(lines).encode('ascii')
    if len(data) > MAX_DESCRIPTOR:
        raise ValueError("Optical descriptor too large")
    return data, extents, total


def descriptor(runs):
    """Describe sequential (absolute Path, byte offset, byte length) DVD runs."""
    return _layout(runs)[0]


def _require(condition):
    if not condition:
        raise ValueError("Unexpected preview block device configuration")


def _node(node, driver, path, size):
    image = node["image"]
    _require(node["ro"] is True and node["drv"] == image["format"] == driver
             and node["backing_file_depth"] == 0 and "backing_file" not in node
             and "backing-image" not in image and "backing-filename" not in image
             and node["file"] == image["filename"]
             and node["file"] in (str(path), path.as_posix())
             and image["virtual-size"] == size and node["node-name"])
    if driver == "file":
        _require(node["children"] == [])


def _graph(devices, nodes, path, size, extents):
    _require(isinstance(devices, list) and isinstance(nodes, list))
    _require(len({device["device"] for device in devices}) == len(devices))
    drives = []
    for device in devices:
        if "inserted" not in device:
            # Empty removable bays have no storage nodes.
            _require(device["removable"] is True and
                     re.fullmatch(r"ide[0-5]-cd0|floppy[01]|sd[0-9]+", device["device"]))
            continue
        _require(device["device"] == "ide2-cd0" and device["removable"] is True
                 and device["tray_open"] is False and device["qdev"])
        drives.append(device["inserted"])
    _require(len(drives) == 1)
    drive = drives[0]
    by_name = {node["node-name"]: node for node in nodes}
    _require(len(by_name) == len(nodes) == len(extents) + 2)
    root = by_name.pop(drive["node-name"])
    for node in (drive, root):
        _node(node, "vmdk", path, size)
        specific = node["image"]["format-specific"]
        data = specific["data"]
        _require(specific["type"] == "vmdk" and data["create-type"] == CREATE_TYPE
                 and data["parent-cid"] == 0xffffffff and len(data["extents"]) == len(extents))
        for record, (source, count) in zip(data["extents"], extents):
            _require(record["format"] == "FLAT" and record["virtual-size"] == count
                     and record["filename"] == source.as_posix())
    _require(drive["children"] == root["children"] and len(root["children"]) == len(by_name))
    links = {item["child"]: item["node-name"] for item in root["children"]}
    for index, source in enumerate([path] + [source for source, _ in extents]):
        name = "file" if index == 0 else f"extents.{index - 1}"
        # The file protocol rounds the descriptor's EOF up to a 512-byte block.
        length = (source.stat().st_size + 511) // 512 * 512
        _node(by_name.pop(links[name]), "file", source, length)
    _require(not by_name)


def check_drive(session, path, size, runs):
    """Fail closed before resume, including when QMP cannot expose the graph."""
    expected, extents, total = _layout(runs)
    # QMP reports extent lengths and sources but omits their file offsets.
    _require(type(size) is int and size == total and _file_size(path) == len(expected)
             and path.read_bytes() == expected)
    try:
        status = session.request("query-status")
        _require(status["running"] is False and status["status"] in ("prelaunch", "paused"))
        _graph(session.request("query-block"), session.request("query-named-block-nodes"),
               path, size, extents)
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError("Incomplete preview block device configuration") from exc
