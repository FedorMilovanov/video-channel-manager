# Future LordChrist quiz execution: engineering boundary

**Owner scheduling regime (2026-12-22):** one QUIZ daily at 15:00 MSK
through 2027-01-07 inclusive (Christmas intensive), then one every 2-3 days
chosen from ready stock, holidays and editorial readiness — never stretched
artificially. Future series (05+) may mix 1-, 2- and 3-day steps; frozen
Series 01–04 keep their 48h rhythm. The active Series 05 release is the
digest-pinned `lordchrist-quiz-series-05-v2` successor (pending slots re-dated
`2026-12-23..2026-12-31`, card 5 V2 wording, published slot 1 untouched);
the sealed v1 files remain byte-frozen. Full calendars, digests, continuation
steps and blockers live in
[`lordchrist-quiz-regime-2026-12-22.md`](lordchrist-quiz-regime-2026-12-22.md).

`video_channel_manager.lordchrist_quiz_preflight` is provider-inert and does
not authorize a publication. Registration is routed through the existing
Series 04 control-plane workflow under its existing shared writer lock.
The general live execution HOLD remains in effect for Series 06+ and all
unreviewed items; only owner-authorized `lordchrist-quiz-series-04` (historical)
and `lordchrist-quiz-series-05` (PR #1367, `active-series.json`, scheduled via
`.github/workflows/lordchrist-quiz-series-04-poster.yml`) hold narrow
`owner_publish_first_post_publication_human_review` authorization. `video_channel_manager.lordchrist_quiz_receiver`
is wired into that workflow's existing `lordchrist-telegram-publisher` lock and
protected state branch, not a parallel writer or a Windows-only clock. The
cloud selector targets that same workflow and refuses held releases.

Before persisting an intent, the receiver must independently establish that
its checked-out runtime SHA equals the exact current main SHA, the activation,
current series spec, runtime, signoff, profile, binding and retired one-off
question source are normally tracked files in that clean runtime (not untracked or redirected), and the state checkout
is the current canonical protected ref. The read-only
`verify_quiz_state_checkout` witnesses a clean canonical checkout, normal tracked
historical ledger paths and the exact remote protected tip. This is a snapshot,
not a lock or a substitute for a non-forced update; the caller must still hold
the shared writer lock and verify exact current main. Under that lock it may
then call `preflight_future_quiz`, binding the dispatch slot,
canonical `active-series.json`, release digest, target, real editorial
provenance, history, and fresh strict-next ledger entry. The caller supplies the independently verified
main SHA; repeating a request value is not verification. For a new series,
`preview_future_quiz_registration` checks the same review and history before
state initialization, rejects an existing ledger and requires a wholly future
calendar. It is read-only. `register_future_quiz_protected` composes that
preview with independently checked runtime main and protected state and writes
a new ledger through a non-forced Git update. Registration requires full protected
history and rejects a series ledger that existed and was later deleted; a missing
file in a shallow checkout is not evidence of a pristine release. Its caller must
hold the shared writer lock; a lost push witness requires inspection, never blind retry. It is
routed through the same workflow's exact `register-future` operation with
exact main CI; the existing execution HOLD still blocks registration for future
series. A preflight result is neither a provider claim nor a receipt and does
not bypass transport HOLD.

Once intent has been durably persisted, do not perform a second remote review
lookup that could strand an intent if GitHub is unavailable. The local
`verify_preflight_intent_binding` compares the selected release, slot, SHA,
payload, target and persisted intent without remote I/O. It checks integrity;
a caller-created preflight object is not proof of provenance or permission to
send. The existing writer's protected claim, one-shot transport, exact outcome
and reconciliation rules remain necessary. An unknown provider effect is not
a retry signal.
The receiver persists an exact intent, wins the existing protected claim, and
records an exact outcome. Local bare-Git mocks exercise success, ambiguous
outcome and crash/no-replay with synthetic authority only. A failed state push
or lost response requires reconciliation, never blind resend. The production
authorization mechanism remains unfinished. The provider-inert
`video_channel_manager.lordchrist_quiz_future_recovery` verifies run/artifact
provenance and exact intent, target and receipt binding. Its read-only fetcher
uses fixed canonical GitHub Actions API paths, fails on incomplete inventory and
validates the downloaded archive. Its read-only claim witness checks the exact
still-dispatching ledger, canonical claim/lease commit and source dispatch,
even if an unrelated protected-state commit followed. The existing shared-lock
workflow also exposes `reconcile-outcome` for an exact future series, source
run/attempt and publication. It authenticates and verifies the archive, rechecks
the claim and live intent, and commits the evidence and ledger together using
a non-forced state push. Verified outcomes become published; ambiguous outcomes
become blocking unknown. No-effect outcomes are not used to reopen dispatch.
No Telegram secret or provider call is used by reconciliation. Missing evidence,
conflicting state or a failed push requires inspection, never blind resend.
Independent review and hosted CI are required before any activation. Nothing
here activates a series or proves Telegram delivery.

The generic protected-claim path resolver also recognizes a future
`lordchrist-quiz-series-XX-v1` and maps it to that series' own
`quiz/lordchrist-quiz-series-XX-ledger.json`, with run evidence in the existing
`quiz-series-dispatches/<run>-<attempt>` directory. This deterministic path
mapping requires each future publication ID to carry the same `sXX` series number;
it does not initialize the ledger, confer execution authority, or permit a second
sender. Historical Series 04 paths remain unchanged.

History checks compare normalized question text against all recorded historical
series items, including pending/HOLD and skipped items, as well as the retired
`book-without-gods-name` source whose provider history is unknown. This is exact
text protection, not semantic deduplication or proof of complete manual history.
Do not use it to rewrite historical ledgers; separate recovery requires its own
reviewed content and authority.
