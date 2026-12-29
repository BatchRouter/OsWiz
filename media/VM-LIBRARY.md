# From the media builder to SetupWiz

Run **Create installer ISO** on the Windows lab PC when preparing media.
Open **Test in VM** to choose a verified build. Choose **Boot installer in VM**
for a new build or **Resume VM** for an existing disk. The builder launches
the QEMU host tools. [SetupWiz](setupwiz/README.md) runs inside the
KernelWiz Linux guest alongside ShellWiz.

## Try your media before saving

On Windows, choose [Preview without saving](COMPACT-PREVIEW.md)
in the builder to test a Tiny11 and Intel EFI pair in a diskless
1080p VM. You can also try the current desktop with the two
installers from an existing combined image. This leaves the library
unchanged.

To keep the tested disc, choose a new output file and **Preview and save ISO**
before booting. Wait for both displays, choose **Stop session**, then close
QEMU after ShellWiz returns. With a configured library the builder registers
the verified export automatically. This saves the boot DVD only. The preview
has no writable guest disk and saves no installation progress.

## Open a combined ISO you already have

Choose **Test in VM → Open existing combined ISO…** even if the
library is empty. Select a combined OsWiz ISO containing the reviewed
English Tiny11 profile. Enter the trusted SHA-256 for the entire ISO
from the build record. Verification runs in the background. The
picker checks the whole image and its payloads, then selects the build.

Keep the original ISO at that path. Registration stores a small private
record without copying the ISO or starting a VM. Selecting an existing
registration preserves its saved state. Choose a launch action separately.

## Try a new Windows installation in memory

The experimental **Install Tiny11 in RAM…** action is available on a
combined Tiny11 and Intel EFI build in a compatible 1080p kit. Leave
KernelWiz handoff and QEMU's local display checked. Read the confirmation
before starting. Allow 19 GiB of available host RAM and commit capacity.
No prepared or saved VM is needed. The Windows disk selector for Sierra
has no effect on this action.

The offline guest signs in as a temporary Windows Administrator. Use
test data only. Select **Open when ready** by Notepad in ShellWiz.
**Session log** shows the read-only Windows display and setup updates.
The experimental installer can stop before first boot. One test started
Windows and displayed Notepad, then stopped responding to typing.
Use **Preview Windows apps** with a prepared disk for the tested typing
path. Closing QEMU discards the temporary installation and documents.
The Intel EFI installer stays on the DVD during this test.

Kit authors can set `OSWIZ_RAM_INSTALL=1` with `OSWIZ_HANDOFF_PREVIEW=1`,
`OSWIZ_LINUX_APPS=1` and `OSWIZ_LOCAL_DISPLAY=1` after rebuilding the
[GuestWiz desktop](guestwiz/README.md#install-tiny11-in-memory). Include
`media/windows/fresh_apps.py`, `media/windows/optical.py` and the same
pinned deployment helper, driver files and tools used by the app preview.
A combined image with `fresh_media=tiny11-ram-v2` boots directly. An
earlier combined image, including v1, uses the updated, pinned handoff
CD alongside the original DVD. This mode requires both x86 BIOS and x64
EFI entries on the Tiny11 DVD. The launcher checks them before boot.

## Update the desktop in a combined Tiny11 ISO

Open **Update OsWiz ISO** in a kit that provides it, or run the builder
with `--refresh`. Select a trusted previous build and supply the SHA-256
of the **whole** previous image. Keep the two Tiny11 fields blank and
choose a new output filename. Review the paths and select **Create ISO**.

On Windows with `OSWIZ_NATIVE_PACK=1` and `OSWIZ_OPTICAL_LAYOUT=python`,
the builder copies the existing Tiny11 DVD and optional Intel EFI disc or
Apple restore image directly into the new desktop layout. It needs space
for one new image plus 64 MiB of headroom. It checks both source pins,
the guest profiles, the GRUB boot image and all final payload hashes before
publishing. The original image stays in place. The update does not rerun
Tiny11 Builder or unpack the original Sierra DMG.

**Test in VM** can use the new build after registration. Existing Windows
disks keep their original enrollment. A new disc digest does not inherit
that disk.

## Reuse a prepared Windows disk after an update

Select the new Intel EFI build in **Test in VM**. In a local display kit,
**Windows disk for Intel EFI preview** appears when the library contains a
prepared copy with the same Tiny11 DVD and the current tools. The default
is **This build only**. Select the original build by name and digest,
then choose **Run prepared Windows apps inside Linux**. Confirm both
builds in the prompt. No new preview or saved installation is created.

The launcher verifies the original enrollment and file identities under
the disk lock. The new disc supplies the desktop and Intel EFI data. See
[GuestWiz DVD selection](guestwiz/README.md#read-sierra-from-the-dvd-beside-windows-apps)
for the alternative with an older disc. Other launch modes ignore the
disk selector. If the Tiny11 payload or tools changed, prepare a separate
preview for the new build.

## Test one or both discs without a VM disk

The [Intel EFI preview](macos/INTEL.md) accepts an EFI-bootable ISO in
the second slot of a native Windows Tiny11 build. In **Test in VM**, select
that build and choose **Test Intel ISO** for a ShellWiz window or **Test
both discs** for two live panels in SetupWiz. Neither test writes an
installation disk. The Mac app sharing actions use an independent host.

With an updated [GuestWiz](guestwiz/README.md) kit, choose **Boot both in
Linux** to let the Linux desktop run both read-only guests. This needs
a handoff image built with GuestWiz and about 8 GiB of available RAM.
Use a combined DVD with `intel_media=efi-dvd-v1` for generic Intel EFI
media. Older GuestWiz builds require Sierra recovery. Leave KernelWiz handoff enabled.
Choose **Stop session** to stop both guests and return to ShellWiz.
Windows and generic Intel EFI can use [KVM acceleration](guestwiz/README.md#accelerate-windows-inside-linux).
Sierra uses software CPU emulation. For individual application windows
choose one of the prepared Windows previews below.

For a compatible kit, enable the [local QEMU display](guestwiz/README.md#open-windows-apps-in-qemus-own-window)
to use the VM's own VGA screen, keyboard and mouse. The GuestWiz app
command accepts `--local-display`. Updated kits can show approved Mac windows
in this same QEMU window alongside prepared Windows apps. Only the Mac
window port is connected. Older kits use VMWiz for this combination.

An unreleased handoff image built with [DVD discovery](guestwiz/README.md#read-the-installers-from-the-boot-dvd)
uses just the combined ISO for **Boot both in Linux**. The launcher prints
**OsWiz will read both installers from the boot DVD**. SetupWiz then shows
the percentage verified before the first video frames arrive. Allow time
for one complete read of both installers. The local display uses QEMU
VGA. Earlier images use host-provided read-only drives.

## Preview Windows apps

To try a new desktop or Intel image before exporting another ISO, the
[compact app preview](COMPACT-PREVIEW.md#preview-windows-apps-with-an-existing-lab)
can use a lab already prepared for the exact Tiny11 disc and tools.
The builder lets you choose the original registered build and mounts its
disk and firmware variables read-only. Use the VM library for initial
preparation.

New handoff images and the updated VMWiz viewer open ShellWiz at
1920 × 1080. Older media retain their original resolution.
Kits with `OSWIZ_HANDOFF_PREVIEW=1` start with **Boot KernelWiz and hand
off to Linux** checked. This [accelerated boot](windows/HANDOFF.md) uses the
pinned handoff CD and a separate, temporary Windows session. Choosing WSL2
turns this option off. Clearing both restores the nested desktop. The boot
mode of a new combined installer comes from its own verified base CD.

For a [live Sierra console beside individual Windows apps](windows/HANDOFF.md#view-sierra-startup-beside-windows-apps),
select a handoff build containing the supported Intel Sierra recovery disc
and Tiny11. Leave **Boot KernelWiz and hand off to Linux** checked and choose
**Sierra + Windows apps**. Read the offline lab notice. When ShellWiz opens,
select a Windows app to prepare Windows on first use. The preview disk is
kept for subsequent boots. App session changes are temporary. Sierra has
no installation disk or network. Its window shows restore startup.

The equivalent command uses the selected ISO digest twice. A fresh
deployment must use the same path and hash for both sources. A separate
recovery build can be paired only with an existing preview, the same
Tiny11 DVD and the same verified handoff desktop.

```powershell
python -B media/vm_library.py --preview-apps $build --handoff --on-demand --intel-recovery $build
```

To open the build picker directly with the kit environment set, run
`python -B media/vm_library.py --picker`. In a kit with
`OSWIZ_FAST_PREVIEW=1`, **Use WSL2 GPU for previews** switches the
Windows and combined app previews to [the GPU desktop](windows/FAST.md).
The checkbox starts off. It leaves the installer, Intel EFI tests and
saved VMs on their regular boot paths. GPU previews start Windows on
demand and reuse an existing prepared copy only for the exact build and
tools hashes. The picker never creates that copy automatically.
For background startup, see [Start Windows in the background](windows/FAST.md#start-windows-in-the-background).

In **Test in VM**, select any registered Tiny11 build and choose **Preview
Windows apps**. No saved Windows installation is required. On first use,
confirm creation of a separate sparse 64 GiB Windows lab disk from the
original combined ISO. Allow room for the disk to grow. Preparation and
first launch can take several minutes. Keep the terminal open.

Windows Audit Mode signs in automatically as the built-in Administrator
only in a temporary guest with no network. Use synthetic data only. The
preview uses no personal profiles and leaves existing installations alone.
Guest changes are discarded after each preview. The lab disk stays under
`Preview-<full ISO SHA-256>-<full tools SHA-256>` in the private library.
An older `Preview-<full ISO SHA-256>` disk can still launch with its
original tools CD. Changing tools requires a new lab disk because the
Windows first-boot profile checks the enrolled tools before starting them.
The launcher leaves earlier previews and saved installations in place.
If preparation stops before `state.json` exists, the launcher refuses to
overwrite that directory.

Choose **Windows + Mac apps…** to view selected Mac windows in the same
ShellWiz session. The Windows preview still runs offline and discards all
Windows changes. Mac windows default to view only. For the optional
**Request Mac button access** checkbox, follow the
[dedicated button guide](macos/transport/BUTTONS.md). Buttons can change
data on the Mac. Ordinary viewing uses a separate [one-use Mac feed](macos/transport/README.md)
and passes only window pixels and geometry to Linux. Wait for the
viewer-ready message in the terminal before sharing on the Mac.
Choose **View Mac apps…** on the media builder itself to open a diskless
desktop with no Windows build or installation.

The CLI command below authorizes preparation and launch without a second
prompt. Append `--mac` only with a dedicated WZM1 binary pipe on stdin.
The preview rejects full console input and always uses a temporary disk.

```powershell
python -B media/vm_library.py --preview-apps $trustedHash
```

`--apps $trustedHash --temporary` starts from your existing
saved Windows installation and requires its usual sign-in. It discards
session changes but still exposes the saved profiles to that guest.

## Create and test

1. Choose a [regular Tiny11 DVD and its matching report](windows/slim/TINY11.md).
   Leave the standard Windows fields empty. The automatic path checks the
   English US image at index 1. Prepare the DVD before assembly. No
   servicing or Windows installation runs on the PC in this step.
2. Optionally select a trusted Mac Virtualization restore IPSW with its
   expected SHA-256. Select **Require both installers** to reject a missing
   input. Choose a new ISO file on a fixed local drive.
3. Choose **Create ISO**. With `OSWIZ_NATIVE_PACK=1` and
   `OSWIZ_OPTICAL_LAYOUT=python`, the Windows Tiny11 packer uses pycdlib
   (tested with 1.22.0) to write the bootable CD without WSL. It checks the
   GRUB boot image and its address in the boot catalog after assembly.
   The default optical layout still uses xorriso in WSL. Both paths check each payload and the whole image,
   publish a new file, then register it. The picker can also reopen
   earlier builds after the builder restarts. A completed build never
   starts a VM on its own.
4. Choose **Test in VM**. Confirm the image name and VM directory in the
   picker. With **Boot installer in VM**, the launcher rechecks the disc.
   Choose **Preview only** in SetupWiz for a diskless DVD boot. Choose
   **Install on a new saved disk** to [deploy Windows](windows/deploy_new.md)
   to a separate sparse 64 GiB VM disk. Allow room for the disk to grow.
   Review the registered owner, regional format, keyboard and time zone.
   Only **Start installation** commits the new disk.
5. The deployment preview is read-only. The steps count observed stages
   from the guest. The final step confirms a display from the disk boot.
   Windows can still be starting. Open **Windows controls** for first-run
   prompts. Account creation, legal terms and sign-in stay in the guest.
   Return with F12 or **Back to setup**. Shut down Windows before closing
   the VM. Leave the launch terminal open.
6. **Resume VM** uses the small trusted desktop CD and existing firmware
   and disk. **Test installed apps** is a [separate experiment](windows/installed_apps.md)
   after Windows first-run setup. It opens the **Windows apps** panel
   inside ShellWiz. Sign in through **Windows controls** and run
   `SHOWAPPS.CMD` from the tools CD. Choose **L**, keep the provider open
   and press F12 to return. Open Notepad or Character Map from ShellWiz.
   To use a disposable overlay, check **Discard Windows changes after
   this app test** before starting. This checkbox applies only to
   **Test installed apps**. **Resume VM** always writes to the saved disk.
   A saved disk records
   allocation only. If installation
   failed, keep the state for diagnosis. The launcher refuses to redeploy
   into an existing directory.

## Optional Mac

If the image contains Apple restore media, a compatible Apple silicon Mac
can host the Mac VM. Prepare the [host](macos/host/README.md) and its
[one-use offer](macos/installer_link/README.md) on that Mac. With the
same IPSW selected in the builder, use **Boot with Mac preview**. Enter
the already verified SSH alias and one-use ID. Confirm the restore locally
on the Mac after SetupWiz is watching. Only approved restore events and
images flow to SetupWiz. Closing the preview does not shut down the Mac.

After guest setup, start the [Mac app offer](macos/transport/README.md).
Select a saved build and enable **Show approved Mac windows during the
app test**. Choose **Test installed apps**. Enter the verified Mac SSH
alias and private one-use window ID. The Mac must already be running.
Its approved windows are view-only. A stopped feeder leaves the Windows
session running. A separate [QEMU display pipe](macos/CONSOLE.md) can
also show a whole Intel guest. Neither viewing mode requires an IPSW in
the selected build. The restore preview still requires one.

## Configure a private Windows kit

Keep the source layout with `media` under the kit root. Provide the
pinned `OsWiz.iso` desktop, `firmware` directory, `Advanced\Deployment`
driver set and `STAGE.EXE` guest helper, and `Advanced\OsWiz-Tools.iso`
for the app experiment. Never run the deployment helper on the host.

Set `QEMU` to the verified WHPX-capable executable. Set `TEMP` and `TMP`
to a short private local path for the console sockets. Use the existing
WSL build prerequisites and `OSWIZ_NATIVE_PACK=1`. Supply trusted digests
in `OSWIZ_BASE_SHA256`, `OSWIZ_HELPER_SHA256` and `OSWIZ_TOOLS_SHA256`.
Set `OSWIZ_VM_LIBRARY` to an absolute, new local directory under a
trusted existing parent. The tool creates a private directory with
restricted permissions. Use the same settings for each launch.

```powershell
python -B media/builder.py
python -B media/vm_library.py --list
python -B media/vm_library.py --register $existingIso --iso-sha256 $trustedHash
python -B media/vm_library.py --boot $trustedHash
python -B media/vm_library.py --apps $trustedHash
```

Run each command as needed. For a trusted local pipe add `--mac` to
`--boot` for restore monitoring or to `--apps` for the separate window
protocol. The picker uses a dedicated pipe for a one-use restore session.
It never stores the SSH alias or session ID in a build record.

Records contain only a local ISO path and the image and payload digests.
Each VM directory is derived from the full ISO digest. The launcher obtains
the helper, firmware, tools, and command paths from the kit. It checks
the disk and firmware identities again on resume. A missing original ISO
is acceptable after enrollment. Registration errors leave the published
ISO intact. Register it with its trusted digest after fixing the reported
problem.

### Experimental Windows apps managed by Linux

An updated [GuestWiz desktop](guestwiz/README.md#run-an-existing-windows-preview-in-linux)
can use `--preview-apps` with `--handoff --preload --linux-apps`. Start
with an existing offline preview. The launcher checks its enrollment
and holds the lock while Linux uses a RAM snapshot. Add `--warm` for
an existing prepared copy and `--intel-recovery` with a compatible
combined disc digest to start Sierra inside the same Linux VM.
To view applications from a running Mac session alongside this Windows
preview, choose **Windows in Linux + Mac windows…**. See the [one-use
connection instructions](guestwiz/README.md#show-selected-mac-windows-beside-windows-apps).
The Mac feed uses the viewer otherwise reserved for local Sierra.

For a local 1080p session, enable the QEMU window and check that the
confirmation names QEMU. Older kits offer VMWiz for viewing. To press
a button in an approved Mac window, follow the [button session guide](macos/transport/BUTTONS.md)
and select **Request Mac button access** before launching. The picker
requires separate confirmation for Windows startup and button access.
If the kit cannot display Mac windows locally, the button request stops.
To use VMWiz instead, deselect the QEMU window and request access again.
The ordinary window offer and the library's `--mac` option remain view only.
On a KVM-enabled build check **Session log** for the selected Windows
accelerator. If KVM is unavailable, software emulation may take over
20 minutes. The separate host-managed preview is also available.

The launcher currently depends on the Windows host, WHPX and the kit.
Booting the ISO alone on a laptop does not provide orchestration for the
companion VMs. Keep media, VM state and captured frames out of Git.
