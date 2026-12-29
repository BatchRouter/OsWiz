# VLC playback checks

Run a single synthetic H.264 file through actual VLC builds. The file lasts 30 seconds, with 1,800 frames at 1920 × 1080, 60 Hz and no audio. The bar at the top moves eight source pixels per frame and wraps every 228 frames. Reuse the same bytes across targets. Encoding again on another CPU can change the SHA-256.

## Hosted baselines

Use the manual media workflow with `playback` or `playback-software`. The latter asks for avcodec with hardware decoding disabled. Download the original `generated-pattern` artifact and record its SHA-256. Use that run ID and digest for `sample_run` and `sample_sha` with these profiles.

* `linux-player` tests the minimal Ubuntu VLC root on a private X display, then packages the application and clip together. Keep the emitted archive checksum.
* `mac-video` runs the signed arm64 VLC executable with its raw video output and a separate AppKit window. The Swift reader checks the [VLC stream header and FRAME records](https://github.com/videolan/vlc/blob/3.0.24/modules/video_output/yuv.c#L207-L245), checks the moving stripe, and counts distinct frames drawn. I420 uses Accelerate and assumes limited-range BT.709 for this fixture. Use `--chroma RV32` with the reader for the packed comparison. The normal Mac GUI path is tested separately by the baseline workflow.

Use disposable runners. The Lua probe is installed briefly in the VLC profile. The macOS setup runs only on a fresh runner and writes first-run preferences. Hosted results describe separate machines and display stacks. No hosted job boots a user-supplied OS.

## Linux playback on the OsWiz desktop

From the repository root, use a trusted standalone ShellWiz base, local KernelWiz handoff and wiz-ports builds, the pinned VGA set, and the archive from your own verified player build. Keep all media outside the checkout. Install pycdlib in the build environment.

```sh
python -B media/playback/author.py --base "$BASE" --base-sha256 "$BASE_SHA" \
  --kernelwiz "$KERNEL" --ports "$PORTS" --linux-display "$DISPLAY_FILES" \
  --player "$PLAYER" --player-sha256 "$PLAYER_SHA" --clip-sha256 "$CLIP_SHA" \
  --output "$NEW_ISO" --direct-video
python -B media/playback/preview.py "$NEW_ISO" "$OUTPUT_SHA"
```

The optional `--direct-video` stops xcompmgr just for this sample and restarts it afterward. The Windows preview requires WHPX and a trusted SDL build of QEMU. The Linux guest gets a single read-only CD. It verifies both digests before running VLC as UID 65534. The desktop remains available after playback. Press F in VLC to switch to fullscreen. No application is installed permanently.

## Separate Windows comparison

Use only a dedicated ready Tiny11 Audit Mode lab enrolled by SetupWiz, with a matching tools pin. The launcher holds its disk and firmware variables read-only, writes to temporary copies or overlays, attaches the private player CD on IDE slot 3, and keeps networking off. It does not forward these windows to ShellWiz. The guest signs in as a temporary administrator. Never run the CD script on the host.

```sh
python -B media/playback/windows_disc.py "$VLC_ZIP" "$CLIP" "$CLIP_SHA" "$NEW_CD" --fullscreen --gdi
python -B media/playback/tiny.py --temporary-audit-preview --library "$LIBRARY" \
  --kit "$KIT" --build "$ENROLLED" --disc "$NEW_CD" --sha256 "$CD_SHA"
```

Use the official VLC 3.0.24 Windows x64 ZIP pinned by the workflow. Set `QEMU` and `OSWIZ_TOOLS_SHA256` from the trusted local kit. Use a short private temp path with space for the overlay. Inside the Windows guest press Win+R and run `E:\run.cmd` once. The console reports the VLC counters and requests guest shutdown after the run. Closing the window early cancels verification. Omit `--gdi` to test the default output. For the optional display check compile `mode.c` with MinGW and `-luser32`, then pass the local build to `windows_disc.py --mode` with `--fullscreen`. The helper checks the two test CD labels and requests a session-only mode. Check actual framebuffer dimensions independently.

## Live Windows VLC in ShellWiz

This opt-in experiment uses two local WHPX guests. KernelWiz hands off to the slim Linux desktop. Once ShellWiz and its taskbar are mapped, the Linux viewer requests playback over a private VirtIO port. The host starts a separate hidden, offline Tiny11 guest from a disposable overlay. Its enrolled Audit Mode launcher starts a fixed sample from the second read-only CD. The guest runs Windows VLC full screen at 1920 × 1080 with software decoding and GDI. A regular Linux X11 window with the shared Wiz header shows a 960 × 540 sample. Neither guest gets a network adapter, host share or writable base disk.

Use only the dedicated ready Audit Mode lab. Its temporary guest account has administrator privileges. This test assumes the CD assignments from the matching preview kit. Do not mount the playback CDs in another installation. Keep your local discs, private hashes, disk copies, firmware, screenshots and logs out of Git.

### Build the viewer

Use the same Ubuntu ABI as the desktop and the same SetupWiz library build as the other shared headers. Build the new ports helper with the Linux musl target. Each output path below should be new.

```sh
cargo build --locked --lib --manifest-path media/setupwiz/Cargo.toml
HEADER=media/setupwiz/target/debug/libwiz_header.so
gcc -O2 -Wall -Wextra -Werror -std=c11 media/playback/surface.c \
  -L"$(dirname "$HEADER")" -lwiz_header -lX11 -o "$VIEWER"
rustc --edition 2024 --target x86_64-unknown-linux-musl -C opt-level=3 -C strip=symbols \
  media/desktop/ports.rs -o "$PORTS"
/usr/bin/python3 -B media/playback/test_surface.py "$HEADER"
python3 -B media/playback/link_disc.py --base "$BASE" --base-sha256 "$BASE_SHA" \
  --kernelwiz "$KERNELWIZ" --ports "$PORTS" --linux-display "$DISPLAY_SET" \
  --viewer "$VIEWER" --header "$HEADER" --output "$LINK_ISO"
```

### Prepare the isolated Windows side

The following example uses PowerShell, x64 MinGW and the Windows GNU Rust target. The build directory must be private. Use the same signed vioserial driver directory and firmware kit as the normal app preview. Keep the emitted hashes with the private launcher. Check tool exit codes before continuing.

```powershell
$src = 'media/playback'
$gcc = 'x86_64-w64-mingw32-gcc'
& $gcc -std=c11 -O2 -Wall -Wextra -Werror -s -static -mwindows '-Wl,--no-insert-timestamp' "$src/start.c" -o "$out/start.exe"
& $gcc -std=c11 -O2 -Wall -Wextra -Werror -c "$src/frames.c" -o "$out/frames.o"
rustc --edition 2024 --target x86_64-pc-windows-gnu -D warnings -O -C linker=$gcc -C "link-arg=$out/frames.o" -C link-arg=-ldwmapi -C link-arg=-lgdi32 -C link-arg=-luser32 "$src/video.rs" -o "$out/provider.exe"
python -B media/windows/app_tools.py --driver "$driver" --provider "$out/start.exe" --provider-sha256 (Get-FileHash "$out/start.exe").Hash.ToLowerInvariant() --output "$out/tools.iso"
$toolsSha = (Get-FileHash "$out/tools.iso").Hash.ToLowerInvariant()
python -B "$src/windows_disc.py" "$zip" "$clip" "$clipSha" "$out/video.iso" --provider "$out/provider.exe"
python -B "$src/prepare_link.py" --library "$library" --kit "$kit" --build "$enrolled" --video-tools "$out/tools.iso" --video-tools-sha256 "$toolsSha" --destination "$out/Prepared" --clone-ready-audit-lab
python -B "$src/link.py" --library "$library" --kit "$kit" --build "$enrolled" --video-tools "$out/tools.iso" --video-tools-sha256 "$toolsSha" --prepared "$out/Prepared" --iso "$linkIso" --iso-sha256 "$linkSha" --disc "$out/video.iso" --sha256 "$videoSha" --temporary-audit-preview
```

The first preparation makes an independent byte-checked sparse copy outside the VM library. Later runs reuse that copy read-only. Allow around two minutes for the cold starts. The host sends one Escape to the disposable Windows guest before launching VLC to dismiss the Audit Mode Start menu. This step is timed and can fail on a different build. The provider checks the child process, window bounds, overlap, client area and the synthetic pattern before sending a frame. These checks are specific to this isolated fixture. They do not establish safe capture of arbitrary applications or a personal session.

Use Space or click the video to toggle playback. Closing the video requests a stop. A completed sample closes the video automatically, shuts down Windows and leaves ShellWiz open. Wait for the shutdown receipt before closing the desktop. An early stop skips the end-of-file check. The guest telemetry times out after 90 seconds including pauses.

### Interpreting the live wire

The viewer requests `PLAY`. The bridge waits for `WVR1` from the provider, then forwards the request. Each little-endian header contains four bytes of magic, a 32-bit sequence starting at one and two 16-bit dimensions. `WZV1` carries a full raw BGRX picture. `WZVR` adds a 32-bit byte count followed by B, G, R, repeat-minus-one groups. Each group covers 1 to 256 pixels and can cross rows. Decoded length must equal 960 × 540 pixels. Only a complete image can replace the displayed one. A frame earns one reply, `NEXT`, `PAUS` or `STOP`. Normal completion uses `WZVE` with the next sequence and zero dimensions. The compact wire works especially well on the test chart's solid colors. Natural footage is a separate benchmark.

The hosted `mac-video` path uses the same packed wire. It runs VLC and AppKit on an Apple silicon runner and boots an x86 Linux kernel plus a minimal Xvfb initramfs with QEMU TCG on that runner. A one-frame mailbox drops stale samples. The Linux viewer reads back its own X11 window and checks the moving stripe. Matching counts and a clean poweroff are required. This automated path has no playback controls or full ShellWiz session. It tests a Mac application sending frames into Linux. Booting macOS from user media remains a separate experiment.

## Interpreting results

A valid run needs a positive display counter, near-end position, a clean stop, and the decoder and EOF evidence. VLC stats update periodically and may stop short of the last frame. Decoded counts may exceed the frame count. A submitted picture, an AppKit draw and a scanout are different measurements. Keep the raw counters. Do not convert them to a monitor refresh rate. Compare repeated runs with the same viewport, window path, hardware, software versions and guest settings. Keep the earlier failed runs as controls.
