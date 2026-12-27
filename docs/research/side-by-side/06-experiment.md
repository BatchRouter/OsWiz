# 06 · What ran together on the actual PC?

[Research index](README.md) · 27 December 2026 · [Reproduction guide](lab/README.md) · [Trial records](evidence/trials.json)

**The three workloads made progress during the same test. The desktop missed an expected menu transition in both test groups.** Five combined runs and five reference runs completed both Start cycles. This is enough to justify investigating native Windows integration, with a specific input bug to isolate first.

## Machines inside the machine

| Layer | Configuration used | What it did |
|---|---|---|
| Physical PC | AMD Ryzen 5 3600, six cores, twelve logical processors, about 31.9 GiB usable RAM, one reported GeForce RTX 3080 with 10,240 MiB VRAM | Supplied CPU, memory, GPU and display services to the host. Hypervisor already active. |
| Windows 11 Pro | Build 26200, NVIDIA WDDM driver 621.47 | Ran the native D3D11 control and WHPWiz. The control reported feature level `0xb000`. |
| WSL 2 | Ubuntu 24.04.5, kernel 6.18.58.1 | Hosted private display infrastructure. In combined trials a separate isolated Linux process continuously rendered through OpenGL on Mesa D3D12. |
| KernelWiz | Diskless x86-64 WHP guest, one virtual CPU, 1,760 MiB guest memory, `session-lab` | Ran the real Linux ShellWiz session under KernelWiz, including taskbar and wallpaper. No Windows guest, no game and no app catalog in this image. |
| Guest display | Softpipe inside the guest, external X11 server, 1440 × 900 virtual desktop | CPU rasterization, X11 transport and remote framebuffer (RFB) observations. No guest GPU device. |

The already-open interactive VM was left alone. Every measured trial created a separate disposable session. “Reference” removes the two added GPU workloads. It still includes the Windows host, WSL display, other background activity and an existing interactive session.

The current VM direction is **Windows hosting KernelWiz**. Reversing the arrow would require the [separate hosting program](07-kernelwiz-host.md). The WHP guest is hardware virtualized. A `tcg` setting used to configure an auxiliary display script does not select the CPU backend for `whpwiz.exe`. [WHP interface](https://learn.microsoft.com/en-us/virtualization/api/hypervisor-platform/hypervisor-platform) · [OsWiz guest display](https://github.com/BatchRouter/OsWiz/blob/c946f2bbf982fdee751ce3476347f78ab387e04a/docs/guest-display.md)

## What counted as a pass

1. **Boot and identify.** Use the checked stage and session archive. Wait for the mapped taskbar and desktop, then check four desktop color samples. Record a raw 1440 × 900 BGRA frame. The ShellWiz file in the measured image matched the staged executable.
2. **Settle.** In the reference arm allow two seconds. In the combined arm start a second private display and wait for an accelerated `glxinfo` and `glxgears` renderer match. Start the Windows hardware control. Reject a mismatch between the adapter names. Name agreement is weaker than a common hardware identifier.
3. **Run two cycles.** Before each action wait 0.8 seconds and click (640, 875) over the private RFB channel. Check for the menu, desktop, menu, desktop in order. Each check allows up to 24 snapshots. It uses three fixed menu color samples or four desktop thresholds. No automatic reclick. Coordinates and colors apply only to this layout.
4. **Verify graphics work.** In combined runs request a batch from Windows before input and after each transition. Each batch clears a 64 × 64 RGBA8 texture 32 times, copies each result to a staging texture, maps it and compares every channel of every pixel, respecting row pitch. Request a hardware device only. [D3D11CreateDevice](https://learn.microsoft.com/en-us/windows/win32/api/d3d11/nf-d3d11-d3d11createdevice) · [D3D11 Map](https://learn.microsoft.com/en-us/windows/win32/api/d3d11/nf-d3d11-id3d11devicecontext-map)
5. **Confirm overlap.** Require the VM and Linux control to stay alive, both guest X11 byte counters to increase across the run, at least two additional positive GLX progress reports and clean exit of the Windows control. Extra pulses are possible while waiting for Linux progress. Reference runs require live guest and bidirectional X11 traffic at each transition.
6. **Discard.** Exit the preview context. The VM is disposable. This procedure does not test clean operating-system shutdown or durable storage.

This checks useful independent progress within an interval. D3D11 work arrives in bursts. The driver may serialize work, and the Linux and Windows reports use different interfaces. There is no capture of physical GPU execution timing. In particular, adding the Linux control does not give KernelWiz a GPU.

## Run ledger

Recorded in execution order. Seconds measure the scripted sequence after readiness, including fixed waits, snapshot acquisition, pixel checks and auxiliary probes. Boot time is excluded. Failing attempts have no completed duration.

| Trial | Controls | Result | Seconds | Last observation |
|---|---|---|---:|---|
| C1 | Windows + Linux | Pass | 15.544 | Desktop restored |
| C2 | Windows + Linux | Pass | 17.698 | Desktop restored |
| C3 | Windows + Linux | Fail | — | Desktop remained visible at second open |
| D1 | Reference | Pass | 12.570 | Desktop restored |
| D2 | Reference | Pass | 13.488 | Desktop restored |
| D3 | Reference | Pass | 17.062 | Desktop restored |
| E1 | Windows + Linux | Pass | 16.866 | Desktop restored |
| F1 | Reference | Fail | — | Desktop remained visible at second open |
| F2 | Reference | Pass | 18.445 | Desktop restored |
| E2 | Windows + Linux | Pass | 15.298 | Desktop restored |
| E3 | Windows + Linux | Pass | 16.019 | Desktop restored |
| F3 | Reference | Pass | 16.484 | Desktop restored |

- **Combined** — 5 of 6 completed. Median of successful sequences 16.019 s, range 15.298–17.698 s. Each completed run produced 160 verified Windows texture readbacks and three GLX progress reports, for totals of **800 and 15**. Excludes partial runs and the separate graphics smoke check.
- **Reference** — 5 of 6 completed. Median of successful sequences 16.484 s, range 12.570–18.445 s.
- **Both arms** — 12 of 12 reached the first return to desktop. Ten completed the second cycle. C3 and F1 both exhausted the frame allowance at `open-1`. Visual checks of the retained final images agree with the classifier. They cannot exclude a transient menu between samples.

Two preliminary attempts preceded the fixed protocol. A timed out waiting for mapped windows for an undetermined reason. B reached the desktop but the Linux control exited with code 125 because the isolated environment lacked the `stdbuf` preload library. The revised control uses `script` to provide a terminal and was independently checked. These are setup failures, recorded separately from C1–F3. The 12 trials were sequential and unevenly interleaved, with small samples, different settling and no load normalization. The medians exclude failures. **Do not infer a speedup, equal reliability, game FPS, input latency or absence of contention.**

## Reproducibility and confidence

The source reference is [OsWiz c946f2b](https://github.com/BatchRouter/OsWiz/tree/c946f2bbf982fdee751ce3476347f78ab387e04a). A separate clean archive reproduced the tested kernel hash. Rust formatting, 12 Rust unit tests, 12 Python unit tests and release bare-metal Clippy with warnings denied passed for that source. This does not certify unrelated edits in the shared working directory. The Linux ShellWiz candidate comes from [PR 123](https://github.com/BatchRouter/ShellWiz/pull/123), revision `7890358929c9877767e15000daefdc8ab362a258`. New development did not silently replace the tested artifact.

The [evidence file](evidence/trials.json) contains per-phase counts, elapsed times, input digests from successful combined runs, frame digests, classifier flags and the retained errors. Hashes refer to the uncompressed original byte streams. PNG conversion changes the digest. The lab records successful samples on completion, so partial GPU counts cannot be reconstructed from failed runs. No profiles, personal paths or raw desktops belong in the repository.

## Most useful next experiment

Instrument the real shell and viewer in an isolated build with monotonic timestamps and event sequence numbers. Record send, receive, target window and focus, button press and release, menu-state change, paint and first observed frame. Use a round-trip calibration to bound uncertainty between clocks. Keep timing traces free of typed text. Run an unchanged control, then independently vary settling time, input source and rendering load. Record all launches including timeouts. Avoid adding retries until the failed stage is identifiable. See the [acceptance plan](09-delivery-and-validation.md).

[Next — standalone KernelWiz](07-kernelwiz-host.md)
