# Boot an Intel EFI disc inside OsWiz

Choose **Test both discs** in the [VM library](../VM-LIBRARY.md) to watch the
Windows DVD and a second EFI disc start together. For a single movable ShellWiz
window choose **Test Intel ISO**. Both actions are offline, view only and
diskless. Close the outer VM window to stop the session.

The [Sierra recovery test](RECOVERY.md) reached the Windows 11 language
picker alongside real Intel restore startup logs. For a live single-user
shell and keyboard control in both guests, use the separate
[compact preview](../COMPACT-PREVIEW.md#optional-sierra-recovery-shell).
The earlier Rust
**Synthetic media** fixture remains available to exercise firmware and
live video without an Apple image. Both appear under the Intel EFI label.
A generic Intel EFI ISO may stop at firmware or require hardware we do not
provide. Treat the guest display as untrusted. Only boot images you trust.

## Prepare a private image on Windows

1. Use a current ShellWiz desktop base with SetupWiz, the local EFI viewer and
   the trusted OVMF pair from the kit. The launcher needs Python, pycdlib,
   QEMU with WHPX and a private temp directory with a short local path.
2. In **Create installer ISO**, leave the standard Windows fields empty.
   Provide the reviewed English x64 Tiny11 DVD and its matching builder
   report. Select a local `.iso` in **Mac IPSW, ISO or DMG** and enter its
   trusted SHA-256. A configured kit also accepts the
   [original Sierra DMG](RECOVERY.md) with its fixed digest. Choose an
   unused output path. Keep the originals.
3. Build the image. Select the new digest in **Test in VM**. Confirm the
   diskless test. The first boot of the emulated desktop may take minutes.
   **Boot installer in VM** and **Preview Windows apps** have separate
   Windows disk workflows. This preview does not install either system.

For an Apple silicon restore, use an `.ipsw` instead and the
[Mac companion](host/README.md) on a compatible Mac. One build has one
second slot. A virtual disk, DMG, recovery package and IPSW cannot be used
as an Intel optical disc by changing the filename.

The native builder accepts the following PowerShell invocation. Supply the
variables from your own files and trusted digests. The final command takes
the SHA-256 of the completed outer ISO printed by the builder.

```powershell
$env:OSWIZ_NATIVE_PACK = '1'
$env:OSWIZ_OPTICAL_LAYOUT = 'python'
$env:OSWIZ_VM_LIBRARY = $privateLibrary
python -B media/builder.py --base-iso $base --base-sha256 $basePin `
  --tiny11-iso $dvd --tiny11-report $report --require-all `
  --intel-iso $efi --intel-sha256 $efiPin --output $output
python -B media/vm_library.py --test-intel $combinedPin --with-windows
```

Omit `--with-windows` for the standalone window. The media builder checks
ISO 9660 and a bounded El Torito EFI no-emulation boot catalog. These
checks do not identify the operating system or even establish the CPU
architecture of the payload. On launch the host rechecks the combined
digest and payloads, verifies the boot profile, and opens separate
read-only ranges of the same file. Each QEMU process gets a private copy
of its UEFI variables. The Intel VM has no network, installation disk,
shared folders or host input. The Sierra profile also attaches a verified
optical volume inside its own ISO. Its guest loader runs under OVMF.

## How the windows arrive

### Linux-managed optical guests

An AHCI handoff image built with the updated GuestWiz advertises
`intel_media=efi-dvd-v1`. Build the combined ISO using the native Python
layout. In this mode one outer VM boots KernelWiz and hands the desktop
to Linux. The following command uses the selected build's three verified
digests and the local 1920 × 1080 QEMU window.

```powershell
python -B media/windows/intel_preview.py --linux-guests --local-display `
  --iso $output --iso-sha256 $combinedPin --dvd-sha256 $dvdPin --intel-sha256 $efiPin
```

GuestWiz validates the catalog and installer extents inside Linux before
launch. Tiny11 receives only its read-only DVD. A generic EFI guest
receives only the Intel ISO. Each has separate firmware variables, a
separate Linux account and no network adapter. Windows has exclusive
access to KVM when available. Intel EFI uses software emulation to avoid
[concurrent nested KVM faults](../../docs/research/nested-kvm-fault.md). Inspect
the two `OW_LINUX_GUEST_RUNNING` records to check actual acceleration.
`OW_LINUX_DUAL_VIDEO` reports connected displays. Inspect both screens
before reporting a successful operating system boot.

The Sierra recovery profile still uses its pinned second volume and
the Penryn software CPU. A malformed recovery disc cannot substitute
an arbitrary partition. A generic EFI disc can also supply the Intel
display beside a prepared Windows VM when the updated desktop reads
the disc over AHCI. Only the Windows app VM has a writable overlay.

### Host-managed optical guests

KernelWiz hands off to Linux with ShellWiz. The handoff image uses WHPX
and the older desktop image uses TCG. The Windows host launches separate
VMs for Tiny11 and the Intel disc. Tiny11 and generic EFI media use WHPX.
The pinned Sierra profile uses TCG CPU emulation. In the paired preview
the host waits for a read-only request from SetupWiz before starting
either guest. Closing SetupWiz or choosing **Stop session** ends both
child VMs while leaving the Linux desktop running. The in-guest SetupWiz
receives only their pixels and local progress messages over the private
console. Its exact `OWS1` profile byte `0x82` requests a diskless preview.
The second feed reuses the bounded PNG decoder and its independent frame
acknowledgement. Acknowledging both displays completes the connection
checks. The progress bar does not measure OS installation.

In the standalone mode the first local viewer packet starts with `WZE1`.
Subsequent `WZM1` records can only update the same display. The viewer
uses the shared Wiz header, identifies this as **Intel EFI · Read only**
and never enables the Mac button channel. Guest windows drawn inside
a framebuffer keep their own controls. This path does not export individual
applications. See [the Mac app protocol](../integration/macwindows/README.md)
for the separate app capture path.

## Reproduce the firmware check

From a fresh output directory in PowerShell, run
`& "$repo/media/macos/efi_fixture/build.ps1"`. It uses Rust with the
`x86_64-pc-windows-msvc` target installed, rust-lld and Python with pycdlib.
The [small Rust executable](efi_fixture/main.rs) disables the firmware
watchdog, prints **OsWiz EFI test** and **Synthetic media**, then waits.
The [disc generator](efi_fixture/make.py) reads back the catalog, FAT
chain and x64 EFI program and prints the ISO digest. Use that digest for
this local test only. Optical timestamps can differ across builds.
Keep generated media outside source control.
