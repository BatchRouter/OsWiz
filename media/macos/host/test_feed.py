"""Verify the Swift feed on an anonymous pipe with a synthetic one-pixel image."""
import json
import os
import struct
import subprocess
import sys
import tempfile
import zlib


def fixture(enabled, output):
    env = dict(os.environ)
    env.pop("OSWIZ_MAC_FEED", None)
    if enabled:
        env["OSWIZ_MAC_FEED"] = "1"
    return subprocess.run(
        ["/bin/bash", "-c", 'exec "$1" --feed-fixture 3>&1', "fixture", sys.argv[1]],
        stdout=output, stderr=subprocess.PIPE, env=env, timeout=15, check=True,
    )


if __name__ == "__main__":
    assert not fixture(False, subprocess.PIPE).stdout
    with tempfile.TemporaryFile() as output:
        assert b"write-only pipe" in fixture(True, output).stderr
        assert output.tell() == 0

    wire = fixture(True, subprocess.PIPE).stdout
    assert 0 < len(wire) < 4096
    for stage in ("installing", "pixel", "installed", "setup", "running", "stopped", "failed"):
        kind, length = struct.unpack_from("<cI", wire)
        body, wire = wire[5:5 + length], wire[5 + length:]
        assert len(body) == length
        if stage == "pixel":
            assert kind == b"P" and body.startswith(b"\x89PNG\r\n\x1a\n")
            assert struct.unpack_from(">II", body, 16) == (1, 1)
            assert zlib.decompress(body[41:53]) == b"\0\x2b\x63\xa1"
        else:
            assert kind == b"M" and length <= 512 and body.endswith(b"\n")
            assert body.startswith(b"OSWIZ_MAC_EVENT ")
            event = json.loads(body.removeprefix(b"OSWIZ_MAC_EVENT "))
            assert event["stage"] == stage
            assert event["progress"] == (0.125 if stage in ("installing", "failed") else 1)
    assert not wire
    print("PASS opt-in Mac feed, regular-file refusal, packet boundaries, PNG and all stages")
