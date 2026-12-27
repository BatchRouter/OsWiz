# Hardware-assisted KernelWiz guests on Windows x64

The WHP profile runs KernelWiz on one virtual CPU through [Windows Hypervisor Platform](https://learn.microsoft.com/en-us/virtualization/api/hypervisor-platform/hypervisor-platform). The Windows runner loads the same flat kernel and app files used by the TCG tests. Each launch creates a new partition. There is no QEMU or firmware in that launch path. ShellWiz itself and the 20 graphical Wiz programs still need Linux in WSL 2. The GPU profile uses Mesa D3D12 for Linux applications. The standalone guests are serial-only.

## Build and run

Follow [the upstream desktop steps](upstream-desktop.md) through staging the kernel applications. The BusyBox input is required for this profile. Use an x64 Windows host with WHP already available, Ubuntu 24.04 in WSL 2 with Windows interop, and a workspace on the Windows drive. Start in the repository root in PowerShell.

```powershell
cargo test --locked --manifest-path native/whpwiz/Cargo.toml
cargo build --release --locked --manifest-path native/whpwiz/Cargo.toml --target-dir out/whp-build
cargo build --release --locked --manifest-path native/vmwiz/Cargo.toml --target-dir out/whp-build
New-Item -ItemType Directory -Force out/gui/whp | Out-Null
Copy-Item out/whp-build/release/whpwiz.exe out/gui/whp/
Copy-Item out/whp-build/release/vmwiz.exe out/gui/VMWiz-whp.exe
```

From WSL, set LAB and REAL_STAGE to the private workspace and final staged desktop. Set QEMU to the x86-64 QEMU executable or the lab wrapper. The comparison also needs the same build tools used for the kernel probes.

```bash
set -e
cp "$REAL_STAGE/lib/kernelwiz"/{kernelwiz.bin,linux.elf,windows.exe,macos.macho,busybox} out/gui/whp/
bash scripts/configure-viewer.sh
python3 -m unittest discover -s tests -p 'test_*.py'
python3 tests/whp.py --qemu "$QEMU" --samples 5
REAL_RUN="$LAB/real/whp-$(date +%s)" OSWIZ_RENDERER=d3d12 python3 tests/whp_session.py
```

In Windows, run `out/gui/VMWiz-whp.exe --shellwiz-whp`. The bridge compares its five data files with the staged files, checks the hypervisor and boots the kernel self-test. A mismatch or failed boot stops startup. Select `--shellwiz-gpu` for the TCG guest CPU with D3D12, or `--shellwiz` for TCG with software rendering. No profile changes the host hypervisor configuration.

For a local archive, set WHPWIZ to the absolute path of whpwiz.exe when running scripts/local-bundle.sh. The bundle records hashes for the runner and all five inputs. Keep the bundle private. Its checksum files detect accidental changes, and require a trusted local copy.

The optional [boot filesystem profile](boot-files.md) uses out/gui/whp-files for the matching runner, kernel and modules, including hwz.tar. Build and stage the corresponding host directory before launching a desktop with that archive. The ordinary profile still uses out/gui/whp. Pass --files to tests/whp.py for the extended comparison.

## What crosses the boundary

The per-session socket mapped into the desktop accepts only three fixed program IDs and a limited BusyBox syntax for cal, factor and seq. The boot filesystem profile also accepts three exact HashWiz operations on files already inside its read-only volume. The service runs outside the Linux desktop sandbox. It supplies no shell, user path, stdin or guest environment to the Windows process. Each accepted request waits for the kernel success marker, the expected termination status and a complete serial reply. The service refuses failed requests. The Windows CLI used by the tests can also pass other printable BusyBox arguments directly.

The standard profile allocates 32 MiB of zeroed RAM, checks the fixed Multiboot v1 header at 8 MiB and bounds one external module to 2 MiB. The [packaged profile](packaged.md) selects 192 MiB for a larger ustar module and permits up to 48 MiB. Larger archives up to 80 MiB use the [extended 512 MiB profile](guest-display.md#shellwiz-on-kernelwiz). It [maps guest RAM](https://learn.microsoft.com/en-us/virtualization/api/hypervisor-platform/funcs/whvmapgparange) with read, write and execute access. KernelWiz installs the guest page permissions. The [VP run loop](https://learn.microsoft.com/en-us/virtualization/api/hypervisor-platform/funcs/whvrunvirtualprocessor) handles only the expected kernel port accesses. UART output stops at 16 KiB. A [cancellation worker](https://learn.microsoft.com/en-us/virtualization/api/hypervisor-platform/funcs/whvcancelrunvirtualprocessor) requests exits every 10 ms and the loop delivers interrupt 32 when enabled. This approximates the timer needed by the watchdog. It does not model a complete interrupt controller or accurate wall time. The loop checks an eight-second deadline between exits and the bridge sets a separate twelve-second process timeout.

Keep the explicit 16-byte alignment of the register buffers and exit context. The Windows SDK aligns WHV_UINT128 to 16 bytes. The windows-sys 0.61.2 layout on this target needed an aligned owner. An early unaligned watchdog trial terminated the host test process with an access violation. The repeat tests below passed after the fix.

## Reference check on 27 December 2026

The kernel SHA-256 was `aec9838f182220eb2b69d11aa04f3eadfcfa4a133e725fa8b4cfb9caf90dcc70`. Direct self-test returns process status 33 on successful debug exit. The tests compare serial output and module status as well as that code.

- Five paired launches for each of ten workloads matched byte for byte. These covered three purpose-built console examples and seven invocations of the original Alpine BusyBox ELF. The Linux and Windows examples have host control runs. No macOS host control was available.
- Median launch-to-exit times across workloads ranged from 58.2 to 78.9 ms for WHP and 173.6 to 252.5 ms for TCG. The measurement includes process startup, boot, program and teardown. It includes WSL interop on the WHP path. TCG used a Nehalem CPU model, 64 MiB and firmware. The different boot paths preclude a general CPU or application performance claim.
- The guest rejected truncated ELF, PE and Mach-O files. Three repetitions each of the memory and spin probes matched TCG with module results 0x100 and 0x402 respectively. The second result means the guest watchdog stopped the loop.
- The desktop test checks the actual double-click and TermWiz report flow and records the backend handling each request. The expected sequence is Linux, Windows, Mac, BusyBox calendar and BusyBox factor. With the optional filesystem, the test also checks three HashWiz operations and verifies the self-digest against the original executable bytes.

The launcher is for trusted local test images. It has no disk, network, GPU, Windows kernel, Darwin kernel or general graphical loader. The desktop and the kernel lab have separate input and graphics paths.
