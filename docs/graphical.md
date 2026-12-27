# KernelWiz graphical lab

This experimental guest runs a standalone Rust kernel on QEMU. The desktop is a local test interface built with an adapted window model, icons and wallpaper. It cannot run the Linux or Windows ShellWiz executable or the full Wiz apps. For those, use the [upstream Linux session](upstream-desktop.md).

## Build and run

The prerequisites are listed in the [README](../README.md). You also need Clang and LLD with ELF, PE and Mach-O support, Git, tar, patch, QEMU standard VGA, an SDL-enabled QEMU and a graphical session. Use a normal Linux-readable ShellWiz clone containing commit `7621ee960fa5e550667bda93bc87d59faa9fa8bc`. The build reads Git objects, so uncommitted changes and the checked-out branch do not affect it.

```sh
export SHELLWIZ=../ShellWiz
CHECK_SESSION=1 bash scripts/build-desktop.sh
python3 tests/graphical.py --qemu "$(command -v qemu-system-x86_64)" \
  --kernel out/oswiz.bin --out out/graphical --smoke
bash scripts/desktop.sh
```

The boot script runs a diskless, single-vCPU, 64 MiB QEMU machine with no network. Use `QEMU` for another executable and `OUT` for another output directory. With a prebuilt image, keep the accompanying notices and run the last command only. TCG was used for testing. KVM is optional and unverified. Close the window or choose Power and confirm shutdown. The latter produces a successful guest exit in the serial log.

## Try it

| Action | Result |
|---|---|
| Click the four tiles or right-click | Open Start, type an app name, use arrows and Enter |
| F1, F2, F3, F4 | Welcome, Terminal, Calculator, Settings |
| Type `status` then Enter in Terminal | Read the running task ID and kernel call count |
| Type `help`, `apps`, `open notes`, `date` or `poweroff` | Use the built-in command interpreter |
| Drag the title bar | Move an unmaximized window within the work area |
| Click a taskbar icon | Launch, minimize or restore that window |
| Click the rightmost sliver | Minimize all windows |
| Open Settings, then Themes | Switch between light and dark mode |
| Double-click a program on the right | Run one of the three [bundled fixtures](../apps/README.md) |
| Ctrl+Alt+G in QEMU SDL | Release captured input to the host |

The keyboard uses a US ASCII layout. Host shortcuts may intercept Alt+Tab, Alt+F4 and the Windows key. The clock reads the emulated RTC in UTC. The NoteWiz lab stores eight Markdown notes of up to 2048 bytes each in RAM, with links, backlinks and a graph. Calculator uses fixed-point arithmetic with six fractional digits. There is no filesystem, network, clipboard, persistence or external application loader. All built-in windows share one task and trust boundary. The bundled programs run one at a time in a separate user memory region. A guest panic ends the VM.

## Source and execution

* [ShellWiz](https://github.com/BatchRouter/ShellWiz/tree/7621ee960fa5e550667bda93bc87d59faa9fa8bc) supplies the wallpaper and pointer painters. The build runs these on the host. The private [session patch](../desktop/shellwiz.patch) contains the freestanding port from local ShellWiz commit `4ad98a4`. It adapts the window model, search ranking and calculator. The optional session tests include controls against the hosted implementations. The build applies the patch to an extracted temporary tree and never modifies ShellWiz. The Linux and Windows ShellWiz binaries still depend on their host platforms.
* [DesignWiz](https://github.com/BatchRouter/DesignWiz/tree/caf6d042cacaea306defe92f23442946f3fd1f82) supplies the icons and Inter font. The reviewed binary atlases are included. To refresh them, run `python3 desktop/assets.py ../DesignWiz` with Pillow and resvg-py. Keep licenses and notices alongside the image.
* The Multiboot image starts at 8 MiB. KernelWiz runs the original five probes before entering the desktop. Standard VGA uses a supervisor-only PCI framebuffer. An absolute VirtIO tablet is preferred, with PS/2 fallback. Keyboard input is polled and an idle call sleeps until a timer interrupt.
* The shell is linked at virtual 64 MiB and backed by physical RAM at 32–56 MiB. The loader copies into non-executable pages and changes their permissions before entering ring 3. Virtual 64–66 MiB holds executable read-only code, 66–76 MiB holds read-only assets and 76–88 MiB holds writable data, a 1152 × 720 BGRX shadow at 80 MiB and a stack. Only code is executable in this region.
* The session's own ABI uses RAX for the number and result, RDI and RSI for arguments. Calls 1, 2, 3, 4, 39 and 60 handle events, presentation, RTC, call count, PID and exit. The display call copies a checked rectangle from a fixed address. Pointer-only movement sends two small rectangles. Other changes repaint the desktop. The driver logs `SHELLWIZ_READY ring=3` after the first valid presentation.

## Verification and next step

The QMP test sends keyboard and mouse events to the emulated devices. It checks framebuffer pixels after launching, dragging, searching, changing theme, maximizing, restoring, minimizing and closing. It requires the guest shutdown marker and exit code 33. Screenshots are saved locally for inspection. This exercises the graphical boot independently of the serial smoke test.

Run `tests/native.py` and `tests/pointer.py` with the same QEMU, image and output options, omitting `--smoke`. These tests check full console reports, fault recovery, a watchdog, pointer reversal, drag and release. A legacy log marker still says SHELLWIZ_READY. It identifies the first frame from the lab task only. General Linux, Windows and macOS application compatibility remains unimplemented.
