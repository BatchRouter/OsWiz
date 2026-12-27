# Running the upstream HashWiz Rust CLI directly on KernelWiz

The [HashWiz CLI](https://github.com/BatchRouter/HashWiz/tree/796f4455235f6dfd1c77b053464cecbb31c08632) runs in ring 3 on KernelWiz. It reads a flat, read-only filesystem supplied with the executable. The regular HashWiz desktop icon still opens the upstream graphical Linux program. The additional **HashWiz CLI** shortcut opens the command in TermWiz. The shell and terminal still require Linux. Each command starts a new kernel instance.

The [packaged glibc profile](packaged.md) uses the desktop binary directly. The smaller profile documented here is a static musl build of the original project and Cargo.lock. It uses the project's existing no-default-features command-line target. Graphical builds still need more OS services. The build script performs no source edits. Review the [upstream Cargo features](https://github.com/BatchRouter/HashWiz/blob/796f4455235f6dfd1c77b053464cecbb31c08632/Cargo.toml) and [file handling](https://github.com/BatchRouter/HashWiz/blob/796f4455235f6dfd1c77b053464cecbb31c08632/src/files.rs) when updating the source.

## Reproduce

Use the [upstream desktop](upstream-desktop.md) and [WHP](whp.md) prerequisites. For the static CLI, the test used Rust 1.100.1, the x86_64-unknown-linux-musl target, GCC, GNU ld, musl development headers and musl-gcc. Install the target with rustup or point KW_MUSL_SYSROOT to the corresponding extracted Rust target sysroot. Set CC_x86_64_unknown_linux_musl to the musl C compiler. Cargo needs the locked dependencies cached or network access on the build machine.

```bash
revision=796f4455235f6dfd1c77b053464cecbb31c08632
curl -fL "https://codeload.github.com/BatchRouter/HashWiz/tar.gz/$revision" -o "$LAB/hashwiz.tar.gz"
export HASHWIZ_MODULE="$LAB/hashwiz-module"
export CC_x86_64_unknown_linux_musl=musl-gcc
bash scripts/hashwiz-module.sh "$LAB/hashwiz.tar.gz" "$HASHWIZ_MODULE"
# REAL_STAGE starts as the staged Linux desktop. Set QEMU_BUNDLE and BUSYBOX_STATIC first.
bash scripts/stage-kernel-apps.sh "$LAB/real/files-desktop"
export REAL_STAGE="$LAB/real/files-desktop"
mkdir -p out/gui/whp-files
cp "$REAL_STAGE/lib/kernelwiz"/{kernelwiz.bin,linux.elf,windows.exe,macos.macho,busybox,hwz.tar} out/gui/whp-files/
# Copy the new Windows whpwiz.exe into out/gui/whp-files before the hardware tests.
bash scripts/configure-viewer.sh
python3 tests/whp.py --files --qemu "$QEMU" --samples 5
REAL_RUN="$LAB/real/files-test" OSWIZ_RENDERER=d3d12 python3 tests/whp_session.py
```

For differential tests on Linux use the trusted build output hwz from the same build. Set CARGO_TARGET_DIR to an absolute private directory before the build to retain it. With an untrusted guest artifact, never execute a file extracted from that artifact on the host.

```bash
python3 tests/bootfs.py --qemu "$QEMU" --kernel "$REAL_STAGE/lib/kernelwiz/kernelwiz.bin" \
    --hwz "$CARGO_TARGET_DIR/x86_64-unknown-linux-musl/release/hwz" \
    --busybox "$BUSYBOX_STATIC" --archive "$HASHWIZ_MODULE/hwz.tar"
```

Keep these lab artifacts private. The staged volume includes the original executable, a 21-byte text file and an empty file. Its code and upstream notices are separate inputs. No host directory, drive, shell command or arbitrary filename crosses the WHP socket. The shortcut launches the default BLAKE3 calculation. Type **sha256** for both sample files, **self** to read the entire executable or **blake3** to return to the default. Type **S** to save the last output into the temporary desktop Documents folder. **Q** exits. Saving the result is a RunWiz operation in the Linux desktop. KernelWiz itself has no persistent storage.

## Kernel contract

A single Multiboot module may carry a raw executable or a restricted ustar archive up to 2 MiB. The first regular file is the executable. The kernel checks the header checksum, bounds, names, member type, uniqueness and two zero end blocks before mounting any member. It accepts up to eight flat names, with eight independent file descriptions. Files refer to immutable supervisor boot memory. Header checksums detect accidental damage to headers only. Use trusted build inputs and the external SHA-256 manifest for the complete package.

A Linux image has a 256 KiB non-executable stack with an unmapped guard. The loader bounds the static TLS template and passes program headers to libc, which initializes the thread pointer. It supports nonblocking descriptor polling and the SIGPIPE disposition used during [Rust startup](https://doc.rust-lang.org/src/std/sys/pal/unix/mod.rs.html). Fault handlers, general signal delivery, threads and dynamic ELF linking remain absent. The process runs with one worker. The limited file operations follow the Linux [open flags](https://man7.org/linux/man-pages/man2/open.2.html), [poll events](https://man7.org/linux/man-pages/man2/poll.2.html), [signal dispositions](https://man7.org/linux/man-pages/man2/sigaction.2.html) and [x86-64 stat layout](https://github.com/torvalds/linux/blob/master/arch/x86/include/uapi/asm/stat.h). Unsupported operations return errors. There is no directory traversal, write access or general POSIX environment.

The initial program aborted during Rust descriptor and SIGPIPE initialization. Once those worked, the first real hash attempt stopped at lstat. File tests now check Linux results, EOF, pointer rejection, failed-read offset preservation, seeking, metadata, closed descriptors, invalid archives and nonzero application exits. The 1,003,864-byte ELF self-check exercises repeated reads with the upstream 128 KiB buffer. Its digest in this build is `60be427d0af101f9f539991e355c32f21fbed5ae1c0fc2f532a46e15eaea8faa`. Build paths and toolchain differences can change the binary. The tests calculate the expected digest from the tested build.
