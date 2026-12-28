# Testing display and input changes

ShellWiz runs on X11 inside the Linux guest. The app panel and the Windows
and Mac viewers draw the [shared header](../setupwiz/README.md) inside
that session. The surrounding host QEMU window belongs to the host.

On a damage-capable guest the display link polls for pending input both
before event processing and after screen capture. Consecutive pointer
packets with identical coordinates can still contain button transitions.
The XTest path skips a redundant motion, sends the button edges and
invalidates the cached coordinates on a key event. An independent pointer
warp by another X11 client can still invalidate this assumption.

KernelWiz compares all 810 framebuffer pages. It copies changed pages to
the shadow buffer, coalesces adjacent dirty rows and presents each run.
It repaints the cursor if a changed run crosses the clipped cursor.
This reduces unnecessary output between distant updates. It still costs a
full capture and comparison per submitted frame.

## Offline checks

Run the Rust unit tests from the checkout root. The host test configuration
includes the dirty-row tests even though the bare-metal binary has no
standard test harness.

```sh
cargo test --locked --lib
cargo clippy --locked --lib --tests -- -D warnings
```

On Linux x86-64 use a C compiler and X11, XTest, Xfixes and Xdamage
development headers. This trace test supplies its own input stream and
XTest functions. The unused guest entry point is discarded. Never run
the actual guest link binary on the host.

```sh
(
  set -eu
  scratch=$(mktemp -d)
  trap 'rm -f -- "$scratch/link-input" && rmdir "$scratch"' EXIT
  cc -O2 -Wall -Wextra -Werror -ffunction-sections -Wl,--gc-sections \
    tests/link_input.c -o "$scratch/link-input"
  "$scratch/link-input"
)
```

## Desktop checks

1. Run the [diskless diagnostic](../windows/setup_diagnostic.md) with
   `--inside-oswiz --multi` and the pinned Swift fixture. Inspect both
   Windows PE editors, the changed text and the remaining editor after
   closing one. The fixture checks Mac viewer pixels only.
2. In an explicitly selected [offline preview](../VM-LIBRARY.md),
   queue Notepad, type disposable text, open FileWiz, switch back to
   Notepad, then type again. Test maximize, restore, close and shutdown.
   With matching WZL2 tools, wait for `KWL_SURFACE_RESIZED` after
   maximizing and restoring Notepad. Check that a click past the original
   right edge moves the caret. On classic Notepad with word wrap off,
   long lines extend outside the restored view. Maximize again to check
   the full text. While Windows redraws, the viewer clips the previous
   image at its original font size. Older tools and fixed-size controls
   continue to use scaled frames.
3. For an independent [Mac window session](../windows/mac_apps.md), check
   the guest log for `KWL_MAC_ONLY` with no `KWL_SETUP_LAUNCHED`.
   Use only synthetic frames when capturing test evidence.

A real Mac provider, the WHPX Windows guest and the emulated KernelWiz
desktop have different timing. Record the accelerator and workload for
each run before comparing results. Passing this trace does not establish
a latency improvement.
