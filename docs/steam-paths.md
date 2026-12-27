# What Windows apps would see in OsWiz

## Two ways to launch a Windows program

**Direct on KernelWiz.** The current loader accepts a narrow set of fixed-address x86-64 PE files. It resolves seven named KERNEL32 imports to our own small service routines. On Windows Hypervisor Platform (WHP), the CPU executes the program inside a hardware-isolated guest. WHP supplies virtual processors and memory mappings. It does not provide a Windows user environment to the guest. No Windows kernel, Microsoft DLLs or Windows drive contents are included. [WHP APIs](https://learn.microsoft.com/en-us/virtualization/api/hypervisor-platform/hypervisor-platform) · [Windows system service entry points](https://learn.microsoft.com/en-us/windows-hardware/drivers/kernel/libraries-and-headers)

**An optional complete Windows guest.** A separate VM could boot Windows normally and present selected app windows, audio and input through ShellWiz. Windows would own the processes, NTFS volume, updates and drivers. This design needs a VM backend, a guest helper, display integration, suitable GPU access and an appropriate Windows license. Today Windows hosts the KernelWiz lab. KernelWiz cannot yet host Windows. A host-side helper using an existing Windows session would be a different mode, only usable while Windows is running.

Check the agreement for the edition, acquisition channel and jurisdiction before provisioning a VM. In Microsoft's [Windows 11 consumer terms](https://www.microsoft.com/content/dam/microsoft/usetm/documents/windows/11/oem-%28pre-installed%29/UseTerms_OEM_Windows_11_English.pdf), sections 2(a)–(d) cover instance limits, separate use of features and virtualization. Do not assume one running Windows installation grants a second instance or permission to extract and redistribute Windows components. OsWiz would ship its own integration code.

## Proposed drive layout

For a direct launch, resolve paths against a per-environment mount table. The user can see mounts in FileWiz. Each application sees its own operating system's conventions. The following examples are design targets.

| Application view | OsWiz view | Lifetime |
| --- | --- | --- |
| C:\Program Files (x86)\Steam | /windows/gaming/c/Program Files (x86)/Steam | Client and runtime |
| C:\Users\Wiz\AppData | /windows/gaming/c/Users/Wiz/AppData | Private user data, preserve before repair |
| D:\SteamLibrary\steamapps\common | /windows/gaming/d/SteamLibrary/steamapps/common | Independent games volume |
| /home/wiz | /linux/default/home/wiz | Linux home |
| /Users/wiz/Library | /macos/default/Users/wiz/Library | Separate macOS profile |

In a full Windows VM these drives would typically be guest volumes. Expose selected files through a broker. Avoid simultaneous writable mounts of the same volume. Keep sharing explicit. A Linux or Mac application can use the same path spelling with different system libraries, permissions, executable formats and APIs.

## Implemented and tested

The diskless test has one profile, two read-only archive mounts under windows/c and windows/d, and a working directory of D:\. It accepts a limited ASCII subset of wide strings, preserves case, matches case-insensitively and rejects ambiguous archive entries. It resolves relative paths, drive roots, slash variants, dot and parent components within the drive. It refuses above-root traversal, device names, network paths, alternate streams, unknown drives and unsupported names. No boot files are extracted. The flat Linux lookup cannot access the drive mounts. The 100-byte archive key limit is specific to this experiment.

The same freestanding PE runs in a private Windows working directory and in KernelWiz under WHP and Linux QEMU TCG. It resolves a mixed-case name with a parent component, opens an existing file, reads in two parts, checks EOF, closes the handle and prints OSWIZ_GAME_DATA_OK. The guest test puts different data at the same path on C and D. The Windows control only reads a synthetic relative file in its working directory. No Steam client, game, account or installation is required.

Build with bash apps/build.sh pointing at a private output directory. In Windows, create SteamLibrary\steamapps\common\OsWiz Test\data.txt below a temporary working directory containing the marker followed by LF. Run paths.exe from that working directory and verify the marker and exit code zero. From the Linux checkout, use the same file with the following command.

```sh
python3 tests/dos_volume.py --qemu "$QEMU" --host out/gui/session-lab --probe "$OUT/apps/paths.exe"
```

## Next acceptance tests

1. Install a synthetic game to a writable disk image. Save under the user profile, reboot, verify, interrupt an update, recover and uninstall. Test rename, deletion, sharing, locking and concurrent writes. Implement per-drive working directories, Unicode, path lengths, error codes, permissions and reparse-point containment against Windows controls. [Windows paths](https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file) · [CreateFileW](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew)
2. Run an unchanged graphical Windows application. Expand DLL loading, processes, threading, synchronization, registry, networking, TLS, UI, audio and graphics. Track failures by executable version. Independently validate input latency and accelerated graphics.
3. Test the actual Windows Steam client, then install, update and play one authorized game. Verify restart and save recovery. A separate library alone cannot preserve every save or prerequisite. Steam install scripts can run installers and set registry values. [Steam install scripts](https://partner.steamgames.com/doc/sdk/installscripts) · [Install locations](https://partner.steamgames.com/doc/api/ISteamApps#GetAppInstallDir)
4. Publish results per title and launch mode. Track vendor and anti-cheat requirements explicitly. Valve's Proton targets Windows games through Linux Steam. Its support depends in part on publisher configuration and does not establish compatibility on KernelWiz. [Valve compatibility guidance](https://partner.steamgames.com/doc/steamhardware/proton)
