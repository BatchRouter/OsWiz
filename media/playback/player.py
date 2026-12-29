"""Run the VLC desktop application with the same verified silent H.264 sample."""
import argparse
from concurrent.futures import Future
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import threading
import time


def fingerprint(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


@contextmanager
def install_probe():
    # The interface lives in the user's data directory. Refuse collisions
    # and remove only the identical test file created by this invocation.
    if sys.platform == "win32":
        home = Path(os.environ["APPDATA"]) / "vlc"
    elif sys.platform == "darwin":
        home = Path.home() / "Library/Application Support/org.videolan.vlc"
    else:
        home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "vlc"
    path = home / "lua/intf/owprobe.lua"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = Path(__file__).with_name("owprobe.lua").read_bytes()
    with path.open("xb") as f:
        f.write(data)
    try:
        yield
    finally:
        if path.is_file() and not path.is_symlink() and path.read_bytes() == data:
            path.unlink()


def extract(log):
    # Report module names, never paths, host identifiers or raw VLC logs.
    modules = {}
    for kind in ("video decoder", "vout display", "hw decoder"):
        names = re.findall(r'using ' + kind + r' module "([a-zA-Z0-9_+-]{1,48})"', log)
        modules[kind.replace(" ", "_")] = list(dict.fromkeys(names))
    modules["hardware_messages"] = sorted(set(re.findall(
        r"Using (D3D11VA|DXVA2|VA-API|VDPAU|VideoToolbox|NVDEC)\b", log, re.I)))
    modules["eof"] = "EOF reached" in log
    modules["signals"] = [s for s in ("Received first picture", "video output creation failed",
                           "failed to create video output", "failed to open decoder",
                           "picture is too late", "buffer deadlock prevented",
                           "decoder is leaking pictures", "cannot start codec") if s in log]
    return modules


def check_display(data):
    if not data.startswith("OSWIZ_APPKIT_VIDEO "):
        raise RuntimeError("The AppKit process did not confirm any video")
    counters = json.loads(data.split(" ", 1)[1])
    if not isinstance(counters, dict) or not all(type(v) is int and v >= 0 for v in counters.values()):
        raise ValueError("Invalid AppKit result")
    print("OSWIZ_APPKIT_VIDEO", json.dumps(counters, sort_keys=True), flush=True)
    if not (0 < counters["drawn"] <= counters["received"] == counters["valid_markers"]
            and counters["drawn_positions"] > 1):
        raise RuntimeError("Unverified or stationary video frames")
    return counters


@contextmanager
def stream_display(command, root, bundle):
    from video_vm import forward

    # Only the receiver worker reads the binary stream. Keep diagnostics off
    # that pipe, including during boot when the main thread waits for PLAY.
    ready, result = threading.Event(), Future()
    with tempfile.TemporaryFile(dir=root) as diagnostics, subprocess.Popen(
            [*command, "--stream-stdio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=diagnostics, bufsize=0) as proc:
        def relay():
            try:
                result.set_result(forward(bundle, proc, ready))
            except BaseException as exc:
                result.set_exception(exc)

        boot = time.monotonic()
        worker = threading.Thread(target=relay, name="video-vm", daemon=True)
        worker.start()
        try:
            deadline = boot + 110
            while not ready.wait(.1):
                if result.done():
                    result.result()
                    raise RuntimeError("Receiver ended before PLAY")
                if proc.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("AppKit or VM failed to reach PLAY")
            # AppKit's own startup clock includes this wait. VLC's clock
            # starts later, after the remote viewer has requested playback.
            ready_ms = round((time.monotonic() - boot) * 1000)
            yield result
            # VLC has exited. Allow the last NEXT, WZVE and receiver teardown.
            stats = result.result(timeout=30)
            if proc.wait(timeout=5):
                raise RuntimeError("AppKit stream reader failed")
            diagnostics.seek(0)
            reports = [line for line in diagnostics if line.startswith(b"OSWIZ_APPKIT_VIDEO ")]
            if len(reports) != 1:
                raise RuntimeError("Expected one AppKit stream receipt")
            counters = check_display(reports[0].decode("ascii"))
            if not (isinstance(stats, dict) and set(stats) == {"frames", "positions"}
                    and all(type(value) is int for value in stats.values())
                    and 1 < stats["positions"] <= stats["frames"] == counters.get("transmitted")
                    and stats["frames"] <= counters["received"]):
                raise RuntimeError("Missing VM movement or mismatched frame counts")
            print("OSWIZ_VIDEO_VM", json.dumps(dict(stats, ready_ms=ready_ms), sort_keys=True), flush=True)
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)
            worker.join(timeout=20)
            if worker.is_alive():
                raise RuntimeError("VM receiver did not stop in time")


@contextmanager
def display(reader, root, chroma, stream_vm=None):
    if reader is None:
        yield [], None
        return
    if sys.platform != "darwin":
        raise ValueError("The AppKit output needs macOS")
    fifo = root / "frames"
    os.mkfifo(fifo, 0o600)
    command = [str(reader), "--sample", str(fifo)]
    flags = ["--intf=dummy", "--vout=yuv", "--yuv-chroma=" + chroma, "--yuv-file=" + str(fifo)]
    if stream_vm is not None:
        with stream_display(command, root, stream_vm) as worker:
            yield flags, worker
        return
    with subprocess.Popen(command, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, text=True) as proc:
        try:
            yield flags, None
            data, _ = proc.communicate(timeout=10)
            if proc.returncode:
                raise RuntimeError("The AppKit process did not confirm any video")
            check_display(data)
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()


def run(binary, clip, sha, mode, root, extra=(), worker=None):
    if not re.fullmatch("[a-f0-9]{64}", sha) or fingerprint(clip) != sha:
        raise ValueError("Wrong video digest")
    result, log, console = (root / f for f in ("stats", "player.log", "console.log"))
    env = dict(os.environ, OSWIZ_VLC_RESULT=str(result), LC_ALL="C")
    flags = ["--ignore-config", "--stats", "--extraintf=luaintf", "--lua-intf=owprobe",
             "--no-play-and-exit", "--no-play-and-pause", "--no-repeat", "--no-loop",
             "--no-video-title-show", "--no-audio", "--no-metadata-network-access",
             "--avcodec-hw=" + mode, "--file-logging", "--logfile=" + str(log), "-vvv"]
    if mode == "none":
        # macOS also has an independent VideoToolbox decoder outside
        # libavcodec. Ask for the same software path on all platforms.
        flags.append("--codec=avcodec")
    if sys.platform != "darwin":
        flags.append("--no-qt-privacy-ask")
    if os.name == "nt":
        flags.append("--no-one-instance")
    first = None
    with console.open("xb") as sink:
        start = time.monotonic()
        with subprocess.Popen([str(binary), *flags, *extra, str(clip)], stdin=subprocess.DEVNULL,
                              stdout=sink, stderr=sink, env=env) as vlc:
            try:
                while vlc.poll() is None:
                    if worker is not None and worker.done():
                        worker.result()  # Propagate receiver failures immediately.
                    elapsed = time.monotonic() - start
                    if elapsed >= 110:
                        print("VLC_TIMEOUT", flush=True)
                        break
                    if first is None and result.exists() and b"FIRST " in result.read_bytes():
                        first = round(elapsed * 1000)
                    time.sleep(.025)
            finally:
                if vlc.poll() is None:
                    vlc.kill()
                code = vlc.wait()
    raw = result.read_text("ascii") if result.exists() else ""
    logs = "\n".join(p.read_text("utf-8", errors="replace") for p in (log, console) if p.is_file())
    details = extract(logs)
    match = re.fullmatch(r"READY\nFIRST decoded=\d+ displayed=\d+ lost=\d+\n"
                         r"DONE decoded=(\d+) displayed=(\d+) lost=(\d+) elapsed_ms=(\d+)\n", raw)
    if code or first is None or not match:
        reasons = re.findall(r"^FAIL reason=([a-z_]+)", raw, re.M)
        print("VLC_DIAGNOSTIC", json.dumps(dict(code=code, ready="READY" in raw, first=first,
              reasons=reasons, log_bytes=len(logs), lua_error="Error loading script" in logs,
              bad_option="unknown option" in logs.lower(), **details)))
        raise RuntimeError("Playback did not return a complete record")
    decoded, displayed, lost, elapsed = map(int, match.groups())
    if mode == "none" and (details["video_decoder"] != ["avcodec"] or
                           details["hw_decoder"] or details["hardware_messages"]):
        raise RuntimeError("The requested software path was not confirmed")
    if not (decoded and displayed and details["eof"] and 28_000 <= elapsed <= 90_000):
        raise RuntimeError("Unexpected frame counts or playback duration")
    return dict(os=platform.system(), arch=platform.machine(), requested=mode, sha256=sha,
                frames=1800, first_counter_ms=first, elapsed_ms=elapsed,
                decoded=decoded, displayed=displayed, lost=lost, **details)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vlc", type=Path, required=True)
    parser.add_argument("--video", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--mode", choices=["any", "none"], default="any")
    parser.add_argument("--appkit", type=Path)
    parser.add_argument("--chroma", choices=["I420", "RV32"], default="RV32")
    parser.add_argument("--stream-vm", type=Path, metavar="DIR",
                        help="Also stream AppKit frames to a Linux VM using DIR/vmlinuz and DIR/initrd.gz")
    args = parser.parse_args()
    if args.stream_vm is not None:
        if sys.platform != "darwin" or not args.appkit:
            parser.error("--stream-vm requires macOS and --appkit")
        if not all((args.stream_vm / f).is_file() for f in ("vmlinuz", "initrd.gz")):
            parser.error("--stream-vm requires a directory containing vmlinuz and initrd.gz")
        args.stream_vm = args.stream_vm.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="owvlc-") as tmp, install_probe():
        with display(args.appkit, Path(tmp).resolve(), args.chroma, args.stream_vm) as (extra, worker):
            report = run(args.vlc.resolve(strict=True), args.video.resolve(strict=True),
                         args.sha256, args.mode, Path(tmp), extra, worker)
        if args.appkit and (report["vout_display"] != ["yuv"] or not report["eof"]):
            raise RuntimeError("Missing complete playback through the raw output")
        print("OSWIZ_VLC", json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
