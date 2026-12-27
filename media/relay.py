"""One local, bidirectional RFB stream between isolated QEMU processes."""
import os
from pathlib import Path
import selectors
import socket
import stat


def private(path: Path):
    info, parent = path.lstat(), path.parent.lstat()
    if (not stat.S_ISSOCK(info.st_mode) or not stat.S_ISDIR(parent.st_mode)
            or info.st_uid != os.getuid() or parent.st_uid != os.getuid()
            or parent.st_mode & 0o077):
        raise ValueError("Both sockets must be owned by this user in private directories")


def forward(transport, display):
    private(transport)
    private(display)
    with (socket.socket(socket.AF_UNIX) as link, socket.socket(socket.AF_UNIX) as peer,
          selectors.DefaultSelector() as selector):
        link.connect(str(transport))
        peer.connect(str(display))
        for source, target in [(link, peer), (peer, link)]:
            source.settimeout(30)
            selector.register(source, selectors.EVENT_READ, target)
        print("OsWiz companion connected", flush=True)
        while True:
            for key, _ in selector.select():
                data = key.fileobj.recv(65536)
                if not data:
                    return
                key.data.sendall(data)
