# The green run that delivers nothing: a 92-run funnel for the quote-v6 lane

**Auditor:** independent, read-only. **HEAD audited:** `3c09387` (`main`, 2026-12-13T05:45Z).
**Sample:** the 92 `schedule` runs of `lordchrist-quote-v6-publisher.yml`, 2026-11-22 → 2026-12-13, all timestamps UTC unless marked MSK.
**Tool:** `tools/audit_run_funnel.py` (new, read-only, 12 tests) + `tools/audit_publication_punctuality.py`.

---

## 0. The one-line finding

**82 of 92 scheduled runs are green, and 12 publications exist.** A green tick on
this workflow is not a delivery signal — 81.5 % of runs stop at `prepare` with a
benign no-op reason, 6.5 % are killed by the CI gate, and only **12 %** reach the
send step. Lateness was already measured by earlier passes; **this report measures
the funnel that produces the lateness**, and shows that the dominant stage is not
the one the working assumptions name.

---

## 1. Measurement

`tools/audit_run_funnel.py` classifies every run by **the deepest step that
actually executed** (`skipped` steps are excluded — a step that never ran proves
nothing). Validated on the real payload:

| deepest stage reached | runs | share |
|---|---:|---:|
| CI gate only (run killed before any publication logic) | 6 | 6.5 % |
| `prepare` — refused inside the publisher (benign no-op) | **75** | **81.5 %** |
| `intent` — durable intent written, send not reached | 0 | 0 % |
| `send` — provider send attempted | 11 | 12.0 % |
| **total** | **92** | |

*Negative control:* if `skipped` steps were counted (a naive implementation, or
reading the UI's step list instead of the API's conclusions), the tool reports
92/92 "send". That is the exact failure mode that makes green runs look like
publications, and the test `test_skipped_steps_must_not_be_counted_as_reached`
pins it.

**Runs per delivered publication: 7.7** (92 runs / 12 publications in window).
Excluding the 31 runs that arrive before the slot opens (see §3), **61 runs still
produce 12 publications: 5.1 per publication.**

---

## 2. Why the funnel degrades — three independent causes, measured separately

### 2.1 The publisher sees a slot that is already closed (structural)

The 17:xx–19:xx MSK runs (the huge `12:00Z` cluster, see §3) reach `prepare` and
take the benign refusal, because `daily_slot_closed_reason`
(`src/video_channel_manager/telegram_state.py:287+`) has already recorded the day
as closed — by the *day's own* earlier delivery. Within the 28 runs covered by
main-push data (2026-12-09 → 2026-12-13), **7 of 11 post-slot runs are "eligible
and green, but publish nothing"**, against 4 that published:

| MSK day | run | outcome |
|---|---|---|
| 12-09 | 20:16, 21:56 | green, no publication |
| 12-10 | 21:49, 23:51 | green, no publication |
| 12-11 | 23:01 | green, no publication |
| 12-12 | 21:50, 23:42 | green, no publication |

This is **correct by design** — a second publication would be a duplicate — but it
means the later crons are *not* backup triggers. They cannot recover a missed day;
they can only confirm one that already happened. Any plan that treats the 7 crons
as redundancy is measuring a mechanism that does not exist.

### 2.2 The CI gate can be blocked for ~hours — and only a human clears it

`Installed Pester-module bootstrap` failed on `main` at attempt 1
(`PowerShell Windows 5.1`, run `48010191359`, 2026-12-08T07:58:03Z). The only
recovery was attempt 2 at **15:42Z** — **8 h 19 m later**, by
`triggering_actor: FedorMilovanov`. Across the 100 most recent `ci.yml` push runs
there is exactly **one** run with `run_attempt > 1`, and it is this one.

So the gate's failure mode is not "CI is slow", it is **"main has no green proof
until a human re-runs CI"**. No retry policy inside the workflow can fix that;
only fixing the bootstrap can. `#1243` (merged as `3c09387`) bounds the Pester
bootstrap retries — I verified the merged `ci.yml` carries
`Install Pester 5.7.1` with explicit `Get-PSRepository`/TLS handling at
`:301`, `:349`, `:396`, which is the right shape. **Boundary:** I have no
post-merge observation (the workflow changed at 05:45Z and the day's CI had already
run), so whether it eliminates the flake is **UNKNOWN**.

### 2.3 CI wall time is a serial chain, not a ladder

`main` CI is not the 5-minute lane it looks like. Decomposed from job timestamps:

| | median | p90 | max |
|---|---:|---:|---:|
| queue before `Early lint and scope` | 4.3 m | 22.0 m | **60.7 m** |
| total wall time (push → all jobs done) | 13.8 m | 51.3 m | **99.6 m** |
| actual CPU work (jobs in parallel) | 13.1–15.8 m | — | — |

The chain is `Early lint` → fan-out → `quality (3.11/3.12/3.13)` +
`PowerShell ×3`, and **the sum of the parallel jobs is ~14 min of work that takes
up to 100 min of wall clock**. On 2026-12-12 the queue alone was 60.7 min
(`48937152167`, `Early lint` queued 05:37:00, started 06:37:42). Measured at fixed
clock times, `main` had a green CI proof at 13 of 20 sampled checkpoints and had
**no CI push run at all** for 6 of them.

That last number matters more than it looks: the tip commit could not be *proven*
green, because GitHub's own `head_sha` filter is a filter on *runs*, and a merge
commit whose workflows were not dispatched is indistinguishable from a failing one
at the gate.

### 2.4 The gate burns its own budget when main moves under it

`SCHEDULED_QUALITY_WAIT_SECONDS = 420` (`telegram_github_quality_gate.py:13`) is
re-entered from scratch each poll, because `:131-133` calls
`require_current_main_ref` **before** the quality lookup. Gate-step durations show
the three regimes exactly:

- **7 runs**: < 1 s — proof already present, gate is free (79 % overall are ≤ 5 s)
- **1 run**: 377 s — waited almost the whole budget, then succeeded
- **3 runs**: **421 s** — exhausted the budget and failed

Gate time is **52.7 % of all job time** on this lane (0.71 h of 1.34 h across 92
jobs), spent in 6 of 92 runs. The gate is cheap when healthy and ruinous when not —
a bimodal cost that no average will reveal.

---

## 3. The scheduling shape invalidates six of the seven crons

Attributing each run to the last cron that *should* have fired:

| cron (UTC) | label (MSK) | runs | days served (of 22) |
|---|---|---:|---:|
| `01:07` | 04:07 | 7 | 6 |
| `03:37` | 06:37 | 6 | 5 |
| `05:13` | 08:13 | 1 | 1 |
| `07:00` (target) | **10:00** | 1 | 1 |
| `07:23` | 10:23 | 6 | 5 |
| `10:00` | 13:00 | 1 | 1 |
| `12:00` | 15:00 | **65** | **22** |

**The target cron delivered 1 run in 22 days.** The `12:00Z` cron covers every
day. This is consistent with (and re-confirms, from a second direction) the
documented GitHub behaviour that the start of every hour is the worst minute to
schedule — but the actionable reading is narrower: *six of seven crons are
decorative*. The system's real trigger is one cron at `12:00Z`.

This also reframes the "34 % of runs arrive before the slot" figure from VID-15:
those 31 runs are the `01:07`/`03:37`/`05:13` crons firing late enough to arrive
early — they are **not** a random sample of the schedule, they are the *only*
sightings of crons that otherwise never appear.

---

## 4. Contradictions resolved

**(a) "Queue delay at the job step."** Job-start latency has median 0.5 min but
p90 19.3 min and max 104.2 min. Decomposed into `run created → job recorded` and
`job recorded → job started`, **99 % of all delay is runner acquisition**
(7 088 min of 7 159 min), and **1 % is GitHub-side run bookkeeping**. It is not the
concurrency queue: I computed same-group overlap across all 163 jobs and it
explains **1.5 min of 846 min of delay (0.18 %)**, with group occupancy at
**0.07–3.3 % of each day**. Runner starvation is real, but it is the *hosted
runner pool*, not this repository's concurrency group.

**(b) "Triggers are dropped."** Adjudicated to: **delayed, not dropped** — 6 of 7
crons leaving no trace on a given day is fully explained by delay, because the
`12:00Z` cron fires every day and the early crons' occasional late arrivals are
the 31 pre-slot runs in §3.

**(c) "The gate fails because CI outruns the 420 s wait."** Partly right but
misdirected: 3 of 4 gate failures *are* the 420 s budget expiring, but the cause
is the **main-ref re-check restarting the budget**, not CI being slow. The 4th
(`48932702870`, 2026-12-12T05:40:18Z) failed in **0 s** — main had moved to
`535529ff`, 35 commits past the run's `2da4952a`, so the refusal was instant and
correct.

---

## 5. Findings (severity · classification · fix direction — **no patch**)

### F1 — A green run is not a delivery; the funnel is 12 % deep · **P1** · Audit Harness / Product
`HEAD 3c09387`, `tools/audit_run_funnel.py`; refuted control = skipped-step counting.
Expected: a passed scheduled run indicates a publication attempt. Actual: 81.5 % stop at a benign `prepare` refusal; 7.7 runs per publication (5.1 excluding pre-slot runs).
**Regression test:** `test_skipped_steps_must_not_be_counted_as_reached`, `test_funnel_keeps_zero_stages_visible`.
**Acceptance:** a dashboard or report that shows *publications*, never *green runs*, as the success metric; the funnel counts must be reproducible from the API alone.
**Fix direction:** report the funnel, not the tick; do not add checks.

### F2 — Six of seven crons are decorative; one cron carries the system · **P1** · CI / Workflow
`HEAD 3c09387`, `.github/workflows/lordchrist-quote-v6-publisher.yml:45-51`.
Expected: 7 crons act as redundancy. Actual: `07:00Z` produced **1 run in 22 days**; `12:00Z` produced 65 and covered all 22 days.
**Counterexample / negative control:** the `12:00Z` cron's 22/22 coverage proves the cron mechanism itself works; only the *spread* fails.
**Fix direction:** treat the schedule as one dependable trigger plus explicit backup, not seven nominal ones; cost/benefit of each must be argued before any is removed (removal alone converts lateness into misses — see VID-15 §7).
**UNKNOWN:** whether `10:00Z` and `05:13Z` also fire and are merely invisible in this sample.

### F3 — Main can have no green proof for hours, cleared only by a human re-run · **P1** · CI
`ci.yml:274-320`; evidence run `48010191359` attempt 1 → attempt 2, 8 h 19 m apart, `triggering_actor FedorMilovanov`. 1 of 100 recent CI push runs ever needed attempt 2.
**Counterexample:** 25/25 CI push runs since 2026-12-09 are attempt-1 green (25 main pushes, 28 distinct commits), so the flake is **rare, not endemic** — a P1 by blast radius (blocks *all* publications), not by frequency.
**Fix direction:** the bootstrap must be self-healing (its own bounded retry) so recovery never depends on a human. `#1243`/`3c09387` moves in this direction; **verified as merged, not yet observed working** (`UNKNOWN`).
**Acceptance:** a synthetic PSGallery hiccup on a scratch branch recovers on attempt 1 within the job, and the gate sees green without human action.

### F4 — Gate budget restarts from zero when main advances · **P2** · Product / Workflow
`telegram_github_quality_gate.py:131-133` (ref check inside the poll loop) + `:13`.
Expected: a 420 s budget bounds total waiting. Actual: the budget is re-spent after every main advance; 3 failures at exactly 421 s, 1 success at 377 s.
**Fix direction:** decide the *policy* first — is the deadline wall-clock or per-attempt? — because "wait for a moving target" and "bound the wait" are in tension by construction. **Do not** widen the window or raise 420 s as a fix: that converts a visible refusal into an invisible miss.

### F5 — CI queue, not CI compute, sets the gate's availability · **P2** · CI / Infrastructure
`ci.yml:19-21`; `Early lint and scope` queue 0–60.7 min against ~10 s of work; CI wall 4.6–99.6 min against ~14 min of parallel work.
**Fix direction:** the queue is repo-wide hosted-runner contention (branch pushes from 3 other lanes overlap main pushes). Reducing *jobs per push* (12 today) reduces the queue for everyone; nothing in the publication lane can fix it alone.
**UNKNOWN:** the account's concurrency limit and whether paid runners would help — billing is not visible to me and this is an owner decision.

### F6 — Runner acquisition, not the concurrency group, is the job-start term · **P2** · Infrastructure (corrects a prior hypothesis)
Same-group overlap explains **0.18 %** of delay; repo-wide pending depth predicts it (0 pending → 0.1 min median; 16–40 pending → 7.2 min median, 18 % > 30 min). Group occupancy 0.07–3.3 %/day.
**Fix direction:** none inside the repository. Do not subdivide the writer lock to chase queue delay — it is not the cause (and #1245's own survey is about lock *width*, not queueing).

---

## 6. What this does to the VID-15 proposal

VID-15 ("wait forward to the slot") assumed the early runs are the raw material for
punctuality. §3 shows the early runs are the *late arrivals of crons that otherwise
never appear*, and §2.1 shows the post-slot runs are structurally barred from a
second publication. So the wait-forward idea is **still valid but rarer than it
looked**: it can only consume runs that land in `[before 10:00 MSK)` on a day whose
slot is *not yet* closed — and §2.3 adds a hard constraint VID-15 did not have:
**at 07:00Z on 6 of 20 sampled checkpoints main had no green CI run at all**, so a
run that waits to the slot will often arrive to find the gate has nothing to prove.
That makes "wait forward" a **partial** measure, not the fundamental fix, and
strengthens — not weakens — the requirement that it must never weaken the gate.

---

## 7. Evidence boundaries

- **Coverage:** main-push history (and therefore is-main-tip checks) exists only from
  **2026-12-09 03:23Z**; the cascade in §2.1 is over **28 of 92** runs. Figures in
  §1/§3 use all 92 runs and do not depend on push history.
- **CI rerun visibility:** Rows 2.2/2.3 use run-level timestamps; GitHub does not
  expose a rerun history beyond the current attempt, so "only a human cleared it" is
  proven from `run_attempt`, `updated_at`, and `triggering_actor`, not from logs.
- **Job/step data:** 92/92 for quote-v6 schedules; 973 runs / 2 287 jobs for the
  repo-wide queue analysis (1000-run window, 2026-12-09 → 2026-12-13).
- **UNKNOWN:** account Actions quota and concurrency limit; whether #1243 fixes
  the PSGallery flake in practice; whether `10:00Z` / `05:13Z` crons fire and are
  merely absent from this sample; the 2026-11-19 → 2026-11-30 publication gap
  (10 days, real in the ledger) — I could **not** attribute it from run data and
  do not claim a cause.
- **Read-only throughout:** no workflow dispatch, no re-run, no state write, no
  provider call. All evidence from the GitHub API and the merged tree at `3c09387`.

---

## 8. CORRECTION (same session, after review): the funnel is attributed, and two claims change

I re-derived §1 from a source I had not used: **check-run annotations** carry the
publisher's exact refusal reason
(`GET /check-runs/{job_id}/annotations`). That replaces inference with attribution,
and it contradicts two things I published above. Recording them rather than editing
them away.

### 8.1 The corrected funnel (n = 92, exact reasons)

| outcome | runs | share | source |
|---|---:|---:|---|
| **A. refused — before 10:00 MSK** (`scheduled_slot_not_open_yet`) | 29 | 31.5 % | annotation |
| **B. refused — slot already verified today** | 29 | 31.5 % | annotation |
| **C. killed by the CI gate** (exit 1, no publisher reasoning) | 10 | 10.9 % | annotation |
| **D. green, no annotation, no send** | 13 | 14.1 % | annotation absent |
| **E. published** | 11 | 12.0 % | ledger match |
| refusals by design (A+B) | **58** | **63.0 %** | |

**The headline survives and sharpens:** 63 % of runs are refused by the publisher
*by design*, and **not one of the 92 attempts ever reached the 10:00–10:59 MSK
window**. Earliest arrival inside the allowed band: 12-04 at 10:04 MSK; next 12-03
at 11:40 MSK. Every other post-slot arrival was 15:xx or later. This is now a
measured statement, not an inference.

### 8.2 Correction 1 — "the later crons are not backup triggers" is now proven

§2.1 inferred this from 7 cases. It is exact: **29 runs** were refused with
`scheduled slot morning is already verified for <date>`. The `12:00Z` cron can never
recover a missed day in this lane; it can only confirm a delivered one.

### 8.3 Correction 2 — the era boundary is 2026-11-30, and the pre-era lane was silent

`.github/workflows/lordchrist-quote-v6-publisher.yml` had **5 crons + a silent
no-op path** until `bf04e166` (2026-11-30T20:48Z, PR #1162 added
`::notice`/`::warning` to the prepare step) and **7 crons** from `333a07e0`
(2026-12-02T17:25Z, PR #1165 added `0 10` and `0 12`). Splitting correctly:

| era | runs | CI gate | silent (green, no send) | refused by design |
|---|---:|---:|---:|---:|
| A: 5 crons, no annotations (to 30.11) | 17 | 4 | **13** | 0 |
| B: 7 crons, annotated (from 01.12) | 75 | 6 | 11 | **58** |

**13 of 17 era-A runs were green and silent** — no send, no annotation, exit 0.
That population is why the "82 green runs" framing was misleading, and it matters
because it is the only place a run can complete successfully without the operator
learning *anything* about why nothing was published.

### 8.4 Correction 3 — a scheduled re-run is a hard trap, not a soft risk

`scripts/lordchrist_quote_v6_publisher.py:202-203` raises `scheduled re-run forbidden`
whenever `GITHUB_RUN_ATTEMPT != "1"`. Re-running a failed scheduled job therefore
**cannot** recover it — the second attempt dies at the same instant the first did.

This compounds F3 (§2.2) badly: when `main` had no green CI proof, the failing run
needed a *whole new dispatch*, not a re-run, and the only thing that fixes the CI
side is a human re-running **CI** (observed: 8 h 19 m). On this lane, therefore,
`scheduled re-run forbidden` removes the one recovery lever an operator would reach
for first. I have not observed a re-run here (all 100 runs are attempt 1), so this is
a **mechanism proven by code, not by incident** — flagged, not claimed as observed.

### 8.5 Correction 4 — `validate_schedule` already permits ~11 h of lateness

`:200-201` refuses only outside `[10:00, 21:00) MSK` — a **660-minute** window. So
the code's tolerance for lateness is eleven hours, while the owner's stated intent is
punctuality and regularity. The narrow window is not the gate; the gate is the
schedule shape. Any narrowing discussion must start here, because this number — not
the cron list — is what currently defines "on time".

### 8.6 What remains unproven

- **13 era-B silent greens** (D): all 11 era-B publications are among them, so D is
  probably "published, annotation not emitted on the success path". I could **not**
  confirm that for the other 2 (neither matches a ledger row), so they stay
  **UNKNOWN**, not explained.
- The **10-day ledger gap 19.11 → 30.11** is consistent with era-A silent refusals,
  but no era-A run carries a reason, so the cause is **UNKNOWN**. What *is* directly
  observable: `content/telegram/lordchrist/dispatches/v6/` has no evidence directory
  at all between `44564265425-1` (19.11) and `46499473942-1` (30.11) — the publisher
  wrote no intent, hence reached `send` never.
