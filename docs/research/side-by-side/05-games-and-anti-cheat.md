# 05 · Which games can we honestly support?

[Research index](README.md) · Publisher evidence checked 27 December 2026

**We have no verified protected multiplayer title in OsWiz.** We did not install a game, open Steam, sign into an account, connect to multiplayer or run an anti-cheat client. The documentation below sets expectations and defines a legitimate path to support. Policies can change independently of our code.

## The question that matters

Where does the protected game process execute? On this machine, Windows can own the game process while a different application runs in a KernelWiz VM. A game installed inside virtual Windows is a separate configuration. An app launched under a user-space compatibility layer is a third. The publisher may treat each differently.

Windows itself can use a hypervisor for virtualization-based security. The presence of a hypervisor flag alone does not identify which configuration a game uses or what a publisher will accept. A normal Windows installation with WHP or WSL enabled is still a configuration that requires title-specific review. [Microsoft VBS](https://learn.microsoft.com/en-us/windows/security/hardware-security/virtualization-based-security) · [Hyper-V partition roles](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/architecture)

## Decision matrix

| Product or route | First-party evidence | OsWiz decision |
|---|---|---|
| VALORANT in a VM | Riot describes this as disallowed. [VALORANT error guidance](https://support.riotgames.com/en-us/valorant/performance/error-codes-and-solutions-in-valorant) | Unsupported on the guest route. Do not attempt a live protected session. |
| Fortnite in virtual Windows | Epic excludes VMs and non-native local operating-system configurations in its PC guidance. [Epic support](https://www.epicgames.com/help/c-34254770/c-37371353/a25107496) | Unsupported on that route. No automatic fallback into it. |
| Either title on the installed Windows host, with KernelWiz beside it | The restrictions above concern the game's execution environment. Neither source certifies our complete proposed configuration. | Unknown. Verify current requirements and get an explicit determination if the combination is unclear. |
| Vanguard system prerequisites | Riot may require specific Windows platform security features depending on the machine. [Vanguard security requirements](https://support.riotgames.com/en-us/riot/performance/vanguard-security-requirements/) | Keep protections intact. Only report an observed requirement and link the official guidance. |
| Games using EA Javelin | EA requires Secure Boot for certain games. [EA support](https://help.ea.com/en/articles/technical-issues/secure-boot/) | Check each title and build. A prerequisite can be necessary without being sufficient for compatibility. |
| Easy Anti-Cheat or BattlEye through Proton | Valve documents support paths that require action by a game's developer or publisher. Kernel-space solutions are outside the documented Proton support path. [Steamworks Proton guidance](https://partner.steamgames.com/doc/steamhardware/proton) | Check the exact title on the exact Linux configuration. The middleware name alone is insufficient. |
| Steam Deck or Steam Machine rating | Valve reviews compatibility for specific platforms. [Valve review process](https://partner.steamgames.com/doc/steamhardware/compat) | Useful evidence for the reviewed platform. Do not copy its rating onto a KernelWiz configuration. |
| VAC-secured play | Valve describes enforcement and user responsibilities in its [VAC FAQ](https://help.steampowered.com/en/faqs/view/571A-97DA-70E9-FF74). | No protected-server testing as a way to discover support. No promise of account safety. |

A restriction for one title is not a universal technical restriction. Conversely, success in a title from the same publisher, an offline menu, a launch splash, or an earlier build cannot establish protected-play support.

## What OsWiz can fix

| Symptom | Legitimate action | Completion evidence |
|---|---|---|
| ShellWiz opens a duplicate game or loses the running task | Correct application identity, lifecycle and reconnect behavior in OsWiz. | Repeat with an original multi-window test app and the supported client. |
| Fullscreen focus or mouse capture breaks | Keep the native game window in charge of input. Correct focus restoration in the viewer. | Repeat switching, DPI changes, dragging and controller handoff. No input reaches a background guest. |
| Update or save fails | Use the store's native verification and repair flow. Resolve file grants, ownership or disk capacity. | New version launches and a known save reopens from the expected owner. |
| A published platform requirement is missing | Show the precise requirement with the publisher's link. Let the user follow supported vendor instructions. | Confirm through the publisher's own approved checks. A successful prerequisite check does not confer broader support. |
| Publisher rejects the environment | Mark that route unsupported. Seek a publisher-supported integration or an officially offered alternative. | New written guidance or vendor-approved validation for that exact context. |

OsWiz should never change platform identity, interfere with game integrity mechanisms, weaken system protections, or silently retry through a disallowed environment. The companion should have no game-process access requirement. Keep baseline measurements on original synthetic applications. Any protected title measurements must follow the publisher's testing rules.

## Product behavior when someone double-clicks

Keep **publisher status** separate from **test status**. This prevents a local smoke test from overriding a rule.

| Publisher status | Local evidence | Result shown in ShellWiz |
|---|---|---|
| Explicitly excluded | Any | Unsupported in this environment. Explain and show the source. |
| Unknown or inconsistent | Any | Unverified. No automatic protected-play test or fallback. |
| Permitted for the exact route | No test | Eligible for approved testing. No compatibility badge. |
| Permitted | Offline functions passed | Offline functions tested. Online status remains unverified. |
| Permitted | Approved end-to-end testing passed | Tested for the stated build, mode, hardware and date. |
| Previously permitted | Game, policy, OS, driver or route changed | Recheck required. Retain the old record as historical evidence. |

If Windows is selected, tell the user that it will open on the local Windows desktop. If the route is unavailable, stop there. Never choose a different execution mode on their behalf after a refusal.

## How to get a real answer from a publisher

Prepare a request for the developer relations or compatibility team. No contact was made during this study.

> We are evaluating a desktop shell running inside a separate WHP guest. The game and its store client would run on the user's existing Windows installation with ordinary Windows graphics, input, and platform security. The proposed companion would request normal launches and report task state. It would not modify the game. Is this configuration supported for the named title and mode? Are there restrictions on concurrent virtualization, window previews, metrics or controller handoff? Is there an approved offline build or test environment we can use for validation?

Attach a minimal diagram, OS version, relevant driver versions, launch sequence and the exact behavior in question. Exclude credentials, device IDs, personal paths and raw account logs. If a VM-based route is proposed later, submit it separately. The response for a native Windows host cannot be reused for a guest.

[Blank per-title record](10-title-record.md) · [Next — measured experiment](06-experiment.md)
