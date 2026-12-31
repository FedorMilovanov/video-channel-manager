# Telegram content agent instructions

Open the applicable contract in full before editing. A nested file may fall outside the automatic instruction budget.

- For `@lordchrist`, read [the channel rules](lordchrist/AGENTS.md).
- For a native quiz, also read [the quiz rules](lordchrist/quiz/AGENTS.md). Check the specific release and current ledger before interpreting any dated hold. Drafting never authorizes sending.

Live Telegram interpretation is [`docs/operations/current-state.md`](../../docs/operations/current-state.md). This file is a historical overlay for Telegram/Svodka work requested on 2026-08-08. It does not reopen Svodka, authorize writes, or override current-state.

For historical Svodka provenance, read before changing content or activation artifacts:

1. `../../docs/operations/svodka-readiness.md`
2. `../../docs/operations/svodka-recovery.md`
3. `../../docs/operations/telegram-multichannel-migration.md`
4. `../../docs/research/2026-08-08-svodka-technical-verification-ledger.md`
5. `../../docs/research/2026-08-08-svodka-second-pass-audit.md`
6. `../../docs/research/2026-08-08-svodka-third-pass-audit.md`

Do not use this overlay to reopen completed Svodka publications or to ignore `docs/operations/current-state.md`. Historical material remains evidence only.

## Personal Telegram Premium Stories

Read [the personal Stories contract](../../docs/operations/telegram-premium-stories.md) for historical research, documentary images, Story captions and manual handoff. This lane is provider-inert and independent of all channel targets, queues and writers.

## Shared Telegram bot is intentional

One Telegram bot intentionally manages multiple channels. The current shared bot is:

- bot id `8716602202`;
- username `@preaching_mp3_bot`.

The shared bot token is a credential, not a channel selector. A legacy secret may still be named `LORDCHRIST_TELEGRAM_BOT_TOKEN`; mapping that same secret into the environment variable expected by the Svodka profile is intentional and is not cross-channel contamination.

Never create a second bot or duplicate token only to make configuration names symmetric unless an explicit future migration changes this architecture.

Exact channel isolation comes from all of the following together:

- selected `TelegramChannelProfile`;
- exact numeric `chat_id` and username;
- exact target-binding digest;
- immutable release digest and provider payload digests;
- separate state branch;
- shared single-writer concurrency group for that channel's mutations;
- fresh read-only preflight immediately before provider mutation.

## Historical Svodka activation overlay (2026-08-08)

The August Svodka rollout later completed and was retired from executable `main`. Durable evidence lives on `state/svodka-telegram`. No new Svodka Telegram mutation is authorized here.

Snapshot of this overlay at authoring time (not live authority):

- channel: `@deep_info_life` / `СВОДКА`;
- profile: `content/telegram/channels/svodka.json`;
- exact binding: `content/telegram/channels/svodka-target-binding.json`;
- pilot queue: `content/telegram/svodka/draft-14-posts-2026-08.json`;
- canonical release id: `svodka-pilot-2026-08`;
- state branch: `state/svodka-telegram`;
- shared bot isolation still applies: credential name is not a channel selector.

Do not infer that a scheduler's existence authorizes publication. Missed windows stay `impossible`; never backfill.

## Content/release rules

- Canonical editorial JSON is edited directly; workflows do not rewrite facts or wording.
- Dynamic web/search results are never auto-published.
- Every structured source URL must remain visible to the reader.
- Prefer primary papers and official institutional sources; do not turn interpretations into established facts.
- The draft queue remains write-disabled. Authorization belongs to a separate reviewed immutable release.
- Quality and preflight must reproduce the same canonical target-bound `svodka-review-candidate` using release id `svodka-pilot-2026-08`.
- Authorized release provenance must self-verify `reviewed_candidate_sha256` against the immutable candidate representation.
- Never hand-edit an approved release to bypass candidate review.
- A missed publication window is skipped as `impossible`; never backfill a stale time-sensitive post merely to preserve count.
- `may_exist` is a hard stop for blind retry.
