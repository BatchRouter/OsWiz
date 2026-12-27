"""Inspect a user-supplied IPSW or view a running Mac guest through its host."""
import argparse
from contextlib import contextmanager
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import plistlib
import re
import stat
import subprocess
import tempfile
import time
import zipfile


def manifest(stream):
    with zipfile.ZipFile(stream) as archive:
        entries = [item for item in archive.infolist() if item.filename == "BuildManifest.plist"]
        if len(entries) != 1 or entries[0].file_size > 64 * 1024**2:
            raise ValueError("Expected one root BuildManifest.plist up to 64 MiB")
        entry = entries[0]
        if entry.flag_bits & 1 or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise ValueError("Unsupported manifest encoding")
        data = plistlib.loads(archive.read(entry))
    if not isinstance(data, dict):
        raise ValueError("Missing build metadata")
    products = data.get("SupportedProductTypes")
    if not isinstance(products, list) or not any(
        isinstance(p, str) and re.fullmatch(r"VirtualMac[0-9]+,[0-9]+", p) for p in products
    ):
        raise ValueError("No VirtualMac target listed in this manifest")
    fields = [data.get(key) for key in ("ProductVersion", "ProductBuildVersion")]
    if not all(isinstance(s, str) and re.fullmatch(r"[a-zA-Z0-9.]{1,64}", s) for s in fields):
        raise ValueError("Invalid version or build")
    return fields


def inspect(path, expected=None):
    if expected is not None and not re.fullmatch("[0-9a-fA-F]{64}", expected):
        raise ValueError("Expected 64 hexadecimal digits for SHA-256")
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Supply a regular file, not a symlink or device")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("Expected a regular file")
        try:
            version, build = manifest(stream)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("Unreadable restore archive or manifest") from exc
        stream.seek(0)
        sha = hashlib.sha256()
        while chunk := stream.read(1024 * 1024):
            sha.update(chunk)
        after = os.fstat(stream.fileno())
        if before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns:
            raise ValueError("Media changed during inspection")
    if expected is not None and sha.hexdigest() != expected.lower():
        raise ValueError("SHA-256 mismatch")
    return dict(status="candidate", backend="apple-virtualization", local_boot=False,
                version=version, build=build, bytes=before.st_size, sha256=sha.hexdigest(),
                digest_checked=expected is not None)


def commands(host, guest, sock):
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*@[a-zA-Z0-9][a-zA-Z0-9.-]*", host):
        raise ValueError("Expected user@hostname")
    address = ipaddress.IPv4Address(guest)
    if not any(address in ipaddress.ip_network(net) for net in
               ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("Expected the guest's private IPv4 address on the Mac")
    ssh = ["ssh", "-F", "/dev/null", "-NT", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
           "-oUpdateHostKeys=no", "-oExitOnForwardFailure=yes", "-oConnectTimeout=10",
           "-L", f"{sock}:{address}:5900", host]
    viewer = ["xtigervncviewer", "-SendClipboard=0", "-AcceptClipboard=0",
              "-SecurityTypes=VncAuth", str(sock)]
    return ssh, viewer


@contextmanager
def forward_screen(host, guest):
    with tempfile.TemporaryDirectory(prefix="oswiz-", dir="/tmp") as tmp:
        sock = Path(tmp) / "screen"
        ssh, viewer = commands(host, guest, sock)
        with subprocess.Popen(ssh) as tunnel:
            try:
                deadline = time.monotonic() + 15
                while not sock.is_socket():
                    if tunnel.poll() is not None or time.monotonic() >= deadline:
                        raise ValueError("SSH tunnel unavailable. Check the host key and login.")
                    time.sleep(0.05)
                yield sock, viewer
            finally:
                tunnel.terminate()


def view(host, guest):
    with forward_screen(host, guest) as (sock, viewer):
        tmp = str(sock.parent)
        env = dict(os.environ, HOME=tmp, XDG_CONFIG_HOME=tmp, XDG_STATE_HOME=tmp)
        env.setdefault("XAUTHORITY", str(Path.home() / ".Xauthority"))
        return subprocess.run(viewer, env=env).returncode


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    check = sub.add_parser("inspect")
    check.add_argument("image", type=Path)
    check.add_argument("--sha256")
    show = sub.add_parser("view")
    show.add_argument("host", metavar="USER@MAC")
    show.add_argument("guest", metavar="GUEST_IPV4")
    args = parser.parse_args()
    try:
        if args.action == "view":
            raise SystemExit(view(args.host, args.guest))
        print(json.dumps(inspect(args.image, args.sha256), sort_keys=True))
    except (OSError, ValueError) as error:
        parser.error(str(error))
