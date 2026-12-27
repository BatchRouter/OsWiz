# EFI filesystem reader control

The default control build of this freestanding x86-64 UEFI application inventories a second lab volume.
It uses the firmware's boot services and file protocols. It never loads or
executes the target file. All application diagnostics go to I/O port
`0xe9`. This is a trusted synthetic-media test for ordinary QEMU and OVMF.

The optional `load` and `start` builds use the same reader and add image services. See the [KernelWiz lab](../../docs/efi-reader.md) for their input pins and distinct outcomes. Only the `start` variant invokes the DVD application. The synthetic control below always uses the default build.

## Run

Use an x86-64 Linux system with GCC, GNU ld supporting `i386pep`, Python 3,
QEMU x86-64 and an existing combined, non-Secure-Boot `OVMF.fd`. No EFI
toolkit, host mounts, package installation or network connection is needed.

```sh
cd experiments/efi-reader
work=$(mktemp -d /var/tmp/efi-reader.XXXXXXXX)
bash build.sh "$work"
TMPDIR="$work" python3 control.py "$work/BOOTX64.EFI" /path/to/OVMF.fd
```

The optional `--qemu` and `--firmware` arguments select a QEMU executable
and its firmware search directory. For the repository's unpacked QEMU,
use the executable directly so the legacy BIOS wrapper does not run.

```sh
demo=$(realpath ../../out/demo)
LD_LIBRARY_PATH="$demo/lib" QEMU_MODULE_DIR="$demo/lib" TMPDIR="$work" \
    python3 control.py "$work/BOOTX64.EFI" "$OVMF" \
    --qemu "$demo/qemu" --firmware "$demo/firmware"
```

The control creates two disposable 1.44 MB FAT12 images per boot and
attaches both to QEMU as read-only virtio block devices. Only the first
contains this reader. The second contains inert patterned bytes named
`\EFI\BOOT\BOOTX64.EFI` in the positive case and `OTHER.BIN` in the
negative case. The temporary images and debug logs are removed at exit.
Do not substitute a system disk or personal media.

## Protocol and limits

The reader calls `LocateHandle(ByProtocol)` separately for Block I/O and
Simple File System. It uses the loaded image's device handle to skip its
own boot filesystem, then checks the other filesystem handles against
the Block I/O list. It opens the fixed path read-only, obtains the file
length with `GetInfo`, reads the exact bytes into a firmware pool and
calls `CalculateCrc32`. The control compares that result with Python's
`zlib.crc32`. CRC32 checks data transport only.

Bounds are 64 handles per protocol, a 512-byte file information buffer
and 4 MiB of file data. The first matching path is used. Missing paths,
unsupported layouts, protocol failures and oversized files produce
`EFI_READER_MISSING`. On success the application writes `0x10` to the
QEMU debug-exit port `0xf4`, or `0x11` on failure. QEMU returns status
33 or 35 respectively. If the device is absent and the port is ignored,
the application returns to firmware.

Verified with stock Ubuntu OVMF 2024.02, Q35, one Nehalem CPU under TCG,
256 MiB RAM and no network, serial port or monitor. Both boots reported
`EFI_READER_HANDLES block=2 fs=2`. The positive result was
`EFI_READER_OK bytes=131119 crc32=0x2bfe9ef3`. The negative result was
`EFI_READER_MISSING` even though the reader itself was present at the same
path on the first volume. This control does not exercise KernelWiz or boot
a guest operating system.
