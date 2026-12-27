# Upstream desktop

VMWiz starts the full Linux ShellWiz executable with `--session`. The app paints its own desktop, Settings, menu, taskbar and icons. Each shortcut is an executable desktop entry in an ephemeral home. The desktop 20-app inventory is drawn from [the Linux staging recipe](real-apps.md). SearchWiz also provides the FindWiz compatibility command. StartWiz opens Setup. LoginWiz is staged without sign-in configuration or activation. The two documentation sites and build dependencies are not separate desktop apps.

This profile uses Ubuntu 24.04 under WSL 2, X11, Openbox, xcompmgr, a session bus and software OpenGL by default. The optional WSL GPU profile accelerates supported OpenGL clients. Apps see WSL resources and a temporary home. The guest has no network access, host drives, shared clipboard or log-in permissions. Its session ends when the viewer closes. Do not save anything important here. Online services, real drive operations, authentication, host settings and installation workflows are outside these tests.

The [hardware guest profile](whp.md) combines the D3D12 desktop with a separate Windows Hypervisor Platform virtual CPU for KernelWiz console programs. The other desktop profiles use QEMU TCG for those programs. Only the Linux host runs the desktop.

## Build in a Linux checkout or in WSL

Use a normal Ubuntu 24.04 x86-64 account with unprivileged user namespaces, an up-to-date signed apt package index, GitHub CLI access to public Actions artifacts, the Ubuntu libglib2.0-bin utilities and the [application prerequisites](real-apps.md). Prepare a private build directory on a Linux filesystem. Downloads are explicit and use the exact source pins, not moving branches.

```bash
export LAB=$(mktemp -d)
mkdir -p "$LAB/real"
bash scripts/real-display.sh --prepare
gh run download 52113453225 -R BatchRouter/ShellWiz -n files-linux-x64 -D "$LAB/packages"
python3 scripts/real-apps.py --download --out "$LAB/real/suite" --dev-packages "$LAB/actions"
bash scripts/stage-real.sh "$LAB/packages/shellwiz-linux-x64.deb"
bash scripts/configure-viewer.sh
```

[ShellWiz candidate run 52113453225](https://github.com/BatchRouter/ShellWiz/actions/runs/52113453225) produced the Linux package for [PR #123](https://github.com/BatchRouter/ShellWiz/pull/123) at head 7890358. It reports 0.1.17. This is a development artifact. The build also accepts the prior [dev run 52103830508](https://github.com/BatchRouter/ShellWiz/actions/runs/52103830508) when downloaded separately and staged with SHELLWIZ_PROFILE=dev. The assembly script compares the DEB digest before extraction. It selects only the shell, desktop metadata, artwork and notices. No package hooks run. The user session does not replace a host taskbar or register a login session.

[Development pins](../scripts/wiz-dev.json) identify GitHub run, artifact, source commit, archive checksum and inner DEB checksum. The [FileWiz candidate](https://github.com/BatchRouter/FileWiz/actions/runs/52112571834) includes both desktop entries. [KeyWiz 0.2.1](https://github.com/BatchRouter/KeyWiz/actions/runs/52118340204) supplies the packaged shortcut editor. OsWiz preserves launcher content, using the same desktop filenames as the source fallbacks to keep shortcut order stable. The other [pinned tools](real-apps.md) include a verified ExeWiz archive and locked StartWiz and DiskWiz builds. Omit `--dev-packages` for the release baseline plus four source builds. Development artifacts expire. Retain the verified cache for replay or review a new run before refreshing the lock. A package job succeeding is separate from the full multi-platform workflow or release approval. The source manifest and staged file checksums are in `$LAB/real/desktop/share/doc/oswiz-suite`. The ExeWiz desktop entry points to its relocated installation at /opt/wiz. No application binary is patched.

## Launch and verify

From the same checkout on Windows, with WSL distribution Ubuntu-24.04 and the Rust MSVC toolchain available, run the following command.

```powershell
cargo run --manifest-path native/vmwiz/Cargo.toml --release --locked -- --shellwiz
```

For client GPU rendering, use `--shellwiz-gpu` instead of `--shellwiz`. This explicitly gives the isolated session access to the WSL /dev/dxg device. It needs the host-supplied WSL D3D12 libraries, a compatible Windows graphics driver and [Mesa D3D12](https://docs.mesa3d.org/drivers/d3d12.html). The bridge checks glxinfo for an accelerated D3D12 renderer before starting the shell. Use the software profile when that check fails or to keep the GPU device out of the session. No Windows feature or driver changes are made. The X server and RFB presentation still use a software path. The standalone KernelWiz guests do not use this GPU path.

The Windows viewer relays RFB over the child process pipes to a private per-session Unix socket. It does not listen on a TCP port. It maps the client area to the 1440 x 900 framebuffer. For the [independent kernel lab](graphical.md), build its diskless image and use `--kernelwiz`. Set OUT and QEMU before running configure-viewer.sh if using custom paths for that lab.

The session uses the Wiz:GNOME identifier from [ShellWiz's session source](https://github.com/BatchRouter/ShellWiz/blob/7890358929c9877767e15000daefdc8ab362a258/src/linux/session.rs) with the GNOME settings schemas in a private keyfile. ShellWiz draws its own Silk wallpaper. A session-local watcher maps the left-handed and natural scrolling preferences to the private X11 mouse buttons. Position packets stay absolute. Device-specific acceleration, touchscreen input and the upstream Wayland window manager are outside this X11 test.

The viewer accumulates [fractional wheel deltas](https://learn.microsoft.com/en-us/windows/win32/inputdev/wm-mousewheel), tracks pressed buttons across wheel events, and releases a captured drag on focus loss. It accepts raw rectangles and [RFB CopyRect](https://www.rfc-editor.org/rfc/rfc6143#section-7.7.2), combines changed regions and invalidates their outward-scaled bounds. This is a software presentation path. No frame rate or acceleration claim follows from the functional tests.

Set OSWIZ_RENDERER=d3d12 in the test environment to exercise the GPU profile. The shell check then requires the D3D12 runtime in the actual desktop and Settings processes. Five checks run inside fresh private Linux sessions. The first opens each program directly and requires a titled window owned by the launched PID. The second dismisses the first-use wizard and double-clicks each shortcut at the recorded coordinates, checks the window title and records its process executable. The coordinates apply to this 1440 x 900 layout and set of entries. The third uses the upstream FileWiz verification mode to test browsing, sorting, filtering, tabs, navigation and previews in a synthetic project. The fourth uses ShellWiz's --render probe for nine panel images. It sends six Settings requests to the running taskbar, verifies that Settings is visible and checks the X11 button map after switching both preferences on and off. The fifth runs KeyWiz's self-check, requests Shortcuts with Ctrl+Alt+K, opens FileWiz with Ctrl+Alt+F, changes the temporary KeyWiz binding to Ctrl+Alt+B and tests both keys against the running shell. The separate pointer test checks the observed position of seven RFB movements, including reversals on each axis.

```bash
for test in verify shortcuts file-check shell-check key-check; do
    REAL_RUN="$LAB/real/$test" bash scripts/real-display.sh "$PWD/scripts/real-session.sh" "$test"
done
python3 tests/session_pointer.py
```

A visible window confirms a launch. It does not certify every app feature. [KernelWiz](graphical.md) still lacks the Linux loader, graphics stack and services to host these programs itself.

## Offline copy for the same machine

After the staged file hashes pass, run `bash scripts/local-bundle.sh out/offline out/gui/VMWiz.exe` with the built viewer and the same LAB and REAL_STAGE values. Use a new destination. Start VMWiz.exe with that folder as its working directory. This profile needs the same Ubuntu 24.04 distribution. It verifies and unpacks the private archive into a fresh Linux directory, uses a disposable home and cleans up on normal exit. Startup includes verification of about a gigabyte of uncompressed data. The local bundle omits all session homes and run logs. It is not a distributable operating system image. Keep the payload out of Git and review redistribution obligations separately.

## Start diskless KernelWiz programs from ShellWiz

Run the following from the repository root after staging the Linux desktop. Use the same compiler tools as the graphical lab. QEMU_BUNDLE points to a private directory with the QEMU x86-64 executable named qemu, the lib directory including its TCG module, and a firmware directory containing bios-256k.bin and the Multiboot option ROM. This is a local integration test. Do not publish the runtime bundle.

```bash
export REAL_STAGE="$LAB/real/desktop"
export QEMU_BUNDLE="$PWD/out/demo"
bash scripts/stage-kernel-apps.sh "$LAB/real/unified"
export REAL_STAGE="$LAB/real/unified"
bash scripts/configure-viewer.sh
REAL_RUN="$LAB/real/reports" bash scripts/real-display.sh "$PWD/scripts/real-session.sh" modules
python3 tests/modules.py --qemu "$(command -v qemu-system-x86_64)" \
  --kernel "${OUT:-out}/kernelwiz.bin" --apps "${OUT:-out}/modules" --reports "$LAB/real/reports"
```

Open Linux Primes, Win Temperatures or Mac Calendar. ShellWiz opens a dedicated TermWiz profile. RunWiz boots a new KernelWiz guest with one program. Type R and Enter to rerun, S and Enter to save once to Documents, or Q and Enter to quit. Closing the desktop discards Documents. There is no host file association or installer.

The [QEMU Multiboot loader](https://github.com/qemu/qemu/blob/master/hw/i386/multiboot.c) passes the file specified with [the initrd option](https://www.qemu.org/docs/master/system/invocation.html) as a boot module. KernelWiz checks its address and length, loads the x86-64 image and enters ring 3. The serial kernel contains no copies of the three program files. RunWiz checks the type, size, exit status, output length and text before displaying it. The automated test compares the reports saved via the real desktop with independent expected results. It also checks rejection of all three truncated files, a three-byte module, multiple modules and a module over 2 MiB.

These three small programs in [apps](../apps) were built specifically for the supported interfaces. Only the programs execute on KernelWiz. The desktop and TermWiz run on Linux. The guest uses software CPU translation, no disk and no network. No Windows or macOS kernel runs here. Arbitrary downloaded executables, installers, shared libraries and GUI applications remain unsupported.

### Run an unmodified Linux distribution program

The optional BusyBox shortcut runs [Alpine v3.22 busybox-static 1.37.0-r24](https://pkgs.alpinelinux.org/package/v3.22/main/x86_64/busybox-static) under KernelWiz. This is the original 1,034,152-byte ELF file. No relinking, patched machine instructions or Linux guest kernel. For local testing, extract bin/busybox.static from the signed x86-64 package and set BUSYBOX_STATIC to the absolute path before running stage-kernel-apps.sh. No download occurs in this step. The script checks the exact file digest. Keep the local bundle private. BusyBox is GPL-2.0-only and the [upstream packaging source](https://gitlab.alpinelinux.org/alpine/aports/-/tree/e5808491252be4fa64843c0390813fd8d33edb40/main/busybox) identifies the release and patches.

The reference check verified the Alpine index and package control signatures with the [Alpine release key](https://alpinelinux.org/keys/alpine-devel@lists.alpinelinux.org-6165ee59.rsa.pub), then matched the compressed data stream to the signed control metadata. SHA-256 values follow.

| Input | SHA-256 |
| --- | --- |
| APK | df999906665ef6e59baf870715fc8a19bd350788ba016747f726f29ed3040f22 |
| Data stream | ff35d35d3bce0d80cee88fee4b4056e088d2a39f39345960f5d60754e58a7be6 |
| ELF | 5493562116f854d59f948e56c16f747a57dd9c8f6382e02015dfb79b0f5f86a9 |

Type `cal 2 2028`, `factor 65535 2027` or `seq 10` in the BusyBox tab. Each command boots a fresh diskless guest. Only these applets and bounded decimal inputs are accepted by the launcher. The command text is passed to the executable as arguments without a command shell. Add `--busybox "$BUSYBOX_STATIC"` to the modules test above for seven comparisons to the same executable under Linux, including printf and expr. The optional reports check expects the BusyBox shortcut test to have run in that build.

The loader supplies a 16-byte aligned stack with up to 16 arguments, an empty environment and a small auxiliary vector. It supports a single synchronous process, a fixed program break, anonymous private mappings with non-executable permissions, bounded writev, per-process FS base and x87/SSE state, and a small set of thread and identity operations. The test in [memory.S](../tests/memory.S) checks zeroing on reuse, isolation of text and stack from allocation changes, mapping removal, invalid vectors and rejection of executable heap pages. No complete signal delivery, secure randomness interface, dynamic loader, filesystem, networking, graphics API or general shell is available to this process. This experiment provides evidence for the specific applets and inputs tested.
