# Experiment log • 27 December 2026

> Linux reference study. The [current OsWiz kernel](../README.md) boots independently. These findings describe the earlier Linux design.

## What actually ran

| Execution path | Control or observed result |
|---|---|
| Windows x64, native | The Rust PE printed OSWIZ_PE_EVENT_OK and exited 37. |
| Ubuntu 24.04 x86-64 on WSL2, Wine 9 | Identical file hash, marker and exit 37, using a fresh temporary prefix. No Windows guest inside Linux. |
| OsWiz base in QEMU | Linux started the static Rust init as PID 1. Its unprivileged ELF child reported UID 1000 and exited 0. Serial commands status, native, unknown-command handling and shutdown passed. |
| OsWiz plus Wine in QEMU | Native check passed. The same Windows executable ran in a new RAM-only prefix under UID 1000. The parent required the exact output line and exit 37 before reporting success. |
| Desktop and Mac | No graphical app, Mac binary, hardware acceleration or installed OS tested. |

The probe uses [CreateEventW](https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-createeventw) with auto-reset and initial state off. A zero-duration [wait](https://learn.microsoft.com/en-us/windows/win32/api/synchapi/nf-synchapi-waitforsingleobject) must time out, signaling must succeed, a wait must succeed once and the next must time out again. The fixture closes the handle, checks the byte count written and returns a deliberately nonzero code so a wrapper that discards exit status will fail. This is a single-threaded semantic test, not a graphics, concurrency or performance result.

## Reproduce

The reference build used Rust 1.100.1, Ubuntu 24.04 amd64, Linux 6.8.0-163-generic from the Ubuntu archive, QEMU 8.2.2, SeaBIOS, two virtual CPUs, and Wine 9.0 from Ubuntu. The WSL2 kernel was 6.18.58.1-microsoft-standard-WSL2. The host exposed no /dev/kvm. [QEMU TCG](https://www.qemu.org/docs/master/system/introduction.html) emulated the entire x86 test machine. This is separate from the Wine API path. Do not compare guest uptime to real boot speed.

Build the Windows control with Rust's x86_64-pc-windows-msvc target in PowerShell in the checkout. The fixture uses raw DLL imports and the Rust linker. Only run this repository's own fixture.

```powershell
New-Item -ItemType Directory -Force out | Out-Null
rustc --edition 2024 fixtures/event.rs --target x86_64-pc-windows-msvc -C linker=rust-lld -C opt-level=s -C panic=abort -C link-arg=/entry:start -C link-arg=/subsystem:console -C link-arg=/Brepro -o out/event.exe
if ($LASTEXITCODE -ne 0) { throw 'Fixture build failed' }
.\out\event.exe
if ($LASTEXITCODE -ne 37) { throw 'Unexpected event result' }
Get-FileHash out/event.exe
```

On Linux follow [the build steps](linux-lab.md) with the same file. The base is a [newc archive](https://docs.kernel.org/driver-api/early-userspace/buffer-format.html) with the [kernel's /init entry point](https://docs.kernel.org/filesystems/ramfs-rootfs-initramfs.html). The optional builder needs dpkg-deb, Ubuntu noble main and universe indexes, the Ubuntu glibc loader, libgcc, libm, libunwind8 and liblzma5. It checks hashes for Wine, libwine and MinGW zlib. The base image uses 256 MiB of configured VM memory and the Wine image uses 3 GiB. Keep about 2 GiB free for assembly.

```sh
bash scripts/build-linux.sh
bash scripts/boot.sh linux-smoke
timeout 60 python3 tests/linux_console.py
bash scripts/windows.sh out/event.exe
bash scripts/boot.sh windows
```

The Wine loader is specific to the Ubuntu package layout. This small environment omits a display server, font rendering and 32-bit Windows support. Expect messages about FreeType and a missing syswow64 helper. These do not count as success. The test only passes when the fixture itself returns the exact marker and status, the guest reports completion, and there is no kernel fault in the log. A real Windows app may depend on any of the omitted components. No registry or installed app persists.

For the desktop package study, use the matching trusted archive keyrings on an amd64 APT host. The unmodified Debian case is expected to report a missing recommended policy agent on the tested snapshot.

```sh
bash scripts/resolve.sh noble
bash scripts/resolve.sh trixie
bash scripts/resolve.sh trixie mate-polkit
```

## Artifact fingerprints

| Artifact | Size in bytes | SHA-256 from the tested build |
|---|---:|---|
| Windows event.exe | 4,096 | `9c63c0550a8afcddc74d55037bc06955bcaa38100d0d10512be1997f3df66aef` |
| Base initramfs | 1,236,040 | `a3f85bd0d9759691fa3dc9c58910f7ea40bda940a4414dfb0be6fdd066f9de9f` |
| Wine initramfs | 684,371,008 | `03e446f40cbc7d22481284d4c16580720fc2c73396b62575b6b5a6c75e25f5d8` |
| Linux kernel | separate | `fd1bce36d1f445baf7e5c93bf05c0eb33ae48889dddc099401f7c7f3a90ceb65` |

Repeated assembly with the same inputs produced identical archive bytes. Compiler, host libraries, package indexes and kernel can move. This is not a hermetic, independently reproduced release. No third-party binaries are committed.

## Failed configurations and limits

* QEMU TCG with CPU model max booted the base, then the Wine run produced a kernel fault. Switching the virtual CPU to Nehalem passed the event test. The precise root cause has not been isolated. Keep a native CPU or KVM control before blaming Linux, Wine or hardware.
* Extracting Ubuntu packages without installing them initially left an unusable wineserver wrapper and a missing zlib1.dll. The builder links the actual 64-bit server and places the matching MinGW DLL in the Wine tree.
* Adding FreeType and its shared libraries alone to the image produced a failed Wine start with a kernel32 load error in the two-CPU test. The minimal console profile was retained. A desktop should use complete maintained packages with font configuration and graphics libraries.
* A fixed-delay console test sent input too early under load. [The test](../tests/linux_console.py) now waits for each prompt before sending the next command.
* The lab only runs controlled inputs, does not supervise arbitrary daemons, and relies on an external timeout. It has no production authentication, persistent state, bootloader, verified boot, update service or installer.
