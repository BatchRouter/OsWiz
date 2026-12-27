# Windows DVD handoff inside KernelWiz

KernelWiz boots first. It pauses slot 1 after the Linux guest is ready, runs the firmware and Windows DVD bootstrap in slot 2, then resumes slot 1. In the desktop build Linux runs the upstream ShellWiz session. The firmware test has no host network, writable disk, answer disk or shared folder. It never accepts license terms or starts installation.

## What ran

One simulated AMD CPU under QEMU 11.2.0 TCG on Windows ran the following experiments. This measures compatibility. It gives no evidence about native speed, games, anti-cheat compatibility or hardware isolation. Use only trusted inputs. Keep the experiment in the outer disposable VM.

| Build | Verified endpoint | What remains |
| --- | --- | --- |
| [Secure Boot capable OVMF lab](firmware-dvd.md) | DXE service table CRCs and the first SMI enable read. KernelWiz parses the optional DVD independently. | Actual SMM transitions, authenticated storage and TPM support |
| `EFI_LAB=load` | Plain OVMF discovers both devices. A UEFI application opens the DVD loader, checks it, calls `LoadImage` and `UnloadImage` and returns control to Linux. | No attempt to run the loaded file in this build |
| `EFI_LAB=start` | `StartImage` enters the Windows DVD bootstrap. Its COM1 prompt is observed. No key is supplied. EFI returns `0x8000000000000012` (timeout). Linux resumes. | Windows Boot Manager beyond the prompt, Windows PE, Setup and Windows kernel boot |
| `EFI_LAB=manager` (serial only) | Boot Manager displays `Loading files...`, completes the first 16 MiB of sequential WIM reads and yields to Linux when KernelWiz stops that slot. | Windows PE startup and the remaining firmware requirements |
| `EFI_LAB=wim` (serial only) | KernelWiz checks the entire 538,987,776-byte Windows PE file transfer against an independent CRC and resumes Linux. | Execution of the transferred environment |
| `EFI_LAB=board` | Windows draws its prompt and logo on a live framebuffer. The monitor verifies the WIM, observes the UEFI exit notification and resumes Linux. | Windows kernel entry and a running PE environment |
| `EFI_LAB=nt` | The monitor identifies `ntoskrnl.exe` at privileged I/O APIC accesses and observes the masked local timer count down. Linux resumes after NT disables it. | The rest of hardware discovery |
| `EFI_LAB=hpet` | NT programs a high precision event timer, receives one routed edge, rearms the timer and writes a local APIC end-of-interrupt acknowledgement. Linux resumes. | Sustained interrupt delivery, Windows PE userspace, Setup and Windows applications |

The [separate Windows Setup viewer](../media/windows/README.md) reached the license page in another host VM. No Windows application windows have been exported from the KernelWiz firmware slot. The [macOS importer](../media/macos/host/IMPORT.md) can be tested with synthetic media on Linux. Native restore and display validation are still pending on Apple silicon.

## Why this worked

1. The host checks the original DVD's full SHA-256 and the EFI file's SHA-256. It attaches just the contiguous DVD extent of the private OsWiz ISO as an extra read-only optical device. No operator-selected physical disk is involved. Keep the files private and unchanged for the whole run.
2. KernelWiz independently walks El Torito and FAT, then exposes two polling legacy virtio-blk interfaces via private PCI configuration pages. The first is a generated 1.44 MB FAT12 reader volume. The second streams the entire DVD in 2,048-byte blocks. Capacity is in 512-byte sectors. Requests contain exactly three checked, disjoint descriptors. A request can only read into ordinary slot 2 RAM. The monitor bounds each transfer to a 4 MiB scratch region, rejects unsupported operations and publishes the used index last.
3. Unmodified plain OVMF boots from the first device. The volatile 528 KiB variable bank is writable in private memory. Firmware code stays read-only. This profile has no Secure Boot, SMM or persistent variable store. The separate secure profile retains its original checks. KernelWiz checks the linked UEFI tables while the app runs.
4. The [UEFI application](../experiments/efi-reader/reader.c) excludes its own volume and uses the firmware filesystem protocol to open `\EFI\BOOT\BOOTX64.EFI`. It checks the device handle of the newly loaded image. Observed file size was 1,037,120 bytes, CRC32 `8c0dba77` and loaded size 1,298,432 bytes. CRC detects a disagreement here. The independent SHA-256 pins identify the reviewed input.
5. The first attempt returned `BlInitializeLibrary failed 0xc0000185`. An independent call to `GetTime` also returned a device error. The virtual CMOS implementation had allowed a write to clear the read-only valid-time bit in register D. Preserving that bit produced a valid date and let the same loader reach its actual prompt. The clock uses a fixed date for testing. The PM timer advances per read.
6. The app logs to port `0xe9`. KernelWiz separately observes the exact COM1 prompt. The verifier requires the matching profile, file identity, nonzero reads from each device, expected return status and ordered Linux progress. An early error, an unloaded image, a lone print or a missing desktop cannot pass the prompt test. The status code 33 from QEMU denotes a completed serial experiment alone.

## Boot Manager and Windows PE media

The 256 MiB fixture first produced `0xc0000017` and a message about RAM disk allocation. In the two serial Boot Manager profiles, slot 2 gets a separate 1 GiB at physical 512 MiB. Slot 1 keeps 256 MiB at physical 128 MiB. The existing serial entry guard requires the outer machine to supply at least 1,760 MiB. The highest byte of slot 2, its firmware, tables and scratch stays below 1,600 MiB. No host files are mapped into the guests.

After the exact DVD prompt, the monitor offers one synthetic space per countdown dot for up to three dots. It stops sending keys on the first other character. A bounded series of simulated APIC timer pulses gives the firmware an opportunity to poll input. Interrupt injection is restricted to the configured timer vector, enabled interrupts, a clear interrupt shadow and an empty pending event. Timing depends on the fixture and does not provide a general clock or keyboard. One unassisted serial byte alone had previously timed out.

The `manager` profile requires both the observed loading message and completed 1 MiB reads over the first 16 MiB of `sources/boot.wim` beginning at LBA 10688 on the pinned DVD. The first request must contain the WIM signature. The `wim` variant checks the whole file, allowing the last sector to contain padding. It advances the CRC only for successful descriptor completions. A mismatch stops the test. The full-disc SHA-256 check remains mandatory in both cases. Verify the file location independently with a local 7-Zip UDF reader and GNU dd. Both streams below produced SHA-256 `6cad04d5952a979513576dfef6e9965caf0812ce1d3d699f94a3c28f4674c0e0` on this DVD.

```sh
set -o pipefail
7z x -so "$WINDOWS_ISO" sources/boot.wim | sha256sum
dd if="$WINDOWS_ISO" bs=2048 skip=10688 count=538987776 iflag=count_bytes status=none | sha256sum
```

An exploratory firmware-only run recorded 514 consecutive full-size requests before Windows Boot Manager displayed `0xc0000225`. The trace omitted small transfers, including any final 19,712-byte remainder. It cannot certify the entire file transfer or show why startup failed. This result is independent of the bounded Linux resume test.

A subsequent diagnostic build observed the final 20,480-byte request at LBA 273856, used the first 19,712 bytes and discarded 768 padding bytes. The entire 538,987,776-byte stream produced CRC32 `8fec27c3`, matching a separate host read. Windows Boot Manager then displayed `0xc0000225` and the monitor resumed Linux. Microsoft lists this status as [STATUS_NOT_FOUND](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-erref/596a1078-e883-4972-9bbc-49e60bebca55). It does not identify which object is missing. The checked-in `wim` test stops deliberately at the verified file transfer and requires no specific Windows error.

## Graphical board

The `board` profile uses 256 MiB for Linux and 1 GiB for the UEFI guest. It is separate from the desktop image. No Linux video or Windows installer is substituted for the contents of the Windows guest's display.

1. The [Rust table builder](../kernelwiz/acpi.rs) generates the fixed hardware description, firmware control structure, AML and interrupt table. The [EFI application](../experiments/efi-reader/platform.h) asks OVMF's [ACPI table protocol](https://uefi.org/specs/UEFI/2.11/20_Protocols_ACPI_Protocols.html) to install them. It follows the live RSDP, XSDT, FADT and their links, verifying the lengths and checksums. The tables describe one CPU. They do not implement general interrupt routing, sleep or device hotplug.
2. A [software graphics driver](../experiments/efi-reader/gop.h) publishes one 1024 × 768 BGRX mode using loader memory. The monitor checks the address against the slot's RAM and writes one 28-byte display configuration through the outer [QEMU firmware interface](https://www.qemu.org/docs/master/specs/fw_cfg.html). [RAMFB](https://github.com/qemu/qemu/blob/v11.2.0/hw/display/ramfb.c) displays those guest pixels directly. A QMP screen capture of the prompt and logo matched independent snapshots of that range byte for byte after removing the unused color byte. This allocation has no post-boot display lifetime guarantee.
3. With graphics available the Windows bootloader stopped writing the countdown to COM1. The entire countdown elapsed between port exits. The monitor briefly intercepts timestamp reads on the identity-mapped firmware CPU so it can sample the screen and service timer interrupts. It checks a 472 × 24 pixel rectangle starting at row 16, including the first countdown dot, against CRC32 `8aa9a707`. Only a matching frame and visible dot permit a space on the virtual serial keyboard, with at most three attempts. There is no OCR, host input or OS installer automation.
4. The full WIM checksum must match before the monitor accepts the reader's `EVT_SIGNAL_EXIT_BOOT_SERVICES` notification. That callback marks entry into firmware shutdown. It cannot certify successful return from the call or execution of the Windows kernel. A run that continued beyond the notification reached an unsupported PCI configuration read at port `0xcfc`. Another diagnostic variant stopped at SVM shutdown before the notification. The `board` profile intentionally stops slot two inside the callback.
5. The first long notification run reproduced a Linux watchdog warning when the suspended guest resumed. The board now subtracts the descheduled interval from the primary VMCB's TSC offset on the same simulated CPU. The watchdog stays enabled. The passing run returned `OSWIZ_DONE` and `KW_OVMF_OK linux_resumed=1`. This remains cooperative scheduling and a test clock.

For isolated graphics tests, the following commands use an executable temporary directory on Linux.

```sh
gcc -std=c11 -O1 -fshort-wchar -Wall -Wextra -Werror -fsanitize=address,undefined \
  -no-pie -maccumulate-outgoing-args experiments/efi-reader/test_gop.c -o "$OUT/test-gop"
"$OUT/test-gop"
```

## Early Windows kernel execution

Set `EFI_LAB=nt` for this opt-in experiment. It uses the paired Linux test image, one simulated CPU, and a 1 GiB Windows slot. Linux waits while the second slot runs. The test stops early enough that the visible screen can still show the Windows logo. Use the serial evidence to tell this run apart from `board`.

1. KernelWiz checks the same read-only disc and WIM as the graphical board. For bulk reads, the outer virtual PIIX3 IDE controller transfers at most 4 MiB into a fixed private buffer. KernelWiz builds the [DMA descriptors](../kernelwiz/prd.rs), checks device identity and port layout, and restores the PCI command word on return. The second slot supplies no outer hardware addresses or packet commands. See QEMU's [IDE bus master](https://github.com/qemu/qemu/blob/v11.2.0/hw/ide/pci.c) and [ATAPI implementation](https://github.com/qemu/qemu/blob/v11.2.0/hw/ide/atapi.c). Do not use this test on bare metal.
2. The UEFI notification returns. Firmware resets the virtio queues. Each reset clears the ring cursor and preserves the monitor's count of completed reads. Subsequent PCI configuration accesses use the slot's private ECAM data. The test requires the expected host bridge vendor read.
3. At a nested page fault in the I/O APIC window, the [probe](../kernelwiz/monitor/duo/firmware/nt.rs) checks CPL 0, long mode, four-level paging, a high kernel instruction pointer and the fault direction. It decodes a bounded 32-bit memory move and checks the guest virtual address against the physical address reported by the CPU model. Unsupported accesses fail the test.
4. The [image check](../kernelwiz/bootstage.rs) walks guest page tables and requires an executable mapping and section inside an AMD64 PE32+ image exporting the exact module name `ntoskrnl.exe`. It checks both the initial selector write and the later read of the first masked redirection entry. This identifies executing code in the pinned test. It provides no signature verification or attestation. See Microsoft's [PE format](https://learn.microsoft.com/en-us/windows/win32/debug/pe-format).
5. The [I/O APIC register model](../kernelwiz/ioapic.rs) exposes ID 1 and 24 initially masked pins, following the [QEMU register layout](https://github.com/qemu/qemu/blob/v11.2.0/hw/intc/ioapic.c). The guest must read the version, ID and pin 0 in sequence. The model stores state only. It cannot deliver interrupts yet.
6. KernelWiz replaces the private local APIC page with trapped timer registers and flushes nested translations. After checking the outer virtual [PIIX4 function](https://github.com/qemu/qemu/blob/v11.2.0/hw/acpi/piix4.c), it uses the [ACPI power management clock](https://github.com/qemu/qemu/blob/v11.2.0/hw/acpi/core.c) at 3,579,545 Hz for both clocks. The [timer model](../kernelwiz/timer.rs) implements the [divider](https://github.com/qemu/qemu/blob/v11.2.0/hw/intc/apic.c) and [one-shot and periodic counts](https://github.com/qemu/qemu/blob/v11.2.0/hw/intc/apic_common.c). Sampling must occur at least once per 24-bit wrap, about 4.69 seconds. This is a short calibration probe.
7. The test requires a masked periodic counter at divide-by-one with an initial count of 0xffffffff, two decreasing count reads with a PM timer sample in between, and a zero count write from the identified NT kernel. The local timer stays masked during the measured interval. The test stops there and resumes Linux. It does not inject a timer interrupt.

Expected evidence includes these lines in order, followed by two positive read counts, the TSC adjustment, `OSWIZ_DONE` and `KW_OVMF_OK linux_resumed=1`. The host also requires QEMU status 33.

```text
EFI_EXIT_BOOT_SERVICES
KW_NT_EXIT callback=1
KW_NT_PCI bridge=8086 config=private
KW_NT_EXEC image=ntoskrnl.exe cpl=0 device=ioapic
KW_NT_IOAPIC version=0x20 id=1 pins=24 pin0=masked
KW_NT_CLOCK pm=24bit lapic=decreasing masked=1 stop=timer-disabled
```

### Diagnosing the next stop

Two separate, disposable debug boots continued past the timer stop with the same pinned Microsoft DVD on QEMU 11.2 TCG. The guest stopped making progress with maskable interrupts disabled. The live NT image's exported `KiBugCheckData` contained the same five values on both boots.

| Stop | Parameter 1 | Parameter 2 | Parameter 3 | Parameter 4 |
|---|---|---|---|---|
| 0x5C | 0x110 | 0x05250631 | 0x14 | 0xFFFFFFFFC0000001 |

Microsoft documents [0x5C as HAL_INITIALIZATION_FAILED](https://learn.microsoft.com/en-us/windows-hardware/drivers/debugger/bug-check-0x5c--hal-initialization-failed). The public page does not identify the failing component from these parameters. A separate trace observed a page fault. That observation alone cannot identify the original failure. Changing the simulated local APIC base frequency from 1 GHz to 100 MHz left the stop data unchanged.

The debugger read the exported stop record from the paused disposable VM. The normal `nt` test intentionally stops earlier, so its successful exit indicates working calibration and Linux resume only. Neither diagnostic boot reached Windows PE userspace. Keep the Windows media, machine state and diagnostic memory private.

### Locating the failure

The kernel's CodeView record identified the matching `ntkrnlmp.pdb` on the [Microsoft public symbol server](https://learn.microsoft.com/en-us/windows-hardware/drivers/debugger/microsoft-public-symbols). DbgHelp resolved the exported `KeBugCheckEx` address with zero displacement. A read-only sample of the original startup stack contained adjacent return sites in `KeBugCheckEx`, `HalpInitializeTimers`, `HalpTimerInitSystem`, and the HAL initialization path. A separate boot reproduced those sites. The later page fault was in `RtlpxVirtualUnwind` on an exception stack with the 0x5C record already populated.

The strongest lead is timer initialization. Nearby stack values also resolved to local APIC timer routines and `HalpTimerReadTimerPairWithLatencyLimit`. These are sampled addresses. A full unwind is still needed. The sample cannot prove which clock, threshold or instruction caused the failure.

| Disposable clock experiment | Result after the EFI handoff |
|---|---|
| Slow the PM and local APIC clocks together by a factor of 64 | Same 0x5C and all four parameters |
| Advance the pair one PM tick per sampled register access | 30 local APIC counter reads, 447,503 PM reads, same stop |
| Drive the timestamp counter, PM timer and local APIC from one synthetic timeline, advancing faster on repeated PM polling | 29 local APIC counter reads, 7,052 PM reads, same stop and timer initialization sites |

These are diagnostic builds only. Some boots stopped earlier with SVM shutdown before the EFI handoff and are excluded from the table. The first attempt to handle timestamp reads also stopped on exit 0x6E. In the successful trace of the reads, this TCG configuration reported the RDTSCP instruction at that exit. Reaching the same failure with different timing models rules out each tested change as a sufficient fix. It does not rule out a timing fault. The normal clock remains unchanged.

### Isolating the missing timer

Two ordinary QEMU control boots used the same Windows 11 LTSC evaluation DVD as the paired test. The controls ran without KernelWiz, on one simulated Q35 CPU with 2 GiB RAM. They differed in the HPET setting. The sampled NT image matched the same debug signature on both boots.

| Q35 timer configuration | NT timer entries at the sample | Last timer problem | Stop record at the sample |
| --- | ---: | --- | --- |
| HPET off | 3 | `0x14` | `0x5C` with the same four parameters as the earlier KernelWiz failure |
| HPET on | 7 | `0` | All five fields zero |

This comparison suggested testing a routable system timer. A zero stop record at a single observation cannot establish that Windows went on to boot. The controls have a different platform from slot 2.

### One acknowledged interrupt in slot 2

The opt-in `hpet` build keeps the original DVD and the `nt` calibration checks. It adds a checksummed ACPI HPET table at a separate location from the other tables. The EFI reader checks the published XSDT, timer ID and memory address. The [private timer model](../kernelwiz/hpet.rs) presents three channel configurations at `0xfed00000`. Its counter advances in 10 ns units derived from the same PM clock as the local APIC. It implements the observed 32-bit one-shot on channel 0. Other interrupt modes and unsupported register accesses fail the probe.

The [slot 2 monitor](../kernelwiz/monitor/duo/firmware/nt.rs) requires the guest to program the legacy IRQ0 route on I/O APIC input 2 for the one logical processor. After the deadline, a guest counter read can cause one SVM interrupt injection. The monitor checks IF, the interrupt shadow, the priority threshold and whether an event is already pending. It then requires a new comparator write, a consumed event and a zero write to the local APIC EOI register from an instruction identified in `ntoskrnl.exe`. Only then can Linux resume successfully.

```text
KW_NT_CLOCK pm=24bit lapic=decreasing masked=1 continue=hpet
KW_NT_HPET timer=0 legacy=1 width=32 gsi=2 vector=0xd1
KW_NT_EDGE timer=0 vector=0xd1 pending=1
KW_NT_EOI image=ntoskrnl.exe rearmed=1 stop=first-ack
KW_EFI_STOP reader_reads=11 dvd_reads=820
KW_EFI_TSC resumed=1
OSWIZ_FIRMWARE_OK slot=1 first_write=0x80b000
OSWIZ_DONE
KW_OVMF_OK linux_resumed=1
```

Two fresh invocations of the paired launcher with the full DVD digest check produced this sequence and QEMU exit status 33. A separate development boot reached the same endpoint. The launcher checks read counts for positive values. The numbers above are observations. This experiment runs the small Linux test guest, with slot 1 paused while Windows runs. It cannot display a Windows app on ShellWiz yet.

The implementation follows the [IA-PC HPET specification](https://www.intel.com/content/dam/www/public/us/en/documents/technical-specifications/software-developers-hpet-spec-1-0a.pdf) and the [QEMU timer model](https://github.com/qemu/qemu/blob/master/hw/timer/hpet.c) for the subset exercised here.

## Reproduce

Use the [paired lab prerequisites](paired-guests.md), GCC, GNU ld with `i386pep`, Python 3 and the plain `OVMF_CODE_4M.fd` and `OVMF_VARS_4M.fd` from Ubuntu ovmf 2024.02-2ubuntu0.10. The exact firmware pins are in [uefi.py](../media/uefi.py). Use a trusted local Windows 11 Enterprise LTSC 2024 evaluation DVD with SHA-256 `67cec5865eaa037a72ddc633a717a10a2bed50778862267223ddb9c60ef5da68` inside a private OsWiz image. No automatic download is performed. Other DVD versions are outside this test.

Set `KERNEL`, `QEMU`, `OVMF` and `COMBINED` to the Linux kernel, tested QEMU executable, firmware directory and private combined image. Use the same mode for every step. Choose `load` first, `start` to exercise the prompt `manager` for 16 MiB of Windows PE reads or `wim` for the full file. Both file tests are serial only. Choose `board` for a graphical Windows loader or `nt` for early kernel execution. Add `--show` to either graphical test to open the SDL window. All full-file profiles allow up to 30 minutes in QEMU. With a slow shared path add `--stage-dvd`. This checks and temporarily copies the embedded DVD before launch, needs 5.2 GB plus free space for the test and removes the private copy when the command exits.

For the first acknowledged timer interrupt use `hpet` as shown below. This profile also supports `--show`. The display is the slot's boot framebuffer and the test ends automatically.

```sh
export EFI_LAB=hpet
loader=7cd32d9c2b3b976b3d4546b18d8f8bbdfc7093d83220729e8b7d624a1fafa2e8
bash scripts/build-linux.sh
bash scripts/build-monitor.sh
python3 scripts/paired.py firmware --kernel "$KERNEL" \
  --monitor "out/monitor/$EFI_LAB/kernelwiz-svm.bin" --ovmf "$OVMF" \
  --reader "$EFI_LAB" --optical-iso "$COMBINED" --loader-sha256 "$loader"
```

For the desktop set `EFI_LAB` to `load` or `start` and use an existing [real ShellWiz initramfs](../media/README.md) as `DESKTOP_INITRD`. The image below uses the original combined image as a second, read-only source so no duplicate installer archive is needed.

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

A longer exploratory run encountered a local APIC performance-counter LVT write at `0xfee00340`. A further attempt timed out. These runs used disposable instrumentation outside the one-edge test. They do not establish the next failure on every boot. Implement and verify sustained timer delivery outside counter reads, in-service tracking and the missing local APIC registers. Require a Windows PE userspace signal inside slot 2 before claiming a complete boot. The current desktop assigns only 64 MiB to its second slot and requires a separate layout before attempting the larger test. No persistent installation belongs in these tests.

## Technical references

- [Microsoft's UEFI platform requirements](https://learn.microsoft.com/en-us/windows-hardware/drivers/bringup/uefi-requirements-that-apply-to-all-windows-platforms) cover time, ACPI and graphics.
- [QEMU firmware configuration](https://www.qemu.org/docs/master/specs/fw_cfg.html) describes the isolated selector and data interfaces.
- [EDK II virtio block driver](https://github.com/tianocore/edk2/blob/edk2-stable202402/OvmfPkg/VirtioBlkDxe/VirtioBlk.c) and [El Torito discovery](https://github.com/tianocore/edk2/blob/edk2-stable202402/MdeModulePkg/Universal/Disk/PartitionDxe/ElTorito.c) describe the firmware path.
- [UEFI image services](https://uefi.org/specs/UEFI/2.10/07_Services_Boot_Services.html) document loading, starting and unloading images.
