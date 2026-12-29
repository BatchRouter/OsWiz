# Preview a disc and optionally save it

Try a new OsWiz desktop with your Tiny11 and Intel EFI installers before
saving another large ISO. The builder opens one 1920 × 1080 QEMU window.
KernelWiz hands off to Linux, which runs ShellWiz, SetupWiz and both guest
processes. This test has no installation disk, shared folder or guest
network. Both discs stay read-only. Once the displays connect, choose
**Windows controls** or **Intel EFI controls** to interact with that
guest. F12 returns to the pair. The overview sends no input. Older
desktop images may only offer **View Intel EFI** or two passive displays.
**Setup log** shows recognized Sierra boot messages on updated DVDs. A
loader message alone does not establish that Recovery started.

## Start a preview

Use a Windows kit with WHPX, QEMU with SDL, Python 3.11 or newer,
pycdlib and a trusted [desktop with DVD discovery](guestwiz/README.md#read-the-installers-from-the-boot-dvd)
and local VGA. Set `QEMU` to the trusted QEMU executable or have it on
your path. For a diskless pair, the launcher checks available RAM and
commit capacity before starting. Allow 10 GiB free for a 7.5 GiB outer
VM and 2.5 GiB of host headroom. The two installers receive 2 GiB each.
A 6 GiB trial reached the Sierra prompt but Windows blue-screened and
reset. The cause remains unknown. The launcher does not automatically
reduce memory when the host is busy. Use short
absolute ASCII paths on a fixed local drive, including a private temporary
directory. Keep all source files in place. Close other programs writing
to them. To use the same ISO library as CI, run
`python -m pip install --only-binary=:all: --require-hashes -r media/requirements-preview.txt`
in your build environment from the repository root.

- **Existing disc** — Open the builder with `--refresh`. Select the
  previous combined Tiny11 and Intel EFI ISO and enter its original
  whole-image SHA-256. Leave both replacement fields blank. This also works
  with the tested Sierra Recovery profile inside a previous combined disc.
- **New pair** — Open the builder normally. Select the regular Tiny11
  DVD and its matching Tiny11 Builder report. Leave the standard Windows
  fields blank. Select an [Intel EFI ISO](macos/INTEL.md) in the Mac field
  and enter its trusted digest. Use **Create ISO** for conversion of the
  supported Sierra DMG or packaging an Apple silicon IPSW. An IPSW needs a
  compatible Mac for restore.

Choose **Preview without saving**. The output field is ignored.
**Video connected** records the first frame from each guest. Read the
actual screens to identify progress. **Stop session** returns to ShellWiz.
Close QEMU to release the input files. Ctrl+Alt+G releases the mouse.

## Preview Windows apps with an existing lab

Use **Preview Windows apps…** in the builder to try a new desktop or
Intel boot image with a [prepared Windows lab](VM-LIBRARY.md#preview-windows-apps).
The kit needs a local VM library, trusted preview firmware, the pinned
tools ISO and a desktop supporting apps and Intel media on its own DVD.
Allow 12 GiB of available RAM and commit capacity for the 9.5 GiB VM.

1. Select the same Tiny11 DVD used to prepare the lab, either in the
   previous disc or as part of a new pair. Leave setup answers out.
2. Select the original build from the matching labs. Check its full ISO
   digest and choose **Start preview**. Nothing is selected by default.
3. Choose a Windows app in ShellWiz. Windows automatically signs in as
   Administrator in a temporary offline session. The Intel console is
   view only. Choose **Shut down Windows** before closing QEMU.

This mode never deploys Windows, saves an ISO or commits Windows changes.
The installer pair stays on one logical DVD. The prepared disk, firmware
variables and tools remain separate, read-only host files. The launcher
checks the original enrollment and file identities, verifies the Tiny11
and tools digests and checks all four QEMU devices while paused. Enrollment
does not authenticate every byte of the prepared disk. Use a trusted lab.

## Save the DVD from a successful session

Choose a new **.iso** on a local drive with room for the entire logical
DVD plus 64 MiB. Choose **Preview and save ISO** before starting. The
optional Sierra checkboxes include the selected local loader in this
export. Use either only with the supported Sierra recovery image.

Wait for both displays, inspect the screens, choose **Stop session** and
close the QEMU window after returning to ShellWiz. Leave the builder running.
It checks the Linux verification and both clean guest exits, then writes the
same sectors to a temporary file beside the requested output. It reopens
the file, checks the manifest, payloads and whole-disc digest, and checks
the sources before publishing. It never replaces an existing destination.
Early closure leaves no export. A successful preview proves the video path
and clean stop. It does not certify either OS installation.

With a configured [VM library](VM-LIBRARY.md), the builder also registers
the saved disc. A registration failure leaves the verified ISO in place.
Use **Create ISO** for builds without a preview.

## Command line

Run from the repository root in PowerShell. Use absolute paths and
digests from a trusted source. Set `$desktop` and `$desktopHash` to
the new standalone desktop and its expected SHA-256. The examples only
verify media. Replace `--check-only` with `--boot` to start the preview.
Add `--save-after-preview $newIso` to that boot command to export it.
Optionally add `--vm-library $library` to register the result. Exit status
3 indicates a preview that ended before the export checks completed.

```powershell
$base = @("--base-iso", $desktop, "--base-sha256", $desktopHash)
python -B media/windows/quick_preview.py @base --check-only `
  --source $previousIso --source-sha256 $previousHash

python -B media/windows/quick_preview.py @base --check-only `
  --tiny11-iso $tinyDvd --tiny11-report $report `
  --intel-iso $intelIso --intel-sha256 $intelHash
```

To verify a prepared lab, set `OSWIZ_TOOLS_SHA256` to the trusted tools
digest. Supply the original registered build digest in `$build` and the
directory containing `firmware` and `Advanced` in `$kit`.

```powershell
python -B media/windows/quick_preview.py @base --check-only `
  --source $previousIso --source-sha256 $previousHash `
  --prepared-apps $build --vm-library $library --app-kit $kit
```

Replace `--check-only` with `--boot` for the interactive app preview.

## Optional Sierra recovery shell

For the [Sierra Base System](macos/RECOVERY.md#check-the-recovery-shell),
use a desktop with both controls (GuestWiz profile 178). Build the
loader with `--features recovery-console`. Keep its `recovery.efi` and
the checked `OpenHfsPlus.efi` in a separate private folder. Set
`OSWIZ_SIERRA_CONSOLE_TOOLS` to that absolute folder and
`OSWIZ_RECOVERY_CONSOLE_SHA256` to the trusted loader SHA-256.

Select **Use the Sierra recovery shell** in the builder or append
`--sierra-console` to the installer pair check or boot command.
This option works with a new pair or a combined disc. The builder
reuses the verified original partitioned volume. It rejects an unrelated
EFI disc, a mismatched loader, serial diagnostics or prepared-app mode.
Choose **Preview and save ISO** to keep this boot mode on a new disc.
**Create ISO** runs the ordinary builder and ignores preview options.

Wait for `sh-3.2#`, choose **Intel EFI controls**, type `sw_vers` and
press Enter. F12 returns to both screens. Check **Windows controls**
separately. This shell is a privileged, offline single-user session with
a read-only root. It provides no graphical macOS desktop or installation
disk. Keep the DVD private and leave the guest offline.

## Optional Sierra startup log

Build the [local Sierra tools](macos/RECOVERY.md) with the
`serial-diagnostics` Cargo feature in a separate private folder.
Point `OSWIZ_SIERRA_TOOLS` at that folder and set
`OSWIZ_RECOVERY_SHA256` to the new loader digest. Append
`--sierra-diagnostics` to the check or boot command. The source must
contain the exact supported Sierra recovery volume. A generic EFI DVD
cannot use this mode.

The preview creates a temporary EFI disc from the trusted loader and HFS
driver and maps only the verified original partitioned Base System into it.
It checks the resulting optical layout and payloads again. Neither input
image changes. The test needed about 9 MB of temporary layout files.
Open **Setup log** to see [the measured milestones](../docs/research/paired-input-and-sierra.md).
Serial output can continue after the enlarged display stops scrolling.

## Verification and limits

The normal ISO writer produces the GRUB boot image, directories, manifest
and file bytes. The preview writer compares each mapped payload sector
against the locked local source. It saves only the other bytes in a
temporary layout, capped at 16 MiB. A generated flat VMDK descriptor
maps the ranges as one optical device. It is private to the launch.
The preview accepts no external descriptor.

The ordinary disc parser verifies the resulting logical DVD. The
launcher checks the descriptor bytes, including offsets, and checks
the entire read-only block graph over QMP before releasing the CPUs.
An unexpected device, unsupported graph or changed source stops launch.
Linux independently checks the selected installers before mapping them
into the guests. The input locks last until QEMU exits. Optical timestamps
can differ across builds. The printed preview digest belongs to this run.

A synthetic test mirrored one authoring pass and compared the logical DVD
with the entire physical output byte for byte. The Windows lab tested an
existing Tiny11 and Sierra Recovery ISO with a new desktop. The logical
volume was 6,166,652,928 bytes. Its layout and descriptor used 568,320
bytes combined. This excludes the original images, runtime logs and VM RAM.
A separate test verified the individual Tiny11 and synthetic Intel EFI
inputs. The fixture establishes media handling only.

Nested KVM is experimental. A four-CPU Windows trial reached Setup and
then blue-screened. With one CPU the Linux QEMU process for Windows exited
early in one trial. A repeat showed the Windows language screen alongside
Sierra boot output at 134 seconds and again at 318 seconds from launch.
Both guests then exited cleanly on request.
Neither a static dialog nor a boot log establishes a
responsive installer. See the [research notes](../docs/research/README.md).
Keep guest images, local hashes, descriptors, logs and screenshots private.
