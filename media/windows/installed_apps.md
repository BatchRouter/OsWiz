# Windows apps from an installed WHPX guest

Use this optional launcher after Windows has completed installation in an
existing SetupWiz state directory. It opens the installed disk and EFI
variables **writable**. Use only a private lab VM with synthetic data.
It never creates a VM disk, attaches a Windows installer to that VM, sends
keys, installs a driver or launches an application in Windows.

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
  --tools $toolsIso --tools-sha256 $toolsSha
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

The first window runs the diskless KernelWiz and ShellWiz desktop under
TCG. The second is the WHPX Windows VM console, needed for manual sign-in,
starting the provider, and shutting down. Neither VM receives a network
adapter, VNC endpoint or shared directory. The Windows VM starts paused,
then resumes once both local sockets are connected in a private temporary
directory. The connection uses the [surface bridge](../integration/GUEST-SURFACES.md).

## Use the guest application

1. Wait for `WZF1_BRIDGE_READY` and sign in to the Windows lab VM.
2. The [image deployment path](deploy_new.md) stages the signed vioserial
   package offline. If the guest still lacks the driver, follow the CD
   readme inside that VM. Never install it on the host.
3. From the current tools CD in the Windows VM, run `SHOWAPPS.CMD` and
   choose Notepad, Character Map, or both. The [selection guide](surfaces/SELECTED.md)
   also covers a read-only About Windows dialog. Use the original
   `OSWIZ.EXE --guest-notepad` for the older single-editor protocol.
   Its temporary editing area appears in a separate ShellWiz window.
   You can minimize the Windows VM console. Use only disposable test text.
4. Close the projected window to discard the document. Shut down Windows
   from its own Start menu and wait for the launcher to return. Closing
   the ShellWiz desktop or losing the bridge still requires Windows
   shutdown. Force-closing Windows QEMU can damage the persistent disk.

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

The launcher supports one Windows provider connection per run. It does not check
whether Windows actually finished installing or whether the guest driver
is present. Its tests use temporary inputs, mocked sessions and connected
sockets. They do not prove a live WHPX boot or an end-to-end app session.

```powershell
python -B -m unittest discover -s media/windows -p test_installed_apps.py
```
