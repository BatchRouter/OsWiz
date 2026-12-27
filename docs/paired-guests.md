# Two guest slots under KernelWiz

KernelWiz is the first kernel in every test here. One disposable QEMU TCG machine starts KernelWiz. Its Rust monitor owns two sets of guest CPU and memory state, runs one guest at a time and decides when to switch. Linux provides userspace and the desktop in the first slot. There are no hardware acceleration or gaming performance results here.

## What actually ran

| Mode | First slot | Second slot | Pass condition |
|---|---|---|---|
| 5 | Ubuntu Linux 6.8.0-163, 256 MiB | A separate boot of the same kernel and initramfs, 256 MiB | Two PID 1 processes, eight worker requests, eight checked answers and two ordered exits |
| 6 | Same small Linux guest | Local OVMF firmware with 256 MiB of RAM | Linux requests the firmware run, receives its observed first write address and finishes |
| 7 | Desktop Linux with 1,472 MiB | Local OVMF firmware with 64 MiB | Linux submits its first frame, KernelWiz runs firmware into DXE, then the original Linux guest resumes and maps upstream ShellWiz Desktop and Taskbar |

Mode 5 passed on Linux QEMU 8.2.2 and Windows QEMU 11.2.0. Modes 6 and 7 use the Windows 11.2.0 TCG build. The older Linux build failed the nonpaged reset-vector checkpoint. The firmware launchers require the tested version family and verify the actual guest milestones. A version match alone proves nothing.

The interactive desktop previously stopped after two million I/O exits, even during normal display polling. This was reproduced as `SVM_IO_LIMIT`. The desktop now has a 64-bit lifetime counter. Bounded smoke and protocol tests keep their budgets. The local test driver enforces a wall-clock timeout.

## Reproduce the serial lab

Use only the trusted local fixtures described in the [monitor guide](monitor-lab.md). The launchers have no writable disk, NIC or shared host folder. The optional DVD check attaches a read-only optical slice. Run the builds on x86-64 Linux, then invoke the Python launchers on a host with a suitable QEMU build. Set `KERNEL` to the trusted Linux bzImage and `QEMU` to the QEMU executable. The Windows host can use the same files copied locally. The default monitor and initramfs paths are under `out`. No operating system or firmware download runs here.

```sh
bash scripts/build-linux.sh
bash scripts/build-monitor.sh
python3 scripts/paired.py pair
python3 scripts/paired.py reject
python3 scripts/paired.py firmware --ovmf "$OVMF"
```

The firmware directory must contain regular `OVMF_VARS_4M.ms.fd` and `OVMF_CODE_4M.secboot.fd` files from Ubuntu's `ovmf 2024.02-2ubuntu0.10`. [The fixture loader](../media/uefi.py) pins both sizes and SHA-256 values before packing them. ROM bytes stay read-only and the experiment never changes the original variable store. A Secure Boot capable firmware file by itself gives no evidence that Secure Boot or any OS loader ran.

The ordinary monitor has no dependency on OVMF. Its two Linux slots reserve separate 256 MiB backing ranges at 128 and 512 MiB, control pages at 96 and 97 MiB and distinct address-space IDs. `VMLOAD`, `VMSAVE` and `FXSAVE64`/`FXRSTOR64` complement `VMRUN`. XSAVE is deliberately disabled in this narrow model. This is a trusted cooperative lab with shared virtual clock, timer and interrupt hardware. A stuck guest can prevent progress. Do not run untrusted code.

PID 1 requests temporary access to four virtual 32-bit I/O ports. These identify the slot, send a word, read a pending word and finish. Access is dropped before spawning a worker. The second slot starts a fresh UID/GID 1000 executable for each request and returns its computed square. A different file at the same path in each RAM filesystem and a live XMM15 value are checked on handoff. The final protocol waits for the serial console to drain and requires a separate userspace completion instruction. Switching while the serial driver was still writing the last message had produced a hang in the early test.

## Run the desktop discovery CD

Use the real compressed desktop archive from the [desktop media build](../media/README.md) as `DESKTOP_INITRD`. Build a new private image. The normal desktop and the Windows Setup companion use their own profiles. The following commands build the small base without installers. The [DVD instructions](firmware-dvd.md) describe adding local media.

```sh
UEFI_PROBE=1 bash media/build-kernel.sh
python3 media/make.py --kernelwiz out/media/uefi-probe/kernelwiz.bin \
  --linux "$KERNEL" --initrd "$DESKTOP_INITRD" --uefi-probe "$OVMF" \
  --output out/desktop-probe.iso
python3 media/boot.py out/desktop-probe.iso --uefi-probe --check
```

Omit `--check` to show the VM. The first frame invokes the firmware slot once. The result is a serial trace and the resumed ShellWiz desktop. The display carries no firmware screenshot or Windows application.

See the [plain OVMF reader](efi-reader.md) for a separate experiment that executes the Windows DVD bootstrap and verifies Linux resume.

## Where the secure firmware probe stops

1. Enter the original x86 reset vector at `F000:FFF0`. Keep DRAM absent until a nested page fault proves the 32-bit transition and a write at `0x80b000`. Map the bounded second-slot DRAM and retry the instruction.
2. Check 64-bit mode, paging and CR3. Supply the observed Q35 MCH and ICH9 PCI fields, PIC masks, a scratch page for early APIC registers and selected CMOS bytes. The APIC page has no interrupt delivery or running timer.
3. Answer early [firmware configuration reads](https://www.qemu.org/docs/master/specs/fw_cfg.html) for the signature, revision, empty file directory and one CPU. Only the exact short byte-input operations on checked identity mappings are supported.
4. Observe the [CPU enumeration interface](https://www.qemu.org/docs/master/specs/acpi_cpu_hotplug.html) identify CPU zero and probe selector one. Protect the top 8 MiB from ordinary guest accesses, report an absent TPM and provide the two PCIe configuration pages used during discovery.
5. Find the system table in slot two and verify the CRCs of the debug pointer and three linked tables. Stop before answering the first SMI enable register read. If requested, KernelWiz now inspects a read-only Windows optical slice. Resume the original Linux slot.

See the [firmware and DVD lab](firmware-dvd.md) for the evidence and remaining work. Only the separate [Windows Setup preview](../media/windows/README.md) reached the Windows installer. macOS restore, login and window integration still require a separately verified [Apple host](../media/macos/host/README.md).
