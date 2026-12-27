# 04 · One library and several filesystem views

[Research index](README.md) · Storage and recovery plan

## Keep the user's mental model

Windows sees ordinary drives. FileWiz can show a Windows environment with a client drive, a library drive and approved shared folders. Linux and macOS keep separate homes and application roots. A shared document can have different path spellings but should have one authoritative file identity.

| Data | View inside the application | Proposed FileWiz location | Owner |
|---|---|---|---|
| Steam client | `C:\Program Files (x86)\Steam` | `/windows/gaming/c/Program Files (x86)/Steam` | Windows |
| Example game | `D:\SteamLibrary\steamapps\common\Example` | `/windows/gaming/d/SteamLibrary/steamapps/common/Example` | Steam on Windows |
| Local saves | Game-specific location under the user's profile or elsewhere | A selected saved-games folder | Game and its documented save mechanism |
| Shared project | `W:\Projects\Model`, `/mnt/Projects/Model` or `/Volumes/Projects/Model` | `/shared/Projects/Model` | One file service with explicit permissions |
| Linux tools | `/usr/bin` and `/home/wiz` | `/linux/default` | Linux environment |
| Mac application data | `/Users/wiz/Library` | `/macos/default/Users/wiz/Library` | Authorized Mac environment |

The drive letters and prefixes are examples. Discover the configured library and app installation directory instead of assuming drive D exists. Valve exposes [GetAppInstallDir](https://partner.steamgames.com/doc/api/ISteamApps#GetAppInstallDir) to eligible Steamworks applications. A general launcher should use interfaces available to it and ask the user to select a library when necessary. Do not impersonate a game or claim Steamworks privileges.

## Three implementation modes

**Existing Windows host.** Keep the actual client, libraries, permissions, cloud synchronization and installs in Windows. The FileWiz view is a namespace offered by a Windows companion. It can start with one explicitly selected, read-only directory. A visible C drive icon should not silently grant the guest full access to the host system.

**Complete Windows guest.** Use a guest-owned virtual disk for system state and optionally another for game data. Export selected folders through the guest while it is running. Do not mount that live disk read-write on the host. A snapshot of one disk can become inconsistent with another. Quiesce writes and take a coordinated snapshot or use an application-aware backup.

**Direct execution under KernelWiz.** Provide a per-process mount table and Windows behavior for the interfaces implemented. The [existing PE experiment](https://github.com/BatchRouter/OsWiz/blob/c946f2bbf982fdee751ce3476347f78ab387e04a/docs/steam-paths.md) maps two read-only archive drives with a limited ASCII subset of UTF-16 inputs. It demonstrated normalization, case-insensitive lookup, correct drive selection and incremental reads. There is no writable NTFS implementation or Steam installer here.

## Identity and access

1. Ask the owning system to open a selected resource. Return a short-lived grant scoped to the current session, owner, root, allowed operations and lifetime.
2. Keep the underlying file handle or stable identity at the owner. Validate each operation through the owner, including a final check that the resolved object remains inside the authorized root. A string prefix check alone cannot protect against a link or reparse-point change.
3. Translate path spelling at the edge. Preserve the original name and case. Respect per-directory case rules. Report a collision if two valid source names would become one destination name.
4. Serialize operations that require shared state, including open sharing, locks, renames, truncation and delete-on-close. Forward conflicts to the user. A read-only mapping should reject writes with an accurate error.
5. On grant expiry or lost connectivity, close pending operations predictably. Do not silently restore a broader grant. Include a revocation control and a list of active shares in Settings.

References for the semantics include [Windows path namespaces](https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file), [CreateFileW sharing behavior](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew), [reparse points](https://learn.microsoft.com/en-us/windows/win32/fileio/reparse-points) and [virtiofs design](https://virtio-fs.gitlab.io/design.html).

## Why a Steam library needs more than game files

Install scripts may create registry values and start prerequisite installers. Saves can live outside the library, and cloud behavior depends on game configuration. Reusing the data disk after reinstalling Windows does not prove that the game, settings, privileges, prerequisites or progress survived. [Steam install scripts](https://partner.steamgames.com/doc/sdk/installscripts) · [Steam Cloud paths and configuration](https://partner.steamgames.com/doc/features/cloud)

Use the store's supported install, verify, move and uninstall flows. Do not let two independent Steam clients update the same live library, or copy account tokens into an OsWiz image. The user should sign in only through a trusted native client. Transactions and elevated prompts remain on the owning side.

## First writable experiment

Use a disposable disk image and an original synthetic package. No real library is needed. The following is an acceptance specification.

| Phase | Test | Evidence required |
|---|---|---|
| Install | Create a game folder, manifest, config and first save. Put different bytes at the same path on C and D. | Manifest hashes match and only the intended volume changes. |
| Play | Open the save through Windows spelling, inspect through FileWiz, then revoke access. | Both views show the same committed data. Further unauthorized opens fail. |
| Update | Write a new version into temporary storage. Stop the disposable guest before and after the commit boundary. | On recovery, one complete version survives and the last confirmed save is intact. |
| Simultaneous use | Hold a sharing restriction while another client tries to replace the file. | The conflicting request fails or waits as documented. No torn content. |
| Repair | Recreate the disposable client environment with the library retained. | Explicitly enumerate recovered, missing and reinstallable components. |
| Uninstall | Remove the synthetic package through its own flow. | Unrelated files are untouched and saved data follows the user's stated preference. |

Add cases for non-Latin names, emoji, case collisions, normalization differences, long paths, missing volumes, offline devices, a full disk, temporary disconnects and time changes. For an unsupported path class, reject the request before touching storage. Compare each result with a same-input native control.

Only after that evidence should a real, authorized, unprotected game be tried in a disposable test library. Verify install, first start, save, close, reopen, update, controller input, audio, play after an environment restart and uninstall. This restart is a durability test. Everyday app switching should require none.

[Next — game compatibility](05-games-and-anti-cheat.md)
