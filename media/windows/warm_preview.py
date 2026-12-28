"""Prepare a separate lab base up to the first guest-requested reboot."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import tempfile

import installed_apps
import setup_state
import whpx


def ranges(stream):
    """Ask NTFS for the populated parts of a sparse test image. Never scan 64 GiB."""
    import ctypes
    from ctypes import wintypes
    import msvcrt
    handle = wintypes.HANDLE(msvcrt.get_osfhandle(stream.fileno()))
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    records = ctypes.create_string_buffer(64 << 10)
    cursor = 0
    while cursor < setup_state.DISK_BYTES:
        count = wintypes.DWORD()
        query = struct.pack("<QQ", cursor, setup_state.DISK_BYTES - cursor)
        # FSCTL_QUERY_ALLOCATED_RANGES. ERROR_MORE_DATA returns a partial list.
        ok = kernel.DeviceIoControl(handle, 0x940cf, query, len(query), records, len(records),
                                    ctypes.byref(count), None)
        if not ok and ctypes.get_last_error() != 234:
            raise ctypes.WinError(ctypes.get_last_error())
        if count.value % 16 or (not ok and not count.value):
            raise ValueError("Invalid sparse disk response")
        for offset, size in struct.iter_unpack("<QQ", records.raw[:count.value]):
            if offset < cursor or not size or offset+size > setup_state.DISK_BYTES:
                raise ValueError("Invalid sparse disk range")
            cursor = offset + size
            yield offset, size
        if ok:
            break


def copy_allocated(source, target):
    with source.open("rb") as reader, target.open("r+b") as writer:
        for offset, size in ranges(reader):
            reader.seek(offset)
            writer.seek(offset)
            while size:
                part = reader.read(min(size, 4 << 20))
                if not part:
                    raise EOFError("Incomplete source disk")
                writer.write(part)
                size -= len(part)
        writer.flush()
        os.fsync(writer.fileno())


def prime(qemu, clone, folder, tools):
    if clone.resumed:
        raise ValueError("First boot must use a new unpublished clone")
    command = installed_apps.windows_command(qemu, clone, tools, "none")
    # This file is disposable until the VM shuts down and both images are
    # flushed below. Batch guest flushes like a temporary QEMU snapshot.
    # Never use this mode for a resumed disk, firmware or user data.
    index = command.index(clone.drive("disk"))
    command[index] += ",cache=unsafe"
    # Windows Setup restarts before entering the one-use Audit session.
    # Preserve that boundary. Signing in and then saving the disk disables
    # the disposable Administrator account on the next boot.
    command.append("-no-reboot")
    with whpx.process(command, folder, folder / "unused", "lab preparation", interactive=True) as (windows, _):
        windows.request("cont")
        shutdown = None
        for line in windows.vm.stdout:
            event = json.loads(line)
            if event.get("event") == "SHUTDOWN":
                shutdown = event.get("data", {})
        if (windows.vm.wait(timeout=10) or not shutdown or shutdown.get("guest") is not True
                or shutdown.get("reason") != "guest-reset"):
            raise RuntimeError(f"Expected a Windows Setup restart, got {shutdown!r}")
    for path in (clone.disk, clone.variables):
        with path.open("r+b") as output:
            os.fsync(output.fileno())


def prepare(args, destination):
    """Explicit, one-time preparation. No viewer, no network, no input forwarded."""
    if not args.preview or args.prepare or args.mac_apps or not args.fast or not args.on_demand:
        raise ValueError("Expected an existing offline Windows app preview")
    if os.path.lexists(destination):
        raise ValueError("Refusing to overwrite an existing prepared image")
    qemu = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64.exe"))
    if not qemu:
        raise ValueError("QEMU with WHPX is required")
    with whpx.Disc(args.iso) as cd, tempfile.TemporaryDirectory(prefix="ow-warm-") as tmp:
        enrollment = whpx.verified_desktop(cd, args)
        flash = whpx.uefi.firmware(args.ovmf, reader="preview")
        split = whpx.uefi.READER_FIRMWARE[0][1]
        folder = Path(tmp) / "vm"
        setup_state._mkdir(folder)
        if not setup_state._private(folder, True):
            raise ValueError("A private working folder is required")
        code = flash[split:]
        (folder / "code.fd").write_bytes(code)
        tools = installed_apps.tools_image(args.tools, args.tools_sha256)
        copy = folder / "OSWIZTOOLS.iso"
        shutil.copyfile(tools, copy)
        tools = installed_apps.tools_image(copy, args.tools_sha256)
        pins = dict(variables=bytes(flash[:split]), iso_sha256=enrollment,
                    dvd_sha256=args.dvd_sha256.lower(), preview_tools_sha256=args.tools_sha256,
                    code_sha256=hashlib.sha256(code).hexdigest())
        with setup_state.session(args.state, resume=True, **pins) as source:
            with setup_state.session(destination, resume=False, **pins) as clone:
                print("Copying the offline lab disk to a new sparse image.", flush=True)
                copy_allocated(source.disk, clone.disk)
                clone.variables.write_bytes(source.variables.read_bytes())
                cd.unchanged()
                print("Starting the private first boot. Leave this terminal open.", flush=True)
                prime(str(Path(qemu).absolute()), clone, folder, tools)
        print("Prepared an independent Windows app preview.", flush=True)
