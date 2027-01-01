# S06/S07 fail-closed publication fix — evidence

- Date: 2026-12-28 (UTC)
- Delivery branch: `arena/07afea75-video-channel-manager`
- Validated base: `c94c49f5af817b65e8e5bbe67ab57a8e48a220df`
- PR #1452: merged at the validated base; it is not an active PR.

## Scope and safety

This is a provider-free, isolated regression patch. It does not activate S06/S07,
initialize a protected ledger, write protected state, contact Telegram, or create
a publication receipt. Existing S06/S07 content authorization and the owner's
publish-first decision are preserved; they are not treated as bare execution
authority. No files from active PRs #1451 or #1453 were edited.

## Exact integration solution for #1452 ownership

1. Add `QuizRolloutExecution(series_id, release_digest, activation_path,
   state_checkout)` to `telegram_editorial_hold.py`. Its `require` method re-reads
   the exact activation, committed runtime, protected Git state, and protected
   history on every use. The state witness requires a canonical clean Git root,
   the exact canonical origin and current protected remote tip, and normally
   tracked predecessor ledgers. Accept only S06/S07 v1 and only the canonical
   activation or the existing protected-state activation pointer, with strict
   schema/digest checks.
2. Require that context at every existing state/provider boundary:
   `initialize_ledger`, `skip_expired_pending`, freshness stale-skip,
   `scheduled_writer_admission`, `prepare_next`, receiver intent/send, and
   `send_poll_once`. A context for another series or a bare S06/S07 payload is
   rejected. A late `EditorialExecutionHold` is never converted into a retryable
   provider outcome.
3. Keep runtime selection and admission read-only. The receiver constructs the
   context only after the existing exact main/state/preflight checks and before
   any durable intent or provider call. Existing protected-state activation
   pointer behavior is preserved.
4. Extend `check_future_quiz_history` so every predecessor from S05 onward must
   be terminal. In particular, terminal S06 cannot hide pending S05 when
   validating S07.
5. Update the existing S06/S07 continuation test to distinguish release
   authorization from execution authorization; do not weaken the new guard.

The patch is in this branch; no competing production branch was created.

## RED on clean current main `c94c49f5…`

All probes used in-memory models and `httpx.MockTransport`; no real provider or
protected-state writes occurred.

| Probe | Observed on clean current main |
| --- | --- |
| Bare `require_execution_not_held`, `initialize_ledger`, and payload guard for S06/S07 | `ALLOWED` for both series |
| Bare `send_poll_once` | one MockTransport call reached (`PROVIDER_CALL_REACHED`) |
| Due `scheduled_writer_admission` for S06/S07 | `requires_writer=True`, `eligible=True`, `publication_fresh` |
| Due manual `prepare_next` for S06 | envelope prepared; in-memory `dispatching/may_exist` |
| S07 history with pending S05 and terminal/published S06 | `ALLOWED` |

Raw logs: `/tmp/vcm-current-main-red-fail-open.log`,
`/tmp/vcm-current-main-red-transport.log`,
`/tmp/vcm-current-main-red-admission.log`,
`/tmp/vcm-current-main-red-prepare.log`, and
`/tmp/vcm-current-main-red-chain.log`.

## GREEN on the exact patch

The same probes now report `BLOCKED:EditorialExecutionHold` for bare guards,
admission, and prepare; direct transport reports `mock_provider_calls=0`; the
chain probe reports `quiz predecessor chain is not terminal:
lordchrist-quiz-series-05`.

Raw logs: `/tmp/vcm-fix-prototype-green-fail-open.log`,
`/tmp/vcm-fix-prototype-green-transport.log`,
`/tmp/vcm-fix-prototype-green-admission.log`,
`/tmp/vcm-fix-prototype-green-prepare.log`, and
`/tmp/vcm-fix-prototype-green-chain.log`.

The 17 cases (15 test functions) in
`tests/test_lordchrist_quiz_s06_s07_fail_closed.py` cover:

- bare guards at admission, ledger initialization, stale-skip, prepare, and
  direct transport, with zero HTTP calls;
- a forged non-Git state directory containing copied ledger JSON is rejected
  before any MockTransport request, with zero HTTP calls;
- valid explicit context for ledger initialization, admission, and prepare;
- all-predecessor terminal enforcement;
- wrong digest, activation path, activation series, committed bundle, channel,
  chat, context series, and missing committed release;
- canonical and protected-state activation pointers;
- read-only runtime selection and `series_state_init` context propagation;
- registration and stale-skip CLI context propagation;
- workflow context wiring and sequential v2-digest bypass rejection.

## Final validation

- Full pytest with coverage: **8370 passed, 6 skipped, 27 subtests passed**.
- Coverage ratchet: **361 modules**, total **90.72880271640174%**; all recorded
  floors passed. `telegram_editorial_hold.py` is **100%**; `lordchrist_quiz.py`
  is **95.20624303233%**.
- `ruff check .`: passed. `ruff format --check .`: **1728 files already
  formatted**. `compileall -q src scripts tests`: passed.
- `mypy src --show-error-codes`: **Success: no issues found in 361 source files**.
- Workflow YAML parsed successfully; `git diff --check`: passed.

Validation logs: `/tmp/vcm-lane-full-coverage-final-exact.log`,
`/tmp/vcm-lane-coverage-ratchet-final-exact.log`,
`/tmp/vcm-lane-ruff-all-final.log`, `/tmp/vcm-lane-ruff-format-all-final.log`,
`/tmp/vcm-lane-mypy-final.log`, and `/tmp/vcm-lane-yaml-final.log`.

A follow-up probe found that a syntactically valid context could still use an
arbitrary non-Git state directory and reach one MockTransport call. The final
patch closes that path by applying the existing protected-state witness inside
`QuizRolloutExecution.require`; the tracked forged-state regression now blocks
with zero HTTP calls. The new lazy dependency was also added to the affected
workflow path filters, and the workflow path-closure tests pass.

These are local exact-patch results, not hosted CI or publication authorization.

## Independent durability and queue follow-up

The existing durable intent/claim/outcome architecture and its rerun, competing
claim, stale snapshot, ambiguous timeout, and unknown-outcome tests were
inspected. Dedicated receipt-write-failure-after-provider-success, process
restart, and lease-expiry regressions remain a separate investigation; this
patch does not claim to close them.

Open draft #1453 prepares quote capacity 100 and explicitly leaves quiz
consolidation unfinished. The requested 50–100 quote and 20–50 quiz simplification
must be assessed jointly with that PR's owner; no competing queue/scheduler
production change was made here.

The detailed receipt-write failure probe and queue-sizing review are recorded in
[`2026-12-28-durability-queue-review.md`](2026-12-28-durability-queue-review.md).
That follow-up found no duplicate-send authorization, but identified a separate
unresolved receipt-recovery incident and confirmed that quiz sizing requires new
reviewed content and release design rather than a schema-limit change.
