# SetupWiz inside OsWiz

The **media builder** runs on the PC that creates the ISO. The **installer UI**
runs inside the booted Linux guest. Keep the two programs separate. On this
lab's Windows host, the only interactive window required at boot is the
OsWiz QEMU display.

The [Windows media kit and VM library](../VM-LIBRARY.md) can launch a
verified build directly from **Test in VM**. Start with **Boot installer
in VM**. After allocating a saved disk, the same build offers **Resume VM**.

## Open apps from ShellWiz

For a fresh, disposable installation choose [Install Tiny11 in RAM](../VM-LIBRARY.md#try-a-new-windows-installation-in-memory).
The Windows apps panel shows the current installation step. **Session log**
opens a live read-only view. Resize or maximize the panel to enlarge the
preview. The initial 1080p layout keeps the latest messages below it.
**Open when ready** queues an app through setup
and first boot. Cancelling an app request leaves installation running.
**Cancel installation** discards the temporary disk. After setup the same
button changes to **Shut down Windows**. No saved Windows disk is attached.

If a Windows app request takes over 20 seconds, the panel reports the
delay and pauses its launch buttons. A valid reply restores the buttons.
You can still shut Windows down. Leaving an app idle does not start the timer.

For an offline demonstration choose **Preview Windows apps**. Use
**Open when ready** to queue one Windows application. Choosing a different
application replaces the request. Cancel it before the guest connects to
stay in the panel. This separate, disposable Audit Mode session starts
as Administrator. See [the preview boundaries](../VM-LIBRARY.md#preview-windows-apps).

Start **Test installed apps** with a current desktop and Windows tools CD.
In the Windows guest, run `SHOWAPPS.CMD`, choose **L** and keep the provider
open. Press F12 to return to the Windows panel. The panel and the ShellWiz
app entries for Notepad and Character Map use the same local Rust sender.
Each action requests one new window. Close a window to free one of the
four slots. Test documents are temporary.

With a connected WZL3 guest, the panel adds **About Windows**. Choose
**Open** to view the Windows version and build. This view-only entry has
no ShellWiz shortcut and cannot be queued. It disappears on disconnect.
Older guests and sessions still starting show only Notepad and Character Map.

The Linux session registers both shortcuts before ShellWiz starts, only
when the independent app port is present. The viewer binds a private
datagram socket after the guest advertises the launcher. Each shortcut
calls `setupwiz --open notepad` or `setupwiz --open charmap`, which sends
one byte and exits without opening a second setup control connection.
The sender uses `/run/wiz/oswiz-launch3.sock` for WZL3 and
`/run/wiz/oswiz-launch.sock` for older launchers. Both accept `1` for
Notepad and `2` for Character Map. Only the live WZL3 socket receives
`3` for About Windows. See [the launch protocol](../integration/GUEST-SURFACES.md).

## Build the guest UI

On Ubuntu x86-64, use the same Rust toolchain as ShellWiz and the pinned
DesignWiz dependency. The app uses X11, software OpenGL and the shared
Inter typeface. It has no Python or Windows GUI dependency.

```sh
cd media/setupwiz
cargo test --locked
cargo build --locked --release
export OSWIZ_SETUPWIZ="$PWD/target/release/setupwiz"
export OSWIZ_WIZ_HEADER="$PWD/target/release/libwiz_header.so"
export OSWIZ_SURFACES=1 OSWIZ_MAC_WINDOWS=1
```

When using a custom Cargo target directory, point `OSWIZ_SETUPWIZ` at the
actual executable there and `OSWIZ_WIZ_HEADER` at its sibling library.
Build a fresh [display overlay](../display/build.sh) with those variables
set before [building the desktop](../desktop/README.md)
with the display and companion overlay enabled. Build a fresh desktop CD.
The optional executable changes only the resulting Linux initramfs. Keep
the regular desktop CD for interactive VNC or individual app tests.

The Windows app panel uses DesignWiz's frameless viewport and ShellWiz
header. Both app viewers use the same `Header::for_app(...).window()`
as ShellWiz's [external window frames](https://github.com/BatchRouter/ShellWiz/blob/c4bd0e8e0871024adcb4edf2a2fa1612dd0b65bb/window-manager/src/frame.rs).
The library paints just the header into a cached X11 image. Openbox
continues to manage stacking, focus and movement. After the drag threshold
is crossed, both viewers pass the original screen coordinates of the
press to Openbox. A delayed first motion should move the window by the
whole pointer displacement. With the WZL2 tools CD,
maximizing or restoring Notepad requests a new Windows editing area.
The viewer keeps the current font size while Windows updates the layout.
Classic Notepad retains its word-wrap setting. Character
Map, Mac views and older Windows tools keep their original resolution.
The viewer scales those frames to fit. The Mac viewer's close button
dismisses the local view only.

Omit the library only for legacy, system-decorated diagnostics. Pass
`--wiz-header` to `media/integration/check_surfaces.py` when testing a
decorated viewer. Its X11 checks use a private display.

Create a new private combined ISO using `media/builder.py` and the trusted
desktop CD digest. Choose the [Tiny11](../windows/slim/TINY11.md) DVD
and matching build report. To include a Mac, supply a compatible IPSW and
its independently obtained SHA-256. Keep all private images and keys out
of the repository.

## Boot the installer VM

Use Windows x64, WHPX, QEMU for Windows, Python 3.11+ and the pinned
development OVMF pair from `media/uefi.py`. From the repository root:

```powershell
python -B media/windows/whpx.py --setupwiz --iso $PrivateIso `
  --iso-sha256 $CombinedHash --dvd-sha256 $Tiny11Hash --ovmf $FirmwareFolder
```

The launcher verifies the complete image and every manifest payload before
booting. The desktop runs on the simulated CPU through GRUB, KernelWiz and
Linux. The session launches SetupWiz inside ShellWiz. A separate Windows VM
starts on the host's hardware virtualization service only after review.
It reads the original byte range from the same disc. Windows has no network
interface, shared folders, host disks or visible VM window of its own.

* **Preview only** boots the Windows DVD without an installation disk. This
  is the default choice on the first screen.
* **Use a temporary virtual disk** creates a fresh sparse 64 GiB file and
  an answer USB in the private session directory. The settings specify a
  registered owner, regional format, keyboard and time zone. They do not
  create a login or include a password, product key or license acceptance.
  The Windows display language is the one present in the image. Nothing
  persists after a normal session exit. Ensure space for disk growth.
* **Use ShellWiz** dismisses setup and leaves the RAM-only desktop running.
  Booting the ISO alone without the host's private console is also possible
  on the supported simulated CPU. The Windows test is then unavailable.
* **macOS** requires a [separate Apple silicon host](../macos/host/README.md).
  The default lab has no Mac feed. An IPSW on the ISO is restore media and
  does not produce a running Mac by itself.

## Keep a Windows disk

For automatic image application choose [Deploy Tiny11](../windows/deploy_new.md).
This option stages the signed serial driver, prepares the EFI and recovery
partitions, and restarts into Windows first-run setup inside the same
SetupWiz display. After deployment, [resume from the small desktop CD](../windows/deploy_new.md#start-without-the-installer)
without reconnecting any installer. The following manual Windows Setup
path is also available.

Append `--control --state F:\Private\Windows01` to the launch command. Use
a local fixed disk and a new folder under an existing, trusted parent. In
SetupWiz select **Install on a new saved disk**, review the name and regional
settings, then choose **Start installation**. The disk and firmware become
persistent at this point. Only this first start attaches a temporary answer
USB. See [settings](../windows/setup_profile.md) and
[storage](../windows/setup_state.md) for the exact limits.

Use **Windows controls** to interact with prompts on the in-guest Windows
display. Click **Back to setup** to return to the progress view. F12
also works with the updated KernelWiz and Linux display link that pass
all twelve function keys. Older CDs only pass F1 through F4.
The operator must review terms
and complete any required account steps. There is no network adapter. Shut
down from inside Windows before closing OsWiz. If the console disconnects
the helper requests shutdown, waits up to 60 seconds and can end QEMU
forcibly, risking data loss.

To reopen, use the same command with `--resume`. Choose **Resume Windows**.
The helper checks the file identities, media and firmware, locks the state,
and boots disk first without sending boot keys or setup answers. This is a
cold start. Interrupting Setup before the installed disk can boot may require
a new directory. No old disk is automatically replaced. The separate
[installed apps experiment](../windows/installed_apps.md) requires a finished
guest, the vioserial driver and manual sign-in. In this mode SetupWiz opens
as a **Windows apps** panel in ShellWiz. Its controls are independent of
the app windows. The deployment helper stages the driver offline.

This is a live VM test. There is no installer for a physical machine.

## OWS1 private console

The guest talks only to `/run/wiz/windows.sock`. KernelWiz routes its bytes
through the existing virtio console. The Windows helper connects to QEMU's
AF_UNIX socket in a private temporary directory. The greeting is `OWS1` and
one byte of flags. Bits 0 to 6 signal disk support, automatic start,
saved disk support, resume, manual controls, a Mac feed and the disposable
navigation check. Bit 7 is valid only for exact profiles. The `0x9f`
profile on the independent app port selects a temporary preview, disables
the interactive Windows console and suppresses desktop frames. The `0x82`
profile opens a [diskless Intel EFI preview](../macos/INTEL.md) beside the
Windows DVD. It accepts a second PNG display without an Apple restore
event, disables Mac status polling and never advertises disk or input support.
The paired DVD profile `0x92` adds manual Windows input. Open **Windows
controls** to send `C` and return with F12 or the toolbar to send `Z`.
Between these events only the Windows guest receives physical key taps
(`K` plus HID usage and modifiers), motion, clicks and scroll
(`M/L/R/U/D` plus little-endian 16-bit X and Y in 0–32767).
The Intel EFI view can expand in either of those profiles and remains read-only.

The opt-in diskless profile `0xb2` (178) adds **Intel EFI controls** beside
**Windows controls**. This exact profile uses the second display for Intel
EFI and disables the Apple restore feed. Wait for the displays to connect,
then click the controls button for one guest. Only the expanded guest
receives keys, pointer motion, clicks and scrolling. Press **F12** or click
**Back to setup** before choosing the other guest. Losing focus or a guest
connection also releases control. Ctrl+Alt+Delete and F12 never reach either
guest in this mode.

Windows retains the `C` and unprefixed input format. The Intel EFI button
sends `I`, then each individual input packet has a lowercase `i` before
`K`, `M`, `L`, `R`, `U` or `D`. The unprefixed `Z` releases either guest.
Video acknowledgments stay independent of the selected guest.

In the Linux-managed optical preview a negative stage packet can also
carry `"stopped":"windows"` or `"stopped":"sierra"`. Only profiles 130, 146 and 178
use this field. SetupWiz marks that panel **Stopped**, removes its last
frame and keeps the other panel connected. Select **Stop session** to
close the remaining guest. A stage notice cannot request a guest action.
The end packet still closes both panels.

The guest sends one JSON line of at most 4096 bytes.
The helper validates the selected mode and supplies no guest-selected path
or command to QEMU.

Replies consist of a type byte, a little-endian 32-bit length and a body.
`S` is a bounded stage event and `P` is a PNG of the Windows framebuffer.
At most one image awaits an `F` acknowledgment. `X` ends the session and `H`
requests powerdown of a saved VM. Input requires the controls view, using
`--control` during setup or `--inside-oswiz` for the installed app test.
In an app session the host sends one empty `W` event after the Linux
renderer reports the first app frame. A session with a console also
requires the first video acknowledgement.
SetupWiz releases console controls and minimizes its window. Background
video checks slow to once every four seconds until controls are active.
The host validates fixed keyboard and pointer events and converts them to
QMP requests. New DVD sessions receive F9 during the initial boot prompt.
The normal progress bar counts verified boot stages. During automatic
deployment, step 3 can include an optional `install` pair of positive
integers giving the current stage and total (at most 64). SetupWiz then
shows the completed stages and the name of the active one. The final
checkpoint is the first acknowledged display from the installed disk.
The preview stays read-only and hides power controls until this point.
Windows first-run setup may take several more minutes.

With `--mac-feed`, supply a trusted local binary pipe on standard input.
The [Mac sender](../macos/host/README.md) emits an opt-in feed on descriptor
3 during restore. The host checks event types, bounds and PNG dimensions
before sending `M` events and `A` frames to the guest. The feed is view-only.
The [Mac installer link](../macos/installer_link/README.md) carries this feed
from an operator-approved session on an Apple silicon Mac. SSH access
and verified host keys must already be configured.

## Evidence runs

For an automatic, diskless test of the **individual guest window** connection,
see the [Windows Setup diagnostic](../windows/setup_diagnostic.md).
That test routes the Windows console to the application viewer instead of
the normal installer. It cannot install Windows or access an existing VM.

Pass `--evidence NEW_DIRECTORY` to run a diskless preview headlessly, save
both displays and a serial transcript, and require a decoded frame in the
guest. Use `--dvd FILE` only as an explicit control for desktop-only images.
Adding `--check-profile` instead exercises the combined ISO with a disposable
disk and sample settings. The guest responds to one host request with Tab.
The host accepts only that navigation key in this test. Evidence mode rejects
saved disks, interactive input and Mac video. Inspect both captures to tell
which prompts were reached. No test accepts terms or signs in.
