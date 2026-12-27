# Running the desktop's own Linux executables on KernelWiz

The graphical session runs on Ubuntu under WSL 2. KernelWiz now starts a subset of its original dynamically linked x86-64 programs without Linux in the guest. The standard HashWiz icon opens the graphical Linux app. Double-click **HashWiz CLI** below BusyBox to run the same packaged hwz bytes in a fresh KernelWiz VM through TermWiz. Enter **sha256**, then **self** to read the entire executable. Save the last output to this session's Documents folder with **S**. Quit with **Q**.

## What worked

We compared the ELF bytes to the contents of the [ShellWiz preview package](https://github.com/BatchRouter/ShellWiz/actions/runs/52113453225) and [HashWiz development package](https://github.com/BatchRouter/HashWiz/actions/runs/52112105152). Both matched exactly. No patch, recompilation, stripping or relinking step was involved. ShellWiz 0.1.17 remains a candidate.

| Command | Result on the Windows Hypervisor Platform and QEMU TCG |
|---|---|
| 20 original executable version queries | All matched the Linux control. The [test list](../tests/packaged.py) includes CLI companions such as spacewiz-scan. |
| shellwiz --help | All 2,244 bytes matched, including the settings and action list. |
| keywiz --self-check | Same successful exit and empty output. |
| gwz --threads 1 KernelWiz message.txt | Found the text and line number. Case-insensitive search also matched. |
| hwz hash --jobs 1 message.txt empty.txt | Both BLAKE3 digests matched. |
| hwz hash --jobs 1 --algorithm sha256 hwz | All 21,018,344 bytes were read. The digest matched the independent host calculation. |

All 26 cases compared exact serial transcripts across the two VM implementations and successful output with Linux. A separate suite repeated 13 workloads five times each. The two desktop paths produced identical saved files for all five shortcuts. Launch tests establish neither graphical operation on KernelWiz nor feature coverage within each program.

## Loader and isolation

* Both the application and its ELF interpreter run in ring 3. KernelWiz validates the ELF headers, segments, permissions, stack, TLS and interpreter name. It sets up a [Linux-style process stack](https://man7.org/linux/man-pages/man3/getauxval.3.html) including AT_BASE, AT_ENTRY, AT_PHDR and 16 bytes of CPU entropy. The [interpreter](https://man7.org/linux/man-pages/man8/ld.so.8.html) performs relocations and loads libgcc_s, libm and libc from the private boot archive. See also the [Linux ELF implementation](https://github.com/torvalds/linux/blob/master/fs/binfmt_elf.c).
* The packaged command profile allocates 192 MiB. The archive is capped at 48 MiB and ends below 64 MiB. Physical memory at 96 to 160 MiB backs a 64 MiB user window at 512 MiB with a guarded 2 MiB stack. The [ShellWiz preview](guest-display.md#shellwiz-on-kernelwiz) uses a separate 512 MiB VM and a larger window. Fixed addresses simplify testing. There is no address randomization, demand paging, disk, host mount or network. The CPU must expose RDRAND. TCG tests configure it explicitly.
* The [private mappings](https://man7.org/linux/man-pages/man2/mmap.2.html) copy ELF bytes into dedicated frames. Fixed segment replacements require existing mappings inside the arena. Anonymous pages cannot become executable. The loader can [remove write permission](https://man7.org/linux/man-pages/man2/mprotect.2.html) on relocated data. Writable executable segments and executable stacks are rejected. File metadata supports newfstatat with AT_EMPTY_PATH.
* Repeated hardware runs exposed a fault on timer IRET after SYSRET. A direct selector probe reproduced it. Including the user privilege bits in STAR restored SS 0x1b and CS 0x23. The probe passed and 16 consecutive hardware self-hashes matched. See the [segment layout](https://github.com/torvalds/linux/blob/master/arch/x86/include/asm/segment.h) and [STAR initialization](https://github.com/torvalds/linux/blob/master/arch/x86/kernel/cpu/common.c).
* One CPU executes one task. The program break is fixed. Files are immutable. There is no general signal delivery, thread creation, X11, Wayland or GPU service in the guest. Only use trusted lab programs. The next graphical milestone is a real display connection and input loop, with enough memory, descriptors, IPC and scheduling for the upstream application.

## Reproduce privately

Begin with a fresh verified [upstream desktop](upstream-desktop.md), the [WHP runner](whp.md), QEMU_BUNDLE, BUSYBOX_STATIC and QEMU. The tested Ubuntu runtime used libc6 2.39-0ubuntu8.14 and libgcc-s1 14.2.0-4ubuntu2~24.04.2. The script records package versions, hashes and notices. Only copy executable and library files into the local lab. Never publish the assembled test archive.

```bash
unset HASHWIZ_MODULE
HASHWIZ_DYNAMIC=1 bash scripts/stage-kernel-apps.sh "$LAB/real/packaged-desktop"
export REAL_STAGE="$LAB/real/packaged-desktop"
guest="$REAL_STAGE/lib/kernelwiz"
mkdir -p out/gui/whp-dynamic
# Supply the Windows build of whpwiz.exe in this directory before testing.
cp "$guest"/{kernelwiz.bin,linux.elf,windows.exe,macos.macho,busybox,hwz.tar} out/gui/whp-dynamic/
python3 tests/packaged.py --qemu "$QEMU" --stage "$REAL_STAGE"
python3 tests/whp.py --dynamic --qemu "$QEMU" --samples 5
python3 tests/bootfs.py --dynamic --qemu "$QEMU" --kernel "$guest/kernelwiz.bin" \
    --hwz "$REAL_STAGE/bin/hwz" --archive "$guest/hwz.tar" --busybox "$guest/busybox"
REAL_RUN="$LAB/real/packaged-test" OSWIZ_RENDERER=d3d12 python3 tests/whp_session.py
bash scripts/configure-viewer.sh
```

For a local Windows menu, add `--keep <new-directory>` to the packaged test and copy [packaged-demo.py](../scripts/packaged-demo.py) into that directory. Run it with Python 3 on Windows. The menu verifies each guest file against the generated checksums before launch. The `--check` option runs all 26 commands. The Windows process starts a VM for each request and prints the guest output. The desktop socket accepts only its existing fixed command list. The [static musl build](boot-files.md) remains available for the small profile.
