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

## Interpreting results

A valid run needs a positive display counter, near-end position, a clean stop, and the decoder and EOF evidence. VLC stats update periodically and may stop short of the last frame. Decoded counts may exceed the frame count. A submitted picture, an AppKit draw and a scanout are different measurements. Keep the raw counters. Do not convert them to a monitor refresh rate. Compare repeated runs with the same viewport, window path, hardware, software versions and guest settings. Keep the earlier failed runs as controls.
