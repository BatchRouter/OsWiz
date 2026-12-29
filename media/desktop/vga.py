"""Opt-in local QEMU console for the handoff desktop, without a host display relay."""
import hashlib
from pathlib import Path
import stat

# Extracted by stage-display.sh. Only the files below enter the initramfs.
FILES = {
    "usr/lib/xorg/bochs.ko": "59bc734c2e690cfd16e0784da7dd7f5473812bfe43d23b2bab43ebcc73991cf4",
    "usr/lib/xorg/drm_ttm_helper.ko": "50d497ab89a6b3fb5bf9a0dea8f867d568927d6d021a847ba7956f3bd2972b95",
    "usr/lib/xorg/drm_vram_helper.ko": "831bc1ae6a2070d1c10bc2dc4fc3d4a8abdc77929469be120ee47c57e6dcd6f4",
    "usr/lib/xorg/modules/input/evdev_drv.so": "779220353422f97596dfa9461cf147794459c0aedafd70ae6bbc4f37f9e571ff",
    "usr/lib/x86_64-linux-gnu/libevdev.so.2": "38125f0052d085b76d67666a6ac1405e31d1bb8b49cb6fb5c6728bf3e9a3f4aa",
    "usr/lib/xorg/modules/extensions/libglx.so": "34f88690c9e082db6ee656b4b78563907157d73e7d347d25595ed3ab8e7cc9f4",
    "usr/lib/x86_64-linux-gnu/libmtdev.so.1": "843e4aa13d0407569a5fb9b44f235c3a788e6afde4ed3ee82a9db37d70a466f7",
    "usr/lib/xorg/modules/libshadow.so": "bf8d989b52872d10c82972a82a1e15bd1bc75dd8304845c0614bf3f3e741abd0",
    "usr/lib/xorg/modules/libshadowfb.so": "51eac5d1dcdf6631d0be946993117f45e7b7875557e5a9e813a4708260e24991",
    "usr/lib/x86_64-linux-gnu/libudev.so.1": "c9ec54d4aac342ad4e068de632dd8a9451a8d7302b7d4756b29c985989f2c02d",
    "usr/lib/x86_64-linux-gnu/libxcvt.so.0": "36bf138363f3412fc1bc620c7e714809b6de6b4e0cfa5b245f7f1294aea119d2",
    "usr/lib/xorg/modules/drivers/modesetting_drv.so": "134469c79c4db6fac706906878f9ee6da3404cf3d4e3fc68bf9d25cb0a7ebde7",
    "usr/lib/xorg/psmouse.ko": "404145bc74ebf6069822dfb22f4b406621a2bf363904f0c18dd9839f96ffe9e5",
    "usr/lib/xorg/ttm.ko": "665b7bf6aeecfdb6f8d0f66bd944a8e957de887b0ae04b089d91b15ce1656c09",
    "usr/lib/xorg/Xorg": "f90b527b655f1cd38311e42360e3131d6b034ddac14129427063a9f1c1c6a705",
}


def display_overlay(archive, folder):
    if (not stat.S_ISDIR(folder.lstat().st_mode) or
            {p.name for p in folder.iterdir()} != {Path(name).name for name in FILES}):
        raise ValueError("Expected the pinned QEMU VGA display file set")
    for sub in ("", "/modules", "/modules/drivers", "/modules/input", "/modules/extensions"):
        archive.directory("usr/lib/xorg" + sub)
    for name, digest in FILES.items():
        path = folder / Path(name).name
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or not 1 <= info.st_size <= 4 << 20:
            raise ValueError("Expected a bounded, regular display file")
        with path.open("rb") as stream:
            data = stream.read((4 << 20) + 1)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Unexpected display digest for " + path.name)
        mode = 0o755 if path.name == "Xorg" else 0o644
        archive.add(name, data, mode=stat.S_IFREG | mode)
    script = Path(__file__).with_name("wiz-vga").read_bytes().replace(b"\r\n", b"\n")
    archive.add("usr/local/bin/wiz-vga", script, mode=stat.S_IFREG | 0o755)
