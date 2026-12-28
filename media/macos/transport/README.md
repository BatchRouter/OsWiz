# View selected Mac apps on another OsWiz computer

For opt-in button presses from ShellWiz on a Windows PC, use the
[separate Mac button offer](BUTTONS.md). It requires a different reader,
a fresh offer, explicit approval and a compatible provider.

The viewing path below carries the [Mac host's WZM1 output](../host/README.md#selected-app-windows-over-virtio)
through one explicitly started SSH session to a Windows or Linux viewer.
It is **view-only**. The guest operator selects windows and approves
sharing. The remote viewer can see and save the selected pixels. No guest
password, keyboard, clipboard, button or desktop control channel is used.

Use Python 3.11+ and trusted matching OsWiz checkouts. Start with an
installed macOS lab VM containing the current guest tools. The receiving
computer must already have an OpenSSH alias for the **physical Mac**,
verified host keys and working noninteractive login as the same regular
user who runs the VM. Use a trusted account and SSH configuration.
These scripts do not configure SSH, grant permissions or discover hosts.

## 1. Prepare the physical Mac

From the checkout root, review `handoff.py`. Put this self-contained
reader at the fixed path used by the remote command. This example
refuses to overwrite an existing copy. Use the same reviewed revision
for both sides of the handoff.

```sh
(set -C; umask 077; cat media/macos/transport/handoff.py > "$HOME/.oswiz-window-feed.py")
```

In the graphical Mac session, set `vm` to the existing VM bundle's
absolute path. Keep this terminal open for the entire VM session. The
redirection order keeps binary frames on a dedicated pipe and normal
launcher messages in the terminal.

```sh
set -o pipefail
bash media/macos/host/launch.sh boot "$vm" --app-windows 4>&1 1>&2 |
  python3 -IB media/macos/transport/handoff.py offer
```

Copy the printed 32-character session ID privately to the receiving
computer. The offer accepts one reader for up to 20 minutes. Leave
the guest provider stopped until the viewer is ready.

### Direct path from a Mac running the provider

For a dedicated Intel Mac or a lab Mac guest that already has a verified
private SSH connection, use the same reader inside the machine running
the app. Use a separate alias for that machine. The VM host does not need
the guest's account or a copy of the disk. Leave offline runner VMs offline.

Build the [window provider and sample](../windows/README.md#manual-test-on-a-mac-guest)
inside macOS and follow its screen recording and window selection steps.
Use the actual sample PID and window IDs. Install the same reviewed reader
in that account as described above. Run this in the graphical session.

```sh
set -o pipefail
"$bin/oswiz-windows" share org.oswiz.WindowSample "$pid" "$ids" 300 |
  python3 -IB media/macos/transport/handoff.py offer
```

Leave the **Share Windows** dialog open. Copy the session ID from the
terminal and start the receiver in step 2. Wait for both readiness
messages there before approving. The prompt does not detect viewer
readiness. Plain `capture` starts immediately and skips this prompt.
There is no input path to the guest. The current Intel build has passed source parsing,
and the pipe has been tested with synthetic pixels. Native compilation,
macOS approval and actual app capture remain unverified.

## 2. Start one receiver

Replace `mac-lab` with the preconfigured alias. Set `SESSION` to the
printed ID. Run from the receiving computer's OsWiz checkout root.
Keep standard error out of these binary pipes.

### Windows without a saved installation

In the Windows media builder choose **View Mac apps…** for a diskless
ShellWiz desktop. See the [standalone receiver](../../windows/mac_apps.md)
for the equivalent binary pipeline. To include a disposable Windows
session, choose **Test in VM**, select a registered Tiny11 image and
choose **Windows + Mac apps…**. The first launch requires a separate
[Windows lab disk](../../VM-LIBRARY.md#preview-windows-apps).

Enter the verified SSH alias and one-use ID from the offer. Wait for
`Mac feed connected` plus either `WZM1 viewer ready` or `Mac app viewer ready`
before approving the share. Keep the PC terminal open. Neither VM needs
a network adapter. Close the diskless desktop when done, or shut down the
temporary Windows session from its Windows apps panel.

### Windows with installed Windows apps

In the Windows media kit choose **Test in VM** and a saved build. Enable
**Show approved Mac windows during the app test**, then click **Test
installed apps**. Enter the verified SSH alias and one-use ID from the
window offer. The ID goes to the helper through stdin. Windows starts
from its saved disk even if the Mac subsequently disconnects. Use Windows
controls in ShellWiz to sign in and open the tools CD.

Use **Command Prompt** (`cmd.exe`) for the binary pipeline. Set the
variables below to the inputs from the [installed Windows apps guide](../../windows/installed_apps.md).
This launches the existing Windows lab disk and firmware state writable.
Only proceed when ready to start that VM. The example assumes the
Windows provider and vioserial are installed. Otherwise add the tools
ISO arguments from that guide.

```bat
python -B media\macos\transport\receive.py mac-lab %SESSION% | python -B media\windows\installed_apps.py --inside-oswiz --mac-apps --iso "%ISO%" --iso-sha256 %ISO_SHA% --dvd-sha256 %DVD_SHA% --ovmf "%OVMF%" --state "%STATE%"
```

Wait for both `Mac feed connected` and `WZF1_BRIDGE_READY`. The two
commands start concurrently. Windows may start even if the SSH login
fails. Always shut down Windows normally from inside the Windows VM.

### Linux with the diskless app viewer

Use the [dedicated Mac-window CD](../../integration/macwindows/BRIDGE.md)
and its trusted digest. This route needs no Windows disk.

```sh
set -o pipefail
python3 -B media/macos/transport/receive.py mac-lab "$SESSION" |
  python3 -B media/integration/macwindows/bridge.py "$ISO" --iso-sha256 "$ISO_SHA"
```

Wait for both `Mac feed connected` and `WZM1 viewer ready`.

## 3. Select and approve in the macOS guest

For the direct path, check the bundle, PID and window IDs in the open
dialog, then choose **Share Windows** or **Cancel**. Cancellation sends
no window frames. Skip the VirtIO command below. Start a fresh offer
for each new session.

For a guest booted with `--app-windows` on an Apple silicon host, follow
the VirtIO steps below.

Use [the guest-only preparation and list command](../windows/README.md#manual-test-on-a-mac-guest)
to identify the on-screen process and window IDs. Substitute only IDs
you intend to share, then review the guest's **Share Windows** prompt.

```sh
"$bin/oswiz-windows" vsock org.oswiz.WindowSample 2145 101,202 100
```

Check that each selected window updates independently. Close the sample
windows normally. Let the stream finish, then shut down the Mac VM in
the guest. A new connection requires a fresh offer and a new Mac VM
boot. Starting capture before the viewer is ready can stall the host's
output pipe and end that session.

## Boundaries and failure handling

The only new listener is an owner-only Unix socket inside a fresh mode
0700 directory on the Mac. It is unlinked after one connection. Other
processes under that account are trusted. The session ID selects the
offer and does not replace SSH authentication. The receiver uses a
fixed remote command with the ID on stdin. It requests strict host-key
checking, noninteractive login, no terminal, no multiplexed connection
and no forwarding. See [OpenSSH client options](https://man.openbsd.org/ssh_config).

The receiving process checks the helper greeting and reuses the guest
bridge's WZM1 decoder. It sends complete records only to stdout and
reports missing close records, invalid data and connection failures
on stderr. Shell startup banners on stdout will break the handshake.
If the ID expired or was already claimed, restart with a fresh offer.
If the client exits, the offer stops when the disconnect reaches its
socket. Losing the feed never requests guest shutdown. Command Prompt
can report the viewer's exit code alone, so also check receiver errors.

## Offline verification

```sh
python3 -B -m unittest discover -s media/macos/transport -v
```

The tests use a local Python stand-in for SSH, private Unix sockets
and synthetic pixels. They cover binary pipe preservation, one-use
cleanup, malformed streams, premature closure and reverse-data rejection.
The native Windows subset checks binary delivery and validation.
No SSH login, Mac VM or live cross-computer session was tested.
