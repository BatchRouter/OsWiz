# A macOS VM on a companion Mac

For the separate offline Intel Sierra experiment on Windows see
[Recovery boot test](RECOVERY.md). The Apple silicon workflow below uses
a different processor architecture, image format and host.

KernelWiz boots first on the PC. Its isolated Linux guest displays a
companion desktop through a private VirtIO channel. The Linux host can run
SSH while the guest remains offline. A compatible Mac owns the macOS VM,
persistent storage, startup and shutdown. The desktop path shows a whole
guest display in a window. An experimental [view-only app handoff](transport/README.md)
can carry selected windows separately. Local protocol tests do not establish
successful macOS restore, capture or display on a physical Mac.

An [independent QEMU display](CONSOLE.md) can also supply a read-only
whole-guest window to the Windows lab. This path can display an existing
Intel VM without treating its system disk as Apple silicon restore media.

## Inspect the restore image offline

From the repository root on Linux or macOS, supply a trusted local Apple
restore file. The optional digest should come from a trusted source.

```sh
python3 media/macos/macmedia.py inspect "/path/to/Restore.ipsw"
python3 media/macos/macmedia.py inspect "/path/to/Restore.ipsw" --sha256 "$EXPECTED_SHA256"
```

Exit 0 prints one JSON object with `status=candidate`, `local_boot=false`,
`backend=apple-virtualization`, version, build, bytes, sha256 and digest_checked.
Exit 2 reports an input error on stderr. A media builder can retain this
receipt privately and repeat the digest comparison on the Mac after transfer.
Keep the IPSW and the VM bundle out of the Linux boot image and source tree.

This heuristic reads a root BuildManifest.plist with a VirtualMac target
and hashes the file. It cannot authenticate the publisher, prove every
payload exists or establish host compatibility. It may reject other manifest
layouts. Only use trusted files. A repackaged Hackintosh disk, generic VM
disk, installer DMG or renamed ISO is outside this restore path.

## Provision once on the Mac

The [OsWiz Mac host tool](host/README.md) is the local implementation.
The [hosted macOS checks](https://github.com/BatchRouter/OsWiz/actions/runs/52392443080)
compiled and verified the host tool and exercised synthetic inputs. An IPSW
restore still requires testing on a compatible Mac. The instructions below
describe Apple's reference implementation as an alternative.

1. Check the [terms for the release](https://www.apple.com/legal/sla/) and intended
   use. For example, [Tahoe §2B(iii)](https://www.apple.com/legal/sla/docs/macOSTahoe.pdf)
   describes up to two additional virtual instances for specified purposes on
   an Apple-branded computer already running the software, with service restrictions.
   The Apple silicon workflow requires an eligible Mac running macOS.
2. Get [Apple's Virtualization sample](https://developer.apple.com/documentation/virtualization/running-macos-in-a-virtual-machine-on-apple-silicon)
   directly from Apple. The inspected revision targets macOS 27 and Xcode 27.
   Check the deployment target of the version you use. Open
   `macOSVirtualMachineSampleApp.xcodeproj` and configure signing in Xcode.
3. Use a dedicated test account without an existing `~/VM.bundle`. The reviewed
   Swift tool creates that directory, a 128 GiB logical ASIF disk, auxiliary
   storage, hardware model and machine identifier. It uses NAT and starts
   with 4 GiB RAM subject to framework limits. Keep these files together.
4. Select `InstallationTool-Swift`. In **Edit Scheme → Run → Arguments**, add
   the absolute path of the verified IPSW as **one** argument before running.
   With zero arguments the sample downloads another image. The tool calls
   `VZMacOSRestoreImage.load`, checks for a supported hardware configuration,
   validates resources and invokes Apple's VM installer. Wait for success
   before running the `macOSVirtualMachineSampleApp-Swift` scheme on the Mac.
5. Finish Setup Assistant on the Mac. Inside the **guest**, note its private
   IPv4 address and configure [Screen Sharing](https://support.apple.com/en-au/guide/mac-help/mh11848/mac)
   for the test session with password-protected VNC viewer access. Use a
   separate password following [Apple's VNC warning](https://support.apple.com/ro-ro/guide/remote-desktop/apde0dd523e/mac).
   Keep port 5900 off public networks. The Mac host needs SSH access from
   Linux and permission to forward to the guest on its isolated NAT segment.

## Open the Linux window

Use an already verified SSH host key and a dedicated key or agent accessible
to this Linux user. No credentials go in the command. Substitute the host
login and the current **guest** IP as seen from the host.

```sh
# Check guest Screen Sharing without opening a viewer.
python3 -B media/macos/macmedia.py check operator@mac.example 192.168.64.5
# Show the viewer inside the KernelWiz desktop. Open the macOS shortcut.
python3 -B media/boot.py "$ISO" --macos-ssh operator@mac.example 192.168.64.5
# Or test the Mac display directly on the Linux host.
python3 -B media/macos/macmedia.py view operator@mac.example 192.168.64.5
```

The standalone `check`, `view` and `--macos-ssh` paths all test the specified
guest on port 5900 through the SSH forward. After the local socket opens,
the check waits up to five seconds for a complete RFB 3.x greeting. It
closes that connection without sending a VNC response or password. The
viewer opens a fresh connection. This verifies reachability at check time.
It cannot establish guest identity, verify the VNC password or guarantee
that the guest stays available until you open the shortcut.

If the SSH tunnel fails, verify the Mac host key and key-based login. For
a timeout, early disconnect or invalid greeting, confirm the guest is awake,
its private address is current, Screen Sharing is enabled and SSH forwarding
to the guest is permitted. Rerun `check` before restarting the desktop.

[OpenSSH](https://man.openbsd.org/ssh.1) runs without a shell or configuration
file, in batch mode with strict host key checking. It forwards a private
temporary Unix socket to the guest via the Mac. SSH protects the Linux-to-Mac
leg. The final Mac-to-guest VNC leg is unencrypted, so use a trusted isolated
segment. [TigerVNC](https://tigervnc.org/doc/vncviewer.html) prompts for the
VNC password and runs with clipboard sharing disabled. Closing the outer desktop or standalone viewer
ends the corresponding tunnel and leaves the VM running. Shut it down from macOS.

## Verification

```sh
python3 -B -m unittest discover -s media/macos -v
```

The tests use synthetic ZIPs, OpenSSH configuration parsing and private
Unix sockets with a simulated SSH forward. They cover fragmented greetings,
timeouts, early disconnects, invalid replies and a fresh viewer connection.
On Ubuntu 24.04 under x86-64 WSL2 a separate
headless TigerVNC 1.13.1 test negotiated RFB 3.8 and selected VncAuth over
a synthetic Unix socket. The Apple sample source ZIP was correctly rejected
as restore media. No guest CPU accelerator was used. The inspector parsed the 36,513,175-byte Apple build manifest for VirtualMac2,1 from a real archive. Installation,
Mac SSH connection, interactive desktop, input and restart persistence still
need verification on compatible hardware. Confirm the guest version with
`sw_vers`, create a disposable file inside the VM, restart and verify the
file survives. Recheck the guest IP before reconnecting.
