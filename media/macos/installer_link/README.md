# Watch the companion Mac restore in SetupWiz

This optional, view-only link carries the Mac host's real restore events and
approved restore-window PNGs to the [Windows launcher](../../setupwiz/README.md).
The Linux guest receives the feed over the existing SetupWiz console. It
needs no SSH access. The [app-window handoff](../transport/README.md) is a
separate protocol for an installed guest.

Use trusted matching OsWiz checkouts and Python 3.11+ on both computers.
The Windows OpenSSH alias must already identify the physical Apple silicon
Mac, with an independently verified host key and noninteractive login as
the regular user running the Mac VM. Use trusted SSH configuration and
a private account. The tools do no discovery or account setup. Anyone
with the same Mac account can claim the offer. Keep the ID private.

## On the Mac

Follow the [host setup guide](../host/README.md) to prepare the VM path,
combined ISO and trusted IPSW digest. Skip the standalone setup command.
From the checkout root, review and
install the single-file reader once. This command refuses to overwrite an
existing file. Verify any existing copy matches the checkout before use.

```sh
(set -C; umask 077; cat media/macos/installer_link/installer_offer.py > "$HOME/.oswiz-installer-feed.py")
```

When ready to import the IPSW, start this pipeline in the graphical Mac
session. Leave the redirections in order to keep logs separate. The Mac
launcher still asks for explicit installation and boot confirmation.

```sh
set -o pipefail
OSWIZ_MAC_FEED=1 bash media/macos/host/launch.sh setup "$vm" "$iso" "$MAC_SHA" 3>&1 1>&2 |
  python3 -IB media/macos/installer_link/installer_offer.py offer
```

Leave the **INSTALL** prompt unanswered. Give the Windows operator the
32-character installer session ID. The private Unix socket accepts one
reader within 20 minutes. There is no TCP listener. If the launcher writes
a packet before attachment, the offer ends. A new offer requires a new
pipeline. Follow the host guide for an existing import or bundle.

## On Windows

With the [Windows media kit](../../VM-LIBRARY.md), select **Test in VM**,
choose the matching build and select **Boot with Mac preview**. Enter the
verified SSH alias and one-use ID. Confirming the second dialog starts
the connection and the VM. The kit sends the ID over a local pipe.
Leave the launcher open. Wait for the connection and the SetupWiz
monitor before confirming the restore on the Mac.

### Command line

Use **Command Prompt** from the checkout root for a binary pipe. Set
`SESSION` to the ID, replace `mac-lab` with the verified SSH alias and
supply the same image, digests and OVMF folder as the SetupWiz guide.
Both sides start concurrently, so the desktop may boot even if SSH fails.

```bat
python -B media\macos\installer_link\installer_receive.py mac-lab %SESSION% | python -B media\windows\whpx.py --setupwiz --mac-feed --iso "%ISO%" --iso-sha256 %ISO_SHA% --dvd-sha256 %DVD_SHA% --ovmf "%OVMF%"
```

Wait for **Mac installer connected** and the SetupWiz monitor. Review and
start the Windows preview inside OsWiz to open the monitor. Only then
confirm **INSTALL** on the Mac if ready. Choose **Progress Only** or
**Share Restore Window** there. The receiving PC can save shared pixels.
Capture requires a compatible Mac and SDK and ends before Setup Assistant.
Check progress against the Mac terminal and confirm the last restore event
before deciding whether to approve **BOOT** locally.

Loss of the viewer does not cancel the restore. A slow pipe can disconnect
the preview. Keep the Mac terminal open and check the actual result there.
If the viewer exits while the Mac is idle, SSH may remain open until the
next event or the end of the Mac pipeline. There is no live reattachment.

## Local checks

```sh
python3 -B -m unittest discover -s media/macos/installer_link -v
```

These synthetic tests exercise a substitute child process, the Windows feed
parser, invalid packets and a one-reader Unix socket on POSIX. They cannot
verify real SSH, Apple restore, screen capture or display in a running guest.
