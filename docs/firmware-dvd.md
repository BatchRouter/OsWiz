# Secure Boot capable firmware and the Windows DVD

The [plain firmware test](efi-reader.md) now reaches the Microsoft DVD prompt. The measurements below describe the separate secure firmware build.

KernelWiz boots first and retains control. In the desktop profile the real Linux guest submits a frame, pauses while the second slot runs an unmodified OVMF image, then resumes to map ShellWiz Desktop and Taskbar. All measurements here use one simulated CPU under QEMU 11.2.0 TCG on Windows. The second slot reaches UEFI driver execution (DXE). It stops before the SMI enable read. Only KernelWiz itself then reads the optional DVD.

## What the evidence means

| Observation | What it establishes |
| --- | --- |
| `KW_OVMF_TSEG mib=8 npt=absent` | The monitor removed the top four 2 MiB nested mappings before the protected layout took effect. SMM entry, execution and return have yet to be implemented. |
| `KW_OVMF_TPM absent=1` | The trusted fixture observed an unpopulated TPM register page. No TPM functionality is claimed. |
| `KW_OVMF_DXE crc=system,boot,runtime tables=6 stop=smi-enable-read` | A unique aligned debug record points to correctly sized system, boot and runtime tables in guest memory. Four CRCs passed. The system table lists six configuration table entries. None of the service functions were invoked by the monitor. |
| `KW_OPTICAL_OK catalog=22 lba=536 bytes=1037120 crc32=8c0dba77` | For the tested Windows 11 evaluation DVD, KernelWiz found the x64 EFI file and matched the independent reader's length and checksum. Other media may differ. |
| `KW_OVMF_OK linux_resumed=1` or `KWL_DESKTOP_DONE` | The original Linux guest successfully made progress after the firmware run. The desktop checker also requires both real ShellWiz windows in order. |

In this secure profile, UEFI has yet to discover the DVD or execute `\EFI\BOOT\BOOTX64.EFI`. Windows Setup in a companion viewer uses a separate host VM. The two desktop icons are launchers. They do not prove either guest has booted. This lab has no writable disk, network device, real hardware passthrough or preemptive scheduler.

## Reproduce the experiment

Use the [paired lab](paired-guests.md) to build the monitor, small Linux archive and optional desktop base. Keep all media in a private directory on stable storage. Verify the source images independently. The profile only supports a specific, single-catalog, FAT12 El Torito layout with a boot image up to 1,474,560 bytes. A rejected disc might work with other firmware.

1. Inspect the original verified Windows ISO with `python3 -B media/windows/optical.py "$WINDOWS"`. Record the EFI file's `sha256` as `LOADER_SHA`. The hash of the entire DVD is a different value.
2. Use an existing [private desktop ISO](../media/README.md) containing the original DVD as `PRIVATE`. A mode 7 base can also be repacked using `media/builder.py`. Its pinned firmware and desktop profile are preserved. Verify a new private image with `python3 -B media/disc.py "$PRIVATE" --verify`.
3. Use either command below. For a combined image built from a mode 7 base, `DESKTOP_PROBE` and `PRIVATE` can refer to the same file. The ordinary desktop base alone cannot run the firmware test.

```sh
python3 -B scripts/paired.py firmware --ovmf "$OVMF" \
  --optical-iso "$PRIVATE" --loader-sha256 "$LOADER_SHA"

python3 -B media/boot.py "$DESKTOP_PROBE" --uefi-probe --check \
  --optical-iso "$PRIVATE" --loader-sha256 "$LOADER_SHA"
```

Omit both optical arguments to leave the secondary channel alone. Omit `--check` to show the desktop. Keep original ISOs unchanged throughout the run. The optical preflight checks the EFI file and the bounded extent. It does not rehash the full DVD or authenticate Microsoft signatures. The independent Python preflight checks SHA-256. KernelWiz uses CRC32 to catch read or parsing differences. The status checker requires the exact matching event once, before the Linux resume.

## Implementation and failures reproduced

- The earlier i440FX experiment stopped after CPU discovery. The pinned firmware's [board check](https://github.com/tianocore/edk2/blob/edk2-stable202402/OvmfPkg/PlatformPei/Platform.c#L232-L249) requires Q35 when SMRAM is required. The monitor implements the observed subset of [Q35 configuration](https://github.com/qemu/qemu/blob/v8.2.2/hw/pci-host/q35.c#L313-L417) and [EDK II memory layout](https://github.com/tianocore/edk2/blob/edk2-stable202402/OvmfPkg/PlatformPei/MemDetect.c#L42-L102). The PM counter advances deterministically on reads. It cannot measure elapsed time.
- Linux could remain halted after DXE. Setting `V_INTR_MASKING` on the firmware VMCB keeps the foreground guest's interrupt source masked while slot two runs with the outer interrupt flag clear. This follows the [QEMU SVM implementation](https://github.com/qemu/qemu/blob/master/target/i386/tcg/system/svm_helper.c). The ordinary foreground Linux VMCB remains unchanged.
- The [DXE pointer](https://github.com/tianocore/edk2/blob/edk2-stable202402/MdeModulePkg/Core/Dxe/Misc/DebugImageInfo.c#L112-L147) and [UEFI table layouts](https://github.com/tianocore/edk2/blob/edk2-stable202402/MdePkg/Include/Uefi/UefiSpec.h#L1818-L2062) provide an independently checkable milestone. The [SMI control driver](https://github.com/tianocore/edk2/blob/edk2-stable202402/OvmfPkg/SmmControl2Dxe/SmmControl2Dxe.c#L190-L232) needs functionality outside this model. Unsupported accesses fail closed.
- The outer QEMU presents a primary boot CD and a secondary slave optical device. The latter is a read-only raw slice of `windows/setup.iso`. Only a separate [fw_cfg](https://www.qemu.org/docs/master/specs/fw_cfg.html) opt-in enables the KernelWiz ATAPI reader. The inner firmware has a different, software-backed configuration. The first combined tests intermittently rejected reads with short polling limits. The new reader uses a longer bounded wait, acknowledges each phase, checks transfer lengths and reports the sector of a transport error. No arbitrary guest commands reach a device.
- A second independent package path lets an Apple silicon Mac [import and verify a local IPSW](../media/macos/host/IMPORT.md). It requires native compilation and testing there. This x86 lab has no local macOS boot result.

## Next acceptance test

Implement isolated firmware interrupt handling and SMM state transitions before advancing the pinned build beyond its current boundary. Exercise them with a minimal test guest first. Then repeat the private virtio block, file open and loader checks from the [plain firmware test](efi-reader.md) with the secure profile. Keep the Linux resume check and error tests at each step.
