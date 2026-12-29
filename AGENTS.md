# Repository agent operating contract
## ENGINEERING FIRST — общий принцип работы (25.11.2026)
**Меньше координационной суеты — больше реальной инженерной работы за одну волну.** Общий регламент всех проектов: [AuditRepo Operating Model — ENGINEERING FIRST](https://github.com/FedorMilovanov/AuditRepo/blob/main/AUDITREPO_OPERATING_MODEL.md) ([policy PR #590](https://github.com/FedorMilovanov/AuditRepo/pull/590)). Прямая директива владельца действует немедленно.
По умолчанию агент самостоятельно закрывает порученный scope от диагностики до проверенного результата, включая связанные мелочи; «Продолжай» — следующий полезный блок в текущем сеансе. MAX — только явно назначенная или уже действующая роль в конкретном направлении, не обязательный режим: наличие runbook не активирует его и не расширяет полномочия. При действующем MAX он сам закрывает доступные исправления и интеграцию, делегирует только целостные пакеты, когда полезны параллельность, специализация или независимая приёмка. Один содержательный handoff по готовому пакету либо немедленная эскалация реального блокера. Без микропоручений, повторных неизменных статусов, искусственных квот и новых уровней управления. При HOLD — независимая разрешённая работа. Сохранять единственного writer, обязательные проверки, независимую приёмку, безопасность, права, ресурсные и релизные ограничения.

This file contains **durable rules**, not a history of old waves or commit SHAs. Historical audits remain evidence; they do not control new work.

## SHORTOREZ / Manrope 01 / local media intake
For SHORTOREZ/Q&A Russian vertical Shorts **when the operator selected Manrope 01**, read [docs/operations/shorts-manrope01-largev3-cpu-review.md](docs/operations/shorts-manrope01-largev3-cpu-review.md) before producing, reviewing or delivering media. Other projects retain their independently approved styles. This operator-selected style requires **Manrope 800, yellow per-word highlighting, source-aware opening, Large-v3 CPU INT8** on the affected Windows machine, and independent ASS/FFprobe/listening gates. Existing 16:9 long-form masters do **not** receive burned subtitles in this workflow. No silent Small/CUDA fallback; TECH_QA never implies editorial, rights or provider write approval.

## Read order
Before changing provider-facing, workflow, state, release, or artifact code, read only the sources relevant to the task, in this order:

1. `docs/operations/current-state.md` — current operational interpretation and provider boundaries.
2. `docs/operations/project-identity-registry.md` — canonical project/provider identities.
3. The exact owning issue for the requested scope.
4. The relevant runbook/contract, especially (for personal Telegram Stories research, documentary photos, design, caption or manual handoff, first read [docs/operations/telegram-premium-stories.md](docs/operations/telegram-premium-stories.md); local-only, not an @lordchrist target or publication authority):
   - `docs/operations/operational-artifact-standard.md`
   - `docs/operations/operational-package-acceptance.md`
   - `docs/operations/retirement-registry-v1.json`
   - `docs/operations/operator-output-handoff-rule.md`
   - `docs/operations/resi-dash-local-handoff.md` and `docs/operations/resi-grace-russian-live.md` for Resi live/capture work.
5. Historical audits only when provenance or a past defect must be understood.
6. `.github/copilot-instructions.md` for Windows/operator handoff details.

### SHORTOREZ — direct chat cutting of already-voiced videos

When the owner says `SHORTOREZ`, provides a video URL for finished-language editorial cutting, or asks to repeat the MacArthur «Божья воля» cutting workflow, **first read [docs/operations/shortorez-chat-workflow.md](docs/operations/shortorez-chat-workflow.md)**. This is a **direct chat-agent workflow through the authorized computer**, NOT the Telegram `/mode` `SHORTS FACTORY MAX`, a new translation job, or automatic platform publication. Reuse existing source-bound renderers, keep the selected source's audible language, and cover all worthwhile semantic units without a fixed five-Short limit. The separate [SHORTOREZ platform routing](docs/operations/shortorez-publication-routing.md) is a provider-inert follow-on, not the media editor.

### Telegram Premium / Custom Emoji routing

For cross-project Telegram editorial work involving Premium/Custom Emoji, first consult [the shared editorial rules](docs/operations/telegram-custom-emoji-editorial.md) and [the owner collection registry](docs/operations/telegram-custom-emoji-registry.json). Use is optional and project-specific contracts take precedence. Keep the shared owner collection separate from the Svodka-specific 67-ID verified catalog. Never infer sender eligibility or live rendering from registry membership; follow the documented capability gates and do not send a test post without explicit authorization.

### @lordchrist content routing

For any task that researches, drafts, edits, formats, or hands off Telegram content for `@lordchrist` / «Господь Бог — Сила Моя», read `content/telegram/lordchrist/AGENTS.md` before using any old draft or example. That local contract routes to the current rich-editorial, quotation, and Android copy/paste standards and defines their precedence. Research drafts are evidence inputs, not presentation authority.

### @legendary-poet YouTube metadata routing
For any request to prepare, correct, audit or hand off **YouTube titles, descriptions, Shorts text, pinned comments or tags** for `@TheLegendaryPoet`, first read [`docs/youtube-metadata-package-master-v3.1.md`](docs/youtube-metadata-package-master-v3.1.md). This owner's **five-block manual package** has a different title style and front-loaded playlist/social links from older legacy descriptions. Do not apply older examples to a new package; do not invent playlist IDs or facts. Exact project identities and playlist links continue to come from canonical registries. Drafting copy never authorizes a provider write. For poetry-quote Shorts and full-poem comment repairs, follow §5a, including its exact-plan validator; API readback is not audio, rendering or pin verification. For viewer replies, also read [`docs/operations/legendary-poet-youtube-viewer-replies.md`](docs/operations/legendary-poet-youtube-viewer-replies.md) and [`docs/operations/youtube-comment-publishing-runbook.md`](docs/operations/youtube-comment-publishing-runbook.md) for natural tone/humor, careful Gospel connections, the distinction between artistic talent and Christian faith, repentance addressed to the living, and guarded execution; this routing does not itself authorize provider writes. For the current channel language policy see docs/operations/youtube-api-quota-and-viewer-language-2026-11-13.md. Owner override 2026-12-10: **RUSSIAN MASTER / NO ENGLISH METADATA / MULTILINGUAL CAPTIONS.** All existing and future The Legendary Poet videos and Shorts: preserve the Russian master and do not create, correct, restore or synchronize any English title/description localization (en, en-US, en-GB, all en-* and case variants). All prior mandatory-English instructions and #903 English metadata plans are retired; historical receipts are read-only and never replay authority. French metadata is an allowed experiment, including future releases; preserve all other existing non-English locales. English and other foreign captions are allowed and encouraged. Keep source title/description, tags, audio and language annotation, status and other metadata unchanged; hold if protected fields drift. Before any metadata write, read the complete actual owner map and enforce the writer's English-key denial. English removal uses scripts/tlp_remove_english_metadata.py, canonical data-dir, exact owner inventory, channel lock, reviewed quota, immutable intent, one localization-only PUT and independent GET verification. Never restore English keys from stale plans. YouTube automatic translation and ranking remain outside our control. Other projects are unaffected.


### Lord God YouTube description source-preservation routing

For any lord-god-strength YouTube Short, longform, title, comment, link, pin, or provider-side copy edit, first read [docs/operations/lord-god-youtube-agent-decision-contract.md](docs/operations/lord-god-youtube-agent-decision-contract.md): two clean first raw lines, verified full-Russian Short URL first among links, native punctuation, longform exceptions, locale/tag preservation; **do not use The Legendary Poet v3.1 playlist-first layout**. For source-preserving descriptions, also read
[docs/operations/lord-god-youtube-description-wave.md](docs/operations/lord-god-youtube-description-wave.md).
In addition to signed copy-plan and project presentation validation, its non-deletion guard preserves original chapters, translation/source credits, primary links and relevant playlist IDs. A passing format check is not permission to discard source evidence or retry an uncertain provider write.
**Panorama Bible Russian-first (owner direction 25 Nov 2026, Issue #795):** for the exact 68-member series of `lord-god-strength`, Russian is the sole public title/description language, including the series playlist; foreign subtitles are preserved and encouraged, not foreign metadata. Do not add or restore foreign title/description localizations. Existing foreign metadata is removed only through separately reviewed exact full-map reduction with archived before-state, unchanged Russian text and captions, one authorized write and immediate/delayed verification; use `plan_panorama_russian_metadata` in the existing Lord God presentation module for offline candidate preparation. Missing map is unknown, not proof of removal. This scoped exception supersedes ordinary locale preservation only for the approved operation; no change to other projects or authority to publish. For new or changed Lord God YouTube chapters, the same runbook's **Chapter publication** section controls semantic boundaries, evidence-backed editorial review, retired-effect rejection and execution confirmation. Fixed-minute grids and self-digests are not editorial approval. Use the existing repository planner and guarded CLI, not an ad-hoc provider script; an API-only owner instruction prohibits Studio/third-party fallback.

Current durable/provider state overrides old chats, screenshots, remembered counts, filenames, stale issue text, and historical packages. Never infer a current authorization from historical success.

## Adaptive reasoning contract
Before implementation or provider-capable handoff, establish:

- requested outcome independent of the old mechanism;
- exact `project_key`, provider surface, target/object type, and existing owning issue when relevant (no new issue for an ordinary owner-requested edit);
- one transport per phase: `local_only`, `official_api_read`, `official_api_write`, `internal_web_read`, `browser_ui_read`, `browser_ui_write`, `isolated_headless_provider_read`, or `isolated_headless_provider_write`;
- allowed and forbidden side effects;
- current phase and provider-effect state: `impossible`, `not_dispatched`, `confirmed_absent`, `may_exist`, or `verified`;
- exact completion postcondition;
- one falsifiable hypothesis, one smallest bounded probe, and one stop condition when diagnosing uncertainty.

Preserve partial success. Resume from the first unverified child operation instead of replaying successful parents. Do not add ceremony that cannot change a decision, block a defect class, or prove a postcondition.

## Identity and provenance
Identity must be stable under irrelevant changes.

- Provider/project identity is selected by canonical project + exact target IDs, never by credential name alone.
- Durable same-object keys must not include timestamps, display copy, generated filenames, or other attempt metadata.
- Operational enable/disable flags must not be part of immutable object identity.
- Attempt identity and durable object identity are separate when retries/re-plans are possible.
- Exact accepted bytes are authoritative: bind SHA-256, exact path/ID, and required probe/metadata evidence.
- A final artifact must consume the exact accepted upstream artifacts it claims. If the provenance policy changes, an older final MP4/ZIP/result is historical evidence until regenerated and re-verified under the new policy.
- Content presented as a quotation must map to a contiguous source passage; synthesis/paraphrase must not be formatted as a quote.
- Never select an artifact by newest file, broad wildcard, title-only match, or remembered path when exact identity is available.

### YouTube OAuth credential-store identity

The default `VCM_DATA_DIR=./data` is **relative to the process working directory**. A manual `youtube login` launched from the user's home and an agent's `youtube scan` in a repository checkout can silently read **different valid token files under the same alias**, with different scopes. For any YouTube provider write, use the **same verified absolute `VCM_DATA_DIR`** as the owner's successfully authorized session and confirm the `video-manager youtube accounts` storage path, actual granted scopes and exact owner channel ID independently. Set an absolute `VCM_YOUTUBE_CLIENT_SECRET_FILE` where needed. Never copy tokens between directories, silently switch to an older read-only token, print secrets, or infer permissions from an alias alone. Command output and audit records must identify the resolved storage directory (no token bytes).

Before YouTube API work, read [docs/operations/youtube-shared-project-quota.md](docs/operations/youtube-shared-project-quota.md): use the canonical official client, verified Cloud-project identity and shared quota stop record, exact-ID bounded reads, and mandatory verification reserve. Never switch accounts/projects to circumvent quota or confuse Remote credits with provider quota.

## Provider mutation boundary
Release/content approval and provider execution authority are separate gates. For YouTube release status and failure diagnosis, see [the release status runbook](docs/operations/routine-release-and-failure-ownership.md).

**Bounded owner instruction = operational scope.** A clear owner request authorizes its exact business operations and necessary child steps; draft-only requests do not authorize publication. Routine YouTube titles, descriptions, tags, playlist metadata, verified subtitles and requested author comments use the supported official API: exact owner/object GET, field-scoped before/after, existing validation/intent/lock/quota guards, one mutation, exact postflight. Agents derive required plans, digests and technical confirmations internally; no repeat approval, per-object issue/PR, fresh CI run or release package merely for editing provider data. Read applicable editorial rules once per work wave and re-read on relevant changes. Use integrated preflight inside the guarded execution; an extra standalone dry-run is optional for routine work when the executor rechecks everything before dispatch. No separate review agent or unrelated PR wait. PR/CI cover actual repository changes, not routine provider edits; verified runtime admission, client/provider authorization and genuine release/rights/editorial gates remain mandatory. Never invent approval, expand scope, bypass a rejected call or revive retired writers. Scope HOLD to the affected object/resource; continue independent authorized work. Historical audits or inaccessible unrelated archives alone do not block fresh adequately evidenced work. Use the canonical grant-backed quota journal without arbitrary per-agent caps or daily manual permission. See [routine release and failure ownership](docs/operations/routine-release-and-failure-ownership.md).

Before any provider mutation:

1. prove canonical project/target identity before credentials are relied on;
2. freeze the exact payload and accepted input digests;
3. prove the relevant review/release gate;
4. prove an explicit execution/write gate for that exact operation;
5. persist durable intent before dispatch;
6. re-check any required exact-current-main / state preconditions immediately before the provider call;
7. use zero blind mutation retries;
8. verify the provider-visible postcondition and persist the result.

A green CI run, review approval, release artifact, credentials, HTTP success, stdout, screenshot, visible UI state, or existing file is not provider execution authority.

Unknown provider outcomes remain blocking. `may_exist`, accepted, processing, or otherwise ambiguous remote effects block replay until read-only reconciliation proves the next safe state.

Upload, processing/visibility, metadata, thumbnail, playlist creation, membership, wall publication, and other remote changes are separate child operations. Preserve verified parent/child success and resume only the first unverified child.

## Runtime and state writers
- One provider account/browser profile/state branch/concurrency namespace has one write owner at a time.
- A single already-authorized VK browser profile/session may be reused across multiple registered project communities when the same VK user manages them; a browser profile is authentication context, not project identity.
- Do not create a new per-project VK browser profile merely for isolation when a known-working authorized profile already exists. Before every `browser_ui_write`, prove the exact `project_key`, `community_id`, and `owner_id` on the active target surface before file selection or mutation.
- For `isolated_headless_provider_write`, use one dedicated provider automation profile/session, never the owner's interactive profile; prove exact project, provider, owner/channel and target before file selection or mutation.
- Parallel agents may work read-only or in disjoint scopes; do not open competing mutation/hardening branches against the same shared runtime.
- Every state writer sharing a durable ledger namespace must share compatible serialization/concurrency rules and be covered by discovery-based regressions where possible.
- A timeout or failed final state push after a provider response is an incident to reconcile, not permission to send again.
- Machine state belongs in durable journals/results/ledgers, not only logs or chat.

## Branch lifecycle

On the owner's Windows machine use `C:\Users\Fedor\Projects\video-channel-manager` as the single normal local code checkout. No extra clones, per-wave runtime copies or persistent worktrees; prefer GitHub/API and hosted CI. A genuinely needed temporary isolated worktree must be scoped and removed when done. Refs fall into three classes, and the class decides whether deletion is allowed, not the prefix or the age:

1. **Durable state refs.** `state/lordchrist-telegram`, `state/svodka-telegram`, and `state/milovi-cake-telegram` are durable state-only refs; never use them as code/runtime sources. The `state/legendary-poet-telegram` ref is separately reserved for later initialized audio publication state, not an executable code source.
2. **Content-addressed evidence refs** — the artifact store of a released media set. The ref name is the prefix of the accepted evidence digest, and runtime bindings reference it by name (for example `milovi_telegram_feed.VIDEO_ARTIFACT_REF` gates every Milovi `sendVideo`). These look like ordinary `agent/...` work branches and are not ephemeral.
3. **Ephemeral work branches** — every other `agent/`, `work/`, `feature/`, `integration/`, `ops/`, `research/`, `arena/`, `tmp*`, or ad-hoc branch.

`main` is the only supported repository code/runtime execution baseline; neither class 1 nor class 2 is ever a code source.

Before deleting **any** ref, read [`docs/operations/protected-evidence-refs.json`](docs/operations/protected-evidence-refs.json); classes 1 and 2 are listed there with a role, an exact tip where the ref is immutable, and a restore command. Byte-identical duplication is **not** a sufficient reason to delete a class-2 ref: when a name is part of a binding, the name is the contract. `tests/test_ref_binding_inventory.py` and `tests/test_milovi_evidence_binding.py` fail if a binding or a deletion ledger contradicts that file.

For class 3: after its PR/scope closes, delete the ref where supported; if ref deletion is unavailable, align it to exact current `main`. Never execute, deploy, recover, or start new work from a closed, unmerged, superseded, or retired branch. Preserve genuinely unique useful work through a focused current-main PR before retiring its ref. Before local cleanup verify retained commits, dirty/untracked/ignored evidence, launcher/process dependencies and runtime pins; use non-forced `git worktree remove`. Preserve unique edits, media, credentials, receipts, journals and operator outputs; only disposable caches are trash. Existing pinned production runtimes are migration exceptions until exact launcher/runtime validation, not permission for new copies. Keep the same absolute data store and one writer.

## Browser and wrapper rules

**Non-disruptive desktop is the default.** Shared HEAVY-job admission and local WebKit/CUDA restrictions are mandatory; choose the most effective authorized transport, including RDC when it improves total cost, speed or quality. LIGHT/bounded MEDIUM need no per-call approval. Read and enforce [`docs/operations/nonintrusive-desktop-and-browser-rule.md`](docs/operations/nonintrusive-desktop-and-browser-rule.md) before any browser/remote desktop work. Without fresh, narrowly scoped owner permission, agents must not open or control visible browser windows/tabs, steal window focus, attach to the owner's interactive browser session, inject mouse/keyboard actions, harvest browser cookies, or create new login/profile workflows. Prefer official APIs/CLI. When the provider UI supports the exact operation and automation is permitted, use an owner-authorized isolated headless session through a reviewed repository-owned executor, subject to any stricter project-specific or API-only instruction; lack of an API alone is not a blocker. Never use the owner's interactive browser/session, copy its cookies, or silently fall back to visible UI.

For browser UI work, bind the active page/modal root, prove visibility/hit testing and ownership of the control, capture before-state, perform one action, then verify the exact transition/postcondition. Playback, selection, modal closure, or matching visible text are not substitutes for separate-field readback.

Native VK `short_video` metadata and scheduling must follow `docs/operations/vk-native-clip-golden-path.md`. The ordinary Video editor/`video.publish` is not interchangeable with Creator Clips; separately prove the exact native caption, hashtags and postponed slot after saving. Do not treat a timestamp from another surface or a disappearing modal as publication evidence.

PowerShell and shell wrappers orchestrate one repository-owned implementation. They must not become a second provider client or duplicate retry, pagination, upload, publication, or postflight logic. Do not create generated `executor.py` files or v2/v3/v4 ZIP families as a shortcut; fix repository code and regress the defect.

For Grace/Resi live capture, use the repository-owned `video-manager resi watch` / `resi sample` / guarded `resi handoff` sequence and the canonical Grace Russian runbook. A Russian-labelled page/player proves routing only, not that an interpreter is actually speaking. Never infer spoken language from the page query, player ID, manifest path, or filename; sample sermon speech first. For unattended Windows capture use supported `resi watch --background`; its PID proves startup only, while durable capture JSON/latest-manifest evidence proves success. Watcher state is target-page scoped and must never be reused across Russian/English pages. If language matters, multiple audio streams are a stop condition until explicit selection exists, and the FULL handoff must use `--require-single-audio`. `resi watch` must not auto-dispatch a multi-gigabyte FULL download. Keep ad-hoc watcher scripts as historical/operator evidence only after the supported command is available.

Retired executors/packages never become runnable again merely because their files still exist. Consult `docs/operations/retirement-registry-v1.json`.

## Artifact and operator handoff

Local/operator artifacts require exact filenames, paths, hashes and success markers. User-facing outputs go to the repository `operator-output` contract unless the user chooses another location. A handoff that requires the operator to search for the produced file is a workflow defect.

Explicit Resi exception: the completed Resi/DASH `<TITLE> - FULL.mp4` master goes to `C:\Users\Fedor\Downloads`; Resi receipts, result JSON, generated handoff/watcher control files and exact-trim outputs remain in repository `operator-output` unless the user explicitly selects another location.

For local media/artifact completion, require the evidence demanded by the owning contract (for example SHA-256, ffprobe/QC, timing/package hashes and exact accepted master bindings). Do not call an artifact-level issue complete from code tests alone.

## CI and merge discipline

Substantial work uses one `agent/{description}` branch and one focused PR.

Merge only when all are true:

- the branch is based on/reconciled with current `main`;
- required CI is green for the exact current PR head/synthetic merge; the full matrix remains mandatory for code, policy/workflow, unknown scope and every main push; only the explicitly allowlisted narrative-docs PR scope uses full Python 3.11 plus the existing external gates;
- no quality threshold was weakened to obtain green;
- the expected head has not moved;
- scope/diff is reviewed;
- review threads are clean;
- provider side effects performed during implementation/tests are exactly those explicitly authorized (normally zero).

An infrastructure incident or old green run never substitutes for exact-current-head green CI. Register new package modules in the coverage ratchet with measured floors and new scripts in scripts/wave-executors.json with exact digests and provider capability; preserve existing thresholds.

Operational-memory/state synchronization is a separate, small change after a runtime/code baseline moves. Do not duplicate historical audit material into `AGENTS.md`.

## Scope closure

Separate three kinds of completion:

- **repository implementation complete** — code/contracts/tests are merged and current-head green;
- **artifact complete** — the exact required final bytes/results are regenerated and verified under the current provenance contract;
- **provider rollout complete** — an explicitly authorized provider operation is verified remotely.

Do not keep repository implementation issues permanently open merely because a future live rollout is intentionally unauthorized. Close the implementation scope when its definition is met and require a new exact owning issue/review for later provider execution. Conversely, do not close an artifact-level issue until its required final artifact evidence exists.

## Current safety defaults

Unless `docs/operations/current-state.md` and an exact reviewed operation prove otherwise:

- provider mutations are unauthorized; unknown external settings (for example effective GitHub rulesets/branch protection or Dependency Graph) remain `UNVERIFIED`;
- local/read-only work may proceed only within the owning issue/contract;
- credentials are never printed, committed, packaged, logged, requested for command-line entry, or used as target selectors.
