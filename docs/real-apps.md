# Linux Wiz application staging

This is a set of upstream Linux x86-64 files for a disposable guest. The full tree contains 20 desktop programs, FileWiz’s secondary Viewer action, companion commands, two offline websites and the LoginWiz lock and greeter binaries. The [upstream Wiz project catalogue](https://github.com/BatchRouter/CoreWiz/blob/dev/repositories.json) and the organization’s public repositories provided the inventory. ShellWiz and the graphical runtime are built separately. The freestanding KernelWiz target lacks the services these Linux applications require. Verify launches in the guest before reporting them as working.

## Development profile

The [upstream desktop](upstream-desktop.md) uses the development profile. The release table below documents the fallback inputs. The development build uses 16 [digest-pinned GitHub Actions DEBs](../scripts/wiz-dev.json). It uses the two CLI and GUI programs and notices from the [ExeWiz Linux build](https://github.com/BatchRouter/ExeWiz/actions/runs/52106465661). [DiskWiz](https://github.com/BatchRouter/DiskWiz/tree/d839cc48066c8c38e0076405107115b2b46a886e) and [StartWiz](https://github.com/BatchRouter/StartWiz/tree/d630e7680bd1a440325404b215a4e1733ca77b62) use locked builds of their upstream desktop and terminal programs. Their launch metadata comes from the fallback packages. The [TermWiz development package](https://github.com/BatchRouter/TermWiz/actions/runs/52108704912) includes shared search, dialogs and messages from [PR #1](https://github.com/BatchRouter/TermWiz/pull/1). It still reports 0.1.1, so use the source revision to distinguish it from the published archive. [FileWiz 0.2.1](https://github.com/BatchRouter/FileWiz/pull/57) uses its first GitHub-hosted Linux package in the development profile. The source fallback remains available. The [GrepWiz package](https://github.com/BatchRouter/GrepWiz/actions/runs/52107204556) uses the same Git tree as the merge of PR #35. The [KeyWiz Linux preview](https://github.com/BatchRouter/KeyWiz/pull/45) supplies a verified DEB for the development profile. BootWiz uses locked development sources in both profiles.

The latest package refresh matched the Git trees of the successful PR builds against the development merges for [ApiWiz #49](https://github.com/BatchRouter/ApiWiz/pull/49), [BenchWiz #35](https://github.com/BatchRouter/BenchWiz/pull/35), [CopyWiz #61](https://github.com/BatchRouter/CopyWiz/pull/61), [HashWiz #37](https://github.com/BatchRouter/HashWiz/pull/37), [SortWiz #15](https://github.com/BatchRouter/SortWiz/pull/15), [StoreWiz #21](https://github.com/BatchRouter/StoreWiz/pull/21) and [WatchWiz #35](https://github.com/BatchRouter/WatchWiz/pull/35). The KeyWiz source fallback includes [#44](https://github.com/BatchRouter/KeyWiz/pull/44). A later PR adds packaging on that base. PR artifacts are development inputs and may expire.

The generated sources.tsv lists every input. For ExeWiz, DiskWiz and StartWiz, the dev record identifies the program used and the older line records the launcher package. The private development cache can be replayed offline. Set WIZ_CARGO_TARGET to reuse a private Cargo build directory. Never share a build target with another untrusted build.

## Prepare a staging directory

Use an unprivileged x86-64 Linux account with Python 3.11 or newer, dpkg-deb, unsquashfs, Git, a C compiler, pkg-config, Rust stable and Cargo. The source builds use the locked dependency graph and three Cargo jobs. Linux development metadata must include xkbcommon. The LoginWiz build locates libpam.so.0 and libxkbcommon.so.0 with the C compiler. On the reference WSL build these files came from Ubuntu 24.04, with xkbcommon.pc unpacked privately. Set `WIZ_XKB_PKG_CONFIG` to that directory when it is outside pkg-config’s search path.

```sh
lab=$(mktemp -d)
python3 scripts/real-apps.py --download --out "$lab/suite"
(cd "$lab/suite" && sha256sum --quiet -c usr/share/doc/oswiz-suite/SHA256SUMS)
```

The staging root contains source, cache and build files. Include **only** `suite/usr/` in an isolated guest’s `/usr/` hierarchy, preserving relative symlinks. Never point the staging directory at the live root or an existing checkout. The script refuses root and a nonempty output directory except for a cache. Downloads require `--download`. To replay offline, copy the verified `cache/` into a fresh output directory and omit that flag. Cargo also needs the cached locked dependencies. To skip the extra Rust builds, add `--only-releases`.

The script reads Debian data payloads directly. It extracts two StartWiz executables, desktop metadata, artwork and notices from the pinned AppImage with unsquashfs. It never invokes a package manager installer, maintainer script, AppImage runtime, setup program or graphical app. Cargo invokes upstream compilation scripts as part of the four locked source builds. The lock and greeter have no launchers, login policy, PAM rules, system service or autostart entry in this tree. Authentication, installer actions, disk writes and real user profiles are outside this staging check.

## Reviewed inputs

The app catalogue, incoming feature branches and packaging were reviewed before selecting these revisions. The linked upstream revisions distinguish tagged releases from local Linux builds. The [staging script](../scripts/real-apps.py) pins each GitHub release URL, payload SHA-256, checksum list and list digest. Source archive pins include a commit and an independent SHA-256. Updates require reviewing and editing the pins. The build never follows a branch.

The release audit compared the bytes of all 19 selected assets against GitHub’s release API digest and the project’s checksum manifest. GitHub reported valid commit signatures on 18 resolved release commits. The TermWiz commit was unsigned. ExeWiz, TaskWiz and TermWiz had mutable release records during review. These statements concern the source commits and the bytes GitHub serves. A release binary can have different provenance from a signed source commit.

| Project | Input | Reviewed source | Executable or web entry |
|---|---|---|---|
| ApiWiz | [v0.3.0](https://github.com/BatchRouter/ApiWiz/releases/tag/v0.3.0) | [`2f81b920aa0a`](https://github.com/BatchRouter/ApiWiz/tree/2f81b920aa0aa16807d6798e7cf350718b692e3e) | `apiwiz-desktop` |
| BenchWiz | [v0.4.0](https://github.com/BatchRouter/BenchWiz/releases/tag/v0.4.0) | [`7108b33ed01c`](https://github.com/BatchRouter/BenchWiz/tree/7108b33ed01c96795566048cddf36c6799ece025) | `benchwiz-desktop` |
| CopyWiz | [v0.5.6](https://github.com/BatchRouter/CopyWiz/releases/tag/v0.5.6) | [`6c5fd0e00922`](https://github.com/BatchRouter/CopyWiz/tree/6c5fd0e009225467cb56a3e86e26a4fb376ffe0b) | `copywiz-desktop` |
| DesignWiz | [v0.7.0](https://github.com/BatchRouter/DesignWiz/releases/tag/v0.7.0) | [`9b9924658da8`](https://github.com/BatchRouter/DesignWiz/tree/9b9924658da808278ec98ea620219468a9ae75f4) | `index.html` |
| DiskWiz | [v0.2.0](https://github.com/BatchRouter/DiskWiz/releases/tag/v0.2.0) | [`6a6692dda820`](https://github.com/BatchRouter/DiskWiz/tree/6a6692dda8203e5d243b3ac5e11447ce33ed6e40) | `diskwiz` |
| DocWiz | [v0.2.1](https://github.com/BatchRouter/DocWiz/releases/tag/v0.2.1) | [`50f77d07b9fc`](https://github.com/BatchRouter/DocWiz/tree/50f77d07b9fc61e8c3bbd49bcebce76ca150fabd) | `site/index.html` |
| ExeWiz | [v0.5.4](https://github.com/BatchRouter/ExeWiz/releases/tag/v0.5.4) | [`0a52781da5cf`](https://github.com/BatchRouter/ExeWiz/tree/0a52781da5cf9117393efa2b180d92c860a8dda3) | `/usr/lib/exewiz/ExeWiz` |
| GrepWiz | [v0.3.0](https://github.com/BatchRouter/GrepWiz/releases/tag/v0.3.0) | [`eb5e504bcdc9`](https://github.com/BatchRouter/GrepWiz/tree/eb5e504bcdc9e3038780292941c2cbfc080005f9) | `grepwiz-desktop` |
| HashWiz | [v0.3.0](https://github.com/BatchRouter/HashWiz/releases/tag/v0.3.0) | [`1cbe5f515566`](https://github.com/BatchRouter/HashWiz/tree/1cbe5f515566af383e6fedd6754e772f3cfd8bed) | `hashwiz-desktop` |
| McpWiz | [v0.5.0](https://github.com/BatchRouter/McpWiz/releases/tag/v0.5.0) | [`0236d3042c9a`](https://github.com/BatchRouter/McpWiz/tree/0236d3042c9afa8996da4474aeffedc196640011) | `mcpwiz-desktop` |
| SearchWiz | [v0.4.8](https://github.com/BatchRouter/SearchWiz/releases/tag/v0.4.8) | [`5f940bee05a6`](https://github.com/BatchRouter/SearchWiz/tree/5f940bee05a652354806d538140dabaaebc48edb) | `searchwiz` |
| SortWiz | [v0.1.0](https://github.com/BatchRouter/SortWiz/releases/tag/v0.1.0) | [`de56d73f58c7`](https://github.com/BatchRouter/SortWiz/tree/de56d73f58c7e75befe29a152e5ddbe9a524ddd9) | `sortwiz` |
| SpaceWiz | [v0.7.0](https://github.com/BatchRouter/SpaceWiz/releases/tag/v0.7.0) | [`e704c72bcaa7`](https://github.com/BatchRouter/SpaceWiz/tree/e704c72bcaa7527bc8a8a53b0e2236e28470d1da) | `spacewiz` |
| StartWiz | [v0.2.19](https://github.com/BatchRouter/StartWiz/releases/tag/v0.2.19) | [`aad1c610a801`](https://github.com/BatchRouter/StartWiz/tree/aad1c610a801770d24f326c3fe51b01f2f369645) | `startwiz-setup` |
| StoreWiz | [v0.1.0](https://github.com/BatchRouter/StoreWiz/releases/tag/v0.1.0) | [`f32e1420d4b2`](https://github.com/BatchRouter/StoreWiz/tree/f32e1420d4b2f67be5a2305897117611e146ea4f) | `storewiz` |
| TaskWiz | [v0.3.0](https://github.com/BatchRouter/TaskWiz/releases/tag/v0.3.0) | [`4ab6ae306fc0`](https://github.com/BatchRouter/TaskWiz/tree/4ab6ae306fc081774c145ce2aa4d9d54ad8b5ba0) | `taskwiz-desktop` |
| TermWiz | [v0.1.1](https://github.com/BatchRouter/TermWiz/releases/tag/v0.1.1) | [`4ca47abf0e8a`](https://github.com/BatchRouter/TermWiz/tree/4ca47abf0e8a97c4abcf01837185451b9611cf22) | `termwiz` |
| WatchWiz | [v0.3.0](https://github.com/BatchRouter/WatchWiz/releases/tag/v0.3.0) | [`7e84a9f79d6e`](https://github.com/BatchRouter/WatchWiz/tree/7e84a9f79d6ebff300f9ce7d6f1f69fcb5ddea1b) | `watchwiz-desktop` |
| ZipWiz | [v0.3.12](https://github.com/BatchRouter/ZipWiz/releases/tag/v0.3.12) | [`a47af7602d38`](https://github.com/BatchRouter/ZipWiz/tree/a47af7602d38da75e1a52ed1faf72217deb72dfa) | `zipwiz-desktop` |
| FileWiz | Source | [`df6776f67ea5`](https://github.com/BatchRouter/FileWiz/tree/df6776f67ea54b67d71fe6551a5d3d351fc6060a) | `filewiz` |
| KeyWiz | Source | [`25b943f3905a`](https://github.com/BatchRouter/KeyWiz/tree/25b943f3905a1272e9d7da30b2797a85df059ee4) | `keywiz` |
| BootWiz | Source | [`eaee7fa44a6b`](https://github.com/BatchRouter/BootWiz/tree/eaee7fa44a6bc97d76201e578a6c6ed38d900c21) | `bootwiz` |
| LoginWiz | Source | [`00f88732f8ab`](https://github.com/BatchRouter/LoginWiz/tree/00f88732f8ab80422033a1ea065d16d0e51324d9) | `wiz-lock`, `wiz-greeter` |

The staging tree includes `usr/share/doc/oswiz-suite/sources.tsv` with full commit IDs and archive hashes. `SHA256SUMS` covers the staged files, including programs compiled locally. Archive digests pin the compressed bytes too. Regenerated upstream archives with a different digest require a fresh review.

The suite check found all 20 expected applications by their launcher names. FileWiz also registers a separate Viewer. In the first complete staging pass, a non-executing ELF scan found 47 x86-64 commands across regular files in the program directories, including package aliases. The staged SHA-256 manifest passed for all 592 file paths. A corrupted private asset and a modified checksum manifest were independently rejected. Staging size was 862 MiB before compression.

## Source build provenance

GitHub verified the signatures on these six development commits. Their extracted lockfiles have these SHA-256 digests.

| Project | Cargo.lock SHA-256 |
|---|---|
| FileWiz | `b76205b51aeb91ba9c5c169641d4252df89007e1f1fbe83c393517eb6b57e4df` |
| KeyWiz | `65f7b67a9c5007564862d4a370df670eb66c8f858cff9ea7f7d71fceb7cb1f8b` |
| BootWiz | `99035302a9e0063b37b436d68db5a3d568508f4b490ae51ad4fb9bdb5b4db7fc` |
| DiskWiz | `9fef57699f0c7dfbffc97c0854c1d78edf6f11bd2205b619436a811a2f5137bb` |
| StartWiz desktop | `06965579fbcde6a14f358c77b70750cc5b99e0a940880723d0683e40d7fa44ca` |
| StartWiz terminal | `b88fafa5fe72582eaeb9e335d37993fedb8b0d6ea39b11d2b255712a5b2afd25` |
| LoginWiz | `ae019ac8797b337038041dc6e6789a585296f573732eb8ccc92b0c61cd6a6000` |

The cache replay uses 14 Debian payloads, two portable tar archives, one AppImage payload, two site ZIPs and seven source archives. TermWiz, CopyWiz and DiskWiz contribute their release artwork as well as a downloaded binary. CoreWiz and DesignWiz dependencies use the exact revisions in each source lockfile.

Before refreshing LoginWiz, a baseline replay with Cargo offline, a clean target directory and the same archived inputs verified all 592 file paths. Of those, 589 were byte-identical across the two directories. BootWiz, FileWiz and KeyWiz embed build paths and their ELF digests changed. Use the per-build manifest for those programs. In a separate release-only replay, all 563 payload paths matched the full tree. The release-only source index is intentionally shorter.

## Linux builds and coverage

- **FileWiz, KeyWiz and BootWiz** were built from reviewed development commits using `cargo build --locked` for their actual application targets. No stable Linux package was available in the release API. The KeyWiz README describes Windows, while the reviewed code enables Linux X11 and Wayland and selects the Linux ShellWiz executable. The X11 session exercises a live shortcut remap. Wayland behavior still needs testing.
- **LoginWiz** provided the Linux binaries `wiz-lock` and `wiz-greeter`. The source build now uses the reviewed revision from the second incoming check. The chosen ShellWiz packaging pins a separate LoginWiz commit 210dee90b39733e1cf48a4ede3e01c3ab910209b. A Wayland session and deliberate authentication integration are required for use. The staging tool omits service and policy files entirely.
- **ShellWiz** is built by the desktop integration separately. FileWiz and KeyWiz may also appear as libraries at ShellWiz’s own revisions. Those embeds and the stand-alone executables have distinct provenance.
- **DocWiz and DesignWiz** provide the actual offline sites under `usr/share/doc/docwiz/site/index.html` and `usr/share/doc/designwiz/index.html`. Viewing them requires a browser. **CoreWiz** provides libraries and **BuildWiz** provides release automation. Neither has a standalone desktop target in the reviewed catalogue.
- The catalogue and live organization inventory yielded no accessible upstream **NoteWiz** repository. The native OsWiz lab editor is separate local work.

The staging script retains release package launchers and resources where supplied. For applications missing a desktop entry, it adds freedesktop metadata pointing straight to the genuine executable with upstream artwork. CopyWiz, the fallback TermWiz archive and DiskWiz use icons extracted from their own release commits. The TermWiz DEB supplies its own icon and launcher. Deb packages retain their commands and supporting data. Static developer archives and C headers are omitted. Each program retains its own terms under the guest’s documentation directory. Review third-party redistribution requirements before sharing a VM. The StartWiz setup executable is available for inspection. Staging never starts it.

The reference build used an isolated Cargo target with Rust 1.100.1, the development profile, stripped symbols and debug information disabled. The LoginWiz workspace’s development profile requests optimization level one. Each local project’s `Cargo.lock`, license and notices accompany the staged binaries. Record actual compiled file hashes for each rebuild since local toolchains and paths can change the bytes.

Runtime requirements include glibc 2.39 for the newest symbol references, libgcc, a working graphical session with compatible X11 or Wayland libraries, keyboard handling and OpenGL/EGL. TermWiz needs a PTY and a shell. Features that call out to other tools, D-Bus, the network, storage devices or privileged services require those facilities in the guest. The stager checks that every desktop entry points to an executable x86-64 ELF and has matching artwork. The hash list records the exact staged bytes. Those checks alone do not prove that the window opens or every operation works.
