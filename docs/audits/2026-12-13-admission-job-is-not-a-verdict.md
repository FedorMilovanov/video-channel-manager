# The admission job is not a verdict: a red control-flow step silently deletes the publisher's own evidence

**Auditor:** independent, read-only. **HEAD audited:** `884fced5` (`main`, 2026-12-13T06:05Z).
**Context:** the `scheduled-admission` job arrived in `#1246` (`cbf8fae6`). This is the first
measurement of its *own* failure surface, as distinct from the pipeline it protects.

---

## 0. The finding

The lane was split into `scheduled-admission` → `quote-v6` so that the CI wait and the
slot decision happen outside the writer. That is the right shape. But the admission
step now duplicates two of the publisher's own refusals, and **whichever one runs
first, the other one's evidence never happens**:

| slot state | admission step says | publisher's `prepare` would say | consequence |
|---|---|---|---|
| before 10:00 MSK | `scheduled_slot_not_open_yet` | same | no send — fine |
| after 10:00, slot verified | `requires_writer=false`, `::warning` "closed" | same reason | **no durable evidence record** |
| after 10:00, no run reached the slot | `requires_writer=true` | `validate_schedule` → `expired` | **`raise` → red step** |

Row 3 is the interesting one, and row 2 is the one that matters for auditing.

---

## 1. The red step is a control-flow device, not a failure

`.github/workflows/lordchrist-quote-v6-publisher.yml:91` runs
`[[ "$(gh api …/commits/main --jq .sha)" == "$GITHUB_SHA" ]]` **before** the decision
and again at `:143`, after it. That guard is correct: a stale SHA must not publish.

But the *same* step also raises when the slot has expired (`:128-130`):

```python
except ValueError as exc:
    report("expired" if now.astimezone(publisher.MOSCOW).hour >= 21 else "blocked", …)
    raise
```

So "today's slot expired before any run arrived" — a **scheduling** fact — and "our
SHA is stale" — a **CI** fact — produce the identical red X on the identical step.
An operator cannot tell them apart, and the distinction is exactly the one this audit
is paid to make. The step's name is "Check whether scheduled quote needs the shared
writer"; it reports a *decision*, and a decision should not be fatal.

## 2. `::warning` is not a record

On the closed-day path the only output is:

- `::warning::Quote V6 admission: closed: <publication_id>: scheduled slot morning is already verified for <date>`
- a line in `$GITHUB_STEP_SUMMARY` (ephemeral)

Meanwhile the process that *would* have written durable evidence —
`scripts/lordchrist_quote_v6_publisher.py:328`, `save_ledger(path, ledger)` on the
`prepared=True` path — is **never invoked**, because the writer job never starts
(`:157-161` requires `requires_writer == 'true'`).

This is the same defect class I reported yesterday in `secret-scan.yml`: the
observation that matters is emitted into a medium that disappears. It is also why my
own funnel measurement had to use **check-run annotations** (`/check-runs/{id}/annotations`)
— GitHub keeps those beyond the job, and it is currently the *only* surviving record
of why a run declined.

**Consequence for the 92-run history:** the refusal reasons I recovered are available
only because the workflow emits `::notice`/`::warning`. On the admission path those
annotations are attached to the *admission* job, which exists only for runs after
`cbf8fae6`. Any future analysis must read annotations from **both** jobs; a tool that
reads the writer job alone will silently see "no reason given" for every closed day.

## 3. Manual dispatch now publishes into a slot it never checked

The admission job runs only for schedules:
`if: github.ref == 'refs/heads/main' && github.event_name == 'schedule'` (`:51`).
The writer's own condition admits manual runs *without* the admission result:

```yaml
((github.event_name == 'schedule' && … requires_writer == 'true') ||
 (github.event_name == 'workflow_dispatch' && needs.scheduled-admission.result == 'skipped'))
```

So for `workflow_dispatch` the "is today's slot already satisfied" question is answered
only by the publisher's `daily_slot_closed_reason` at send time — after intent has been
persisted, after the CI re-proof, immediately before the irreversible POST. I checked
the guard and it is **not a duplicate-publication risk** (`telegram_state.py:305-320`
returns a reason for manual mode when `published_today` is non-empty, and the run exits
3 before any provider call). It is a **latency-and-evidence** difference: a refused
manual run now discovers its refusal at the last possible moment instead of at
admission, and leaves the same ephemeral-only trace.

Not a defect. A deliberate asymmetry that nobody has written down, and which the
admission job gives the owner an obvious place to fix.

---

## 4. What the merge did *not* change (verified, not assumed)

I re-measured the things this audit has been tracking, because a large merge is
exactly when stale claims start circulating:

| property | value on `884fced5` | how verified |
|---|---|---|
| crons in the quote lane | **still 7**, unchanged (`07:00Z` target, `12:00Z` workhorse) | `grep -n cron:` on the merged file |
| `validate_schedule` lateness cap | **still 660 min** (`[10:00, 21:00) MSK`) | `:240` |
| scheduled re-run guard | **still `GITHUB_RUN_ATTEMPT != "1"` → forbidden** | `:242-243` |
| earliest arrival inside the allowed band, 92-run history | **still 10:04 MSK** (12-04) | annotation census |
| main-CI wall time on the new tip | **7.5 min** (`884fced5`, run `49074871354`), `Early lint` queue **73 s** | job timestamps |
| CI attempt-1 flakiness | 25/25 green since 09.12; the one exception remains `48010191359` (08.12) | attempt API |

So: the *architecture* moved twice today (admission split, raw-outcome CI reporting),
and the *punctuality shape* moved not at all. That is consistent with what the merged
PRs say they do — none of them claims to be punctuality work — and it is the honest
summary for the owner: **today's merges made the pipeline more correct and no more
punctual.**

---

## 5. Findings

### A1 — Expiry and staleness render as the same red step · **P2** · Workflow
`lordchrist-quote-v6-publisher.yml:91,128-130,143`. Expected: an operator can tell "slot expired" from "SHA stale". Actual: identical failing step, identical red X; the only discriminator is the annotation body, which the UI truncates.
**Fix direction:** end the admission step successfully and carry the verdict in an output (`verdict=expired|stale|eligible|closed`); let the *writer job's* condition be the gate. A failed job should mean "something is broken", not "the answer was no".
**Acceptance:** a scheduled run at 21:30 MSK on a day with no publication exits 0 with `verdict=expired`, and the run is green with a reason — the same contract that already works for closed days.

### A2 — A closed day leaves no durable evidence · **P2** · Workflow / Audit Harness
`:111-135` (warning + step summary) vs `:328` (`save_ledger`, unreachable on this path).
**Fix direction:** append a one-line, append-only admission record to the state branch, or at minimum keep the annotation on the job that all tooling reads.
**Regression guard:** my `tools/audit_run_funnel.py` now declares the lane's topology (`classify_lane`, `admission_refused`) so a closed day is counted as a shape, not as a broken pipeline — 20 tests pin it, including that an **unrecognised** reason is never silently treated as a refusal.
**Evidence boundary:** I did **not** observe a post-merge scheduled run (the next cron is in the future), so the shapes are modelled and unit-tested, not yet observed in production.

### A3 — Manual dispatch bypasses admission by design, undocumented · **P3** · Workflow
`:51` vs `:157-161`. No duplicate-publication risk (verified at `telegram_state.py:305-320`); the difference is *when* a refusal is discovered.

---

## 6. Evidence boundaries

- **Proven:** the two guards in the admission step (`:91`, `:143`), the `raise` on expiry (`:128-130`), the writer condition (`:157-161`), the manual bypass, that `save_ledger` is unreachable on the closed path, and every row of the §4 table (each re-measured today, not carried over).
- **UNKNOWN:** post-merge *scheduled* behaviour — no scheduled run has executed on `884fced5` yet (last one, `49062179086` at 03:34Z, predates the merge by 2.5 h). Also unknown whether `gh api` inside the admission step is rate-limited under the 12-minute timeout; it makes 2 calls per run, which is negligible, but I cannot see the token budget.
- **Read-only:** no dispatch, no re-run, no state write. Everything from the merged tree, the run API, and git.

---

## 7. Recheck against current `main`: the admission record now survives the refusal

Rechecked 14.12 against `origin/main` (`015ec7e`). This section supersedes the present-tense
claims in §§1–2 and A1–A2 where the workflow has changed; it does not rewrite what was observed
on `884fced5`.

### 7.1 The expired path still exits red, but now records why

The admission step still catches `ValueError`, calls `report("expired" …)` when the MSK hour is
21 or later, then re-raises. A red result still does double duty: expiry is a scheduling refusal,
while either current-main SHA guard can fail for a stale release. So the design concern in A1
remains, but the evidence is no longer just an ambiguous red X: the expiry path emits a named
`Quote V6 admission: expired: …` warning and appends the same line to `GITHUB_STEP_SUMMARY`.
A SHA-guard failure does not emit that expiry record. The operator can distinguish these outcomes
from the summary/annotation even though both make the step red.

### 7.2 A2 is fixed on current `main`

The `report()` helper now appends statuses `blocked`, `expired`, `low`, and `complete` to
`GITHUB_STEP_SUMMARY`. The closed path reports `closed` to stdout and the summary as well; it
also exits successfully with `requires_writer=false`. The historical claim that a closed day
leaves no durable evidence is therefore stale for current `main`.

This is a run-level record, not an append-only state-branch ledger. It survives as the Actions
run summary, but does not create a publication-ledger entry. That distinction matters for later
cross-run analysis; it does not justify describing the current path as evidence-free.

### 7.3 Updated disposition

- **A1 (red expiry vs stale SHA): narrowed, not fully removed.** Expiry still raises, but has a
  distinct warning and summary. The remaining design question is whether a scheduling refusal
  should be a successful `verdict=expired` output rather than a failed job; current evidence does
  not show that operators confuse the two.
- **A2 (closed day has no durable evidence): fixed** on current `main` by the step summary.
- **A3 (manual dispatch bypasses admission):** not re-evaluated here; the historical conclusion
  remains bounded to the cited workflow control flow.

The branch workflow is based on `b95262e`; the comparison above is against the current remote
`main`, not a claim that this change exists in the branch's merge base.
