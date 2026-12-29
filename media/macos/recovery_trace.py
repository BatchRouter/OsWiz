"""Recognize Sierra serial markers without printing guest content."""
import json
import re
import sys
from pathlib import Path


LIMIT = 16 << 20
MARKERS = {
    "efi_exit_event": b"OSWIZ_EFI EXIT_BOOT_SERVICES",
    "loader_cache_error": b"Error loading kernel cache",
    "darwin_16": b"Darwin Kernel Version 16.",
    "root_wait": b"Still waiting for root device",
    "root_device_error": b"vfs_mountroot: can't setup bdevvp",
    "root_mount_error": b"cannot mount root, errno = ",
    "base_system_mount": b"mounted OS X Base System",
    "launchd": b"com.apple.xpc.launchd",
    "uhci": b"UHCIPCI::attach",
    "hid": b"IOHIDEventDriver::attach",
    "display_client": b"IOFramebufferUserClient::attach",
    "display_shared": b"IOFramebufferSharedUserClient::attach",
    "console_update": b"IOConsoleUsers: time(",
    "init_exit": b"pid 1 exited --",
    "busy_first": b"busy timeout[0], (240s)",
    "busy_extended_ok": b"busy extended ok[1], (240s,",
    "busy_second": b"busy timeout[1], (240s)",
    "dsmos_wait": b"Waiting for DSMOS...",
    "dsmos_arrival": b"DSMOS has arrived",
}

# Match the bounded fields in GuestWiz's milestones.rs. A warning shares
# the VM prefix, and a network fallback can also announce a BSD root.
STRUCTURED = {
    "vm_pages": re.compile(rb"vm_page_bootstrap: [0-9]{1,10} free pages and [0-9]{1,10} wired pages[\r\n]"),
    "disk_selected": re.compile(rb"BSD root: disk[0-9]{1,10}(?:s[0-9]{1,10}){0,2}, "
                                rb"major [0-9]{1,10}, minor [0-9]{1,10}[\r\n]"),
}


class MarkerStream:
    """Keep only the overlap needed for split markers and a fixed set of labels."""
    overlap = 128

    def __init__(self):
        self.tail = b""
        self.seen = set()

    def feed(self, chunk):
        data = self.tail + chunk
        self.tail = data[-self.overlap:]
        hits = [(data.find(marker), name) for name, marker in MARKERS.items() if name not in self.seen]
        for name, pattern in STRUCTURED.items():
            if name not in self.seen and (match := pattern.search(data)):
                hits.append((match.start(), name))
        new = [name for pos, name in sorted(hits) if pos >= 0]
        self.seen.update(new)
        return new


def summarize(stream):
    """Report observed strings only. Absence, especially at EOF, is inconclusive."""
    data = stream.read(LIMIT + 1)
    if not data or len(data) > LIMIT:
        raise ValueError("Expected a nonempty capture up to 16 MiB")
    return {
        "first_seen_in_order": MarkerStream().feed(data),
        "dsmos_wait_count": data.count(MARKERS["dsmos_wait"]),
        "dsmos_arrival_count": data.count(MARKERS["dsmos_arrival"]),
    }


def main(argv):
    if len(argv) != 1:
        print("Pass one private Sierra serial capture.", file=sys.stderr)
        return 2
    try:
        source = Path(argv[0])
        if source.is_symlink() or not source.is_file():
            raise ValueError()
        with source.open("rb") as stream:
            report = summarize(stream)
    except (OSError, ValueError):
        print("Use a readable, nonempty regular file up to 16 MiB.", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
