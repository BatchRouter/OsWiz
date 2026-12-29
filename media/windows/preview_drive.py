"""Read-only QEMU optical adapter for pinned, local preview files.

Keep the descriptor and all sources locked for the lifetime of QEMU. VMDK's
RW extent syntax describes the layout. Enforce read-only access on every
node separately before the guest starts.
"""
import json
from pathlib import Path
import re

STATE_BYTES = 64 << 30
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
             and "full-backing-filename" not in image
             and node.get("offset", 0) == image.get("offset", 0) == 0
             and node.get("size", size) == image.get("size", size) == size
             and node["file"] == image["filename"]
             and node["file"] in (str(path), path.as_posix())
             and image["virtual-size"] == size and node["node-name"])
    if driver == "file":
        _require(node["children"] == [])


def _prepared(args, excluded):
    """Accept just the complete raw views produced by app_views(..., dvd=0)."""
    if args is None:
        return {}
    _require(isinstance(args, list) and len(args) == 12 and all(isinstance(s, str) for s in args))
    result = {}
    for i, serial in enumerate(("ow-win-preview", "ow-win-tools", "ow-vars-dvd0")):
        slot = 11 + i
        source = Path(json.loads(args[4 * i + 1])["file"]["filename"])
        raw = {"driver": "raw", "node-name": serial, "read-only": True,
               "file": {"driver": "file", "filename": str(source), "read-only": True}}
        # Compare the exact generated args, rejecting duplicate JSON keys, partial
        # views (offset/size), writable overrides and alternate frontends.
        frontend = f"virtio-blk-pci,drive={serial},serial={serial},addr=0x{slot:x}"
        _require(args[4 * i:4 * i + 4] == ["-blockdev", json.dumps(raw), "-device", frontend])
        _require(source not in excluded)
        excluded.add(source)
        length = _file_size(source)
        if serial == "ow-win-tools":
            _require(65536 <= length <= 64 << 20 and length % SECTOR == 0)
        else:
            _require(length == (STATE_BYTES if serial == "ow-win-preview" else 540672))
        result[serial] = (slot, source, length)
    return result


def _app_device(session, device, nodes, prepared):
    drive = device["inserted"]
    serial = drive["node-name"]
    slot, source, length = prepared.pop(serial)
    qdev = device["qdev"]
    _require(device["removable"] is False and
             re.fullmatch(r"/machine/peripheral-anon/device\[[0-9]+\]/virtio-backend", qdev))
    parent = qdev.rsplit("/", 1)[0]
    # QEMU reports the PCI address as a packed slot/function number.
    _require(session.request("qom-get", path=parent, property="type") == "virtio-blk-pci"
             and session.request("qom-get", path=parent, property="addr") == slot << 3
             and session.request("qom-get", path=qdev, property="type") == "virtio-blk-device"
             and session.request("qom-get", path=qdev, property="serial") == serial)
    root = nodes.pop(serial)
    for node in (drive, root):
        _node(node, "raw", source, length)
    # A sliced raw view would also have a json: filename, rejected by _node.
    links = root["children"]
    _require(links == drive["children"] and len(links) == 1 and links[0]["child"] == "file")
    _node(nodes.pop(links[0]["node-name"]), "file", source, length)


def _graph(session, devices, nodes, path, size, extents, prepared):
    _require(isinstance(devices, list) and isinstance(nodes, list))
    by_name = {node["node-name"]: node for node in nodes}
    _require(len(by_name) == len(nodes) == len(extents) + 2 + 2 * len(prepared))
    named = set()
    apps = bool(prepared)
    drives = []
    for device in devices:
        if device["device"] == "":
            _app_device(session, device, by_name, prepared)
            continue
        _require(device["device"] not in named)
        named.add(device["device"])
        if "inserted" not in device:
            # Empty removable bays have no storage nodes.
            _require(device["removable"] is True and
                     re.fullmatch(r"ide[0-5]-cd0|floppy[01]|sd[0-9]+", device["device"]))
            continue
        _require(device["device"] == "ide2-cd0" and device["removable"] is True
                 and device["tray_open"] is False and device["qdev"])
        if apps:
            _require(session.request("qom-get", path=device["qdev"], property="type") == "ide-cd")
        drives.append(device["inserted"])
    _require(len(drives) == 1 and not prepared)
    drive = drives[0]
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


def check_drive(session, path, size, runs, *, app_views=None):
    """Fail closed before resume, including when QMP cannot expose the graph."""
    expected, extents, total = _layout(runs)
    # QMP reports extent lengths and sources but omits their file offsets.
    _require(type(size) is int and size == total and _file_size(path) == len(expected)
             and path.read_bytes() == expected)
    try:
        status = session.request("query-status")
        _require(status["running"] is False and status["status"] in ("prelaunch", "paused"))
        prepared = _prepared(app_views, {path, *(source for source, _ in extents)})
        _graph(session, session.request("query-block"), session.request("query-named-block-nodes"),
               path, size, extents, prepared)
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError("Incomplete preview block device configuration") from exc
