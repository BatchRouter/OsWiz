# Linux reference lab

> Linux reference study. The [current OsWiz kernel](../README.md) boots independently. These findings describe the earlier Linux design.

A Linux desktop research project from BatchRouter. The first prototype boots into a Rust console and tests a real Windows x64 executable through Wine. It runs in RAM with no guest drives, network or host directory shares.

**Start with [the research and recommendation](research.md).** The Linux experiment remains available as a reference. ShellWiz already has a Linux desktop and its own Rust Wayland compositor. Neither is included in this boot experiment.

| What works in the lab | What remains to prove |
|---|---|
| Linux kernel → Rust PID 1 → unprivileged native Rust process → power off | Login, desktop, hardware drivers, persistent updates, rollback and bare-metal performance |
| A self-authored PE32+ test exercises Win32 event behavior and propagates an exit code | General Windows apps, games, GPU acceleration, 32-bit dependencies and desktop integration |
| Research on Darling and authorized Mac integration | Running a Mac app locally |

## Boot the small system

Use x86-64 Linux, stable Rust with Cargo, GCC and static glibc development files, binutils, Python 3, Bash, GNU coreutils and QEMU system x86. Use a readable, trusted x86-64 Linux kernel with built-in initramfs, procfs, sysfs, devtmpfs, serial console and ACPI support. No root privileges are required. On an Ubuntu build machine a kernel can be extracted from a signed archive package without installing it.

```sh
mkdir -p out/kernel
(cd out/kernel && apt-get download "$(apt-cache depends linux-image-virtual | awk '/Depends: linux-image-[0-9]/ {print $2; exit}')" && dpkg-deb -x linux-image-*.deb .)
export KERNEL="$(realpath out/kernel/boot/vmlinuz-*)"
bash scripts/build-linux.sh
bash scripts/boot.sh linux-smoke
bash scripts/boot.sh linux-console
```

In the console type `status`, `native` or `poweroff`. This is a fixed command set. The test image has no installer or general shell. The default QEMU accelerator is TCG for portability. Use `ACCEL=kvm` only with working KVM. Keep the two environments distinct in results.

## Windows experiment

Use the [tested setup and control](experiments.md). On Ubuntu 24.04 amd64 with the Windows fixture built separately, run the following from the same directory with KERNEL still exported.

```sh
bash scripts/windows.sh out/event.exe
bash scripts/boot.sh windows
```

This optional image downloads three hash-pinned Ubuntu packages unless supplied in DEBS, copies selected host libraries, creates an ephemeral Wine prefix and checks exactly one fixture. Allow several minutes under TCG. A successful test prints `OSWIZ_PE_EVENT_OK exit=37` and `OSWIZ_DONE`. Never use the fixture argument for untrusted software.

## Verify changes

```sh
cargo fmt --manifest-path linux/Cargo.toml --check
cargo clippy --manifest-path linux/Cargo.toml --locked --all-targets -- -D warnings
cargo test --manifest-path linux/Cargo.toml --locked
python3 -m unittest discover -s tests
bash scripts/build-linux.sh
bash scripts/boot.sh linux-smoke
timeout 60 python3 tests/linux_console.py
```

See [development notes](../AGENTS.md) before integrating a Wiz project. This repository contains source and research. Generated kernels, runtime binaries and personal files stay out of version control.
