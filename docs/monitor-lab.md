# KernelWiz monitor lab · a Linux kernel inside KernelWiz

**Measured on 27 December 2026.** The opt-in Rust monitor started a second kernel, exercised a Linux userspace process and returned to the monitor. The Windows evaluation DVD reached Setup in an independent QEMU control. No Windows guest has booted under this monitor. A supported Apple silicon Mac was unavailable.

[Storage design and beginner’s guide](storage-design.md) · [Earlier feasibility study](research/side-by-side/README.md)

## Two independent paths

```text
QEMU TCG, AMD SVM model, one virtual CPU
  KernelWiz as L1 monitor
    Original 64-bit I/O and memory boundary probes
    Ubuntu Linux 6.8.0-163-generic as L2, 256 MiB RAM
      OsWiz Rust PID 1 and unprivileged user process
      Optional ext4, NTFS and folder-view readback

Separate QEMU UEFI machine, 2 virtual CPUs, 4 GiB RAM
  Windows 11 Enterprise LTSC evaluation DVD, read only
    Windows Setup language selection, no installation disk
```

The first path uses the existing KernelWiz Multiboot entry. QEMU sees KernelWiz as its kernel and an opaque module. The monitor supplies the Linux machine state. The outer CPU is software-emulated. KVM was unavailable in the test WSL environment. These results establish neither hardware virtualization speed nor bare-metal safety. The existing WHPWiz, ShellWiz and catalog experiments remain separate.

## What changed

- `kernelwiz/monitor.rs` configures AMD SVM control and host-save pages, an I/O bitmap, nested page tables and independent entry registers. `kernelwiz/monitor/enter.S` saves and restores general registers across VMRUN. A probe requires exactly three port operations and a halt. A second entry deliberately accesses the first byte past 256 MiB and must produce the expected nested page fault.
- `kernelwiz/monitor/linux.rs` checks a restricted [Linux 64-bit boot protocol](https://docs.kernel.org/arch/x86/boot.html) profile, supplies a memory map and an initramfs, passes the parameter pointer in RSI and starts at the 64-bit entry. It forwards virtual COM1 traffic, excludes UART loopback diagnostics and looks for ordered success lines. The host runner checks the guest transcript and QEMU exit.
- `kernelwiz/folder.rs` supplies bounded FAT16 sector reads. `kernelwiz/monitor/projection.rs` converts the selected boot folder into a guest-RAM data volume. `linux/storage-init.rs` verifies independent readers as UID 1000 and transfers PID 1 to the normal Linux init.
- Start-up is gated on an explicit feature and the test CPU model. A failed gate returns an error. The normal kernel still boots through its usual console and application path. No new dependencies are needed for that path.

The guest format is a seven-byte `OSWIZL2` tag, one mode byte, then two little-endian 32-bit sizes and the two payloads. Mode zero is exactly the eight-byte probe. Modes 1, 2 and 3 select smoke, console and storage. Use existing trusted images only. The monitor expects a current x86-64 kernel with a 16 MiB preferred load address and a raw newc archive of up to 32 MiB.

## Run from the repository root

Use the [normal toolchain](../README.md), Python 3.11+, x86-64 Linux, a local QEMU system emulator with TCG and SVM, and the [diskless Linux prerequisites](linux-lab.md). These commands assume that `KERNEL` points to the trusted Linux bzImage and `OUT` is a fresh private directory. No installation, disk attachment or download is performed by the VM runners.

```bash
umask 077
export OUT="$(mktemp -d)"
test -f "$KERNEL"
bash scripts/build-monitor.sh
bash scripts/build-linux.sh
python3 scripts/nested.py probe
python3 scripts/nested.py reject
python3 scripts/nested.py linux
python3 tests/nested_console.py
python3 scripts/nested.py console
```

At `oswiz>` try `status`, `native` and `poweroff`. The console expires after 30 minutes. Test mode exits after the completion line and returns QEMU debug-exit 33, which the wrapper maps to success. This is completion of an in-RAM exercise. It does not demonstrate orderly shutdown of a persistent guest.

The tested outer machine has 1,792 MiB to use the existing large-session boot validation. L1 reserves monitor data at 96 MiB and 256 MiB of backing starting at 128 MiB. L2 sees its own physical range starting at zero. A four-level paging configuration avoids an unsupported mode transition encountered during early testing. Reference implementations include [QEMU SVM execution](https://github.com/qemu/qemu/blob/v8.2.2/target/i386/tcg/sysemu/svm_helper.c) and the [AMD64 architecture manuals](https://www.amd.com/en/search/documentation/hub.html).

## Filesystem experiment

On Ubuntu 24.04 the optional builders use the tools and libraries in e2fsprogs, util-linux, mtools, dosfstools and ntfs-3g. Run as a regular user. If using a privately extracted NTFS package, add its tools to PATH and point `NTFS_LIBDIR` and the dynamic loader at the directory containing `libntfs-3g.so.89`. The scripts do not install these packages.

```bash
python3 scripts/storage-files.py
init="${CARGO_TARGET_DIR:-linux/target}/x86_64-unknown-linux-gnu/release/oswiz-init"
python3 scripts/storage-files.py --out "$OUT/storage.cpio" --init "$init"
python3 scripts/nested.py storage --initrd "$OUT/storage.cpio"
cargo run --locked --example folder_snapshot > "$OUT/projects.fat"
fsck.fat -n "$OUT/projects.fat"
mdir -i "$OUT/projects.fat" ::/PROJECTS
mtype -i "$OUT/projects.fat" ::/PROJECTS/NOTES.TXT
```

The standalone host check creates two new 64 MiB sparse files. The initramfs profile uses two smaller 8 MiB images. Only fresh regular files in a private temporary directory are formatted. Neither image is attached to the host or mounted. The first nested startup needed a null device and procfs to support the reader processes, then the code-page module for mtools. After fixing those dependencies the guest independently confirmed both formats and both projected files.

## Independent OS media controls

**Windows.** Use an authorized local ISO and a matching OVMF code/template pair. The Linux runner needs a stock QEMU binary without a wrapper forcing a second BIOS. A private copy is used for UEFI variables. The runner sends Space during the initial optical boot interval, then observes the framebuffer. Review images before claiming any boot milestone. A process reporting “running” only means QEMU is running.

```bash
QEMU=qemu-system-x86_64 python3 scripts/windows-media.py \
    --iso "$WINDOWS_ISO" --ovmf "$OVMF_DIRECTORY" --out "$OUT/windows"
```

The [Microsoft evaluation center](https://www.microsoft.com/en-us/evalcenter/download-windows-11-enterprise) supplied the English US x64 Enterprise LTSC evaluation image. The measured ISO was 5,112,850,432 bytes, observed SHA-256 `67cec5865eaa037a72ddc633a717a10a2bed50778862267223ddb9c60ef5da68`. The digest identifies this local download. It was not independently matched against a Microsoft LTSC hash. No license acceptance, activation, account creation, OS installation, games or protected play took place.

**macOS.** Use the [official Apple sample](https://developer.apple.com/documentation/virtualization/running-macos-in-a-virtual-machine-on-apple-silicon) for an eligible Apple silicon Mac. The inspected archive was [Apple’s published source ZIP](https://docs-assets.developer.apple.com/published/bcec04487547/RunningMacOSInAVirtualMachineOnAppleSilicon.zip). Run `python3 scripts/mac-reference.py --archive "$APPLE_SAMPLE" --out "$OUT/mac-project"`. The helper validates the specific archive and both Swift schemes. On an eligible host it can inspect the Xcode project. It never fetches an OS or runs an installer. Apple’s installation tool selects a compatible restore image. The inspected sample uses `~/VM.bundle` and specifies a macOS 27 deployment target. Check hardware, license, toolchain and path first. On this x86-64 Windows PC the OS test was skipped. No IPSW was acquired.

## Test record and open limitations

| Check | Observation |
|---|---|
| Rust and Python | 14 kernel library tests, 2 Linux init tests and 12 repository Python tests passed. Formatting, host library, Linux and bare-metal profile Clippy and ordinary diskless boot passed. |
| Nested smoke | Three of three fresh outer boots completed on QEMU 8.2.2 TCG. The Linux init invoked its native child as UID 1000. |
| Nested storage | Three of three fresh boots completed, including an independently verified projected folder, NTFS and ext4. |
| Negative inputs | Six expected failures covering CPU support, memory, magic, truncated sizes, implausible lengths and invalid images. |
| Interactive mode | The Linux console responded to status, a second user process, unknown command and poweroff. On Windows a full-line pipe write once lost a terminator. Pacing the Windows input relay fixed the repeated test. |
| Windows media | The initial TCG CPU configuration stopped at 497 seconds during boot. The revised Q35, Nehalem, single-thread TCG configuration reached language selection with QEMU 8.2.2 under WSL and QEMU 11.2.0 on Windows. The successful captures were at 240 and 150 seconds respectively. The capture timestamps do not measure boot times. |
| Windows hardware control | WHPX on Q35 paused after an unexpected virtual processor exit. A PC machine trial was still at firmware artwork at the 180-second cutoff. Both logged register warnings. Neither qualified. |
| macOS | Source archive and Swift schemes verified. Host incompatible. No Mac boot. |

**Scope boundary.** Only a single trusted guest runs at a time. This lab borrows QEMU’s timer, PIC and CMOS and forwards the virtual serial device. It lacks complete MSR and CPU-state isolation, independent timers, preemptive scheduling, ACPI, virtual PCI, general block devices, UEFI inside KernelWiz, TPM, GPU, persistence and recovery. No untrusted code, host passthrough or direct boot on physical hardware. One boundary fault provides only a narrow regression check.

**Next engineering step.** Add a read-only virtual block transport for the sector provider, then validate identification, arbitrary reads, reset and cancellation with a disposable Linux driver. Develop virtual interrupts and CPU-state isolation before adding guest firmware. Retain the Windows control to distinguish a broken installation image from missing virtual hardware.
