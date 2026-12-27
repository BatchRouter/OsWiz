# KernelWiz 0.1.0 • First standalone boot

This records the original serial build at b79e69f. The [graphical build](graphical.md) and current serial lab load at 8 MiB.

27 December 2026. The original OsWiz build is a freestanding kernel. WSL2 hosted the compiler and QEMU here. Inside the VM, [QEMU's Multiboot loader](https://github.com/qemu/qemu/blob/master/hw/i386/multiboot.c) loads just the OsWiz binary at 1 MiB. Its header specifies the load and entry addresses and the end of zero-initialized memory.

## Execution

* The entry stub checks the handoff, sets up a GDT, enables paging, long mode, NX and SYSCALL, and calls Rust in ring 0. The virtual PC uses a 16550-compatible serial port for input and output. A timer wakes the idle console at about 100 Hz so it can halt between input checks.
* The first 2 MiB are supervisor-only. A task sees one read/execute page at 4 MiB and a writable, non-executable stack page after a gap. The same two pages are cleared and reused for each task. The kernel selects the calling convention when it launches a probe. There is no preemptive scheduler.
* The processor enters ring 3 using IRETQ. Calls cross into the kernel with SYSCALL, switch to a kernel stack, save the register frame and invoke Rust. Ordinary calls resume with SYSRETQ. Exit returns to the console's saved continuation. The fault test checks the faulting address, origin and access type, then discards the task. See the [Intel architecture manuals](https://www.intel.com/content/www/us/en/developer/articles/technical/intel-sdm.html) for the CPU mechanisms.

## Evidence

QEMU 8.2.2 ran the 11,016-byte image with TCG, one CPU and 64 MiB RAM. Its SHA-256 was `a8a5668f0a5f76bd2620ace923f77a43bd69d6cadf789b4de5a559b2a1c24eeb`. The [serial test](../tests/console.py) saw 5 tasks and 13 calls at the first prompt, then 14 tasks and 35 calls after interactive checks. It required two complete suite passes and the expected shutdown result. The earlier busy-wait console occupied approximately one host core. Timer-based sleep reduced that substantially. No bare-metal performance inference follows from TCG.

| Test | Passed | Limit |
|---|---|---|
| Linux ELF | The same linked test file ran under Linux and KernelWiz. It checked ring 3, getpid, an unknown call, write and exit. | One fixed-address segment with no libc, interpreter, dependencies or startup arguments. |
| Win64 | The same assembly function returned 37 in a native Windows PE control and a KernelWiz user task. Four integer arguments use registers, the fifth uses the stack, and the caller reserves shadow space. | The kernel test links the function directly. It does not load a PE, run Win32 or provide an NT kernel. |
| Darwin | The raw probe checked x86-64 BSD getpid, write, exit and carry-based failure with errno 78. | No Mach-O loader, frameworks or Mac reference run. |
| Protection | A user read of the supervisor page produced the expected page fault and the next ELF still succeeded. | The kernel handles only this controlled fault and timer interrupts. It is unsafe to accept arbitrary code. |

The dispatch tables follow [Linux syscall numbers](https://github.com/torvalds/linux/blob/master/arch/x86/entry/syscalls/syscall_64.tbl), [XNU BSD numbers](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/kern/syscalls.master), [XNU syscall classes](https://github.com/apple-oss-distributions/xnu/blob/main/osfmk/mach/i386/syscall_sw.h), [XNU return flags](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/dev/i386/systemcalls.c) and [Darwin errno definitions](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/sys/errno.h). The Win64 probe follows [Microsoft's calling convention](https://learn.microsoft.com/en-us/cpp/build/x64-calling-convention).

### Reproduce the controls

The Linux probe is linked by [build.rs](../kernelwiz/build.rs). Run the generated `linux` file from the target's build output on x86-64 Linux. The reference executable SHA-256 was `2cbb966ff31a8ed019e16ec61a8201cd3cd5855736b6b6d4a177cd5219f7b159`.

To make the separate native Windows control with GNU binutils supporting i386pep, run these from the repository root.

```sh
mkdir -p out
as --64 -o out/win64.o kernelwiz/probes/win64.S
ld -m i386pep --no-insert-timestamp --entry wincheck --subsystem console -o out/win64.exe out/win64.o
```

On Windows run `out\win64.exe` and check `$LASTEXITCODE` in PowerShell. The expected value is 37. The Windows startup code consumes the entry function's return value. KernelWiz uses its own [test wrapper](../kernelwiz/probes/winentry.S) to submit the result to the exit service.

## Original roadmap before the graphical port

Start with complete exception handling, checked user memory access, per-task address spaces, a physical page allocator and a scheduler. Then add a RAM filesystem, a framebuffer, keyboard input and two separately owned windows. Keep the existing Linux desktop as a comparison target. Running ShellWiz directly would also require a compatible runtime, graphics and input interfaces, IPC and the platform services that its Linux code expects. Supporting apps from another OS will require much more than matching system call numbers.
