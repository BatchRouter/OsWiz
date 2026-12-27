# OsWiz · A real ShellWiz desktop alongside Windows games

**Feasibility study, 27 December 2026** · [Measured results](06-experiment.md) · [Test source and reproduction](lab/README.md) · [Delivery plan](09-delivery-and-validation.md)

**Build the no-reboot experience first. Keep standalone KernelWiz as a separate engineering goal.** On this PC, let the installed Windows system run Windows Steam, its games and the GPU driver. Keep the real ShellWiz desktop running inside KernelWiz. A small Windows companion could open a native game window when the user chooses a title in ShellWiz. Only the launch request and task state need to cross the boundary. The game can keep its own display path.

The companion is a proposal. Today the system can run the ShellWiz session and separate native graphics work at the same time. It cannot yet launch or manage a Windows game from that session. There is no evidence that Windows itself, a full macOS installation or a protected multiplayer game runs under KernelWiz.

## Three questions, three answers

| Question | Verdict | What supports it |
|---|---|---|
| Can an independent Rust kernel run the actual Linux ShellWiz binary? | **Demonstrated in a VM, with limits.** | The tested package ran its taskbar and background under KernelWiz. Graphics were software-rendered with an external X server. The tested session had an empty app catalog. |
| Can Windows and Linux use accelerated graphics while the desktop accepts input? | **Demonstrated for a small workload, with an intermittent failure.** | 5 of 6 combined sessions completed two Start cycles. 5 of 6 also completed without the added GPU workloads. Both failures showed a closed desktop on the second open. |
| Can we install Windows games and guarantee anti-cheat compatibility? | **Unverified per title. Some routes are explicitly excluded.** | No games, logins or anti-cheat clients were tested. A publisher can reject a VM regardless of its speed. [Publisher evidence](05-games-and-anti-cheat.md) |

## Where each part would run

```text
One physical PC · one RTX 3080 · current test direction

Windows installation with its supported graphics driver
  ├─ Native Windows graphics probe                       measured
  ├─ WSL 2 Linux graphics probe using Mesa D3D12          measured
  ├─ WHPWiz → KernelWiz → real ShellWiz, CPU rendering   measured
  │                     ↕ X11 to a private WSL display  measured
  └─ Windows companion → Steam → native game window      proposed
              ↑ approved app ID from ShellWiz            proposed

Separate research direction
  Firmware → KernelWiz or small monitor → isolated OS guests
```

An independent kernel can be a guest today and grow into a hardware owner later. Letting the Windows game run on its existing host gives us a practical way to explore the desktop experience. It does not settle the longer-term boot architecture.

## Reading guide

| Chapter | Decision it helps make |
|---|---|
| [01 · Architecture](01-architecture.md) | Compare Windows-first, Linux-first, partitioning and KernelWiz-first designs. Consider a separate graphics service. |
| [02 · Desktop and launch](02-desktop-and-launch.md) | Define the real Wiz apps' roles, launch protocol, task identity, focus and failure recovery. |
| [03 · Hardware and graphics](03-hardware-and-graphics.md) | Decide what can change automatically, where a second GPU helps and why three busy systems cannot each get full performance. |
| [04 · Files and Steam](04-files-and-steam.md) | Map drives and Unix paths, set write ownership, and protect updates and saves. |
| [05 · Games and anti-cheat](05-games-and-anti-cheat.md) | Compare publisher requirements and legitimate fixes. Separate policy from local test status. |
| [06 · VM experiment](06-experiment.md) | Inspect all twelve trials, both setup failures, confidence limits, actual hardware and next diagnosis. |
| [07 · KernelWiz as host](07-kernelwiz-host.md) | Identify the kernel and monitor milestones before attempting an independent Windows guest. |
| [08 · Operating systems and licensing](08-platforms-and-licensing.md) | Evaluate Windows installation media, Linux applications, Proton and a Mac companion. |
| [09 · Delivery and validation](09-delivery-and-validation.md) | Turn the idea into an ordered series of tests with concrete acceptance criteria and failure rules. |
| [10 · Game record](10-title-record.md) | Capture build, mode, hardware, evidence and limitations for each title. |

## Read the evidence independently

The [sanitized trial ledger](evidence/trials.json) includes raw-frame hashes, test outcomes and graphics progress. From this directory run `python lab/analyze.py` on Windows or `python3 lab/analyze.py` on Linux. The [lab guide](lab/README.md) also explains how to rerun the workloads from a prepared OsWiz checkout. The measurements cover **800 successful D3D11 texture readbacks** across five complete combined runs. They establish progress, with no game frame-rate or latency result.

The study uses [OsWiz c946f2b](https://github.com/BatchRouter/OsWiz/tree/c946f2bbf982fdee751ce3476347f78ab387e04a) and a pinned [ShellWiz Linux candidate](https://github.com/BatchRouter/ShellWiz/pull/123). Source links to private repositories require access. Product, research and publisher sources are linked at the point of use. Recheck changing policies, source branches, packages and platform support before integrating them.

**Next decision** — isolate the lost menu transition, then open a single original Windows test window from ShellWiz. Require reliable round-trip focus, a saved document and measured frame pacing before moving to an ordinary offline game. Pursue publisher-supported routes for protected games. No anti-cheat bypass, VM concealment or security weakening is part of this design.
