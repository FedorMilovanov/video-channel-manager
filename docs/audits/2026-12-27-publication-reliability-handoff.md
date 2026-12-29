# Publication reliability handoff — PR #1394 inventory

## Current persisted-claim replay fix (supersedes the earlier final recheck for this patch)

The earlier final recheck below is historical evidence for the previous patch,
not a verdict on the current replay fix. On the previous delivered head
`ebec8c5b177667f14140d4fce492520393e764fa`, an isolated provider-free regression
reproduced the reported chain: an existing protected claim with no outcome,
a commit returned by `require_dispatch()`, and a newly minted direct admission
could reach mocked `sendPoll`.

The current patch closes that path without changing the ordinary
`consume_dispatch_claim() -> commit` contract. The quiz claim-creation path now
returns an identity-authenticated, process-local `_DispatchClaimCreation` with
its own one-shot state only after the protected claim transaction and verified
push using the real Git runner. A weak identity set authenticates genuine objects;
there is no string-token or commit-keyed capability registry. Standalone
registration is only a fail-closed compatibility stub and never registers a
caller-supplied commit; direct creation attempts against an existing
claim and forged capability objects fail closed. The public compatibility issuer
is fail-closed and never mints;
only the private issuer owned by the canonical send transaction consumes that
creation once and binds the series, release digest, envelope, and claim commit
into a single-use admission. Unused creations and admissions are revoked during
cleanup. Direct regressions cover the real protected-claim/absent-outcome witness
with zero MockTransport calls, including direct private registration/forged
capability attempts, plus successful, mismatched, repeated, and revoked lifecycle.

Local code/test validation for this patch: **8518 passed, 6 skipped, 27 subtests
passed**; statement coverage ratchet passed for **362/362 modules**, total
**90.69444444444444%**. Ruff check/format (1744 files), mypy (362 source files),
compileall, pip check, and `git diff --check` passed. Hosted CI on the exact new
head remains a separate required check. No real provider call, activation,
protected-state mutation, or publication was performed.

## Final recheck — 2026-12-28 (historical; superseded for the current replay fix)

- Delivery base is current `main` `c94c49f5af817b65e8e5bbe67ab57a8e48a220df`.
  PR #1452 is merged at that commit; #1451 and #1453 were not edited.
- The assigned branch was rebased to retain only the docs handoff and the reviewed
  fail-closed patch. The obsolete `a548f104…` production commit, S06/S07 runtime
  artifacts, signoffs, and owner-decision proposal files are not restored.
- Exact solution: add `QuizRolloutExecution` as an explicit, revalidated context
  for S06/S07 v1; require it at ledger initialization, stale-skip, admission,
  `prepare_next`, receiver intent/send, and direct poll transport. Bare payload
  bytes never authorize S06/S07. Revalidate the exact activation (canonical main
  pointer or the existing protected-state pointer), committed release, and all
  predecessors from S05 onward. The receiver remains the provider-write boundary.
- Current-main RED probes allowed bare guards/ledger/admission/prepare/direct
  transport and allowed S07 with pending S05 plus terminal S06. The same probes
  on this patch block them; MockTransport records zero provider calls.
- Final isolated validation on the exact patch: **8369 passed, 6 skipped, 27
  subtests passed**; Ruff check/format, compileall, and mypy (361 files) passed;
  coverage ratchet passed for **361 modules**, total **90.728042%**. The new
  regression file contains 16 provider-free tests.
- Evidence artifacts are outside the repository at `/tmp/vcm-current-main-red-*.log`,
  `/tmp/vcm-fix-prototype-green-*.log`,
  `/tmp/vcm-fix-prototype-full-coverage-final.log`, and
  `/tmp/vcm-fix-prototype-coverage-ratchet-final-exact.log`.
- Durability investigation so far: the existing architecture already has durable
  intent/claim/outcome records and no retry writer. Existing tests cover rerun,
  competing claims, stale snapshots, ambiguous timeout, and unknown outcomes, but
  dedicated receipt-write-failure-after-provider-success, process-restart, and
  lease-expiry cases remain to be tested. No production durability change is
  included in this patch.
- Queue simplification remains a separate coordination item. Open draft #1453
  currently prepares quote capacity 100 and explicitly does not consolidate
  quizzes; the proposed 50–100 quote / 20–50 quiz range needs joint review with
  that PR owner before any production change.

## Historical basis and scope (ref notes below are superseded)

- Current `main`: `46cef0d88a59f0db884d083045ed87ab00be8429`.
- Historical PR #1394 head before this docs-only handoff: `a548f104843ff4470f5b077da9d8fb985c9f8920`; merge-base with current main: `5800fa0c75424b60b6df37e9c6a1e1be46854a33`.
- The handoff commits are metadata-only; historical code and release evidence remains bound to the historical head above and is not current execution authority.
- Compared with merged #1401 (`f705da02cdd5c5d2fc726f653eab0b02b9458844`), #1419 (`95989c6c8ff25205a5740272ef47e9a6c696114a`), #1450 (`ed3171fcb606f9c9c235ab9e9c2cbf3ae470d3d8`) and open #1452 (`e87ebce7619e111ccb06cc762897615609a3885a`).
- Protected state was inspected read-only at `31b20f0e545f02d5afeed3081bf70591bad38643`. No protected-state write, real Telegram/provider call, or publication was performed.

## Inventory disposition

### Integrated

- `tests/test_lordchrist_quiz_series05_schedule.py` is byte-identical to current main; it arrived through #1450 commit `3775b7f4aa2067b10af6397b5bd87d6f8092f987`.
- Current main contains the later S06/S07 runtime/signoff implementations from #1419. The old PR #1394 artifacts are not execution authority and must not be restored over them.

### Obsolete artifacts — do not restore

- `content/telegram/lordchrist/quiz/lordchrist-quiz-series-06-runtime.json`
- `content/telegram/lordchrist/quiz/lordchrist-quiz-series-06-editorial-signoff.json`
- `content/telegram/lordchrist/quiz/lordchrist-quiz-series-07-runtime.json`
- `content/telegram/lordchrist/quiz/lordchrist-quiz-series-07-editorial-signoff.json`
- `docs/audits/lordchrist-s06-s07-owner-decision-preparation.json`
- `docs/audits/lordchrist-s06-s07-owner-decision-preparation.md`

These bind the superseded candidate digests and January calendars. Current main has re-verified #1419 candidates instead.

### Reworked implementations — no wholesale cherry-pick

The workflow, quiz preflight/receiver, multichannel CLI/state, editorial hold, and sequential/payload tests have later implementations on main. Their presence does not prove hunk-level equivalence; each retained security hunk needs semantic review rather than restoring the old branch wholesale.

### Unique security work not integrated

- The `QuizRolloutExecution` context family is absent from current main. PR #1394 threaded it through editorial hold, freshness/admission, ledger/state, CLI, receiver and direct transport. Current #1452 changes only `AUTHORIZED_ROLLOUT_SERIES_IDS` and its test.
- The explicit predecessor-chain guard for older series is absent from current main. An isolated fixture with pending S05 and published/verified S06 allows the S07 history check on both clean main and #1452; #1394 had a `quiz predecessor chain is not terminal` guard for this case.
- `tests/test_lordchrist_quiz_series06_07_release.py` is absent from main and contains 15 tests. Artifact-specific tests are obsolete, but the no-context, active-series, payload-binding, chain and direct-transport regressions need selective adaptation; they must not be copied with the old release artifacts.

## Confirmed isolated RED probes

All probes used clean source snapshots and in-memory models. MockTransport was used for HTTP; no real provider or protected-state mutation occurred.

| Probe | Clean main `46cef0d…` | PR #1452 `e87ebce…` |
| --- | --- | --- |
| `require_execution_not_held`, `initialize_ledger`, bare payload guard for S06/S07 | BLOCKED | ALLOWED |
| `send_poll_once` with MockTransport | 0 provider calls | 1 provider call reached |
| S07 history with pending S05 and terminal S06 | ALLOWED | ALLOWED |
| Due `scheduled_writer_admission` with pending ledger | BLOCKED | `requires_writer=True`, `eligible=True` |
| Due manual `prepare_next` for S06 | BLOCKED | envelope created; in-memory entry `dispatching/may_exist` |

Coordination evidence was posted to #1452:

- https://github.com/FedorMilovanov/video-channel-manager/pull/1452#issuecomment-8133594111
- https://github.com/FedorMilovanov/video-channel-manager/pull/1452#issuecomment-8133600828
- https://github.com/FedorMilovanov/video-channel-manager/pull/1452#issuecomment-8133607995

## S05/S06/S07 release and ledger evidence

- Clean-main `validate_series(..., require_release_authorized=True,
  require_execution_authorized=False)` passed for S05 v1/v2, S06 v1, and S07 v1:
  10 items each. S06 runs 2027-01-01 through 2027-01-13 and S07 runs
  2027-01-15 through 2027-02-02 at 15:00 MSK.
- In protected ref `31b20f0…`, the S05 v2 ledger matches the current-main S05 v2
  runtime through `verify_ledger_against_release`: **5 published/verified,
  1 skipped/impossible, 4 pending/impossible**. No S06 or S07 ledger path exists
  in that protected snapshot. This is ledger evidence, not complete live channel
  history or fresh publication authorization.
- S05 still has pending entries. Do not infer that all predecessors are terminal;
  the synthetic chain fixture is not a substitute for actual state reconciliation.

## Scheduler/cloud/cross-track baseline

- A real detached clean-main worktree at `46cef0d…` passed **270 tests** across
  `test_lordchrist_cloud_dispatch.py`, `test_lordchrist_cloud_dispatch_safety.py`,
  `test_lordchrist_cloud_dispatch_dry_run_workflow.py`,
  `test_lordchrist_cloud_dispatch_v10_chain.py`, and `test_lordchrist_slot_watch.py`.
- Existing workflow schedules, exact-slot admission, dispatch journals, active-run guards,
  and unresolved cross-track effects were inspected read-only. No new scheduler was created.
- PowerShell is not installed in the isolated Linux environment; Windows fallback remains
  hosted-CI evidence rather than a local execution claim.

## Coverage follow-up

- Current main register floor for `src/video_channel_manager/platforms/vk/clips_ui_inventory.py`: **94.25%**.
- Clean-main focused `tests/test_vk_clips_ui_inventory.py`: **7 passed**, module coverage **94.771%**; the historical 94.12% deficit did not reproduce in that focused run.
- A full real-worktree clean-main run at `46cef0d…` completed with **8352 passed, 6 skipped,
  27 subtests passed**. Its full coverage report contains all **361 registered modules**.
- Full `scripts/coverage_ratchet.py` check exited **0**: total **90.7475%** against the
  registered **90.0%** floor; `clips_ui_inventory.py` measured **94.7712%** against **94.25%**.
  This is a valid local full-ratchet result, not a substitute for exact-head hosted CI.
- Hosted main CI run `52188733897` was still completing/queued at the last observation; its
  final result must be checked before using it as hosted evidence.

## Next concrete step

Coordinate one sequential-authorization fix in #1452 across admission, ledger initialization, intent preparation, direct transport and predecessor-chain validation. After the owner response, preserve only the minimal adapted security fixes/regressions on the current main-based lane. Do not restore old S06/S07 artifacts and do not treat #1394 as fully superseded until that unique security work is preserved or explicitly coordinated.

## Independent baseline on current main

Clean isolated `main` `46cef0d…` archive tests, with no real provider access or protected-state changes:

- 147 collected; **146 passed, 1 skipped** across
  `test_telegram_multichannel_transport.py`, `test_telegram_multichannel_state.py`,
  `test_telegram_dispatch_claim.py`, `test_lordchrist_cross_track_effect_guard.py`,
  and `test_lordchrist_quiz_execution_hold.py`.
- Existing tests already cover single-attempt timeout classification, 429/ambiguous
  response classification, competing/stale claims, CAS/stale snapshot rejection,
  duplicate publication prevention, and unresolved cross-track effects.
- This is focused existing-test evidence, not a complete lifecycle or full-CI proof.

At the final remote recheck, `main` remained `46cef0d…`, #1452 remained `e87ebce…`,
and protected state remained `31b20f0…`. No active #1451/#1452 files were edited.
The docs-only branch SHA is delivery metadata, not code evidence.
