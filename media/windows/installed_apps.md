# Windows apps from an installed WHPX guest

For the [separate offline preview](../VM-LIBRARY.md#preview-windows-apps),
use the VM library's **Preview Windows apps** action. It runs only with
a dedicated Audit Mode state and a private copy of its pinned tools CD.
The normal installed VM launcher below cannot open that state.

The [performance preview](FAST.md) runs the ISO's ShellWiz and FileWiz on
WSL2 with Direct3D 12. It can start the offline Windows guest from the app
picker. The regular KernelWiz boot also supports Windows on demand.

**Windows + Mac apps…** normally adds an approved, view-only
[Mac window feed](../macos/transport/README.md) to the same temporary
session. The [diskless Mac viewer](mac_apps.md) also works independently.
An explicit [button offer](../macos/transport/BUTTONS.md) can return
selected button presses to the Mac. Both launchers keep Mac events
separate from Windows input.

In both modes **Windows apps** lives on the ShellWiz desktop. The app
list opens without a nested Windows desktop. In a normal session choose
**Windows controls** for sign-in, then F12 to return. The panel minimizes
when the first app opens. Restore it from the taskbar to shut down Windows.
Closing the panel while Windows is running also minimizes it.

Use this optional launcher after Windows has completed installation in an
existing SetupWiz state directory. It opens the installed disk and EFI
variables **writable by default**. Use only a private lab VM with synthetic data.
It never creates a VM disk, attaches a Windows installer to that VM, enters
setup answers, installs a driver or launches an application automatically.

For a disposable test, append `--temporary`. QEMU then uses a disk overlay
and a private copy of the saved UEFI variables. Changes disappear at shutdown.
This option still reads the original disk, including any accounts and files
it contains. It keeps the same exclusive session lock as a persistent boot.

An interrupted QEMU process on Windows can leave a large temporary overlay
behind. Each VM now gets its own scratch directory under the temporary
session folder. The launcher waits for the child to exit before removing
that directory, including after a forced child exit. A host crash can still
interrupt cleanup. The launcher never scans the shared temporary folder.
Set `TEST_QEMU` to a trusted QEMU path and run the test below to exercise
forced exit with a blank disk and no guest operating system.

```powershell
python -B -m unittest discover -s media/windows -p test_setup_channel.py
```

## Start the two guests

Use Windows x64, Python 3.11 or later and a trusted Windows QEMU build
with WHPX, local SDL or GTK windows and Unix sockets. Set QEMU to its
executable path if needed. Supply the original combined Tiny11 OsWiz ISO,
the two trusted SHA-256 values from the build, the pinned OVMF directory
and the absolute path of the existing SetupWiz state directory. The state
must match those inputs and be closed in other sessions. The launcher
uses its existing test.raw and vars.fd and takes the SetupWiz state lock.

```powershell
python -B media/windows/installed_apps.py `
  --iso $iso --iso-sha256 $isoSha --dvd-sha256 $dvdSha `
  --ovmf $firmware --state $installedState `
  --tools $toolsIso --tools-sha256 $toolsSha --inside-oswiz
```

Omit both tools arguments if the guest already has a trusted provider
and vioserial. Otherwise use the separately built [OSWIZTOOLS CD](app_tools.py).
The image is presented read-only and has no autorun. Use `--display sdl`
if the local QEMU build uses SDL instead of GTK.

For a [standalone desktop boot](deploy_new.md#start-without-the-installer)
set `--iso` and `--iso-sha256` to the small boot CD and its digest, then
add `--install-sha256 $isoSha` with the original combined image digest.
Keep the original `--dvd-sha256`. The app launcher can then run with
the combined ISO offline.

With `--inside-oswiz`, the only graphical window on the host runs the
diskless KernelWiz and ShellWiz desktop under TCG. The Windows VM still
runs separately under WHPX. Its QEMU display is hidden. Neither VM receives
a network adapter, VNC endpoint or shared directory. Use a current desktop
CD with SetupWiz, wiz-console and wiz-surfaces. The library uses this mode
for **Test installed apps**. Omit the flag for older two-display kits.

The Windows guest starts paused. A resume request and all three private
socket connections must succeed before its CPU starts. The console uses
OWS1 over PCI slot 10. Only explicit Windows controls forward clicks and
keys to that console. The [surface bridge](../integration/GUEST-SURFACES.md)
uses its own slot 14 to exchange app frames and input with the provider.
The optional Mac viewer uses slot 13. The provider has no access to the
setup protocol. These are separate channels within the same trusted lab.

## Use the guest application

1. Wait for `WZF1_BRIDGE_READY`. In **Windows apps**, click
   **Windows controls** and sign in to the Windows lab VM.
2. The [image deployment path](deploy_new.md) stages the signed vioserial
   package offline. If the guest still lacks the driver, follow the CD
   readme inside that VM. Never install it on the host.
3. From the current tools CD in the Windows VM, run `SHOWAPPS.CMD` and
   choose **L**. Leave it open. Press F12 to return to the Windows panel.
   Choose **Notepad** or **Character Map** there, or search for the
   Windows entries in ShellWiz. Open up to four windows. Each Notepad
   starts with a new temporary document. Close one to make room for a
   different app. You can open another even after closing the last one.
   The older menu options 1, 2 and 3 open fixed sets instead.
   The [selection guide](surfaces/SELECTED.md)
   also covers a read-only About Windows dialog. With the opt-in lab tools
   and updated desktop, **About Windows** appears as a third panel action
   once the provider connects. It can show the registered owner and
   organization. Use synthetic guest details only. Use the original
   `OSWIZ.EXE --guest-notepad` for the older single-editor protocol.
   Its temporary editing area appears in a separate ShellWiz window.
   The session panel minimizes automatically after the first app appears.
   You can also press F12 to return to the panel and minimize it from
   the ShellWiz header. Use only disposable test text. With WZL2 or WZL3 tools,
   maximize and restore resize the Notepad editing area in Windows.
   Allow time for Windows to return a fresh frame after each change.
   Character Map and older tools retain the original pixel dimensions.
4. Close the projected window to discard the document. Restore **Windows
   apps** from the taskbar, click **Shut down Windows** and wait for the
   launcher to return. You can also use Windows' own Start menu. Closing
   the session window while Windows is running minimizes it. Exiting the
   entire desktop instead can interrupt writes to the persistent disk.

With the multi-window build of both the desktop ISO and tools CD,
`OSWIZ.EXE --guest-notepads` starts two temporary editors instead. Click
each one separately and close them in either order. The private desktop
and binary checks still apply. The mode cannot open arbitrary programs.

### Optional Mac app windows

Supply `--mac-apps` only with a trusted binary WZM1 pipe on standard
input. The [Mac host relay](../macos/host/README.md) emits this format
for a guest-approved selection. The viewer is read-only on a distinct
virtual port. No network service, automatic Mac discovery or remote
sign-in is provided. Transport between physical machines must already
be available and trusted. The [view-only handoff](../macos/transport/README.md)
supports an existing SSH setup. Ending the feed never requests Windows
shutdown. Shut down the installed VM normally even if the feed fails.

With an existing QEMU Mac, `--mac-console` accepts a [whole-screen
display pipe](../macos/CONSOLE.md) in place of `--mac-apps`. Both
viewers require a separate, explicitly started source.

The launcher supports one Windows provider connection per run. The **L**
option keeps that connection open across launches. It does not check
whether Windows actually finished installing or whether the guest driver
is present. Its tests use temporary inputs, mocked sessions and connected
sockets.

## Installed-guest check

The separate hardware test used WHPX for an offline Windows 11 Enterprise
LTSC x64 Evaluation guest prepared with regular Tiny11. KernelWiz and
Linux ran under QEMU TCG with ShellWiz 0.1.19. The test used a temporary
overlay of an installed lab disk still at first-run setup and a private
copy of its EFI variables. Windows displayed an expired evaluation notice.
No activation, personal account or licence acceptance was automated.

The operator used [Windows Audit Mode](https://learn.microsoft.com/en-us/windows-hardware/manufacture/desktop/boot-windows-to-audit-mode-or-oobe?view=windows-10)
for this isolated deployment test. Windows-side input came through the
test VM monitor. After linking the tools CD, the operator used the Linux
panel to open Notepad and ShellWiz search to launch Character Map.
The two windows displayed different typed strings. Both could be raised
above FileWiz 0.3.0 from the ShellWiz taskbar. After closing Character
Map, the surviving editor accepted a second line. After closing both,
search launched a fresh, empty Notepad in the first slot and it accepted
new input on the same connection. Starting FileWiz took over a minute
during the parallel lab run. The initial request
to print a cross-process child failed on this build. The current provider
prints the private Notepad client and checks the editor crop instead.
This exercise covers only those two classic programs and test input.
Normal signed-in startup, full menus, file operations and other apps
remain untested.

### ShellWiz resize check

The WZL2 run used a separate offline [preview disk](../VM-LIBRARY.md)
on the same WHPX and TCG configuration. The tools started automatically.
All keyboard and pointer input went to the Linux desktop. The Windows
monitor was used only to start the guest and request ACPI shutdown.

The ShellWiz maximize button changed Notepad's reported client from
320 × 176 to 1152 × 620. Clicking at desktop position (452, 79) and
typing inserted a word in the middle of the second line beyond the old
right edge. The restored editor showed the beginning of that line. Word
wrap was off. A second maximize showed the complete edit and the same
frame checksum as before restore. The panel missed a shutdown click
under load. An ACPI request shut down the guest cleanly. The lab disk
and EFI variables retained their original sizes and modification times.

The follow-up build clipped the previous pixels at their original size
while waiting for the guest. The same click and insertion survived two
maximize and restore cycles. Character Map opened alongside Notepad.
The operator minimized the app panel, focused Character Map, closed both
apps individually and reopened the panel from the taskbar. A short click
on **Shut down Windows** triggered ACPI. Windows exited with status zero.
This second run also left the base file sizes and timestamps unchanged.
The emulated Linux desktop still had noticeable input and startup delays.

```powershell
python -B -m unittest discover -s media/windows -p test_installed_apps.py
```
