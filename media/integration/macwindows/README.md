# Mac application windows on X11

`viewer.c` displays the WZM1 output of the
[Swift provider](../../macos/windows/Windows.swift). Each selected window gets
its own X11 top-level window, titled with its source PID and CGWindowID. The
WM_CLASS instance is `oswiz-mac-ID` and the class is `OsWizMacWindow`.
Source pixels, position, size and lifetime update independently. Closing an X11
window hides its local view until the stream ends. The default is read-only.
The [optional button return pipe](BRIDGE.md#button-return-pipe) requires a
fresh viewer build and explicit enablement at both ends.

The [local EFI console](../../macos/INTEL.md) also uses this renderer.
It sends `WZE1` on the first frame over a local socket. This mode has
one read-only window in class `OsWizEfiWindow` and only accepts a keyframe
or a pixel patch for ID 1. It cannot negotiate button access.

## Build and test

From the repository root on Linux, use a C11 compiler with Xlib headers and
libX11. The tests need Xvfb, xvfb-run, xauth, Python 3 and libXtst.so.6.
Alternatively pass a private Xtigervnc executable with `--server` to check.py.
Pass `--wiz-header` when using a viewer built with the DesignWiz library.
They launch their own display and use synthetic data.

Keep [renderer.h](renderer.h) beside `viewer.c` when staging source.
The [offscreen Mac test](../../macos/windows/README.md#test-native-appkit-drawing-and-the-window-connection)
uses the same decoder, keyframe and patch drawing, receipt formatting and
button encoder with AppKit views. The Mac test substitutes memory buffers
for X11 images and requires no VM.

```sh
umask 077
lab=$(mktemp -d)
src=media/integration/macwindows
cc -std=c11 -O2 -Wall -Wextra -Werror "$src/viewer.c" -lX11 -o "$lab/mac-viewer"
sh "$src/test.sh" "$lab/mac-viewer"
```

With Swift available, also check the provider's actual serialization.

```sh
bash media/macos/windows/test.sh --fixture "$lab/windows.wzm"
sh "$src/test.sh" "$lab/mac-viewer" "$lab/windows.wzm"
```

### Compare the two test panels on Linux and macOS

The [live Mac check](../../macos/windows/README.md#opt-in-to-live-capture-of-two-test-panels)
captures two panels owned by the test. The Linux runner independently
generates the same color changes and closes with the Swift publisher.
No captured content moves between hosts. With Swift and Xvfb installed,
run the following after building the viewer above.

```sh
provider=media/macos/windows
swiftc -swift-version 5 -parse-as-library -O "$provider/WindowLink.swift" \
  "$provider/Windows.swift" "$provider/PanelSequence.swift" -o "$lab/synthetic-panels"
python3 -B "$src/check_panels.py" "$lab/mac-viewer" "$lab/synthetic-panels" "$(command -v Xvfb)"
```

The production app relay sends fragmented records to a local C viewer.
An independent X client checks geometry, class, window identity, map state,
interior and border pixels before acknowledging each event. Closing one
panel must preserve the other. The last close must leave the display empty
while the socket remains open. Look for both `OSWIZ_X11_PANELS=verified`
and `OSWIZ_LIVE_CAPTURE=verified` in the same run. These checks cover
the two ends separately. A live connection to ShellWiz still needs testing.

### Other socket and input checks

The socket test reads back X11 pixels and geometry across creation, a partial
patch with a simultaneous move, an independent move and resize, exposure,
local hide and remote close. A second private Xvfb run uses XTEST to check
per-window left-button coordinates and revision numbers after a partial
patch and resize. Right clicks are ignored. The optional file replay checks decoding through
EOF. It has no playback delay, so windows may disappear immediately.

## Guest integration

Stage the binary with the desktop's Xlib runtime. After X11 and the guest
socket are ready, launch it with the desktop session's DISPLAY and credentials.

```sh
/usr/local/bin/mac-viewer /run/wiz/macos.sock
```

This requires a dedicated, trusted WZM1 feed on the Mac port. Select this
viewer only for that mode. The console socket accepts one client and other
protocols cannot share it. A supervisor may instead pipe the byte stream to
`mac-viewer -`. The viewer supplies no transport across machines, authentication,
desktop launcher or capture permissions. Do not mix provider diagnostics into
the stream. Frame logs report source geometry, before local placement.

The viewer accepts one PID, up to four distinct IDs and images up to
2048 × 1536. It requires the lab desktop's 32-bit little-endian BGRX pixel
layout and ignores alpha. It clamps source origins to the visible screen and
preserves raster size. Larger windows can extend off screen, and a window
manager may adjust placement. Closed IDs cannot be reused. EOF after a whole
record releases all views. Invalid metadata, sequence gaps and truncated
records cause a nonzero exit. The [guest bridge test](BRIDGE.md) also
verified two synthetic windows in a KernelWiz VM running ShellWiz. A live
macOS source still needs verification.
