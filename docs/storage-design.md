# Storage in OsWiz · one drive, several views

**Keep the OS disks in their native formats. Share ordinary documents through one file service.** KernelWiz should route file requests and enforce access. It can expose a virtual disk for programs that need one. A new on-disk format would create years of work on compatibility and recovery before users could trust it with their files.

## The difference in plain terms

A physical drive stores numbered chunks of data. A partition assigns a range of those chunks to a purpose. A filesystem records which chunks belong to which files, their names, permissions and how to recover from an interrupted write. A virtual disk is a file a monitor presents as a sequence of chunks to another OS. It can hold a partition table, boot files and a complete filesystem. [QEMU disk images](https://www.qemu.org/docs/master/system/images.html)

| Format | Normal owner | Example of behavior we must respect |
|---|---|---|
| [NTFS](https://learn.microsoft.com/en-us/windows-server/storage/file-server/ntfs-overview) | Windows | Files can have access control lists and additional data streams. A Windows program may hold a file open and deny others permission to modify or delete it. |
| [ext4](https://docs.kernel.org/filesystems/ext4/index.html) | Linux | A directory normally distinguishes `Save` and `save`. Executable permission bits, owners, links and open file descriptors matter. |
| [APFS](https://support.apple.com/guide/disk-utility/file-system-formats-dsku19ed921c/mac) | macOS | Volumes can be case-sensitive or case-insensitive. APFS supports snapshots and space sharing. Mac software can also depend on filesystem metadata. |
| FAT16 | Removable-media and compatibility scenarios | A small subset of file semantics is easy to recognize. The OsWiz experiment deliberately uses only short names and read-only content. |

These examples cover only part of each format. Naming, security and locking depend on both the operating system interface and the particular filesystem configuration.

## Suggested layout

```text
One local SSD, managed by the host
  OsWiz/
    systems/
      Windows/system.img       complete Windows disk, including NTFS
      Linux/system.img         complete Linux disk, including ext4
    shared/
      Projects/Notes.txt       one authoritative working document
    state/
      grants/                  which environment can open which folder
      backups/                 local checkpoints, still on this SSD

Supported Mac, if paired
  Its existing APFS volume     macOS, applications and local machine state
  Approved share               access to Projects via the file service
```

No repartitioning is necessary for this design. A virtual disk can be sparse, so its physical size can grow with use. Reserve room for updates, checkpoints and temporary files. Report the free space on the backing drive separately from free space inside each disk. A second SSD can help contention. A separate backup protects against losing the first disk. Three virtual disks on one failed SSD disappear together.

## What the bootable CD does today

KernelWiz remains the first OS kernel on the CD. It owns the nested Linux guest, which runs ShellWiz from RAM. A [private ISO](../media/README.md) can contain both other installers. That gives the user one file to carry. It does not merge three live filesystems.

| Media path | Who reads it | Where writes go |
|---|---|---|
| `/boot/kernel.bin` and `/boot/guest.bin` | GRUB loads KernelWiz and its guest payload. KernelWiz starts Linux | Linux changes remain in guest memory |
| `/windows/setup.iso` and `/windows/answer.img` | A separate Windows VM sees a read-only DVD slice and an answer USB device | A new sparse 80 GiB disk in private VM state. Setup preview discards it on exit |
| `/macos/restore.ipsw` | The export tool verifies the restore archive. The Mac host is responsible for installation | The proposed Mac helper creates a 128 GiB sparse disk inside a separate Mac bundle |

The Windows preview reached the license page. No installation was completed. The separate persistent installer command and Mac bundle still need a full install, restart and data retention test. The small formatted files below are disposable storage experiments. A shared writable file service is future work.

## How a single document would work

| The app sees | File service resolves |
|---|---|
| Windows `W:\Projects\Notes.txt` | approved share ID and relative name `Projects/Notes.txt` |
| Linux `/shared/Projects/Notes.txt` | the same share ID and name |
| macOS `/Volumes/OsWiz/Projects/Notes.txt` | the same share ID and name on an eligible paired system |

The app opens the file through its normal API. The guest driver or network client sends a request to the owner. The owner checks the grant, resolves the path inside the permitted root, checks locks, opens the file and returns a handle. Every later read or write identifies this open file. Ordinary file sharing requires no NTFS-to-ext4 conversion. Existing shared-directory designs include [virtiofs](https://libvirt.org/kbase/virtiofs.html). Choose supported clients per environment. No live file service is included in this lab.

**Where translation becomes difficult**

- Linux can have both `Notes.txt` and `notes.txt`. A case-insensitive Windows share must report a conflict or use a reversible mapping. Silently selecting one loses information.
- Removing a file while another process is reading it can succeed on one system and fail under another's sharing rules. Do not retry an unsafe operation as a different one.
- Prevent symlinks, reparse points, device paths and relative traversal from reaching data outside the granted root. Never trust a display name as authority.
- Handle writeback errors and simultaneous edits explicitly. Use one owner, version checks, temporary writes, durable flushes and an atomic replacement where supported. Test recovery during writes before offering persistent saves.
- Keep Windows system files, the registry, Steam installations, macOS application bundles and Linux package-manager databases with their native owners. Shared save files need game-specific support and backups.

## A folder presented as a disk

A guest requesting an individual file tells us its name. A guest issuing a raw disk write might only say “replace sector 90.” A single save can change directory records, allocation tables, data, timestamps and journal state over many writes. Reconstructing the intended file operation halfway through that sequence is unsafe. A read-only view avoids this ambiguity.

The new Rust implementation in `kernelwiz/folder.rs` borrows file contents and synthesizes individual FAT16 sectors. Its API has no write operation. In this experiment KernelWiz materializes a 4 MiB view **in guest RAM at boot**, using two synthetic regular files packaged under `shared/Projects`. It includes a boot sector, two matching allocation tables, a root directory, a Projects directory and file data. It has no bootloader. The volume is meant for data only. It supports at most 14 files in that directory, ASCII 8.3 names and bounded content. It rejects ambiguous, duplicate, reserved and overlong names.

The guest receives the original folder plus the generated file `/project.fat`. An unprivileged Linux reader (`mtype`) reads `::/PROJECTS/NOTES.TXT` and `::/PROJECTS/PATTERN.BIN` from that image. The guest compares the bytes to the originals, including a 1,537-byte file that crosses several sectors. A separate host-side example passes `fsck.fat -n` and both files can be read using mtools. Neither creates a live Windows drive letter. This test has no ongoing host directory access or synchronization.

The other test writes different data to `/identity.txt` inside separate NTFS and ext4 image files. It checks each write leaves the other image unchanged. Inside the nested Linux guest, `ntfscat` and `debugfs` read the files without mounting the images. The Linux userspace readers handle both formats. No APFS implementation was tested.

## What to build next

Implement one versioned directory service with a read-only grant for a synthetic folder. Test listing, metadata, open/read/close, rename races and revoked handles. Add a Windows client and a Linux client to exercise the exact same document. Then add transactional writes, locking and crash tests. Reserve the virtual disk view for clients that truly need a block device. Reuse an existing native filesystem underneath it.

[Boot lab and reproduction](monitor-lab.md) · [Drive mapping and Steam](research/side-by-side/04-files-and-steam.md)
