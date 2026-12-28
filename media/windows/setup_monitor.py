"""Guest profile validation and private frame transport for the setup CD."""
import ctypes
import json
import struct

import setup_profile


def sparse_disk(path):
    """Exclusive creation, only inside this session's private temporary directory."""
    import msvcrt
    from ctypes import wintypes
    with path.open("xb") as drive:
        handle = wintypes.HANDLE(msvcrt.get_osfhandle(drive.fileno()))
        count = wintypes.DWORD()
        # FSCTL_SET_SPARSE. Never allocate a full 64 GiB fallback.
        if not ctypes.windll.kernel32.DeviceIoControl(handle, 0x900C4, None, 0, None, 0,
                                                       ctypes.byref(count), None):
            raise OSError("Temporary storage must support sparse files")
        # Windows CRT truncate may explicitly write tens of GiB of zeroes
        # even to a sparse file. Set the logical EOF directly instead.
        kernel = ctypes.windll.kernel32
        if not kernel.SetFilePointerEx(handle, ctypes.c_longlong(64 << 30), None, 0):
            raise ctypes.WinError()
        if not kernel.SetEndOfFile(handle) or path.stat().st_size != 64 << 30:
            raise OSError("Could not create the sparse test disk")


def read_profile(line):
    data = json.loads(line)
    if data == {"mode": "preview"}:
        return None
    if (not isinstance(data, dict) or set(data) != {"mode", "name", "locale", "keyboard", "timezone"}
            or data.pop("mode") != "disposable"):
        raise ValueError("Invalid request")
    setup_profile.validate_profile(**data, fresh_disposable=True, media_locale="en-US", tiny11=True)
    return data


class Monitor:
    def __init__(self, profile, stream):
        self.profile = profile
        self.stream = stream
        self.stage = "media"

    def send(self, kind, payload):
        if len(payload) > 8 << 20:
            raise ValueError("Frame too large")
        self.stream.sendall(struct.pack("<cI", kind, len(payload)) + payload)

    def report(self, step, message):
        self.stage = message
        self.send(b"S", json.dumps({"step": step, "message": message}).encode())

    def configure(self, command, folder, opts):
        if opts.get("profile") != "tiny11" or not self.profile:
            raise ValueError("Expected reviewed Tiny11 media")
        sparse_disk(folder / "test.raw")
        answer = setup_profile.profile_volume(**self.profile, fresh_disposable=True, tiny11=True,
                                              media_locale=opts["locale"], index=opts["index"],
                                              slim=opts["slim"])
        with (folder / "answer.img").open("xb") as f:
            f.write(answer)
        command.remove("-no-reboot")
        command[command.index("-boot") + 1] = "order=c,once=d"
        command.extend(["-drive", "if=none,id=test,file=test.raw,format=raw",
                        "-device", "ide-hd,bus=ide.0,drive=test",
                        "-device", "qemu-xhci",
                        "-drive", "if=none,id=profile,file=answer.img,format=raw",
                        "-device", "usb-storage,drive=profile,removable=on"])
        self.report(2, "Attached temporary settings USB and blank virtual disk")
