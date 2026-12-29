# Where does Sierra stop during a paired boot?

On a boot DVD with the updated [GuestWiz](../../media/guestwiz/README.md), open
**Setup log**. Read the recovery steps independently of the connection bar.
Video can connect in firmware before Darwin starts. A first occurrence in
the serial log means the guest printed the message. It does not certify the
current state of a process or prove a graphical desktop.

## Interpreting the new observations

| Observed label | Evidence | What remains to check |
| --- | --- | --- |
| `vm_pages` | [XNU printed both page counts](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/osfmk/vm/vm_resident.c#L824-L835). The page hash warning is excluded. | Did XNU find a root disk? |
| `root_wait` | [IOKit printed a root wait](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/iokit/bsddev/IOKitBSDInit.cpp#L508-L530). A retry can also print this. | Look for a later disk choice and mount. |
| `disk_selected` | [The BSD root record](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/iokit/bsddev/IOKitBSDInit.cpp#L550-L580) identified a disk with both device numbers. | The filesystem may still fail to mount. |
| `root_device_error` or `root_mount_error` | [Block-device setup](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/bsd/vfs/vfs_subr.c#L1034-L1037) or [a mount attempt](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/bsd/kern/bsd_init.c#L861-L889) failed. | Check for a successful retry. |
| `base_system_mount`, then `launchd` | The recovery filesystem reported a mount and launchd emitted a message. | A usable Recovery window needs visible controls and an input response. |
| `busy_first`, `busy_extended_ok`, `busy_second` | [IOService waitQuiet](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/iokit/Kernel/IOService.cpp#L3537-L3622) reported a first timeout, extended success or second timeout for a 240-second request. | These labels are first sightings only. They cannot identify a caller or pair concurrent waits. |

## After launchd

The `display_client` label records an attachment attempt. The
[server sets its connection during start](https://github.com/apple-oss-distributions/IOGraphics/blob/IOGraphics-515.3/IOGraphicsFamily/IOFramebufferUserClient.cpp#L57-L65).
In this [IOGraphics implementation](https://github.com/apple-oss-distributions/IOGraphics/blob/IOGraphics-515.3/IOGraphicsFamily/IOFramebuffer.cpp#L2162-L2206)
a new shared client needs a server connection. A later `display_shared`
therefore provides stronger evidence of progress. Neither observation
certifies that a frame was drawn. Attachment tracing can be absent.

The [console update path](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/iokit/Kernel/IOService.cpp#L4699-L4723)
can print a specific line when passed an array of sessions. Only the
`console_update` event is reported. The general screen-lock log is ignored.
Neither indicates that someone signed in. The independent `init_exit`
event indicates [XNU reported PID 1 exiting](https://github.com/apple-oss-distributions/xnu/blob/xnu-3789.70.16/bsd/kern/kern_exit.c#L465-L472).
Always check the actual screen for recognizable controls. The diskless
Intel preview is view-only, so a response to input requires a separate test.

## Comparing two runs

- Keep the installer payloads, loader, guest devices, Windows activity,
  acceleration and display cadence fixed. Start time is local to the
  Sierra process launch. Exclude host checks and Linux DVD verification.
- Compare the first disk selection, mount and launchd observations. Treat
  missing labels as unknown. The observer polls in batches and
  [QEMU's ring can overwrite unread bytes](https://github.com/qemu/qemu/blob/v8.2.2/chardev/char-ringbuf.c#L61-L66).
  A few milliseconds between observations in the same poll has no timing significance.
- Compare changes in [block counters](https://github.com/qemu/qemu/blob/v8.2.2/qapi/block-core.json#L903-L930)
  with the [outer Linux drive](https://docs.kernel.org/block/stat.html).
  Cache hits can make guest reads advance without new physical reads.
  File refaults are system-wide and cannot identify the installer being read.
- Check [memory stall time](https://docs.kernel.org/accounting/psi.html)
  separately from [runnable CPU wait](https://docs.kernel.org/scheduler/sched-stats.html).
  [QMP vCPU records](https://github.com/qemu/qemu/blob/v8.2.2/qapi/machine.json#L70-L110)
  can share an execution thread. Count its scheduling time once.
- No raw serial text or filenames are required for these comparisons.
  Keep all local logs, per-machine observations, images and screenshots private.
