# Windows apps in ShellWiz

For a disposable Windows VM with classic Notepad, see the
[private virtio-serial experiment](GUEST-SURFACES.md). It requires a reviewed
LTSC binary and projects only a new temporary document.

For a diskless test of separate windows without a RemoteApp server, use the
[Windows controls experiment](CONTROLS.md). It projects two Win32 controls
from the Windows host. The rest of this page describes the RemoteApp path.

This optional Linux overlay adds **Notepad (Windows)** and **Paint (Windows)** to
Start. Both have a **Check Windows app setup** menu action. The action checks
the local client, display setting and approval file without probing the service.
The launcher reports setup failures on stderr and through xmessage when available.

The intended path is ShellWiz → FreeRDP 3 X11 RemoteApp → a guest-local
forwarder → a Windows RemoteApp host. Windows runs the program. FreeRDP creates
X11 windows that the Linux window manager can move and focus. Each alias gets
a separate WM_CLASS matching its desktop entry. The [FreeRDP X11 implementation](https://github.com/FreeRDP/FreeRDP/blob/3.33.1/client/X11/xf_window.c#L1049-L1059)
sets the class on RemoteApp windows. This avoids cropping a desktop stream or
trying to infer window boundaries from the framebuffer. A regular RDP desktop
or a Windows VM alone does not provide the required [published aliases](https://learn.microsoft.com/en-us/powershell/module/rdmgmt/new-rdremoteapp?view=windowsserver2022-ps).
Wine would execute applications in Linux and cannot supply a Windows guest session.

## Private lab build

Use the desktop builder's Ubuntu 24.04 amd64 lab and exported LAB directory.
Supply a trusted extracted package tree in FREERDP_ROOT. The tested Ubuntu
packages freerdp3-x11, libfreerdp3-3, libfreerdp-client3-3 and libwinpr3-3
are version 3.33.1+dfsg-0ubuntu0.24.04.1. Stage their dependencies there if
the lab lacks them. The script checks the four binaries against SHA-256 pins
and uses ldd on trusted lab inputs. Host library dependencies vary. The result
is private test media without a redistributable package or license inventory.

```sh
umask 077
work=$(mktemp -d)
python3 -B media/integration/stage.py "$FREERDP_ROOT" "$work/apps"
OSWIZ_REMOTEAPP_OVERLAY="$work/apps" bash media/desktop/build.sh "$work/desktop.cpio.gz"
TEST_BUSYBOX="$LAB/alpine/busybox" python3 -B media/integration/test_remoteapp.py
sh media/integration/oswiz-winapp plan notepad
```

The plan prints one argument per line. The tests use a synthetic client and
optionally desktop-file-validate. No command above contacts Windows or enables
launch. Omit OSWIZ_REMOTEAPP_OVERLAY for the original desktop.

## Runtime contract and gaps

The launcher accepts only `open`, `check` or `plan` and one of `notepad` and
`mspaint`. No paths, files, extra arguments, credentials or user-selected hosts
are accepted. The only approved initial destination is Linux guest loopback
`127.0.0.1:13389`. A trusted guest supervisor must supply a regular file
`/run/oswiz/remoteapp` containing exactly that address and a newline after
explicit approval. The image never creates it. Removing it blocks future
launches. This gate prevents accidental launches and is not an isolation
boundary against processes within the guest.

A working deployment still needs a local transport to a trusted Windows host,
server-side alias publication and access controls, trust roots and a matching
certificate for the endpoint, and an independently arranged NLA sign-in.
No interactive terminal is attached. The launcher cannot complete a password
prompt. The overlay supplies none of those services. It disables proxy use,
clipboard and audio forwarding, requests no drive sharing and rejects
untrusted certificates. The fixed initial target does not enforce network
isolation against server-directed redirects. Constrain egress at the guest
boundary before using a live host.

Offline checks used the [ShellWiz 0.1.17 preview parser](https://github.com/BatchRouter/ShellWiz/blob/7890358929c9877767e15000daefdc8ab362a258/src/linux/desktop_entry.rs)
with TryExec relocated into a private staging tree. Both entries matched their
classes and parsed their primary and menu commands. FreeRDP 3.33.1 parsed the
plans into RemoteApp settings for both aliases. The merged initramfs built.
Live sign-in, actual Windows window placement, keyboard focus, simultaneous
launches and teardown remain unverified.
