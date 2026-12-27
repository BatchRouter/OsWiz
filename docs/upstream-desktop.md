# Upstream desktop

VMWiz starts the full Linux ShellWiz executable with `--session`. The app paints its own desktop, Settings, menu, taskbar and icons. Each shortcut is an executable desktop entry in an ephemeral home. The desktop 20-app inventory is drawn from [the Linux staging recipe](real-apps.md). SearchWiz also provides the FindWiz compatibility command. StartWiz opens Setup. LoginWiz is staged without sign-in configuration or activation. The two documentation sites and build dependencies are not separate desktop apps.

This profile uses Ubuntu 24.04 under WSL 2, X11, Openbox, xcompmgr, a session bus and software OpenGL. There is no hardware GPU acceleration in this profile. Apps see WSL resources and a temporary home. The guest has no network access, host drives, shared clipboard or log-in permissions. Its session ends when the viewer closes. Do not save anything important here. Online services, real drive operations, authentication, host settings and installation workflows are outside these tests.

## Build in a Linux checkout or in WSL

Use a normal Ubuntu 24.04 x86-64 account with unprivileged user namespaces, an up-to-date signed apt package index, GitHub CLI access to public Actions artifacts, and the [application prerequisites](real-apps.md). Prepare a private build directory on a Linux filesystem. Downloads are explicit and use the exact source pins, not moving branches.

```bash
export LAB=$(mktemp -d)
mkdir -p "$LAB/real"
bash scripts/real-display.sh --prepare
gh run download 52108819329 -R BatchRouter/ShellWiz -n files-linux-x64 -D "$LAB/packages"
python3 scripts/real-apps.py --download --out "$LAB/real/suite" --dev-packages "$LAB/actions"
bash scripts/stage-real.sh "$LAB/packages/shellwiz-linux-x64.deb"
bash scripts/configure-viewer.sh
```

[ShellWiz candidate run 52108819329](https://github.com/BatchRouter/ShellWiz/actions/runs/52108819329) produced the Linux package for [PR #123](https://github.com/BatchRouter/ShellWiz/pull/123) at head b97247a. It reports 0.1.17. This is a development artifact. The build also accepts the prior [dev run 52103830508](https://github.com/BatchRouter/ShellWiz/actions/runs/52103830508) when downloaded separately and staged with SHELLWIZ_PROFILE=dev. The assembly script compares the DEB digest before extraction. It selects only the shell, desktop metadata, artwork and notices. No package hooks run. The user session does not replace a host taskbar or register a login session.

[Development pins](../scripts/wiz-dev.json) identify GitHub run, artifact, source commit, archive checksum and inner DEB checksum. The other [pinned tools](real-apps.md) include a verified ExeWiz archive and locked StartWiz and DiskWiz builds. Omit `--dev-packages` for the release baseline plus four source builds. Development artifacts expire. Retain the verified cache for replay or review a new run before refreshing the lock. A package job succeeding is separate from the full multi-platform workflow or release approval. The source manifest and staged file checksums are in `$LAB/real/desktop/share/doc/oswiz-suite`. The ExeWiz desktop entry points to its relocated installation at /opt/wiz. No application binary is patched.

## Launch and verify

From the same checkout on Windows, with WSL distribution Ubuntu-24.04 and the Rust MSVC toolchain available, run the following command.

```powershell
cargo run --manifest-path native/vmwiz/Cargo.toml --release --locked -- --shellwiz
```

The Windows viewer relays RFB over the child process pipes to a private per-session Unix socket. It does not listen on a TCP port. It maps the client area to the 1440 × 900 framebuffer. For the [independent kernel lab](graphical.md), build its diskless image and use `--kernelwiz`. Set OUT and QEMU before running configure-viewer.sh if using custom paths for that lab.

Two independent tests run inside fresh private Linux sessions. The first opens each program directly and requires a titled window owned by the launched PID. The second dismisses the first-use wizard and double-clicks each shortcut at the recorded coordinates, checks the window title and records its process executable. The coordinates apply to this 1440 × 900 layout and set of entries.

```bash
for test in verify shortcuts; do
    REAL_RUN="$LAB/real/$test" bash scripts/real-display.sh "$PWD/scripts/real-session.sh" "$test"
done
```

A visible window confirms a launch. It does not certify every app feature. [KernelWiz](graphical.md) still lacks the Linux loader, graphics stack and services to host these programs itself.

## Offline copy for the same machine

After the staged file hashes pass, run `bash scripts/local-bundle.sh out/offline out/gui/VMWiz.exe` with the built viewer and the same LAB and REAL_STAGE values. Use a new destination. Start VMWiz.exe with that folder as its working directory. This profile needs the same Ubuntu 24.04 distribution. It verifies and unpacks the private archive into a fresh Linux directory, uses a disposable home and cleans up on normal exit. Startup includes verification of about a gigabyte of uncompressed data. The local bundle omits all session homes and run logs. It is not a distributable operating system image. Keep the payload out of Git and review redistribution obligations separately.
