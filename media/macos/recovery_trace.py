"""Recognize Sierra serial markers without printing guest content."""
import json
import sys
from pathlib import Path


LIMIT = 16 << 20
MARKERS = {
    "efi_exit_event": b"OSWIZ_EFI EXIT_BOOT_SERVICES",
    "loader_cache_error": b"Error loading kernel cache",
    "darwin_16": b"Darwin Kernel Version 16.",
    "base_system_mount": b"mounted OS X Base System",
    "launchd": b"com.apple.xpc.launchd",
    "uhci": b"UHCIPCI::attach",
    "hid": b"IOHIDEventDriver::attach",
    "display_client": b"IOFramebufferUserClient::attach",
    "dsmos_wait": b"Waiting for DSMOS...",
    "dsmos_arrival": b"DSMOS has arrived",
}


class MarkerStream:
    """Keep only the overlap needed for split markers and a fixed set of labels."""
    overlap = max(map(len, MARKERS.values())) - 1

    def __init__(self):
        self.tail = b""
        self.seen = set()

    def feed(self, chunk):
        data = self.tail + chunk
        self.tail = data[-self.overlap:]
        hits = sorted((data.find(marker), name) for name, marker in MARKERS.items()
                      if name not in self.seen)
        new = [name for pos, name in hits if pos >= 0]
        self.seen.update(new)
        return new


def summarize(stream):
    """Report observed strings only. Absence, especially at EOF, is inconclusive."""
    data = stream.read(LIMIT + 1)
    if not data or len(data) > LIMIT:
        raise ValueError("Expected a nonempty capture up to 16 MiB")
    offsets = sorted((data.find(marker), name) for name, marker in MARKERS.items())
    return {
        "first_seen_in_order": [name for pos, name in offsets if pos >= 0],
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
