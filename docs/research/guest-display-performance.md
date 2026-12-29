# A faster 1080p OsWiz desktop

Start with the real KernelWiz boot and local VGA. Compare the private viewer on
the same image before changing graphics devices. Both paths already support
1920 × 1080. The isolated file reader can be tested independently below.
End-to-end frame rate and input latency still need measurement.

## Measuring the frame reader

The [paired preview reader](../../media/guestwiz/src/capture.rs) keeps
one frame and up to 128 KiB of scratch space per VM. After a difference
it copies the first changed chunk and reads the remainder directly into
the cached image. An incomplete read or changed length during a read
invalidates the image. An unchanged frame skips delivery. No sampling
interval, input command, frame acknowledgement or QMP format changes.

Run this Linux benchmark in a private local checkout with at least
16 MiB free in `/dev/shm`. The two files hold synthetic P6 images.
They are opened exclusively and unlinked before any bytes are written.

```sh
cd media/guestwiz
lab=$(mktemp -d)
rustc --edition 2024 -O bench_capture.rs -o "$lab/bench"
"$lab/bench"
```

The [harness](../../media/guestwiz/bench_capture.rs) compares the former
whole-file allocation and equality check with the current reader. Each
pair uses the same rewound file. Order reverses every two pairs. Each
scenario uses 12 warm-up pairs and 100 measured pairs. Median and 95th
percentile times are in microseconds. The test checks the entire emitted
image and suppression decision outside the timed section. It exercises
static screens and changes at the first and last pixel. It excludes QEMU
capture, metadata, opening and removing the dump, encoding, transport,
rendering and input. Compare both methods on the same host under similar
load. An improvement here cannot establish the desktop frame rate.

## What moves the pixels

The [Windows launcher](../../media/windows/direct_desktop.py) uses
[WHPX](https://www.qemu.org/docs/master/system/whpx.html) for the outer VM.
For the Linux-managed app test it selects six virtual CPUs, 7680 MiB and no
NIC. Keep those settings fixed. The [desktop session](../../media/desktop/session)
forces [Mesa llvmpipe](https://docs.mesa3d.org/drivers/llvmpipe.html) with one
render worker. The separate fast preview skips KernelWiz and cannot establish
booted OsWiz performance.

| Route | Work to measure |
| --- | --- |
| Local display | [Xorg modesetting](../../media/desktop/wiz-vga) has acceleration disabled and draws a software cursor. Standard VGA feeds QEMU's SDL window. Check pointer movement separately from window movement. |
| Private display | Xtigervnc sends updates through a private Unix socket and virtio serial. [VMWiz](../../native/vmwiz/src/rfb.rs) applies raw rectangles and CopyRect. Its [paint handler](../../native/vmwiz/src/main.rs) invalidates damage but holds the pixel lock across a whole-image StretchDIBits call. Windows can clip the draw. Measure lock wait before assuming a full copy. |
| Windows app inside Linux | The [provider](../../media/windows/surfaces/apps.rs) scans the captured client and sends one bounding rectangle per update. The [Linux receiver](../../media/integration/surfaces.c) applies patches and coalesces resizes. Initial clients are bounded at 960 × 640 and editor resizes at 1152 × 640. Desktop resolution is independent of those limits. |

At four bytes per pixel a 1920 × 1080 frame is 8,294,400 bytes. Multiply by
updates per second and divide by 1,048,576 for MiB/s on **one uncompressed
leg**. Full updates cost 237.3 MiB/s at 30 Hz or 474.6 at 60 Hz. At 30 Hz
with rectangles covering 5% of the desktop the payload falls to 11.9 MiB/s.
Two distant changes can still produce a nearly full bounding box. These
figures exclude headers, compression, stride padding and additional copies.
Reading and writing one full buffer at 30 Hz alone accounts for 474.6 MiB/s
of logical memory traffic.

## Experiments in order

1. Compare both routes at 1∶1, then repeat with the viewer scaled down.
   Try one and two llvmpipe workers on each route. Confirm the renderer and
   worker count in the running process. Keep the extra worker only if it
   improves response under nested load without slowing guest progress.
2. Time capture, pixel comparison, transfer and paint separately. For typing,
   try skipping byte-identical rows before the existing RGB comparison.
   Preserve the ignored fourth byte, empty updates and exact patch bounds.
   Compare unchanged, caret, distant-corner and full-scroll cases. A second
   scan can lose on scrolling. Test against the current decoder byte for byte.
3. If viewer lock waits dominate, test a reusable dirty-region staging buffer
   for unscaled paints and release the lock before drawing. Keep the scaled
   path as a control. Apply every dependent update in order. Coalesce only
   pending paints, keep input responsive and avoid periodic redraws at idle.
   For sustained motion compare immediate paints with a 16.7 ms deadline
   advanced on a monotonic clock. Skip expired deadlines after a slow paint.
4. Keep [QMP screendump](https://www.qemu.org/docs/master/interop/qemu-qmp-ref.html)
   for diagnostics. [GuestWiz](../../media/guestwiz/src/machine.rs) writes and
   rereads a full PPM before detecting duplicates. At 1080p RGB that is
   5.93 MiB each way per sample, even for an unchanged screen. The
   [app startup preview](../../media/guestwiz/src/apps.rs) already gates
   captures on visibility and stops them when linked. Compare watch off and
   on during boot separately from interactive app tests.

## Isolation and acceleration

GuestWiz runs inner QEMU headless. Record verified KVM or multithreaded TCG
for each guest separately. Outer WHPX alone proves neither nested KVM nor
GPU rendering. Keep TCG results separate and compare one versus two inner
vCPUs only on guests that can boot with either. [QEMU's threading and display
options](https://www.qemu.org/docs/master/system/invocation.html) describe
one execution thread per vCPU under multithreaded TCG.

For a future interactive whole-guest console, first check VNC support in the
[staged QEMU 8.2.2 runtime](../../media/guestwiz/stage.sh). Test one Unix
socket per guest in a restricted directory, with a dedicated Linux viewer
identity and explicit per-guest access. Keep the NIC disabled, forbid TCP,
clipboard and file exchange, and keep QMP private. Use a disposable test to
verify that another guest cannot open the socket and that closing one viewer
leaves the other responsive. A full desktop exposes more content than the
selected app protocol. Keep it a separate opt-in mode.

[QEMU virtio-gpu](https://www.qemu.org/docs/master/system/devices/virtio-gpu.html)
defaults to 2D. Before a 3D trial, verify the Windows QEMU build has a working
accelerated backend and compatible host graphics context. Linux needs the
matching kernel driver, Mesa guest driver and a session free of software
overrides. Confirm hardware rendering with renderer identity and correlated
GPU activity under load. Inner guests need their own supported virtual GPU,
drivers and an accelerated backend inside Linux. Preserve the VGA boot path
until firmware, handoff, input and recovery pass. A host GPU drawing the
viewer window establishes only host presentation.

## Decision test

Run three alternating trials per configuration with synthetic content.
Check the actual root dimensions, then sample 30 seconds each of idle,
typing, dragging and scrolling, first alone and then with a nested guest
busy. Record host CPU time, Linux process CPU time, bytes, painted updates,
95th percentile frame interval during motion and input-to-visible delay.
Do not add nested CPU times to outer totals. Use a single host clock for
input and visible response. Suggest a first target of 33.3 ms between motion
frames at the 95th percentile and under 100 ms for typing at that percentile.
Reject runs with lost input, stale pixels, cross-guest output or stalled boot.

## Small GuestWiz change for idle consoles

The [session selector](../../media/desktop/session) gives the Mac viewer
either a local read-only EFI console or an external app feed. They are
mutually exclusive. Only the first uses GuestWiz for capture.

* **Local EFI.** [recovery_console](../../media/guestwiz/src/main.rs)
  sleeps 750 ms after each capture. Duplicate suppression happens after
  the QMP file round trip. On changes, [Console](../../media/guestwiz/src/frame.rs)
  sends the entire scaled image even for a patch. A 1920 × 1080 source
  yields a 640 × 360 view and 921,600 pixel bytes per changed record.
  The [viewer](../../media/integration/macwindows/viewer.c) waits for
  events indefinitely. Hiding its window does not stop capture.
* **External Mac apps.** The [Swift sender](../../media/macos/windows/Capture.swift)
  waits 200 ms between rounds, then takes selected-window snapshots serially
  and rechecks ownership. Five rounds per second is an upper bound before
  work and backpressure. Changing GuestWiz cannot improve that cadence.
* **Windows apps.** [exchange](../../media/guestwiz/src/apps.rs) blocks on
  input in its own thread. The supervisor's 150 ms panel timeout does not
  delay every keystroke. A burst can still fill the 256-entry diagnostic
  queue. Seven notices per normal input reply allow 36 complete cycles
  without a drain. Test 64 synthetic empty replies with a delayed supervisor
  before changing this. If blocked sends matter, keep the current phase in
  a shared snapshot and preserve reliable launch, failure and shutdown
  notices. Do not shorten the idle timeout to mask backpressure.

**First patch to test.** Change only the local EFI capture schedule.
Capture immediately, then wait one 750 ms tick normally, two ticks after
four consecutive duplicates and four ticks after eight. Check child exit
each tick. Reset on any change and propagate errors immediately. Keep fixed
sampling for boot diagnostics where brief output matters. Longer intervals
can miss short transitions and add up to 2.25 seconds of sampling delay.

**Acceptance.** Use a fake clock and synthetic P6 frames to check the first
record, duplicate thresholds, a changed pixel, a size change and child exit.
On the same six-vCPU Linux-managed profile compare two 60-second stationary
periods after warm-up, one per policy. Count captures, PPM bytes and process
CPU seconds for GuestWiz and inner QEMU separately. Expect about 80 versus
20 samples if capture time is negligible. Require at least 60% fewer capture
bytes at the same source size, no duplicate viewer records and a drop in
combined CPU time across repeated runs. A persistent change must appear
within three seconds plus measured capture and delivery time. Confirm the
next interval returns to 750 ms. Replay the same Windows typing burst
alongside both runs and compare 95th percentile response time. Keep only
aggregate timings and counters. This tests CPU and transport costs without
requiring or demonstrating GPU acceleration.
