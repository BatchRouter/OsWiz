# Selecting applications inside the Windows guest

This is an optional mode for a **disposable installed Windows 11 Enterprise
LTSC 2024 Evaluation x64 guest** with a synthetic local account. It requires
the [private WZA1 connection](../installed_apps.md), the named
`org.oswiz.windows.0` virtio-serial port and the guest vioserial driver.
Use a provider built from this checkout on the trusted tools CD. There is
no autorun, network service, command channel or remote app discovery.

## Guest commands

For on-demand launch from the Linux desktop, choose **L** in
`SHOWAPPS.CMD` or run `OSWIZ.EXE --guest-launcher` on the read-only CD.
This opts in to the [WZL2 protocol](../../integration/GUEST-SURFACES.md).
Update the bridge and desktop first. Older desktops cannot run WZL2.
Older WZL1 tools CDs still work on the updated desktop with fixed-size clients.
The provider advertises Notepad and Character Map and waits for a request.
Only fixed numeric identifiers cross the connection. Each new Notepad
starts in its own process. There are four slots, reusable after close.
Notepad starts at 320 × 176 pixels. The desktop can request an editor
width of 320–1152 and height of 176–640 pixels. If Windows refuses, the
viewer scales the previous image. Character Map stays fixed.
In standard builds, About Windows requires explicit guest selection.
The launch mode is for the in-OsWiz app session with the updated tools and
desktop CD. Exiting the provider ends the connection for this boot.

### Recovering one window

The launcher checks the private Notepad editing area before and after
input. If Windows changes the size during a late layout pass, the
provider can restore the requested child dimensions once per check.
It first verifies the owner, visibility and containment of both the
actual and requested rectangles. It verifies the resulting bounds again.
It never resends the input.

If a running launcher client fails during a key or click, the provider
releases that client and sends a fixed error notice in its window.
Close the affected window and reopen the app. Unsaved changes can be
lost. The slot stays reserved until close. Further valid input gets
empty updates and a valid resize is refused. Pending events cannot
reach a replacement client. Other slots remain available.

This behavior requires a newly built provider. Rebuild the tools CD
and use a fresh disposable installation. Keep the original tools CD
and digest for each existing preview.

### Private lab launcher

Only the lab build compiled with `--cfg oswiz_lab_about` advertises WZL3.
Use it with a matching WZL3 bridge and **only a synthetic guest account
and registration**. The About Windows dialog can display the registered
owner and organization on the Linux desktop. The same `--guest-launcher`
command sends `WZL3` followed by little-endian u16 values `0, 7, 1, 0`.
Aliases 1 and 2 retain their usual behavior. An explicit request for alias
3 opens the pinned System32 winver dialog in any free slot. It stays
fixed-size and ignores clicks and keys. Close releases the slot.

### Fixed selections

Wait for `WZF1_BRIDGE_READY`. In the Windows VM, open a terminal in the
directory containing the provider. Choose **one** command for this session.

```powershell
.\OSWIZ.EXE --guest-selected charmap
.\OSWIZ.EXE --guest-selected charmap notepad
.\OSWIZ.EXE --guest-selected winver charmap notepad
```

Choose one to three distinct aliases. Their order assigns the Linux window
IDs. Each guest process starts fresh on a separate, non-input Win32 desktop
shared only by the selected session. The provider does not switch the user's
desktop. The host can minimize the Windows VM console once the apps appear.
The existing private desktop, WinPE and control fixture commands still work
independently.

| Guest alias | Projected client | Input and limits |
| --- | --- | --- |
| `charmap` | Character Map | Click recognized native character grids, lists or text controls. Select an editable field before typing printable ASCII, Enter or Backspace. Buttons, including Copy, menus and popups are excluded. |
| `winver` | About Windows | View only. The dialog can show registered owner and organization details. Use only a synthetic guest identity that may be shown in ShellWiz. |
| `notepad` | Temporary classic Notepad editing area | Existing 320 × 176 editor behavior. Its new document is discarded at close or disconnect. |

Close each projected window independently. The provider requests an ordinary
WM_CLOSE for its own utility processes. It never force-terminates Character
Map or About Windows. A utility that hangs, refuses closure or never exposes
a suitable window may remain in the guest until shutdown. Shut down Windows
from its own VM console. A new selection requires a new bridge session.

## Scope of the checks

Only the fixed System32 programs below can be selected. Size and SHA-256
are checked before the fresh process starts. Pins come from the reviewed
x64 LTSC build 26100 install.esd, index 1. No path, command arguments, PID,
HWND or replacement digest is accepted from a caller.

| Program | Bytes | SHA-256 |
| --- | ---: | --- |
| charmap.exe | 274432 | `7e36122b493b6a3902ef9a335221c2c38b7cc514be617fd1e6ac02ee5f2b54fb` |
| winver.exe | 32768 | `53de1af89065816ccfad467e8fde2c2ed9dd5092c57af3b1b878c20e7d424001` |
| notepad.exe | 360448 | `f8f6599de9b8a27f4dbabd996b9d2a02a55640f87ee523338c43cfbe74cd9443` |

The provider checks the fresh PID and window ownership before printing
the client area or targeting a child. It never reads a desktop framebuffer.
In an installed LTSC guest, printing Notepad's child EDIT directly failed.
The provider now prints the private parent client into a bounded bitmap
and sends only the EDIT rectangle. It checks ownership and
geometry again before copying any rows. Windows PE retains its separate
visible-client path.
The connection sends a key frame per client, then a changed rectangle or
an empty update after each key or click. An accepted WZL2 resize sends a
full replacement image. No periodic refresh, clipboard bridge, file access
UI or dragging is supported. A launch outside the initial dimensions
is rejected. Fixed selections stop on capture failure. Invalid events,
malformed replies, unverified resize rollback and broken transport
still end the session. A private desktop and a named
port do not provide a security boundary against a compromised VM.

## Local verification

From the checkout on x64 Windows with a current Rust toolchain, build the
tests in a fresh temporary directory. They create synthetic Win32 controls
on a non-input desktop and never launch the named programs.

```powershell
$out = New-Item -ItemType Directory -Path (Join-Path $env:TEMP ([guid]::NewGuid().ToString()))
rustc --edition 2021 -Dwarnings --test media/windows/surfaces/host.rs -o "$out\tests.exe"
& "$out\tests.exe"
rustc --edition 2021 -Dwarnings media/windows/surfaces/host.rs -o "$out\OSWIZ.EXE"
rustc --edition 2021 -Dwarnings --cfg oswiz_lab_about --test media/windows/surfaces/host.rs -o "$out\lab-tests.exe"
& "$out\lab-tests.exe"
rustc --edition 2021 -Dwarnings --cfg oswiz_lab_about -O media/windows/surfaces/host.rs -o "$out\lab-provider.exe"
```

These checks cover selection, content pins, input, window ownership,
the child crop, delayed layout, synthetic clients and protocol updates.
An isolated native Windows control exercised a late child resize.
A separate test fed nine Windows provider replies into the decorated
Linux viewer on a private X display. A simulated capture failure left
the other window responsive and allowed close and reuse of the failed
slot. These tests do not identify the cause of the earlier Tiny11
input stalls. A separate
[installed-guest check](../installed_apps.md) exercised the WZL1 launcher
and a later WZL2 preview verified native resizing of classic Notepad.
The older fixed selections were outside that run.

A separate WHPX check deployed the regular Tiny11 evaluation from a
private combined ISO onto a new lab disk. Before the guest connected,
the handoff desktop offered only Notepad and Character Map. After the
WZL3 greeting the third action opened the pinned Windows 11 24H2 version
dialog. Moving it preserved its image. Notepad accepted text and Character
Map opened while the dialog stayed visible. The disk space guard stopped
that first run during shutdown. It did not establish a clean exit.

On a fresh run, clicking the version dialog's OK button and sending text
and Enter left its pixels unchanged. The ShellWiz close control removed
it. A second Notepad opened in the same slot and accepted different text
while the original editor and Character Map stayed open. The launcher
covered the next close target. ACPI stopped Windows with exit code zero.

The next run minimized the launcher before closing the remaining windows.
All three slots closed independently. The panel's **Shut down Windows**
action stopped the guest with exit code zero. ShellWiz stayed open and
the third action disappeared on disconnect. The lab disk and firmware
retained their sizes and modification times. The harness removed its
temporary state after closing Linux.
