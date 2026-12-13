# Non-intrusive desktop and browser operation

This is the default operating contract for agents, operator scripts, local tools, and remote access working on the owner's Windows computer. It applies to **all project_keys**, including Milovi Cake and Legendary Poet. It does not grant provider-write authority.

## Default: the owner's desktop is hands-off

- The owner is actively using the machine. Treat the visible desktop, mouse, keyboard, clipboard, active window, browser tabs, logged-in profiles, notifications, and session state as **owner-owned, not automation infrastructure**.
- Do **not** open Chrome/Edge/Firefox windows or tabs, switch or focus windows, click/scroll/type in visible applications, move the pointer, inject keystrokes, attach DevTools/CDP to the owner's interactive browser, open a browser with `Start-Process`, or dismiss dialogs as a side effect of investigation.
- Do **not** use screenshots, global shortcuts, cookie/profile extraction, or foreground UI automation on the owner's interactive desktop to work around missing API authorization. These restrictions protect the owner's desktop; they do not prohibit DOM-driven automation in the isolated headless provider workflow below. Existing `focus_*`, `click_*`, browser-probe and other ad-hoc scripts are **not** standing permission to run them.
- Do not automatically open File Explorer or another visible application as an output handoff convenience. Printing the verified exact file path is sufficient; the owner decides when to open it.
- Do not close, restart, kill, or reconfigure any owner browser or browser profile to finish an agent task. Do not create proliferating profiles, browser installations, logins, or account sessions. One dedicated provider-automation profile may be used when the owner authorizes its login; never clone or extract the owner's existing browser profile.
- A tool being capable of acting on the desktop, an old successful browser session, or an earlier login instruction does not supersede this rule.

## Preferred transport, in order

1. **Official provider API / repository-owned CLI**, with exact target identity, least privilege, durable no-replay semantics and provider postflight.
2. Read-only HTTP/source inspection; GitHub/remote shell operations with bounded scope. Never consume another agent's mutable session or change the user's active workspace.
3. **Isolated headless browser tests and provider UI automation** only in a genuinely separate CI runner, container, or dedicated noninteractive desktop/session with no owner cookies, no foreground window, no focus changes, and bounded CPU/memory. An invisible/headless flag on the owner's interactive session is **not by itself** proof of isolation. Provider UI writes require the owner's exact task-specific authorization, the existing provider-write/rights gates, a reviewed repository-owned executor, one writer, durable intent, and provider-visible postflight. Any stricter project-specific or API-only owner instruction still takes precedence. Use a dedicated automation profile, never the owner's browser profile. Do not bypass CAPTCHA, 2FA, security challenges, rate limits, access controls, or provider terms.
4. **No safe API is not, by itself, a blocker.** If the provider's authorized UI supports the requested operation and permits automation, use the isolated headless path above. Classify as **blocked / owner-interaction-required** only when neither an authorized API nor an allowed isolated UI path exists, or when authentication, permission, or a provider challenge genuinely requires owner action. Never silently downgrade to the owner's visible browser.

### Windows reproducible isolation

For justified local Windows browser work, including authorized provider UI reads/writes, follow the [Windows isolated Chromium runbook](windows-isolated-headless-browser.md). Require a native CreateProcessW desktop assignment, independent actual/input desktop proof before launch, bundled Chromium headless, a dedicated profile, bounded cleanup and fail-closed behavior. A successful local smoke grants neither authenticated access nor publication authority. Never switch to the owner's visible browser on failure.

## Shared workstation and Remote Commander resource policy

Follow the shared [local execution resource protocol](https://github.com/FedorMilovanov/AuditRepo/blob/main/LOCAL_EXECUTION_RESOURCE_PROTOCOL.md) (canonical path in AuditRepo; use integrated current authority when available). These minimum rules are mandatory independently of link availability:

- QUALITY FIRST, RESOURCE SMART: choose the fastest reliable authorized execution surface by total cost (time, tokens, RDC credits, CI queue, local load, evidence fidelity). GitHub/API normally suits simple repository reads/status; hosted CI normally suits full matrices. RDC is welcome when local batches, worktree edits or short verification materially improve speed, quality or cost. LIGHT (short reads/commands/edits) and genuinely bounded MEDIUM (incremental build/file transform/isolated short probe) may proceed autonomously, with proportionate resource checks and owned cleanup for MEDIUM; no per-call approval, proof of failed alternatives, hard call cap or heavy slot for these. Sustained/uncertain pressure, full builds, persistent browsers/servers and bulk media are HEAVY; never relabel to bypass admission.
- Batch related local commands, compact outputs and retain one process/call ID. Reconcile timeout/unknown effects before replay; no rapid polling, redundant clones/builds, account switching to evade service limits; read-only discovery of available authorized connections follows the shared protocol. Use one reachable authorized device for the task; no fixed account name or remembered device ID is mandatory.
- Before resource-heavy work on the owner's Windows machine, verify fresh system Commit, free RAM, disk and shared admission. Warn at 75% Commit, deny new heavy jobs at 80%, diagnose at 90%; deny if free RAM < 6 GiB, target disk free < 15 GiB or admission/counters unknown. Until a verified common controller exists, maximum one heavy job machine-wide with positive coordination; otherwise hosted CI or HOLD. After verified rollout, use its actual enforced slot count (initially one; maximum two only after measured acceptance). Never run parallel browser engines within a slot.
- No local Windows WebKit or CUDA by default; exceptions need explicit owner approval and bounded isolated execution. Browser probe 10 min, heavy build/QA 20 min by default; approved long media jobs require an explicit deadline. Close contexts/browsers/servers in finally and use an external watchdog for hangs; clean only the identified owned process tree, never owner tabs, other agents or dirty worktrees.
- Report substantive phase outcomes and actual RDC calls where meaningful, exact evidence, completion/cleanup and HOLD; no per-call reporting ritual. Additional useful calls are encouraged when they improve evidence. Do not bypass existing evidence, rights, publication, security, visual acceptance or required exact-head checks to save resources. A written policy alone is not proof of a deployed controller.

This extends, never relaxes, the nonintrusive-desktop contract. Use official provider API/connector and exact-ID verification under existing write/quota gates; RDC is encouraged for efficient local media/file batches and existing worktree loops when faster or more reliable; prefer official API for provider readback and preserve provider-write authority. Simple status/drafting normally needs no RDC. Long FFmpeg/ASR jobs require a separately justified deadline and disk reserve.

## Rare, explicit UI exception

Only a **fresh, explicit, task-specific request from the owner** to operate a particular GUI can permit visible browser automation. Before it starts, explain the exact account, page, intended actions, expected effect on the user's foreground desktop, and a bounded window. Obtain acceptance specifically for interruption; general instructions to "continue", "finish to zero" or old approvals do not qualify. Stop immediately if the owner resumes working or the page/target is uncertain. Keep interaction to one existing approved profile and one window; no credential capture or hidden CDP attachment. Verify the target and result; close only windows the agent itself created with consent, never the owner's windows.

This visible-UI exception applies only to foreground interaction. It does not bar isolated headless provider UI work under the preferred-transport rules above; such work still requires exact task-specific owner authorization and the separate provider-write/rights gates.

If login, challenge, 2FA, or a new OAuth grant is required, offer **one** official URL or precise manual step, explain why, and then wait for the owner to complete it. Do not open it remotely or poll the visible browser. Never ask for passwords, session cookies, or verification codes.

## YouTube OAuth working-directory trap

When a program defaults to relative `./data`, **each current directory has its own token store**. OAuth can have write permission in one shell while a second shell sees only an older read-only token. The canonical signal is the **resolved token directory printed by `video-manager youtube accounts`**, the granted scope and exact channel ID, not the account alias or a remembered success message. For provider writes, set `VCM_DATA_DIR` to one verified **absolute path** (and `VCM_YOUTUBE_CLIENT_SECRET_FILE` to a verified absolute file if needed); do not copy, export, move or print credential files. Do not retroactively rewrite the user's credential stores or alter the project checkout to reconcile this without an explicit reviewed migration plan. No agent-opened OAuth/browser windows.

## Required preflight and reporting

- Record the transport as `official_api_read`, `official_api_write`, `local_only`, `internal_web_read`, `isolated_headless_test`, `isolated_headless_provider_read`, `isolated_headless_provider_write`, or `explicit_visible_ui`; prove whether it touches the interactive desktop.
- Before remote command execution, verify the selected device and avoid commands that start visible apps or manipulate focus. Keep agent work in an isolated worktree; never reset/clean the owner's dirty checkout.
- In an operational handoff, report separately: work completed without desktop interaction, actions needing explicit owner interaction, and any provider permissions still missing. A policy-imposed stop is not "zero", but it is preferable to hijacking the owner's workstation.
- Browser automation launched by a CI test is not permission to control the user's Windows desktop. Isolated headless provider UI automation is a separate noninteractive transport, not foreground desktop control; provider mutation still requires the repository's separate exact-operation write and rights gates.

## Regression policy

When changing agent guidance or operator entrypoints, keep this rule linked from root `AGENTS.md` and `.github/copilot-instructions.md`. Test that both point to the same canonical contract. Do not copy stale screenshots, ephemeral account names, login links, or browser script filenames into the durable instructions.
