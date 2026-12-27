# OsWiz

**KernelWiz is the base of OsWiz.** The current build boots a standalone Rust kernel on one x86-64 CPU in QEMU. It has a live serial console, user-mode tasks, page protection and a few system calls. The VM has no drives, shared folders or network. No Linux, Windows or macOS guest image is involved.

The [graphical build](docs/graphical.md) boots into a native freestanding port of ShellWiz with a taskbar, Start search, mouse and keyboard input, and six built-in windows. It runs one user-mode process. All state is temporary. There is no installer or general application loader. The [Linux reference lab](docs/linux-lab.md) is a separate comparison environment for Wine and the hosted desktop stack.

## Run it

On x86-64 Linux or WSL2, use stable Rust, GNU binutils for x86-64, Python 3, Bash, GNU coreutils and QEMU system x86 with its Multiboot firmware. The build uses Rust's [freestanding target](https://doc.rust-lang.org/rustc/platform-support/x86_64-unknown-none.html).

```sh
rustup target add x86_64-unknown-none
# Desktop requires a sibling ShellWiz clone, Git, tar, patch and QEMU SDL.
CHECK_SESSION=1 bash scripts/build-desktop.sh
bash scripts/desktop.sh

# The smaller serial lab builds independently.
bash scripts/build.sh
bash scripts/boot.sh smoke
bash scripts/boot.sh console
```

With a prebuilt `out/kernelwiz.bin`, only the boot step is needed. The default is QEMU TCG with 64 MiB of guest RAM and a Nehalem virtual CPU. Set `ACCEL=kvm` only if KVM is available. The lab uses QEMU's debug-exit device to end the guest. The wrapper treats exit status 33 as successful shutdown.

The following commands are available in the serial lab. In the graphical build press F2 and enter `help`.

| Command | What it does |
|---|---|
| `status` | Show task and system-call counts |
| `linux` | Run an embedded static ELF64 program in ring 3 |
| `win64` | Call a Win64 integer function and check that it returns 37 |
| `darwin` | Exercise Darwin-style x86-64 BSD calls and error flags |
| `guard` | Check that a user task cannot read the kernel's first page |
| `test` | Run all probes, then rerun the ELF after the expected page fault |
| `poweroff` | End this VM |

## What is running

[Entry assembly](kernelwiz/entry.S) handles the Multiboot handoff, long mode, page tables, privilege transitions, system-call entry, timer interrupts and the expected fault. [Rust](kernelwiz/main.rs) owns the console and sequential test execution. [Format and ABI checks](kernelwiz/lib.rs) validate the narrow ELF layout, resolve call numbers and bound reads. No external program can be supplied from the prompt.

Read [the evidence and limits](docs/kernelwiz.md) before extending it. The [earlier research](docs/research.md) covers the Linux compatibility baseline. Its Wine result applies only to that environment.

## Verify

```sh
cargo fmt --check
cargo test --locked
cargo clippy --locked --lib --tests -- -D warnings
cargo clippy --locked --release --target x86_64-unknown-none --bin kernelwiz -- -D warnings
bash scripts/build.sh
bash scripts/boot.sh smoke
```

Use [the development guide](AGENTS.md) to check incoming Wiz work. Keep experimental kernels inside disposable VMs.
