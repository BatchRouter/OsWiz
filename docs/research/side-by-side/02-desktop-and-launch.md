# 02 · A Windows game beside ShellWiz

[Research index](README.md) · Proposed design, no game launcher was installed

## The first user journey

A person opens Start, finds a Windows app with a small **Windows · local PC** label, and opens it. A native Windows window appears over the OsWiz desktop. The user switches to FileWiz, then returns to the game. Closing the game returns focus to ShellWiz. Closing ShellWiz leaves the independent Windows app running unless the user explicitly requested otherwise.

This is feasible to prototype without replacing the Windows shell or changing the boot configuration. The first demonstration should use an original test window with a changing color, a visible counter and keyboard input. The [experiment in this report](06-experiment.md) exercises coexistence only. It has no application-launch channel.

## Keep the existing applications intact

| Owner | Proposed responsibility | What should stay elsewhere |
|---|---|---|
| ShellWiz | Discover approved app identities, show running state, request activation and display errors with its existing visual components. | No game-specific launching code or privilege decisions. |
| FileWiz | Browse user-approved locations and open a selected file through an explicit grant. | No mounting of an entire Windows profile for convenience. |
| RunWiz | Choose a supported execution mode, persist the user's preference and track lifecycle. | Never treat text copied from a desktop file as an unrestricted host command. |
| VMWiz and WHPWiz | Provide display and input transport and a small separate control channel. | No authority to install games, retrieve passwords or elevate. |
| New Windows companion, if needed | Run in the interactive user's normal session. Resolve approved IDs locally, request launch, observe allowed window state and report results. | No system service or kernel driver in the first experiment. |
| KernelWiz | Expose a bounded guest device and keep guest processes isolated. | Avoid placing store-specific policy in privileged code. |

These assignments are proposals. Existing [RunWiz](https://github.com/BatchRouter/OsWiz/blob/c946f2bbf982fdee751ce3476347f78ab387e04a/native/runwiz/src/main.rs) launches fixed guest examples in the opposite direction. Its name alone does not establish a Windows launch API. The [Linux ShellWiz package candidate](https://github.com/BatchRouter/ShellWiz/pull/123) already contains the catalog, desktop and taskbar. Reuse those components. Keep any application changes in their owning project.

## One launch, end to end

1. **Register a test app locally.** On Windows, the user approves an application and sees the publisher, origin and permissions. The companion retains the native identity. The guest receives an opaque ID and display metadata. Version or signer changes require a new policy decision.
2. **Advertise to the guest.** Publish a small versioned catalog for the current session. A generated launcher references a fixed guest-side command and the opaque ID. Never parse an arbitrary host command from a guest shortcut.
3. **Request launch.** Bind the request to a short-lived connection, a unique request ID and a user gesture. The host checks its own allowlist and, during the prototype, asks for visible confirmation outside the guest. A guest-provided claim that someone clicked is insufficient authority.
4. **Open normally.** Use the supported application or store entry point in the Windows session. Let Windows handle its normal user prompts. A launcher may reuse an existing process or create several helpers. Process creation alone does not prove a game opened.
5. **Observe and reconcile.** Track app identity, task group and zero or more windows. Send state changes, never raw process handles. Allow a background client to continue after a game window closes. Re-query state after a connection loss instead of replaying the launch.
6. **Return focus safely.** When Windows declines activation, highlight the running item and let the user select it. Windows limits which processes may take foreground focus. [SetForegroundWindow rules](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setforegroundwindow)

### Example of the proposed message boundary

```json
{
  "version": 1,
  "request_id": "trial-0007",
  "operation": "launch",
  "app_id": "local.graphics-demo",
  "grants": []
}
```

A response contains the same request ID, a state, a stable per-session instance ID when known and a short error category. The example grants nothing. Launching a file later adds a single expiring file grant, never a global directory list. Put protocol versioning, maximum message size, cancellation and backpressure into the first version. Reject unsupported operations and duplicate IDs with different payloads.

```text
available → awaiting consent → starting → window visible ⇄ background → closed
                ↓                 ↓                ↓
             declined          failed          disconnected → re-query
```

Keep the native companion disabled until explicitly enabled. Protect any local Windows IPC endpoint with a per-user access policy. Validate lengths and identities on both sides. A compromised guest must not turn a game shortcut into an arbitrary Windows process launcher. [Microsoft pipe access controls](https://learn.microsoft.com/en-us/windows/win32/ipc/named-pipe-security-and-access-rights)

## A window can feel integrated without moving game pixels

For games, start with the actual Windows window in front of the VMWiz desktop. ShellWiz can maintain taskbar state while Windows owns focus, rendering, audio and input. This avoids copying every game frame into the guest and back out. It also exposes a genuine limitation. The game is a separate host window, so ShellWiz cannot clip, stack or resize it like a native guest surface without additional cooperation.

For productivity apps, evaluate independent surface presentation later. [WSLg](https://github.com/microsoft/wslg) integrates windows and uses shared memory for local remoting. [WinApps](https://github.com/winapps-org/winapps) illustrates a Linux launcher opening individual Windows application sessions. Their environment, licensing, direction and protocols differ from our proposal. A [Windows DWM thumbnail](https://learn.microsoft.com/en-us/windows/win32/dwm/thumbnail-ovw) is useful for visual previews where permitted. A preview is not a complete interactive application surface.

Do not force a graphics overlay into a game. Keep authentication, purchases, elevated prompts, protected media and protected applications in their native UI. If an app does not permit a preview, show its icon.

## Pointer and keyboard correctness

- **Desktop mode.** Convert client coordinates to physical image coordinates exactly once, accounting for scaling, per-monitor DPI and letterboxing. At 1:1, top-left must remain top-left. Never mirror an axis simply because one device reports relative movement.
- **Game mode.** When the native window owns focus, Windows sends its input directly. Stop guest forwarding before focus changes. Avoid sending the same click or controller event to two windows. [Windows raw input](https://learn.microsoft.com/en-us/windows/win32/inputdev/about-raw-input)
- **Transitions.** On focus loss clear the guest's pressed-state bookkeeping and release guest pointer capture. Test Alt-Tab with Shift, Ctrl, a mouse button or controller trigger held. Preserve ordinary OS escape routes.
- **Recovery.** On viewer disconnect, give physical input back to the host. A hung guest must never trap the user's controls.

### Acceptance cases

| Case | Observable pass condition |
|---|---|
| One launch, two rapid clicks | One app instance or the app's documented multi-instance behavior. No duplicate purchase or installer prompts. |
| User denies access or removes the app | Clear error and no host action. The stale entry can be removed. |
| Same app in two environments | Distinct identities and visible environment labels. The active task points to the correct one. |
| App restarts during an update | Task identity survives a new process or reports uncertainty. No automatic second launch. |
| Companion crashes during play | Windows app remains usable. ShellWiz reconciles on reconnect. |
| 100%, 125%, 150% and mixed monitor scaling | Corners, wheel, dragging, relative motion and rapid reversals behave correctly. |
| Close game, keep Steam resident | Game task disappears, Steam can stay open and the prior ShellWiz task can regain focus. |

[Next — hardware sharing](03-hardware-and-graphics.md)
