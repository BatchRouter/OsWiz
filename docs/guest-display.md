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

## ShellWiz on KernelWiz

Run the separate preview with `vmwiz.exe --kernelwiz-shell` from the checkout after the steps below. ShellWiz draws its own preview, Start menu and Settings. The Linux server sees an empty Wiz installation. Its only session script reports readiness, observes the window and sleeps. The X server, Openbox and compositor still live in WSL 2. Closing the outer window discards the VM.

The ShellWiz ELF in this image matched the [0.1.17 candidate](https://github.com/BatchRouter/ShellWiz/actions/runs/52113453225) with SHA256 `ccc5d00d5471ab94d64cf3b7554260500435ba74734fd1ec9d1589f0e11f4ab6`. The launcher compares its bytes to the checked stage before boot. No changes to ShellWiz or its assets were required.

### Renderer and memory

The original GLVND-only image reached GLX but could not select a configuration. The Linux control loaded a 42 MiB Gallium library and a 137 MiB LLVM library. We tested the same preview with Softpipe on Linux, then built the [Mesa Xlib software driver](https://docs.mesa3d.org/xlibdriver.html) with Softpipe only. The stripped library is about 17 MiB. This implements the GLX API in the guest and presents through ordinary X11 calls. CPU rasterization and large pixel transfers make motion slow. Hardware virtualization accelerates the CPU. No GPU device is exposed to the guest.

A 160 MiB application window still failed allocating texture caches. The Linux control grew its heap by about 196 MiB before the first worker. The tested guest archive is 65,720,320 bytes. It uses 512 MiB guest RAM. The loader bounds the archive at 80 MiB, checks its end at or below 96 MiB and places the 416 MiB process backing store above that boundary. The user mapping starts at 512 MiB. The smaller console and X11 images keep their existing RAM profiles. The display watchdog refreshes on successful X11 data transfers. Console watchdog tests retain the shorter fixed timeout.

### Threads and limits

A single CPU schedules up to 128 simultaneous threads cooperatively in the display profile. The [clone](https://man7.org/linux/man-pages/man2/clone.2.html) subset accepts glibc's thread flags after clone3 returns ENOSYS. Each thread has its own saved register frame, FS base, x87/SSE state, signal mask and clear-TID address. The scheduler handles sleep, basic [futex waits and wakes](https://man7.org/linux/man-pages/man2/futex.2.html), polling and thread exit. It switches at blocking calls or after a bounded number of syscalls. It cannot preempt arbitrary user code to schedule another thread. This is a trusted program experiment, with no general fork, process tree, robust futex handling or signal delivery.

The glibc test starts 56 workers in 14 rounds and checks per-thread values, floating point rounding, barrier synchronization, TID clearing, joins, sleep and futex errors against Linux. The interactive test checks rendered desktop pixels, opens the real Settings UI, checks its navigation and tiles, closes it, verifies the restored desktop and requires a successful application and WHP exit. Synthetic Alt+F4 did not reliably close the preview after closing Settings, so the automated test clicks the visible close button.

The default taskbar invocation still reports ENOSYS and the standalone settings command expects an existing taskbar. Full session mode needs the keeper, process creation and IPC. The preview has no installed app catalog, persistent settings, general networking or system service backends. Opening a settings page does not establish that its underlying device works. Use the existing Linux desktop profile for the complete installed suite.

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

The two display shortcuts appear only in the WHP profile. The software profile retains the original Linux desktop and the five diskless console entries.

### Build the Softpipe preview

Use a fresh `out/gui/gl-lab` containing newly built Windows release binaries `whpwiz.exe` and `vmwiz.exe` from their respective locked Cargo manifests under `native/`. The Linux steps use the same `REAL_STAGE` and private `LAB` as above. Supply a local [Mesa source tarball](https://archive.mesa3d.org/mesa-25.2.8.tar.xz). The build script checks the SHA256 from the [upstream release notes](https://docs.mesa3d.org/relnotes/25.2.8.html), disables automatic dependency downloads and never installs a system driver.

Build tools used include GCC, G++, [Meson](https://docs.mesa3d.org/meson.html) 1.8.5, Ninja, Bison, Flex, m4, pkg-config, Mako, PyYAML, packaging, PLY and the Ubuntu development headers for X11, XCB (including RandR), Xext, DRM, zlib, zstd and expat.

```bash
host=out/gui/gl-lab
OUT="$host" bash scripts/build.sh
bash scripts/mesa-softpipe.sh "$MESA_TAR" "$LAB/softpipe"
python3 scripts/display-module.py shellwiz "$host/x11.tar" --mesa "$LAB/softpipe"
python3 tests/pthreads.py
python3 tests/guest_shell.py --out "$LAB/shell-check"
OUT="$PWD/out/gui" bash scripts/configure-viewer.sh
```

Open `out/gui/gl-lab/vmwiz.exe --kernelwiz-shell` from Windows in the checkout. The preview uses the existing WSL runtime. Keep the local images and captures private.

## ShellWiz session

The separate session profile boots the same binary and libraries with --session in a 1,760 MiB WHP guest. The supervisor starts the taskbar and backdrop through a bounded [fork](https://man7.org/linux/man-pages/man2/fork.2.html), [execve](https://man7.org/linux/man-pages/man2/execve.2.html) and [wait](https://man7.org/linux/man-pages/man2/wait.2.html) implementation. Each of four slots has separate user mappings and up to 416 MiB of backing. Fork eagerly copies present pages. The guest can only re-execute its original boot program. It supports a small set of pipe, socket pair, lock and guest-local listener operations. These are cooperative trusted processes. General POSIX descriptor inheritance, signals, scheduling fairness and resource recovery remain unfinished.

Build WHPWiz and VMWiz in release mode on Windows. Copy both executables into out/gui/session-lab. After preparing the preview archive and environment above, run these checks from the same checkout.

```sh
host=out/gui/session-lab
OUT="$host" bash scripts/build.sh
cp out/gui/gl-lab/x11.tar "$host/session.tar"
python3 tests/processes.py
python3 tests/guest_session.py --out "$LAB/session-check"
OUT="$PWD/out/gui" bash scripts/configure-viewer.sh
```

Run out/gui/session-lab/vmwiz.exe --kernelwiz-session on Windows. The viewer waits for both ShellWiz windows on a private display with an empty Linux stage. The acceptance test verifies the taskbar, wallpaper and Start menu opening and closing. The process control checks five sequential children per run, memory separation, exec, inherited pipes, close-on-exec sockets, exit status and slot reuse. The viewer discards the VM on disconnect. The desktop has an empty catalog. The device widgets lack real data. Settings was verified in preview mode only. X11, the window manager and compositor remain external, and software rendering is slow. See the [Windows drive experiment](steam-paths.md) for a separate, diskless test.
