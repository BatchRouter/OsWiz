# WZM1 windows in the diskless ShellWiz guest

This opt-in Linux runner reads one binary stream from standard input. It
starts a read-only KernelWiz CD with a private Mac VirtIO console in PCI
slot 11. The guest opens [mac-viewer](README.md) on `/run/wiz/macos.sock`
after ShellWiz has mapped its desktop and taskbar. Each selected window
gets a separate X11 window. The default is read-only. There is no
clipboard, host share, writable VM disk or network adapter.

## Button return pipe

The Windows media builder can connect the same viewer through the
[one-use button offer](../../macos/transport/BUTTONS.md). The following
manual pipe setup is for a Linux host.

Use the fresh CD build below with an explicitly authorized
[Mac button provider](../../macos/windows/README.md#try-a-button-in-an-individual-window).
The bridge requires live WZM1 input on a pipe and a separate write-only
pipe on descriptor 3. Supply private FIFOs through a trusted transport.
Do not use regular files, an untrusted sender or a pipe from an earlier
session. Open the transport ends before launching. The bridge prints
its ready message when the guest viewer connects.

```sh
python3 -B media/integration/macwindows/bridge.py "$iso" --iso-sha256 "$expected" \
  --buttons < "$FRAME_PIPE" 3> "$BUTTON_PIPE"
```

The bridge replaces the first WZM1 magic with `WZB1` on the guest socket
only. This opts in the X11 viewer, whose title then says **Buttons enabled**.
Each left press returns 20 bytes in little-endian `<4sIIIHH` order, with
magic `WZB1`, source PID, window ID, last displayed sequence **for that
window**, then unsigned local x and y. The bridge checks current dimensions
and revision before forwarding. Stale input and input for a full pipe can
be dropped. A blocked or failed return path never retries a press.
The Mac rechecks the target and limits each displayed revision to one
activation attempt. No keyboard events cross the bridge. Synthetic
`--check` mode and ordinary WZM1 replay leave the return path disabled.

## Build a dedicated CD

Use the [staged Ubuntu desktop inputs](../../desktop/README.md), Python
3.11+, QEMU x86-64, a trusted Linux bzImage in `KERNEL` and the Swift
compiler for the synthetic provider test. From the repository root run

```sh
set -eu
umask 077
export OUT=$(mktemp -d /var/tmp/oswiz-mac.XXXXXXXX)
unset OSWIZ_VIEWER_ROOT OSWIZ_REMOTEAPP_OVERLAY OSWIZ_SURFACES
export OSWIZ_DISPLAY_OVERLAY="$OUT/link"
bash media/build-kernel.sh
OSWIZ_MAC_WINDOWS=1 bash media/display/build.sh "$OSWIZ_DISPLAY_OVERLAY"
bash media/desktop/build.sh "$OUT/guest.cpio.gz"
iso="$OUT/MacWindows.iso"
python3 -B media/make.py --kernelwiz "$OUT/media/kernelwiz.bin" \
  --linux "$KERNEL" --initrd "$OUT/guest.cpio.gz" --output "$iso"
expected=$(sha256sum "$iso" | cut -d' ' -f1)
```

Keep the build digest separately when moving the CD. Use only a trusted
WZM1 CD with this runner. The Mac port is reserved for WZM1 for this boot.
Never use `--macos-ssh`, a VNC viewer or a Windows surface stream on that
port. Build a fresh overlay without the flag to return to the ordinary
companion mode.

## Exercise two synthetic windows

```sh
python3 -B -m unittest discover -s media/integration/macwindows -v
bash media/macos/windows/test.sh --fixture "$OUT/windows.wzm"
python3 -B media/integration/macwindows/bridge.py "$iso" \
  --iso-sha256 "$expected" --check --evidence "$OUT/mac-proof" < "$OUT/windows.wzm"
```

The unit tests run without a VM. The second command creates the [Swift
provider fixture](../../macos/windows/README.md). The last command requires
that exact fixture, starts headless QEMU, verifies boot order and checks
the guest viewer acknowledgement for each of the seven records. It waits
for visible color changes in QEMU frames after opening, patching, resizing
and closing the two windows. Movement is checked through the viewer's
reported geometry. The optional new evidence directory receives five
synthetic guest PNGs. The check allows 30 seconds for fixture input and up
to 30 minutes for the diskless run, including TCG boot. It quits its own
QEMU process on completion or failure.

The first successful guest run used the Swift fixture and the real Linux
ShellWiz desktop. The viewer acknowledged all seven messages. The resize
frame caught the color change while the window manager was still resizing.
The next frame showed the full 300 × 180 purple area with the first window
closed. The final frame showed neither test window. These checks cover
display and window lifetime only. They provide no evidence of macOS boot,
live screen capture, input forwarding or application compatibility.

## View a trusted provider stream

Omit both check options to open a local QEMU window. Pipe only the
provider's raw WZM1 stdout, keeping diagnostics on stderr. For example,
with a private stream delivered to a local pipe by your own transport

```sh
python3 -B media/integration/macwindows/bridge.py "$iso" \
  --iso-sha256 "$expected" < "$private_pipe"
```

The runner starts reading after the guest is ready, so the producer must
tolerate pipe backpressure during boot. It checks each record, waits for
the guest viewer to apply it and exits on stream EOF. Use Control-C to
stop early. The session has a 30-minute upper bound. An instant fixture
replay can close both windows before the compositor paints them. Use
`--check` for fixture replay. The runner does not launch a Mac process,
grant capture permissions or connect to a remote system. The live Mac
capture and transport require a separately configured, trusted source.
