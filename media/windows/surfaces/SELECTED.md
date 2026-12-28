# Selecting applications inside the Windows guest

This is an optional mode for a **disposable installed Windows 11 Enterprise
LTSC 2024 Evaluation x64 guest** with a synthetic local account. It requires
the [private WZA1 connection](../installed_apps.md), the named
`org.oswiz.windows.0` virtio-serial port and the guest vioserial driver.
Use a provider built from this checkout on the trusted tools CD. There is
no autorun, network service, command channel or remote app discovery.

## Guest commands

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
The connection sends a key frame per client, then a changed rectangle or
an empty update after each event. No periodic refresh, clipboard bridge,
file access UI, dragging or dynamic resize is supported. A client larger
than 960 × 640, an unexpected size change, failed ownership check, print
failure or invalid event stops the session. A private desktop and a named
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
```

These checks cover selection, content pins, input, window ownership,
synthetic client rendering and WZA1 updates. Real utility rendering and
control behavior still need an installed-guest acceptance run.
