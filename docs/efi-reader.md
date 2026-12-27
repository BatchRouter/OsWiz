# Windows DVD handoff inside KernelWiz

KernelWiz boots first. It pauses slot 1 after the Linux guest is ready, runs the firmware and Windows DVD bootstrap in slot 2, then resumes slot 1. In the desktop build Linux runs the upstream ShellWiz session. The firmware test has no host network, writable disk, answer disk or shared folder. It never accepts license terms or starts installation.

## What ran

One simulated AMD CPU under QEMU 11.2.0 TCG on Windows ran all three stages. This measures compatibility. It gives no evidence about native speed, games, anti-cheat compatibility or hardware isolation. Use only trusted inputs. Keep the experiment in the outer disposable VM.

| Build | Verified endpoint | What remains |
| --- | --- | --- |
| [Secure Boot capable OVMF lab](firmware-dvd.md) | DXE service table CRCs and the first SMI enable read. KernelWiz parses the optional DVD independently. | Actual SMM transitions, authenticated storage and TPM support |
| `EFI_LAB=load` | Plain OVMF discovers both devices. A UEFI application opens the DVD loader, checks it, calls `LoadImage` and `UnloadImage` and returns control to Linux. | No attempt to run the loaded file in this build |
| `EFI_LAB=start` | `StartImage` enters the Windows DVD bootstrap. Its COM1 prompt is observed. No key is supplied. EFI returns `0x8000000000000012` (timeout). Linux resumes. | Windows Boot Manager beyond the prompt, Windows PE, Setup and Windows kernel boot |

The [separate Windows Setup viewer](../media/windows/README.md) reached the license page in another host VM. No Windows application windows have been exported from the KernelWiz firmware slot. The [macOS importer](../media/macos/host/IMPORT.md) can be tested with synthetic media on Linux. Native restore and display validation are still pending on Apple silicon.

## Why this worked

1. The host checks the original DVD's full SHA-256 and the EFI file's SHA-256. It attaches just the contiguous DVD extent of the private OsWiz ISO as an extra read-only optical device. No operator-selected physical disk is involved. Keep the files private and unchanged for the whole run.
2. KernelWiz independently walks El Torito and FAT, then exposes two polling legacy virtio-blk interfaces via private PCI configuration pages. The first is a generated 1.44 MB FAT12 reader volume. The second streams the entire DVD in 2,048-byte blocks. Capacity is in 512-byte sectors. Requests contain exactly three checked, disjoint descriptors. A request can only read into ordinary slot 2 RAM. The monitor bounds each transfer to a 4 MiB scratch region, rejects unsupported operations and publishes the used index last.
3. Unmodified plain OVMF boots from the first device. The volatile 528 KiB variable bank is writable in private memory. Firmware code stays read-only. This profile has no Secure Boot, SMM or persistent variable store. The separate secure profile retains its original checks. KernelWiz checks the linked UEFI tables while the app runs.
4. The [UEFI application](../experiments/efi-reader/reader.c) excludes its own volume and uses the firmware filesystem protocol to open `\EFI\BOOT\BOOTX64.EFI`. It checks the device handle of the newly loaded image. Observed file size was 1,037,120 bytes, CRC32 `8c0dba77` and loaded size 1,298,432 bytes. CRC detects a disagreement here. The independent SHA-256 pins identify the reviewed input.
5. The first attempt returned `BlInitializeLibrary failed 0xc0000185`. An independent call to `GetTime` also returned a device error. The virtual CMOS implementation had allowed a write to clear the read-only valid-time bit in register D. Preserving that bit produced a valid date and let the same loader reach its actual prompt. The clock uses a fixed date for testing. The PM timer advances per read.
6. The app logs to port `0xe9`. KernelWiz separately observes the exact COM1 prompt. The verifier requires the matching profile, file identity, nonzero reads from each device, expected return status and ordered Linux progress. An early error, an unloaded image, a lone print or a missing desktop cannot pass the prompt test. The status code 33 from QEMU denotes a completed serial experiment alone.

## Reproduce

Use the [paired lab prerequisites](paired-guests.md), GCC, GNU ld with `i386pep`, Python 3 and the plain `OVMF_CODE_4M.fd` and `OVMF_VARS_4M.fd` from Ubuntu ovmf 2024.02-2ubuntu0.10. The exact firmware pins are in [uefi.py](../media/uefi.py). Use a trusted local Windows 11 Enterprise LTSC 2024 evaluation DVD with SHA-256 `67cec5865eaa037a72ddc633a717a10a2bed50778862267223ddb9c60ef5da68` inside a private OsWiz image. No automatic download is performed. Other DVD versions are outside this test.

Set `KERNEL`, `QEMU`, `OVMF` and `COMBINED` to the Linux kernel, tested QEMU executable, firmware directory and private combined image. Use the same mode for every step. Choose `load` first or `start` to exercise the prompt.

```sh
export EFI_LAB=start
loader=7cd32d9c2b3b976b3d4546b18d8f8bbdfc7093d83220729e8b7d624a1fafa2e8
bash scripts/build-linux.sh
bash scripts/build-monitor.sh
python3 scripts/paired.py firmware --kernel "$KERNEL" \
  --monitor "out/monitor/$EFI_LAB/kernelwiz-svm.bin" --ovmf "$OVMF" \
  --reader "$EFI_LAB" --optical-iso "$COMBINED" --loader-sha256 "$loader"
```

For the desktop use an existing [real ShellWiz initramfs](../media/README.md) as `DESKTOP_INITRD`. The image below uses the original combined image as a second, read-only source so no duplicate installer archive is needed.

```sh
UEFI_PROBE=1 bash media/build-kernel.sh
python3 media/make.py --kernelwiz "out/media/uefi-probe/$EFI_LAB/kernelwiz.bin" \
  --linux "$KERNEL" --initrd "$DESKTOP_INITRD" --uefi-probe "$OVMF" \
  --reader "$EFI_LAB" --output "$EFI_LAB.iso"
python3 media/boot.py "$EFI_LAB.iso" --uefi-probe --reader "$EFI_LAB" \
  --optical-iso "$COMBINED" --loader-sha256 "$loader" --check
```

Omit `--check` for a visible desktop. The Windows prompt appears in the serial transcript. To build a self-contained lab ISO, include the original installer arguments documented in [boot media](../media/README.md) at creation and pass the same resulting file to both ISO arguments. The ordinary companion launch path uses its own desktop profile.

## Next tests

A single simulated UART keystroke did not advance this loader. Build an independent test of the UEFI console input protocol and interrupt delivery. Require new DVD reads beyond the prompt before claiming further progress. Add and verify ACPI tables and GOP graphics, then test Windows PE in a larger isolated second slot. The current slot has 256 MiB in the serial test and 64 MiB with the desktop. No persistent installation belongs in these tests.

## Technical references

- [Microsoft's UEFI platform requirements](https://learn.microsoft.com/en-us/windows-hardware/drivers/bringup/uefi-requirements-that-apply-to-all-windows-platforms) cover time, ACPI and graphics.
- [QEMU firmware configuration](https://www.qemu.org/docs/master/specs/fw_cfg.html) describes the isolated selector and data interfaces.
- [EDK II virtio block driver](https://github.com/tianocore/edk2/blob/edk2-stable202402/OvmfPkg/VirtioBlkDxe/VirtioBlk.c) and [El Torito discovery](https://github.com/tianocore/edk2/blob/edk2-stable202402/MdeModulePkg/Universal/Disk/PartitionDxe/ElTorito.c) describe the firmware path.
- [UEFI image services](https://uefi.org/specs/UEFI/2.10/07_Services_Boot_Services.html) document loading, starting and unloading images.
