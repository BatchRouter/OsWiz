# Press a selected Mac button from ShellWiz

Use a disposable Mac lab account, a dedicated test app and a trusted receiver.
This mode can change data in the selected Mac app, even during a temporary
Windows preview. Shared pixels can be saved on the receiver. The default
[view-only connection](README.md) stays separate.

The Mac operator chooses the process and windows. Only an enabled button in
the focused, selected window can receive an Accessibility press. There is
no generic mouse injection, keyboard, clipboard, focus change, shell or file
transfer on the window link. The provider can reject overlapping or changed
windows. Read the [provider limitations](../windows/README.md#try-a-button-in-an-individual-window)
before testing. A Mac app can change what its button does.

## Prepare a one-use connection

The PC needs Windows Python 3.12+, the matching ShellWiz desktop CD and
OpenSSH with an already verified private host alias. The SSH login must
reach the same regular account that runs the offer. Use the existing
Mac companion or a matching checkout and Python 3.11+ on the Mac.
The Apple silicon VM path requires a compatible Mac with an already installed
VM. The direct path runs in a graphical Mac session that has its own SSH
alias. Do not enable networking on a shared CI runner to try this.

Review `buttons.py` and install this independent reader on the offering Mac.
The example refuses to replace an existing copy. Check an existing file
against the reviewed source before reusing it.

```sh
(set -C; umask 077; cat media/macos/transport/buttons.py > "$HOME/.oswiz-window-buttons.py")
cmp media/macos/transport/buttons.py "$HOME/.oswiz-window-buttons.py"
```

Follow [the sample app guide](../windows/README.md#manual-test-on-a-mac-guest)
in the selected macOS session. Only grant Screen Recording and Accessibility
to a trusted helper and launching terminal. The operating system's permissions
are broader than this single session. Choose **one** of the following routes.

### Direct from an Intel or Apple silicon Mac session

Start the sample and obtain its actual process and window IDs. Use the
absolute path to the freshly built provider. Leave the confirmation prompt
open until the receiving desktop is ready.

```sh
python3 -IB media/macos/transport/offer_buttons.py direct \
  "$bin/oswiz-windows" org.oswiz.WindowSample "$pid" "$ids" 300
```

### From the physical Apple silicon Mac hosting an OsWiz Mac VM

Set `vm` to the absolute path of the existing VM bundle and run this in the
physical Mac's graphical session. Review the normal host boot prompt. The
launcher opens two fresh pipes and the dedicated VirtIO socket. Complete
the PC steps before starting the selected-window provider inside the guest.

```sh
python3 -IB media/macos/transport/offer_buttons.py host "$vm"
```

## Connect inside OsWiz

1. On the Mac keep the printed **Button session ID** private. It expires
   after 20 minutes if unused. The PC must use the dedicated offer type.
2. On the PC open **Create installer ISO**. For a diskless session select
   **Request button access** and choose **View Mac apps**. With Windows,
   open **Test in VM**, select a build and tick **Request Mac button access**
   there. Choose **Windows + Mac apps**, or enable **Show approved Mac
   windows** before **Test installed apps**. Only use the saved-disk option
   when writing to that Windows installation is intended.

   For [Windows managed by Linux](../../VM-LIBRARY.md#experimental-windows-apps-managed-by-linux),
   select a build with a prepared Windows preview. Use a matching kit with
   [local Mac display support](../../guestwiz/README.md#open-windows-apps-in-qemus-own-window).
   Enable KernelWiz handoff and QEMU's 1080p window. With **Request Mac
   button access** checked, choose **Windows in Linux + Mac windows…**.
   Confirm that the Windows preview prompt names QEMU and mentions button
   access before approving startup. Local Sierra stays off.

3. Review the separate button warning, enter the verified SSH alias and paste the one-use
   button ID. The checkbox resets after use. Declining cancels the connection.
   An ordinary viewer or restore offer cannot authorize buttons.
4. Wait for the terminal to report both the button connection and the
   ShellWiz viewer ready. On the Apple silicon host route, now run the
   following **inside the guest** using the sample's actual IDs.

   ```sh
   "$bin/oswiz-windows" vsock-buttons org.oswiz.WindowSample "$pid" "$ids" 300
   ```

5. Verify the app and IDs on the Mac, select **Allow Buttons**, and focus
   the intended sample window there. In ShellWiz look for **Mac · Buttons**
   in the title. Click **Press count** once. Check that the chosen window's
   counter advances on both sides. Wait for fresh pixels before the next
   click. Focus the second window on the Mac to test it separately.

The Mac provider limits button processing to two minutes or its sample
limit. A displayed revision can be used once. Missing or stale presses
are dropped. End sharing in the provider terminal. Closing a ShellWiz
view hides it locally. Shut down the Mac VM normally if using the host
route and shut down Windows from its session panel. Revoke test permissions
when finished.

## What was verified

On a Windows PC, the diskless KernelWiz and ShellWiz VM displayed two
synthetic Swift windows. Two local POSIX helper processes replaced the SSH
hop. A title-bar click stayed local. A client click returned (70, 62) on
window 101 revision 1. Its reply changed the window pixels. After moving
and resizing window 202, the next click returned (100, 78) on revision 5.
Both windows retired cleanly.

The same exchange passed alongside classic Notepad from a separate,
offline Tiny11 preview. The Linux desktop used QEMU TCG and the temporary
Windows guest used WHPX. Moving the Notepad header and typing into the
editor worked. Notepad accepted more text after the Mac stream closed.
Windows shut down from the ShellWiz panel with exit code zero. The disk
and firmware files retained their original sizes and modification times.

A synthetic picker test checks both PC confirmations, cancellation, and
the local 1080p launch arguments. It sends a test offer through a private
pipe and substitutes a mock process for the launcher. This test does not
exercise a live Mac or deliver a press inside the local VM.

The bridge tests cover malformed data, replay, limits, stalled or disconnected
endpoints and default view-only behavior. Run the POSIX helper round trip
with `python3 -B -m unittest discover -s media/macos/transport`.
This check used synthetic data. Native Mac SDK builds, SSH between computers,
real application capture and Accessibility activation still require a live Mac.
