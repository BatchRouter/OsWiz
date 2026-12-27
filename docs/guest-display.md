# Graphical Linux clients on standalone KernelWiz

Double-click **XEyes** and **XCalc** in the hardware profile. Each runs in a separate diskless KernelWiz VM. Both use the unmodified Ubuntu x11-apps 7.7+11build3 executable with the original dynamic loader and libraries. The shell, X server, compositor and window manager still run in the temporary Linux session. The client programs execute in ring 3 on KernelWiz using the Windows Hypervisor Platform. Neither program is a replacement for a Wiz desktop app.

## What was measured

The test launches both programs with real RFB pointer packets on the 1440 × 900 upstream ShellWiz desktop. Both windows were present at once. Clicking 7, +, 3 and = displayed 10 in the calculator. This value was checked visually. The test measures the pupil center inside the right eye directly from the framebuffer. Moving left to right changed its x coordinate from 1159 to 1277. Moving up to down changed its y coordinate from 327 to 452. Both guest kernels returned their startup and successful app exit records after the close buttons were clicked.

Each client ELF was compared against the corresponding file inside the original Ubuntu package. The launcher checks the staged guest inputs against the local VM runner directory. The calculation and eye movement were also exercised as standalone client tests against a private X server. XCalc uses fallback fonts with the built-in server font path. A first UI test waited too long for the optional welcome screen. Another failed because a large RFB update arrived in several reads. The test now bounds welcome detection and reads the complete update before checking pixels.

## How data flows

1. ShellWiz launches RunWiz from an ordinary desktop entry. The application-specific socket accepts a fixed launch request. The desktop supplies no executable path or command line.
2. WHPWiz boots a 192 MiB VM. Its one process gets a fixed DISPLAY and guest-local environment. The loader maps the packaged shared libraries, and the guest handles file access, clocks, stream descriptors, vectored I/O, polling, event counters, timers and a bounded epoll set.
3. The only accepted display address is the private X71 Unix socket. The kernel checks every user span and moves up to 64 KiB through a supervisor buffer. A synchronous I/O exit transfers requests to the runner. The broker connects only to the per-session server, with eight channels per VM. No protocol replay, image matching or app-specific drawing code participates.
4. X11 draws windows and returns input to the client. VMWiz carries the private desktop's frames and absolute pointer events. Closing a guest window ends its process. The display VM watchdog permits long waits for input. The console profile keeps its shorter fixed wall time.

This is a trusted-program lab. X clients share the nested display and can observe one another. Keep the environment disposable and use only the verified images. There is no general networking, host clipboard or file forwarding through the display device. Linux support is limited to the tested syscall subset. The [X11 protocol](https://www.x.org/releases/current/doc/xproto/x11protocol.html), [Unix socket addressing](https://man7.org/linux/man-pages/man7/unix.7.html), [epoll API](https://man7.org/linux/man-pages/man2/epoll_ctl.2.html) and [mapping rules](https://man7.org/linux/man-pages/man2/mmap.2.html) informed this implementation.

## ShellWiz's current boundary

The real 0.1.17 candidate previously stopped because it had no display. Its preview now opens three X11 connections, queries RANDR and XKEYBOARD, initializes its event loop and talks to GLX. It exits with code 1 when glutin finds no suitable GL configuration. The regular session also requests a supervisor process, pipes and process creation. The full desktop still needs WSL 2.

The Linux control loaded libGLX_mesa, a roughly 42 MiB Gallium library and a roughly 137 MiB LLVM library. Those two dependencies alone exceed the entire current 48 MiB boot archive and 64 MiB process address window. The [Mesa LLVMpipe documentation](https://docs.mesa3d.org/drivers/llvmpipe.html) explains its runtime code generation. Increasing the boot file limit alone will not provide the necessary memory management, worker scheduling and rendering services. The next comparison should measure a smaller Mesa software configuration and a VM graphics device while keeping ShellWiz unchanged.

## Reproduce

Use the [packaged profile](packaged.md) prerequisites and the Ubuntu xruntime extracted by the display preparation script. Start with a new directory and a verified pre-guest REAL_STAGE. Build the Windows WHPWiz executable into the whp-graphics directory first.

```bash
unset HASHWIZ_MODULE
HASHWIZ_DYNAMIC=1 KERNELWIZ_X11=1 bash scripts/stage-kernel-apps.sh "$LAB/real/graphics-desktop"
export REAL_STAGE="$LAB/real/graphics-desktop"
guest="$REAL_STAGE/lib/kernelwiz"
host=out/gui/whp-graphics
cp "$guest"/{kernelwiz.bin,linux.elf,windows.exe,macos.macho,busybox,hwz.tar} "$host/"
for app in xeyes xcalc; do
    mkdir "$host/$app"
    cp "$host"/{kernelwiz.bin,whpwiz.exe} "$host/$app/"
    cp "$guest/$app.tar" "$host/$app/x11.tar"
done
REAL_RUN="$LAB/real/guest-check" OSWIZ_RENDERER=d3d12 python3 tests/guest_windows.py
python3 tests/whp.py --graphics --qemu "$QEMU" --samples 5
python3 tests/packaged.py --qemu "$QEMU" --stage "$REAL_STAGE"
bash scripts/configure-viewer.sh
```

The two display shortcuts appear only in the WHP profile. The software profile retains the original Linux desktop and the five diskless console entries. For the separate experimental ShellWiz preview run `python3 tests/guest_shell.py`. It currently returns a failure with the graphics diagnostic above. Keep the artifacts private.
