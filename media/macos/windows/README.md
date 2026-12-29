# Publish selected Mac windows

Run this provider **inside the companion macOS guest**. The guest
needs macOS 14.2+. The build targets the native Intel or Apple silicon
architecture. The Intel build uses an explicit pipe inside macOS.
The host VM launcher and VirtIO link still require Apple silicon.
The existing VNC route still displays an entire desktop. Local `capture`
starts immediately after permission and selection checks. For a
[direct viewer over SSH](../transport/README.md#direct-path-from-a-mac-running-the-provider),
use `share` to require confirmation before the first capture. Both
commands are view-only. The opt-in button mode below accepts a narrow set of requests.
There is no clipboard, file recorder, listener or IP client. Binary
frames go to a caller-supplied pipe or socket, or directly to the
physical Mac through an explicitly enabled VirtIO socket.

## Test without capturing anything

With Swift 6.0.3 or compatible on Linux or a Mac, run from the checkout root.

```sh
umask 077
lab=$(mktemp -d)
bash media/macos/windows/test.sh --fixture "$lab/windows.wzm"
```

Omit `--fixture` for in-memory checks only. The optional new file contains
two synthetic colored surfaces. It exercises keyframes, rectangular damage,
movement, resizing and independent closure. The tests do not list or
capture any real window or request access. On a Mac they also
compile and sign the provider and sample without launching them.

The [Linux X11 viewer](../../integration/macwindows/README.md) can replay
that fixture. Use its test script to run on a private Xvfb display. The
Swift 6.0.3 Linux tests passed in WSL2. The viewer also replayed the Swift
fixture on Xvfb. The macOS sources passed Swift frontend parsing for
arm64 and x86-64 macOS 14.2. The [guest bridge test](../../integration/macwindows/BRIDGE.md)
also replayed all seven synthetic records in a diskless KernelWiz VM running
ShellWiz. The hosted Apple silicon build also compiles and signs the
provider. Screen Recording permission, ScreenCaptureKit selection and
capture from another running app still require a real guest test.

## Test native AppKit drawing and the window connection

On macOS 14.2 or newer with the matching SDK and a graphical session,
run `bash media/macos/windows/test-appkit.sh` as a regular user. The
Mac hosted check runs the same command. It builds a separate test
executable with the two WindowSample panels kept offscreen.

The test [draws each view](https://developer.apple.com/documentation/appkit/nsview/cachedisplay(in:to:))
into a bitmap, prepares BGRA Core Media samples and passes them through
the provider's buffer checks and WZM1 encoder. A local socket pair carries
the frames through the app relay used by the PC. The test receiver checks
the button-mode handshake. A private [C adapter](../../integration/macwindows/renderer_fixture.c)
runs the [viewer code](../../integration/macwindows/renderer.h) on in-memory
buffers. It decodes the frames, draws both surfaces, generates the viewer
receipts and encodes a click for the first window at its own revision.
The relay sends that click through the return pipe.
The provider reads the packet, checks the point against the real offscreen
button bounds, consumes the revision once, presses its own counter, checks the other window's counter,
closes the first panel, resizes the second and closes it. The Python
receiver checks all six records against the C receipts. It compares all
pixels in each remaining surface after every update, including the changed
counter and the unaffected second window. It also checks that closed
surfaces are released and out-of-bounds clicks are rejected.
No screenshots or recordings are saved. The test never lists windows,
calls ScreenCaptureKit, opens an X11 display or sends system input.
The [Linux viewer tests](../../integration/macwindows/README.md) cover X11
painting and event handling separately. Run the manual test below
to cover permission prompts, live capture and Accessibility targeting.

## Opt in to live capture of two test panels

Run `bash media/macos/windows/test-live-capture.sh --owned-panels` in a
disposable graphical Mac session as a regular user. This separate check
requires macOS and SDK 14.4+ for [current-process window discovery](https://developer.apple.com/documentation/screencapturekit/scshareablecontent/getcurrentprocessshareablecontent%28completionhandler%3A%29).
The provider and offscreen test retain their 14.2 targets.

The test checks the console session. On macOS 15 or newer it uses only the
current process's eligible content, following the [owned-window approach
used by Chromium](https://chromium.googlesource.com/chromium/src.git/+/refs/tags/136.0.7103.115/ui/snapshot/snapshot_mac.mm#165).
On 14.x it also checks [existing screen access](https://developer.apple.com/documentation/coregraphics/cgpreflightscreencaptureaccess%28%29)
because of an older multi-instance issue. It never requests broader permission
or changes settings. It briefly shows two owned
color panels. Before and after each single-window snapshot it checks its
own PID, exact panel ID and view. Only synthetic identifiers enter the pipe.
The C renderer returns one click for the first panel after displaying
both panels in memory. The app relay checks the window and revision and
forwards the packet over a private pipe. Swift accepts only the expected
center click on revision 1, consumes it once and checks replay rejection.
It delivers the press and release directly to the first owned panel using
[NSWindow.sendEvent](https://developer.apple.com/documentation/appkit/nswindow/sendevent%28_%3A%29).
Both panels ignore physical mouse events. Nothing is posted to another
process or the global event queue. The test writes no pixels to disk.
The test uses the same button relay and C renderer as the offscreen check.

- `OSWIZ_LIVE_CAPTURE=unverified` with exit 0 means a platform, GUI or
  access preflight was unavailable. No live result can be claimed.
- `OSWIZ_LIVE_CAPTURE=verified` and `OSWIZ_OWNED_CLICK=verified` with exit 0
  require distinct red and green panels, a returned click, a blue redraw of the first,
  no sibling mouse events and an unchanged sibling recapture within two
  seconds of the click, followed by both closes.
- Compilation errors, missing windows after preflight, capture errors,
  timeouts and incorrect frames fail the command.

This tests local ScreenCaptureKit and rendering into memory. Another app,
guest permissions, interactive control and ShellWiz display still need the
manual checks below.

## Manual test on a Mac guest

Use a regular test account with no private data visible. Build from the
checkout inside the intended Mac with the macOS 14.2+ SDK and
Command Line Tools. Choose a fresh private output path. If building on
the host, transfer both locally signed products to the guest with your
trusted transfer method and set `bin` to that directory inside the guest.

```sh
bin="$PWD/out-mac-windows"
bash media/macos/windows/build.sh "$bin"
```

The following commands are **guest-only**. The sample app opens two
disposable windows. The access command explicitly asks macOS for screen
recording permission. The system may attribute permission to the terminal
or launching app. This system grant can be broader than the selected
windows. Review the prompt and enable it only for the trusted test setup.
Relaunch the terminal if required. The other commands preflight permission
and stop if it is missing.

```sh
open "$bin/WindowSample.app"
"$bin/oswiz-windows" request-access
"$bin/oswiz-windows" list org.oswiz.WindowSample
```

The list uses [shareable window metadata](https://developer.apple.com/documentation/screencapturekit/scshareablecontent)
and prints only matching on-screen layer-zero windows, without titles.
Identify the sample PID and one or two desired IDs by their positions.
**Replace the examples below** with the guest's current IDs. The first
manual check pipes frames through a byte counter so no pixels are saved.
Move a slider, drag a window, resize it and close the windows separately
while this command runs.

```sh
set -o pipefail
"$bin/oswiz-windows" capture org.oswiz.WindowSample 2145 101,202 100 | wc -c
```

The final argument is a sample count from 1 to 300. The provider waits
200 ms between rounds, in addition to capture and output time. A slow
reader blocks subsequent captures. Use Control-C to end early. Close the
test app and revoke screen recording permission when done.

Select only a dedicated test app and windows you intend to share. A selected
window can change content during the session. A new window is never
automatically added. For every sample the provider uses an individual
[desktop-independent window filter](https://developer.apple.com/documentation/screencapturekit/sccontentfilter/init(desktopindependentwindow:))
and [ScreenCaptureKit's sample buffer API](https://developer.apple.com/documentation/screencapturekit/scscreenshotmanager/capturesamplebuffer(contentfilter:configuration:completionhandler:)).
It excludes child windows, shadows, cursor and audio. There is no display
capture fallback. A missing, minimized or unlisted window is retired when
it disappears from the on-screen list. A changed frame geometry during
capture discards that sample. Protected content may be unavailable.

## Publish to the physical Mac

Boot the VM in [app-window mode](../host/README.md#selected-app-windows-over-virtio)
on the physical Mac. Use the same guest-only preparation, screen access
and `list` command as above. Replace these examples with the IDs you
verified inside the guest. Choose the command matching the host mode.

```sh
# --app-windows on the Mac
"$bin/oswiz-windows" vsock org.oswiz.WindowSample 2145 101,202 100
# --app-buttons on the Mac, in a separate session with Accessibility access
"$bin/oswiz-windows" vsock-buttons org.oswiz.WindowSample 2145 101,202 100
```

Review the selected process and window IDs before choosing **Share
Windows** or **Allow Buttons**. Cancel is the default. No guest shell
redirections, IP address or Screen Sharing setup are needed. The guest
uses Darwin's [AF_VSOCK address format](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/sys/vsock.h)
and the fixed host CID. It never falls back to another service or to a
desktop capture. A missing device, incompatible mode or failed greeting
ends the attempt. The guest retains all window selection and action checks
described below. The host receives one session per boot.

## Try a button in an individual window

Use the [Mac button offer](../transport/BUTTONS.md) for a Windows PC running
ShellWiz. It supplies both private pipes, the SSH handoff and a separate
confirmation step. The manual `capture-buttons` procedure below requires a
**trusted duplex transport** and the
[Linux viewer and bridge](../../integration/macwindows/BRIDGE.md#button-return-pipe).
Use only a disposable guest
and an app without sensitive data. A button can modify or delete data.
Grant Accessibility permission in guest Privacy & Security only if you
trust the helper and its launching terminal. This permission can affect
other apps. Revoke it and screen recording permission after the test.

1. Start the new WindowSample app, list its windows as above and bring the
   intended window to the front. Use fresh private pipes for each session.
2. With the Linux side ready, provide the reverse pipe on standard input
   and a trusted frame pipe on standard output. Substitute the current
   process and window IDs. The paths below refer to existing private FIFOs.

   ```sh
   "$bin/oswiz-windows" capture-buttons org.oswiz.WindowSample 2145 101,202 300 \
     < "$BUTTON_PIPE" > "$FRAME_PIPE"
   ```

3. Confirm the process and windows on the Mac and select **Allow Buttons**.
   Keep the intended guest window focused. In ShellWiz, click its **Press
   count** button. Check that the corresponding Mac window increments
   once, the second counter stays unchanged and the updated pixels return.
   Change focus inside the Mac guest to exercise the other window.
4. Control-C ends the session. Button processing also stops at the round
   limit or after two minutes. Do not reuse a pipe containing old requests.

The provider checks [Accessibility trust](https://developer.apple.com/documentation/applicationservices/1460720-axisprocesstrusted)
and uses [application-scoped hit testing](https://developer.apple.com/documentation/applicationservices/1462077-axuielementcopyelementatposition)
followed by [AXPress](https://developer.apple.com/documentation/applicationservices/1462091-axuielementperformaction)
on an enabled button in the selected, focused window. It checks matching
window geometry, rejects ambiguous same-process overlaps and skips the
top 32 points. No global pointer, keyboard, text or focus events are
posted. Other controls, custom drawing and background windows may not
respond. An attempted action consumes the displayed revision, even on
failure. Wait for a new frame before clicking again.

Portable tests exercised packet validation and rejection of stale,
duplicate, off-window and retired targets. Native permission prompts,
Accessibility actions and the complete Mac-to-ShellWiz round trip still
need verification on an Apple silicon Mac.

## WZM1 protocol

Each record starts with 40 little-endian bytes. The Python struct format
is `<4sIIIiiHHHHHHI`. The app bundle is selected locally. No executable
path, title or bundle string is transmitted.

| Offset | Value |
|---|---|
| 0 | Four ASCII bytes `WZM1` |
| 4, 8 | Positive UInt32 process ID and Core Graphics window ID |
| 12 | UInt32 sequence starting at 1 across all windows, incremented per record |
| 16, 20 | Signed Int32 guest origin x and y in points, rounded to integers |
| 24, 26 | UInt16 width and height in points, one output pixel per point |
| 28, 30, 32, 34 | UInt16 local damage x, y, width and height |
| 36 | UInt32 operation |

1. **Keyframe** creates a surface or replaces its entire raster after a
   resize. Damage is the full window.
2. **Patch** replaces the smallest bounding rectangle covering all changed
   pixels. Apply the current origin as well. Unchanged samples are suppressed.
3. **Move** has no pixel payload and zero damage. Keep the prior raster.
4. **Close** retires the ID, with zero geometry, zero damage and no payload.

Keyframes and patches carry exactly `damageWidth * damageHeight * 4`
top-down packed BGRA bytes. No row padding crosses the pipe. A session
contains one PID and at most four explicitly selected windows, each at most
2048 × 1536 pixels. Close all remaining surfaces on EOF or error. Normal
completion emits a close for every published window. The fixture uses
seven records and occupies 609,560 bytes.

Use a dedicated trusted transport for live output. The wire format itself
provides no encryption or authentication. Never mix it with the WZF1
control fixture or the VNC stream. Connecting a live Mac guest to the
viewer needs a separate transport and session supervisor.
