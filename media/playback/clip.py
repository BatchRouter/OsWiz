"""Generate once, then use the same verified MP4 on every playback target."""
import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path


FPS = 60
SECONDS = 30
FFMPEG = ("ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n")


def encode(path):
    # Overlay counts frames from one. The white bar advances eight pixels/frame.
    graph = (
        f"testsrc2=size=1920x1080:rate={FPS},drawbox=w=iw:h=96:color=black:t=fill[bg];"
        f"color=white:size=96x64:rate={FPS}[bar];"
        "[bg][bar]overlay=x='mod((n-1)*8,1824)':y=16"
    )
    subprocess.run([
        *FFMPEG, "-f", "lavfi", "-i", graph, "-frames:v", str(FPS * SECONDS),
        "-an", "-c:v", "libx264", "-threads", "1", "-preset", "veryfast",
        "-pix_fmt", "yuv420p", "-b:v", "8M", "-maxrate", "10M", "-bufsize", "16M",
        "-g", "120", "-movflags", "+faststart", path,
    ], check=True)


def verify(path):
    probe = subprocess.check_output([
        "ffprobe", "-v", "error", "-count_frames", "-show_entries",
        "stream=codec_name,width,height,pix_fmt,avg_frame_rate,nb_read_frames,duration",
        "-of", "json", path,
    ])
    expected = dict(codec_name="h264", width=1920, height=1080, pix_fmt="yuv420p",
                    avg_frame_rate=f"{FPS}/1", nb_read_frames=str(FPS * SECONDS),
                    duration=f"{SECONDS:.6f}")
    streams = json.loads(probe)["streams"]
    if len(streams) != 1 or not expected.items() <= streams[0].items():
        raise ValueError(f"Unexpected playback streams: {streams}")

    for frame in (0, FPS * SECONDS - 1):
        # Seek between frame timestamps so rounding cannot skip the last frame.
        row = subprocess.check_output([
            *FFMPEG, "-ss", f"{max(0, frame - 0.5) / FPS:.6f}", "-i", path,
            "-frames:v", "1", "-vf", "format=gray,crop=1920:1:0:48",
            "-f", "rawvideo", "pipe:1",
        ])
        x = frame * 8 % 1824
        if len(row) != 1920 or min(row[x+8:x+88]) < 200 or max(row[:x] + row[x+96:]) > 60:
            raise ValueError(f"Missing or misplaced marker at frame {frame}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    dest = parser.parse_args().output.absolute()
    if dest.suffix.lower() != ".mp4" or dest.exists() or dest.is_symlink():
        parser.error("Choose a new .mp4 path")
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        clip = Path(temp) / "clip.mp4"
        encode(clip)
        verify(clip)
        with clip.open("rb") as source, dest.open("xb") as target:
            shutil.copyfileobj(source, target)
    digest = hashlib.sha256()
    with dest.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    print(f"H.264 1920x1080 yuv420p {FPS} fps {SECONDS:.1f}s {FPS * SECONDS} frames silent")
    print(f"SHA256 {digest.hexdigest()}  {dest.name}")


if __name__ == "__main__":
    main()
