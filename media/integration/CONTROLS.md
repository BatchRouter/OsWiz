# Separate Windows controls on the KernelWiz desktop

This opt-in experiment gives two **native Win32 controls** their own X11
windows inside ShellWiz. A single QEMU process boots KernelWiz and its
Linux desktop. The Windows computer running the test supplies two hidden
controls through [a Rust helper](../windows/surfaces/host.rs). There is no
second VM, full Windows framebuffer, screenshot of the host desktop, or
Windows Setup session on this path. This is a transport experiment. It
cannot launch arbitrary Windows applications or run on a laptop without
a Windows process supplying the controls.

## Build the guest

Use the [desktop prerequisites](../desktop/README.md) with the pinned
ShellWiz and FileWiz inputs. Omit the viewer and RemoteApp overlays for
this experiment. Use a fresh private build directory and a trusted Linux
bzImage in `KERNEL`.

```sh
umask 077
export OUT=$(mktemp -d /var/tmp/oswiz-controls.XXXXXXXX)
unset OSWIZ_VIEWER_ROOT OSWIZ_REMOTEAPP_OVERLAY
export OSWIZ_DISPLAY_OVERLAY="$OUT/link"
bash media/build-kernel.sh
OSWIZ_SURFACES=1 bash media/display/build.sh "$OSWIZ_DISPLAY_OVERLAY"
bash media/desktop/build.sh "$OUT/guest.cpio.gz"
python3 -B media/make.py --kernelwiz "$OUT/media/kernelwiz.bin" \
  --linux "$KERNEL" --initrd "$OUT/guest.cpio.gz" --output "$OUT/Controls.iso"
sha256sum "$OUT/Controls.iso"
```

The surface client owns the Windows console port for this boot. Do not mix
the fixture with RFB or send it real credentials. The normal desktop build
keeps its existing companion behavior. Only use the matching lab CD.

## Run on a Windows PC

Use a private working directory and Python 3.11+, Rust and QEMU x86-64.
From the checkout on Windows, build the test controls and run the host
tests. Set `$iso` to your new CD and `$expected` to the SHA-256 printed
by the trusted build.

```powershell
rustc --edition 2021 -Dwarnings --test media/windows/surfaces/host.rs -o "$env:TEMP\oswiz-control-tests.exe"
& "$env:TEMP\oswiz-control-tests.exe"
rustc --edition 2021 -Dwarnings media/windows/surfaces/host.rs -o "$env:TEMP\oswiz-controls.exe"
$fixture = "$env:TEMP\oswiz-controls.exe"
python -B media/integration/native_windows.py $iso --iso-sha256 $expected `
  --host $fixture --host-sha256 (Get-FileHash -LiteralPath $fixture).Hash
```

Click the **Edit** window and type ASCII characters. Press Backspace or
Enter. Click a planet in **List**. Use the title bars to move or close
the windows independently. Input and window contents are temporary.
Close the QEMU window to finish. Append `--check` to test input, movement
and closure without opening a display. For three screenshots of the test
guest, append `--check --evidence FOLDER` with a new directory name.

## Data path

1. The runner checks the ISO and the helper. On Windows, the QEMU child
   connects to an exclusive loopback listener. The runner closes that
   listener after one connection and checks the peer's PID before starting
   the helper. Under WSL it uses a private Unix socket and Windows interop.
   The guest has no network adapter. This is a trusted local test.
2. KernelWiz supplies the virtio console queue used by the Linux
   [console relay](../display/console.c). The guest connects through
   `/run/wiz/windows.sock`. ShellWiz Desktop and Taskbar must already
   have mapped.
3. The helper creates an EDIT and a LISTBOX using Win32, renders their
   own client areas to top-down DIBs and responds to a small input set.
   It never enumerates other windows, reads a clipboard or injects global
   input. [The Xlib client](surfaces.c) assigns each surface its own
   window, class, backing buffer and close request.
4. The stream uses a little-endian 12-byte header with `WZF1`, ID 1 or 2,
   width, height and a zero reserved field. The latter four values are
   unsigned 16-bit integers. Frames contain 320 × 176 BGRX pixels.
   A zero size acknowledges close. Input uses four little-endian 16-bit
   integers for ID, operation, and two arguments. Operation 1 appends a
   character to Edit, 2 selects a client position in List, 3 closes one
   control. No filename or executable crosses this boundary.

This path still sends 225,280 pixel bytes per update. It needs changed
regions, backpressure, focus and window lifecycle handling, a user-approved
guest-side app publisher and a persistent guest transport before it can
replace the full-screen companion.
