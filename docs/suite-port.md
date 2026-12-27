# Running the upstream Wiz suite

OsWiz is the host project. The other 26 repositories in the suite snapshot include desktop applications, session services, shared libraries and build tools. Each source link pins the manifest reviewed for that project. The Linux column links to release assets observed in GitHub or the upstream build notes. The 17 Linux x64 releases may trail the source pins. Asset listings establish availability only. Guest execution still requires testing.

## First full session

Use a disposable x86-64 Linux guest with a normal userspace, a writable home, D-Bus, fonts and OpenGL support. Start with the upstream X11 session, which uses Muffin and cinnamon-session. The ShellWiz maintainer reports running it on Mint 22.3. The Wayland window manager preview has test coverage only. Build the [full ShellWiz package](https://github.com/BatchRouter/ShellWiz/blob/7621ee960fa5e550667bda93bc87d59faa9fa8bc/docs/linux.md) and [FileWiz](https://github.com/BatchRouter/FileWiz/blob/2393c4df9e1dab8514a48ac81f2ea4b1ec415cc0/README.md#linux) from their pinned checkouts with their lockfiles. Run FileWiz from Start, navigate a test folder and open a file through an upstream application. Test a new terminal tab and a command in the guest shell, then close and reopen the apps.

KernelWiz needs a Linux runtime to run these builds unchanged. A guest operating system can supply that runtime when virtualization and display integration are available. Running the binaries directly also requires a dynamic loader, Linux system calls, filesystems, processes, threading, graphics and session services. A console fixture exercises only the calls that fixture makes. Count an app as working only after launching its complete upstream binary and observing its own UI and a real operation. Record the source commit or release and checksum, guest image, command, output and screenshot. Resource and storage tools report the system where their processes run.

## Desktop, session and installers

| Upstream source | Linux x64 evidence | Runtime or test requirement |
|---|---|---|
| [ShellWiz](https://github.com/BatchRouter/ShellWiz/blob/7621ee960fa5e550667bda93bc87d59faa9fa8bc/Cargo.toml) | [Preview](https://github.com/BatchRouter/ShellWiz/blob/7621ee960fa5e550667bda93bc87d59faa9fa8bc/docs/linux.md) | Linux source preview. X11 shell or Wayland session, session bus and desktop services. |
| [FileWiz](https://github.com/BatchRouter/FileWiz/blob/2393c4df9e1dab8514a48ac81f2ea4b1ec415cc0/Cargo.toml) | [Build](https://github.com/BatchRouter/FileWiz/blob/2393c4df9e1dab8514a48ac81f2ea4b1ec415cc0/README.md#linux) | Linux source build. File metadata, user directories, Trash and external file handlers. |
| [TermWiz](https://github.com/BatchRouter/TermWiz/blob/4ca47abf0e8a97c4abcf01837185451b9611cf22/Cargo.toml) | [v0.1.1 archive](https://github.com/BatchRouter/TermWiz/releases/download/v0.1.1/termwiz-linux-x64.tar.gz) | Interactive PTYs, a real shell, signals, resize and child processes. |
| [LoginWiz](https://github.com/BatchRouter/LoginWiz/blob/61881a50f7bb0b66c79a4c996b2b7cf621076ce9/Cargo.toml) | [Session](https://github.com/BatchRouter/LoginWiz/blob/61881a50f7bb0b66c79a4c996b2b7cf621076ce9/README.md) | Linux source. Wayland session lock, PAM rules and a test account. Sign-in remains experimental. |
| [KeyWiz](https://github.com/BatchRouter/KeyWiz/blob/dbc13215499bda81fa8cd4030c45511dab057846/Cargo.toml) | [Windows](https://github.com/BatchRouter/KeyWiz/blob/dbc13215499bda81fa8cd4030c45511dab057846/README.md) | Windows 11 shortcut editor. Requires a Windows session and the upstream shell integration. |
| [StartWiz](https://github.com/BatchRouter/StartWiz/blob/d5d49ae9eff98f7125fa50d4de33991f4d9f97f1/desktop/Cargo.toml) · [CLI](https://github.com/BatchRouter/StartWiz/blob/d5d49ae9eff98f7125fa50d4de33991f4d9f97f1/terminal/Cargo.toml) | [v0.2.19 binary](https://github.com/BatchRouter/StartWiz/releases/download/v0.2.19/startwiz-linux-x64) | Suite installer. Test the desktop and terminal installers in a disposable guest. |
| [StoreWiz](https://github.com/BatchRouter/StoreWiz/blob/164912cfa7a71e99fe05947a5c75115c10add355/Cargo.toml) | [v0.1.0 AppImage](https://github.com/BatchRouter/StoreWiz/releases/download/v0.1.0/storewiz-linux-x64.AppImage) | Package catalog and installation. Needs network access, user storage and the package launcher. |
| [ExeWiz](https://github.com/BatchRouter/ExeWiz/blob/76185940985424a87739e335ec1019c22c4a138b/Cargo.toml) | [v0.5.4 DEB](https://github.com/BatchRouter/ExeWiz/releases/download/v0.5.4/ExeWiz-0.5.4-linux-x64.deb) | Package launcher and builder. Needs filesystem permissions and child process execution. |

## Files and storage

| Upstream source | Linux x64 evidence | Runtime or test requirement |
|---|---|---|
| [CopyWiz](https://github.com/BatchRouter/CopyWiz/blob/19fe668adb765784ef611969f3d4d636d4a9abb2/Cargo.toml) | [v0.5.6 AppImage](https://github.com/BatchRouter/CopyWiz/releases/download/v0.5.6/copywiz-linux-x64.AppImage) | Directory traversal, writable destinations and filesystem metadata. Compare actual file contents after copying. |
| [ZipWiz](https://github.com/BatchRouter/ZipWiz/blob/f1aba16f602193655e9c5bd686bd5071caf537b7/Cargo.toml) | [v0.3.12 archive](https://github.com/BatchRouter/ZipWiz/releases/download/v0.3.12/zipwiz-linux-x64.tar.gz) | Archive file I/O, working space and codecs. Test extraction and compare output. |
| [SortWiz](https://github.com/BatchRouter/SortWiz/blob/205de7729c4f91416b74a1c23024df9aede310c9/Cargo.toml) | [v0.1.0 AppImage](https://github.com/BatchRouter/SortWiz/releases/download/v0.1.0/sortwiz-linux-x64.AppImage) | Read a fixture directory and verify the resulting sort on a disposable copy. |
| [SpaceWiz](https://github.com/BatchRouter/SpaceWiz/blob/e10beadfebc4a10bdd9f723a333fd8bcea609d7d/Cargo.toml) | [v0.7.0 AppImage](https://github.com/BatchRouter/SpaceWiz/releases/download/v0.7.0/spacewiz-linux-x64.AppImage) | Disk-space analysis. Compare directory totals and treemap with a known tree. |
| [SearchWiz](https://github.com/BatchRouter/SearchWiz/blob/01b30dc33723c5135977f3c218f8fa0a77859c54/Cargo.toml) | [v0.4.8 AppImage](https://github.com/BatchRouter/SearchWiz/releases/download/v0.4.8/searchwiz-linux-x64.AppImage) | File name index and update notifications. Supply a writable cache and a test tree. |
| [WatchWiz](https://github.com/BatchRouter/WatchWiz/blob/80cb28ba0414617cbaf41066b4778e2aef2a6545/Cargo.toml) | [v0.3.0 archive](https://github.com/BatchRouter/WatchWiz/releases/download/v0.3.0/watchwiz-0.3.0-x86_64-unknown-linux-gnu.tar.gz) | Filesystem events. Test create, rename and delete from another process. |
| [GrepWiz](https://github.com/BatchRouter/GrepWiz/blob/647c68ee7b2f79cc9b1a5747d19ce647586d9725/Cargo.toml) | [v0.3.0 archive](https://github.com/BatchRouter/GrepWiz/releases/download/v0.3.0/grepwiz-0.3.0-x86_64-unknown-linux-gnu.tar.gz) | File content search. Verify matches and replacement previews on known text. |
| [HashWiz](https://github.com/BatchRouter/HashWiz/blob/6dad8b8a11d09e6f8afa13ce5c4e979392d5dc48/Cargo.toml) | [v0.3.0 archive](https://github.com/BatchRouter/HashWiz/releases/download/v0.3.0/hashwiz-0.3.0-x86_64-unknown-linux-gnu.tar.gz) | File checksums and manifests. Verify an upstream tool result against a host fixture. |
| [DiskWiz](https://github.com/BatchRouter/DiskWiz/blob/5dbbd4e8513be218a87af7d7127aa9d0f1ffd945/Cargo.toml) | [v0.2.0 archive](https://github.com/BatchRouter/DiskWiz/releases/download/v0.2.0/diskwiz-0.2.0-x86_64-unknown-linux-gnu.tar.gz) | Block inventory and partition planning. Test on a disposable disk image. |
| [BootWiz](https://github.com/BatchRouter/BootWiz/blob/eaee7fa44a6bc97d76201e578a6c6ed38d900c21/Cargo.toml) | [Source](https://github.com/BatchRouter/BootWiz/blob/eaee7fa44a6bc97d76201e578a6c6ed38d900c21/README.md) | Linux image writer documented. Use only a disposable virtual device for verification. |

## Processes, performance and services

| Upstream source | Linux x64 evidence | Runtime or test requirement |
|---|---|---|
| [TaskWiz](https://github.com/BatchRouter/TaskWiz/blob/3fed0bcde516a6e0c19c0f7e3e9eb1805c044152/Cargo.toml) | [v0.3.0 archive](https://github.com/BatchRouter/TaskWiz/releases/download/v0.3.0/taskwiz-0.3.0-x86_64-unknown-linux-gnu.tar.gz) | Process, CPU and memory data for the running Linux system. Observe a known child process. |
| [BenchWiz](https://github.com/BatchRouter/BenchWiz/blob/c8a1999fc838ca5a35e882377dc48eba4076be3a/Cargo.toml) | [v0.4.0 archive](https://github.com/BatchRouter/BenchWiz/releases/download/v0.4.0/benchwiz-0.4.0-x86_64-unknown-linux-gnu.tar.gz) | Clocks, threads, process execution and scratch storage. Record guest CPU and accelerator. |
| [ApiWiz](https://github.com/BatchRouter/ApiWiz/blob/81530b9f35c41826e12a0f0f821892266db1d8ca/Cargo.toml) | [v0.3.0 AppImage](https://github.com/BatchRouter/ApiWiz/releases/download/v0.3.0/apiwiz-0.3.0-x86_64-unknown-linux-gnu.AppImage) | HTTP client. Supply sockets, DNS, a certificate store and a local test endpoint. |
| [McpWiz](https://github.com/BatchRouter/McpWiz/blob/7b508069de965465c0465aba33207689dea93f03/Cargo.toml) | [v0.5.0 archive](https://github.com/BatchRouter/McpWiz/releases/download/v0.5.0/mcpwiz-0.5.0-x86_64-unknown-linux-gnu.tar.gz) | MCP server and setup app. Exercise real client transport, configuration and subprocesses. |

## Shared code and publishing tools

| Upstream source | Linux x64 evidence | Runtime or test requirement |
|---|---|---|
| [DesignWiz](https://github.com/BatchRouter/DesignWiz/blob/caf6d042cacaea306defe92f23442946f3fd1f82/Cargo.toml) | Library | Shared UI library. Keep each application's locked revision and graphical backend. |
| [CoreWiz](https://github.com/BatchRouter/CoreWiz/blob/6634379bab4057d50ee1c7c2d9b629a458119722/Cargo.toml) | Libraries | Shared base and mount libraries. Supply Linux mount information to their consumers. |
| [DocWiz](https://github.com/BatchRouter/DocWiz/blob/0f2addd140c5ee5690923e4ef03599420df224e0/Cargo.toml) | [Site](https://github.com/BatchRouter/DocWiz/blob/0f2addd140c5ee5690923e4ef03599420df224e0/README.md) | Documentation site generator. Publish static output or serve a local copy. |
| [BuildWiz](https://github.com/BatchRouter/BuildWiz/blob/645e81b590cf5aafc23d97f68a76fbdf65ca30dd/README.md) | CI | CI and packaging for supported operating systems. Run in the build environment. |

Before updating a pin, run `python3 scripts/incoming.py ShellWiz FileWiz` with the relevant names, then review the selected revisions and release assets. Respect each app's own dependencies. For example, the pinned FileWiz and ZipWiz manifests select different DesignWiz revisions.
