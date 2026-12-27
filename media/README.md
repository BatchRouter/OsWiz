# OsWiz boot media

**KernelWiz remains the first OS kernel.** A BIOS CD starts GRUB, which loads the Rust KernelWiz monitor and one data module. KernelWiz checks SVM and nested paging, runs an I/O probe, checks the guest memory boundary, owns the display and input devices, and starts a RAM-only Linux guest. Linux runs the real ShellWiz session. The monitor continues to handle I/O each time the guest presents a frame or polls for input.

This is a one-CPU QEMU TCG experiment. It requires the simulated AMD CPU and deliberately refuses hardware it has not verified. Do not write it to a laptop drive. Host GPU acceleration, durable user storage, hardware isolation and native game performance are outside this result. The monitor lends the emulated PIC, timer and CMOS to the sole guest. Use only trusted lab payloads. Treat the guest-root desktop and unencrypted local display channels as a single trust domain.

## What was observed

| Experiment | Observation | Remaining gap |
| --- | --- | --- |
| BIOS CD with a small Linux archive | KernelWiz ran the SVM probes, started Linux and observed a user ELF exit successfully | One vCPU, software CPU |
| Desktop CD | Real ShellWiz wallpaper, taskbar, Start menu and widgets in an outer QEMU screen capture | Software rendering, partial keyboard support and slow first render |
| Companion Windows VM | Windows 11 Enterprise LTSC 2024 Evaluation Setup appeared as a movable viewer window on ShellWiz. It reached Microsoft's license screen after about seven minutes. No terms were accepted | The Windows CPU and virtual disk belong to a second QEMU process. No finished Windows installation, guest cleanup, game or per-app session was demonstrated |
| Windows media | The private builder accepted a 5,112,850,432-byte ISO plus a separate answer volume | Setup reads the original medium through a separate runner. The desktop cannot mount the outer CD yet |
| macOS | Tested structural inspection of synthetic restore manifests and an isolated viewer connection | No real Mac restore, Apple hardware, native boot or Mac app test |

The companion test used the earlier PR 123 ShellWiz build, no credentials and new blank VM state. A newer hosted build and the upstream FileWiz executable are available for the desktop profile. See [the desktop inputs](desktop/README.md). [Windows app launchers](integration/README.md) remain disabled without an explicitly configured RemoteApp service. Start menu entries are not evidence of running Windows apps.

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

The launcher attaches one read-only virtual CD. No network, physical devices, host directories or writable system disks are attached to the desktop. On TCG allow several minutes for boot and rendering. Press the Windows key to open Start. Close the outer VM window to discard this desktop. The Windows companion has its own lifecycle. A setup probe terminates at the configured deadline. Shut down a persistent companion normally in its own OS.

## Add original user media

Use a trusted base ISO and independently verified input digests. Omit either optional image and its corresponding hash to leave that companion absent. `--require-all` rejects missing inputs. Use only regular files in a private directory. Keep them unchanged during authoring. Use the resulting disc locally. The builder does not download OS images, accept licenses, run the installers, or publish their contents.

```sh
python3 -B media/make.py --base-iso "$BASE" --base-sha256 "$BASE_SHA" \
  --windows-iso "$WINDOWS" --windows-sha256 "$WIN_SHA" --image-index 1 --locale en-US \
  --macos-image "$RESTORE" --macos-sha256 "$MAC_SHA" --require-all \
  --output "$OUT/Private.iso"
```

The ISO contains `/manifest.json` and the boot files, plus optional `/windows/setup.iso`, `/windows/answer.img` and `/macos/restore.ipsw`. The format uses ISO 9660 level 3 multi-extent files for large images. The answer file lives inside a nonbootable disk image. Never put it in a physical installer. Its partition choices apply to disk zero inside the isolated Windows guest only. `--stock` omits the optional four-app cleanup. The builder does not strip system services or modify install.wim.

Use the original Windows ISO directly or extract it in a fresh private directory and compare its digest to the original before use.

```sh
xorriso -osirrox on -indev "$OUT/Private.iso" -extract /windows/setup.iso "$OUT/extracted.iso"
sha256sum "$OUT/extracted.iso"
```

For the display test, build with the TigerVNC option and run [the Windows helper](windows/README.md) in a second terminal. The test guest uses OVMF, a software TPM, a private sparse file and a local Unix socket. A bounded probe is for inspection only. Never proceed with a real installation in a timed probe.

```sh
python3 -B media/windows/guest.py --install --iso "$WINDOWS" --sha256 "$WIN_SHA" \
  --ovmf "$OVMF" --state "$OUT/probe" --vnc-socket --probe-seconds 1200
# In another terminal, with the same OUT value, once screen.sock exists
python3 -B media/boot.py "$OUT/OsWiz.iso" --windows-socket "$OUT/probe/screen.sock"
```

Windows executes in a companion process while KernelWiz runs the Linux desktop. The Linux viewer speaks RFB to a guest Unix socket. A small guest process passes bounded buffers to KernelWiz, which forwards them over its port-zero [VirtIO console](https://docs.oasis-open.org/virtio/virtio/v1.2/virtio-v1.2.html). A one-connection helper joins this to the private Windows display socket. No TCP listener or clipboard bridge is needed. The viewer can scroll when the remote desktop is larger than its window.

For macOS, the inspector checks a restore archive for a VirtualMac target. See [Mac provisioning](macos/README.md) and [Apple's VM sample](https://developer.apple.com/documentation/virtualization/running-macos-in-a-virtual-machine-on-apple-silicon). The sample uses a compatible Apple silicon Mac. Carrying the image on the disc cannot make it executable on this x86-64 monitor.

## Kernel and test details

The media feature reserves 32–352 MiB for the relocated module, control pages at 384 MiB, a 1152×720 display buffer at 400 MiB and two separate console queues at 408 and 410 MiB. Linux gets 1,472 MiB starting at 512 MiB. The guard probe faults at guest physical 0x5c000000. The Linux link requests a narrow set of virtual I/O ports and passes a page-aligned user address. While the vCPU is suspended, KernelWiz checks guest page-table permissions and backing bounds. The legacy VirtIO device uses monitor-owned buffers. Guest-supplied pointers are never device addresses.

The input path supports basic US characters, navigation, common shortcuts and two pointer buttons. It does not forward every modifier transition. The display link copies whole frames and presents changed regions. TCG can be slow even while the desktop appears idle. The app session runs as root in this disposable lab. There is no untrusted guest boundary.

```sh
for path in media media/macos media/windows media/integration; do
  python3 -B -m unittest discover -s "$path"
done
```

`--check` validates serial evidence in order and requires a displayed frame. The desktop also checks that the X server can see both ShellWiz windows and a nonblank frame. A manual screen capture and interaction check still matter. The separate [monitor lab](../docs/monitor-lab.md) covers the original small guest and storage probes.
