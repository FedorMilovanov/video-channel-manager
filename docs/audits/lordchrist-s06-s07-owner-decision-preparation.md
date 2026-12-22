# S06/S07 owner-publish-first preparation — proposal only

**Status: `proposal_only_not_authorization`.** This is an inert review artifact, not an owner confirmation, independent human review, signoff, runtime, activation, protected-state write, receipt, or Telegram delivery. The current chat instruction authorizes preparation only; it is not evidence of an independent GitHub `APPROVED` review.

## Policy finding

The S05 owner direction in [#1009 comment 7907733184](https://github.com/FedorMilovanov/video-channel-manager/issues/1009#issuecomment-7907733184), the exact S05 content merge in PR #1342, and the S05-only execution change in PR #1367 cannot simply be inherited by S06/S07. In the current `main`, `require_future_series_editorial_signoff()` allows `owner_publish_first_post_publication_human_review` only for the exact Series 04 and Series 05 authorizations. Series 06/07 otherwise require `independent_human_approved` signoff and verified GitHub review provenance.

PR #1380 (`ee285af59ee5fdb44755ef5326a0bcc6a16f3a21`) fixes the exact S06/S07 content bytes and candidate digests; it is content provenance only, not independent review or permission to send. A new owner publish-first decision for S06/S07 would therefore need its own explicit confirmation bound to the exact series, item hashes, and schedule below. The same technical publish-first model is possible only after that separate decision; it is not granted by this document or by the preparation instruction.

## Exact unsigned candidates

Both candidates below were built locally with the existing renderer and target binding. They remain `release_authorized=false`; no canonical runtime or signoff file was created.

| Series | Candidate release | Candidate digest | Spec SHA-256 | Items | Schedule (`Europe/Moscow`) |
|---|---|---|---|---:|---|
| S06 | `lordchrist-quiz-series-06-v1` | `sha256:c1118ddae853454eea99a5df3150b8a38a7dbbb5140bb46b87d1eb507cd90673` | `sha256:4e962f47bf71bc4f1dd5f7b609ec4ea9f1c66cb892efac5ab1c5a0b9afe68531` | 10 | `2027-01-10T15:00:00+03:00` through `2027-01-19T15:00:00+03:00`, daily |
| S07 | `lordchrist-quiz-series-07-v1` | `sha256:63292df3bfc456ebac0b8a309e4b5ce4b98ce2d9343d000e54e23249b6870b17` | `sha256:4639cb2e09682e2b9480d53aeace567408941b4892737b43dddf3e782cd1d06c` | 10 | `2027-01-20T15:00:00+03:00` through `2027-01-29T15:00:00+03:00`, daily |

The accompanying [`lordchrist-s06-s07-owner-decision-preparation.json`](lordchrist-s06-s07-owner-decision-preparation.json) records all 20 exact `publication_id` / `source_sha256` pairs generated directly from the specs. It is a content-binding manifest, not editorial approval.

## Read-only snapshot used for this preparation

- `main`: `a25819b6aa9e195129048c31efc2c526cacbbcc9`.
- `state/lordchrist-telegram`: `b0905de0308d17c691d238ba47097f0229c49155`.
- `active-series.json` still selects S05 with automatic execution and release digest `sha256:106a5e3d50e31edb811e51528ceef126c7cde46daa09c94280f06dc4886b3bcb`.
- S05 ledger blob `3fe0affa53710e6dae731c514520a6259693645e`: 10 `pending/impossible` entries and zero non-null intent/message/publication receipt fields.
- S06/S07 canonical runtime, signoff, and ledger files are absent. These are observations to re-read, not standing authority.

## Draft wording for a separate owner confirmation (not confirmed)

> Подтверждаю отдельное owner publish-first решение только для exact S06 (`sha256:c1118ddae853454eea99a5df3150b8a38a7dbbb5140bb46b87d1eb507cd90673`) и S07 (`sha256:63292df3bfc456ebac0b8a309e4b5ce4b98ce2d9343d000e54e23249b6870b17`), со всеми 20 точными карточками и расписанием из этого манифеста. Независимое pre-publication human review не заявляется; человеческая проверка выполняется после verified Telegram publication. Реальная активация остаётся строго последовательной: S06 только после terminal S05, S07 только после terminal S06, через applicable admission, canonical `active-series.json`, однократный `register-future` и existing writer. Это подтверждение не создаёт receipts и не разрешает отправку сейчас или повторный send после неизвестного результата.

This wording is intentionally a draft. It must not be copied into a signoff or treated as owner authority until the owner actually confirms it through an acceptable provenance channel.

## Gates that remain unchanged

1. Obtain either the separate exact owner decision above or genuine independent human `APPROVED` review of the exact content. Do not substitute a local JSON, CI, PR merge, or assistant audit.
2. Build the runtime/signoff through the existing guarded release path. Do not manually set `release_authorized=true`, copy the S05 signoff, or create canonical S06/S07 files as a shortcut.
3. Before S06 activation, every S05 predecessor entry must be terminal with valid evidence: published entries require verified receipts/message identities. No card may be marked terminal merely to open the gate; a skipped state needs its own valid evidence and authorization and does not substitute for a missing publication receipt. Pending, dispatching, unknown, or `may_exist` entries block.
4. Activate S06 only after S05 is terminal, then activate S07 only after S06 is terminal. Each transition requires fresh current-main/CI proof, the canonical active-series switch, one guarded `register-future`, the shared writer lock, and the exact new ledger. S07 must not hide an unresolved S05.
5. Preserve one verified slot per day, strict-next selection, exact target/payload checks, durable intent before dispatch, verified outcome/receipts, and no replay after an unknown result. Admission is not publication.

No scheduler rewrite, provider call, protected-state mutation, activation, or release authorization was performed for this preparation.
