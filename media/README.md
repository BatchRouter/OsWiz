# OsWiz boot media

[Preview without saving](COMPACT-PREVIEW.md) tests Tiny11 and Intel EFI
media on the Linux desktop in a single 1080p Windows-hosted VM. It can
reuse a previous combined ISO without writing another full copy.

[Create an ISO and boot SetupWiz](setupwiz/README.md). The Linux installer
runs inside ShellWiz. It displays Windows Setup, with optional controls and
a [restartable Windows disk](windows/setup_state.md). The WHPX lab runs
Windows in a separate guest on the host. The Mac image on the disc requires
an [Apple silicon host](macos/host/README.md) for restore. A local pipe can
carry restore events and optional view-only video to the installer.

The [VM library](VM-LIBRARY.md) now offers **Test installed apps** after
setup. The Windows session panel runs inside ShellWiz. A second channel
delivers app windows, and a third can receive selected Mac windows. Use
the [guest tools guide](windows/installed_apps.md) for the manual sign-in
and app selection steps. The [diskless diagnostic](windows/setup_diagnostic.md)
can exercise the same Linux renderer and panel before Windows sign-in.

The separate PC tool, `builder.py`, only packages media. On Windows set
`OSWIZ_NATIVE_PACK=1` for Tiny11 builds to verify and copy large payloads
directly on the PC. WSL still supplies xorriso and the bootable layout.
Use a new output name on local NTFS. The builder checks the Tiny11 report,
copies the selected IPSW or reuses the pinned source's IPSW, then verifies
the payloads and publishes the completed ISO with a hard link. It needs
space for the entire new disc. Source images remain unchanged.

**KernelWiz remains the first OS kernel.** A BIOS CD starts GRUB, which loads the Rust KernelWiz monitor and one data module. KernelWiz checks SVM and nested paging, runs an I/O probe, checks the guest memory boundary, owns the display and input devices, and starts a RAM-only Linux guest. Linux runs the real ShellWiz session. The monitor continues to handle I/O each time the guest presents a frame or polls for input.

This is a one-CPU QEMU TCG experiment. It requires the simulated AMD CPU and deliberately refuses hardware it has not verified. Do not write it to a laptop drive. Host GPU acceleration, durable user storage, hardware isolation and native game performance are outside this result. The monitor lends the emulated PIC, timer and CMOS to the sole guest. Use only trusted lab payloads. Treat the guest-root desktop and unencrypted local display channels as a single trust domain.

The separate [firmware and optical lab](../docs/firmware-dvd.md) supports a second desktop base for the same builder. It reads a Windows EFI loader in KernelWiz and returns to ShellWiz. The [plain firmware lab](../docs/efi-reader.md) can also load or start the Windows DVD bootstrap inside KernelWiz and return to the desktop after its prompt. Choose the ordinary base for the companion preview below.

## What was observed

The [separate Windows controls demo](integration/CONTROLS.md) tests typing,
selection, moving and closing individual windows on the real ShellWiz desktop.
The host Windows PC supplies the two controls. It does not boot a Windows guest.

| Experiment | Observation | Remaining gap |
| --- | --- | --- |
| Tiny11 deployment on WHPX | SetupWiz applied an English x64 image to a new virtual disk and reached Windows first-run setup. A disposable overlay resumed the disk inside ShellWiz and shut down through the session panel. | No personal account, completed sign-in or game test |
| Three display channels | In one ShellWiz session, two Windows PE Notepads accepted different text and closed independently. The Mac viewer replayed a separate synthetic Swift sequence. | Live Mac app capture and signed-in Windows app publishing remain unverified |
| BIOS CD with a small Linux archive | KernelWiz ran the SVM probes, started Linux and observed a user ELF exit successfully | One vCPU, software CPU |
| Desktop CD | Real ShellWiz wallpaper, taskbar, Start menu and widgets in an outer QEMU screen capture | Software rendering, partial keyboard support and slow first render |
| Companion Windows VM | Windows 11 Enterprise LTSC 2024 Evaluation Setup appeared as a movable viewer window on ShellWiz. It reached Microsoft's license screen after about seven minutes. No terms were accepted | The Windows CPU and virtual disk belong to a second QEMU process. No finished Windows installation, guest cleanup, game or per-app session was demonstrated |
| Windows media | The launcher found a 5,112,850,432-byte DVD and a 1,474,560-byte answer image on the same disc as KernelWiz. Setup read the disc and reached its license page | The host supplies the read-only slice. KernelWiz does not own the Windows vCPU or install disk |
| macOS | The inspector read an actual VirtualMac2,1 build manifest. A synthetic VNC peer negotiated authentication through a second console during Windows Setup | No real Mac SSH connection, macOS boot, login or Mac application tested |

The integrated display test used the [hosted ShellWiz preview](desktop/README.md) with standalone FileWiz and disposable Windows state. No passwords were entered. Both companion shortcuts show whole desktops. The separate [RemoteApp overlay](integration/README.md) still requires a compatible, explicitly configured Windows service for individual app windows.

## Build and boot

Use a private Ubuntu 24.04 x86-64 lab, Rust with `x86_64-unknown-none`, GNU binutils, Python 3.11+, a C compiler, X11, Xtst and Xfixes development headers and libraries, QEMU, `grub-common`, `grub-pc-bin` and `xorriso`. Follow the [desktop staging instructions](desktop/README.md) first. Set `KERNEL` to the trusted Linux bzImage. This profile was tested with Ubuntu 6.8.0-163-generic, SHA-256 `fd1bce36d1f445baf7e5c93bf05c0eb33ae48889dddc099401f7c7f3a90ceb65`.

```sh
umask 077
export OUT=$(mktemp -d /var/tmp/oswiz.XXXXXXXX)
bash media/build-kernel.sh
bash media/display/build.sh "$OUT/link"
export OSWIZ_DISPLAY_OVERLAY="$OUT/link"
# For the optional companion, prepare TigerVNC first and also set OSWIZ_VIEWER_ROOT.
bash media/desktop/build.sh "$OUT/desktop.cpio.gz"
python3 -B media/make.py --kernelwiz "$OUT/media/kernelwiz.bin" \
  --linux "$KERNEL" --initrd "$OUT/desktop.cpio.gz" --output "$OUT/OsWiz.iso"
python3 -B media/boot.py "$OUT/OsWiz.iso" --check
python3 -B media/boot.py "$OUT/OsWiz.iso"
```

The launcher attaches one read-only virtual CD. No network, physical devices, host directories or writable system disks are attached to the desktop. On TCG allow several minutes for boot and rendering. Press the Windows key to open Start. Close the outer VM window to discard this desktop. The built-in setup preview ends with the desktop. Shut down a separately launched persistent companion normally in its own OS.

## Add original user media

Use a trusted base ISO and independently verified input digests. Omit either optional image and its corresponding hash to leave that companion absent. `--require-all` rejects missing inputs. Use only regular files in a private directory. Keep them unchanged during authoring. Use the resulting disc locally. The builder does not download OS images, accept licenses, run the installers, or publish their contents.

```sh
python3 -B media/make.py --base-iso "$BASE" --base-sha256 "$BASE_SHA" \
  --windows-iso "$WINDOWS" --windows-sha256 "$WIN_SHA" --image-index 1 --locale en-US \
  --macos-image "$RESTORE" --macos-sha256 "$MAC_SHA" --require-all \
  --output "$OUT/Private.iso"
```

The ISO contains `/manifest.json` and the boot files, plus optional `/windows/setup.iso`, `/windows/answer.img` and `/macos/restore.ipsw`. The format uses ISO 9660 level 3 multi-extent files for large images. The answer file lives inside a nonbootable disk image. Never put it in a physical installer. Its partition choices apply to disk zero inside the isolated Windows guest only. `--stock` omits the optional four-app cleanup. The builder does not strip system services or modify install.wim.

### Graphical builder and verification

With Tk installed, run `python3 -B media/builder.py --base-iso "$BASE" --base-sha256 "$BASE_SHA"`. On Windows, use `python` with Ubuntu-24.04 in WSL and install the authoring dependencies in that distribution. Set `OSWIZ_WSL` to use another distribution. The GUI accepts the optional inputs, their independent hashes, edition index, language and a new ISO destination. The [offline Windows tool](windows/slim/README.md) can first export one edition and remove up to four or, with the explicit `Minimal` profile, fifteen consumer packages on an authorized build host. That path has mock tests only. Use index 1 and `--stock` for the resulting single-edition media.

```sh
python3 -B media/disc.py "$OUT/Private.iso" --verify --macos-sha256 "$MAC_SHA"
```

Omit the Mac option for a Windows-only disc. Verification reads the entire payload set and checks the VirtualMac build inside any IPSW. Keep the trusted whole-ISO digest separately. The internal manifest alone cannot authenticate its own origin. The reader accepts the layout emitted here, including contiguous level 3 extents, and rejects ambiguous or fragmented files. It never mounts an image or opens a physical device.

### Refresh the desktop on an existing combined image

For a private Tiny11 build, use the [Tiny11 import procedure](windows/slim/TINY11.md).
That explicit option replaces the Windows installer and removes the separate
answer volume. The ordinary desktop refresh below keeps the installers.

Use a trusted existing combined ISO and the new desktop-only ShellWiz base. Supply both whole-image hashes. Keep the two input files unchanged. Choose a new ISO on a private volume with hard link support and enough free space for another combined image and two copies of the desktop. For the graphical picker use `media/builder.py --refresh` with the same base arguments and omit `--output`.

```sh
python3 -B media/builder.py --refresh --source "$ORIGINAL" --source-sha256 "$ORIGINAL_SHA" \
  --base-iso "$BASE" --base-sha256 "$BASE_SHA" --output "$OUT/Updated.iso"
python3 -B media/boot.py "$OUT/Updated.iso" --check
```

The [refresher](refresh.py) replaces the monitor, Linux desktop and GRUB menu and uses [xorriso boot image replay](https://scdbackup.sourceforge.net/man_1_xorriso.html). It checks the answer volume against the selected Windows settings and keeps each installer digest. It verifies all listed files and the embedded Mac manifest before publishing a new file without overwriting an existing one. Record the new whole-image hash. A refresh never changes the guest disks or installs an operating system.

For a persistent guest see [Windows waiting for the ShellWiz viewer](windows/README.md#open-persistent-windows-from-shellwiz) or [Mac setup on Apple silicon](macos/host/README.md#launch-from-a-combined-oswiz-iso). Both paths still need interactive setup.

### Preview Windows Setup from the same disc

Build with the viewer and use a Linux host with [Windows runner dependencies](windows/README.md). Provide the independently verified Windows DVD hash and a directory containing the matching OVMF pair.

```sh
python3 -B media/boot.py "$OUT/Private.iso" --setup-preview \
  --windows-sha256 "$WIN_SHA" --ovmf "$OVMF"
```

The launcher waits for the Linux startup marker, then starts a second QEMU process with a software TPM and fresh sparse disk. The Windows runner verifies the original DVD range on the same descriptor QEMU inherits. QEMU sees just that range through its [raw block driver](https://www.qemu.org/docs/master/interop/qemu-qmp-ref.html). The helper also compares the small packaged answer image against the supported profile. No second 5 GB installer copy is needed. The preview sends F9 only during early DVD boot. Stop at the license page. Close the outer VM window to discard the preview. For a persistent installation, use the separate explicit [install command](windows/README.md) with a new state directory and decide the license terms inside Setup.

### Connect companion displays

Use `--windows-socket "$STATE/screen.sock"` instead of the preview for a running local Windows companion. For macOS, transfer the private ISO to a compatible Apple silicon Mac or export a verified IPSW. Build and use the [Mac host helper](macos/host/README.md) there, then configure the [Mac guest's screen sharing and host SSH](macos/README.md).

```sh
python3 -B media/disc.py "$OUT/Private.iso" --export-macos "$OUT/Restore.ipsw" --macos-sha256 "$MAC_SHA"
python3 -B media/boot.py "$OUT/Private.iso" --windows-socket "$STATE/screen.sock" \
  --macos-ssh operator@mac.example 192.168.64.5
```

The SSH option uses an existing verified host key and private guest address. Alternatively pass `--macos-socket` with an existing user-owned Unix socket in a private directory. Either display is optional. Only the Linux host needs SSH access. The nested Linux guest has no network interface.

Windows opens automatically. Open the macOS shortcut once its guest is available. If double-click timing is difficult under TCG, right-click the icon and select **Open**. Each viewer receives one connection per desktop boot. After closing a viewer, restart the desktop to reconnect. The protocol is RFB via independent port-zero [VirtIO consoles](https://docs.oasis-open.org/virtio/virtio/v1.2/virtio-v1.2.html). No TCP listener or clipboard bridge is added to the test PC. VNC authentication alone provides no encrypted display transport. Use only a trusted, isolated test environment.

## Kernel and test details

The media feature reserves 32–352 MiB for the relocated module, control pages at 384 MiB, a 1152×720 display buffer at 400 MiB and Windows receive and transmit queues at 408 and 410 MiB and Mac queues at 412 and 414 MiB. Linux gets 1,472 MiB starting at 512 MiB. The guard probe faults at guest physical 0x5c000000. The Linux link requests a narrow set of virtual I/O ports and passes a page-aligned user address. While the vCPU is suspended, KernelWiz checks guest page-table permissions and backing bounds. The legacy VirtIO device uses monitor-owned buffers. Guest-supplied pointers are never device addresses.

The input path supports basic US characters, navigation, common shortcuts and two pointer buttons. It does not forward every modifier transition. The display link copies whole frames and presents changed regions. TCG can be slow even while the desktop appears idle. The app session runs as root in this disposable lab. There is no untrusted guest boundary.

```sh
for path in media media/macos media/windows media/integration; do
  python3 -B -m unittest discover -s "$path"
done
```

`--check` validates serial evidence in order and requires a displayed frame. The desktop also checks that the X server can see both ShellWiz windows and a nonblank frame. A manual screen capture and interaction check still matter. The separate [monitor lab](../docs/monitor-lab.md) covers the original small guest and storage probes.

## Manual hosted checks

The [media workflow](../.github/workflows/media-checks.yml) uses GitHub-hosted Linux, Windows and Apple silicon runners. It runs only on manual dispatch. The Mac job compiles and verifies the local signature with the Apple SDK and checks invalid input. No job boots guest operating systems, fetches installers, services a real image or publishes artifacts.

[GitHub requires the workflow on the default branch](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_dispatch) before manual dispatch is available. Review [private repository usage](https://docs.github.com/en/billing/concepts/product-billing/github-actions) before starting a run. From the repository root, use `gh workflow run media-checks.yml --ref dev` once merged. Native macOS installation and testing on an eligible Mac remain separate.
