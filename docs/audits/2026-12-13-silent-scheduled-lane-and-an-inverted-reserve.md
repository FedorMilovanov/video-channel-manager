# Two measured facts about the lane: the scheduled path published nothing for 9 days, and the new reserve excludes the days it was meant to protect

**Auditor:** independent, read-only. **HEAD audited:** `884fced5` (`main`, 2026-12-13T06:05Z).
**Context:** `#1246` (`cbf8fae6`) introduced `telegram_github_quality_gate.admission_wait_seconds`
with a 20-minute reserve. This is the first measurement of that reserve against real
arrival data, plus a re-derivation of what the pre-01.12 lane actually delivered.

---

## 0. Two sentences

1. **`admission_wait_seconds` reserves 20 min for runner queue; this lane's p90 queue is 23.0 min
   and p95 is 29.1 min (13 of 92 runs exceed 20).** The constant excludes exactly the tail it
   exists to protect, and because the writer's margin to `21:00` is already only ~12 min at
   a nominal cron, the reserve zeroes the gate's wait budget for **25 of 92 runs**.
2. **No scheduled run has ever published.** In the pre-01.12 era, 17 scheduled runs → 0 publications;
   the only publication in that window (30.11) came from **`dispatch_mode: manual`**.

---

## 1. The reserve is tuned for the repo, applied to a starved lane

`telegram_github_quality_gate.py:162-165`:

```python
# Reserve 20 minutes for runner queue and setup (observed p90 ~18 minutes).
slack = (end - now) - 1200
return min(requested, SCHEDULED_QUALITY_WAIT_SECONDS, max(0.0, slack))
```

The comment's "observed p90 ~18 minutes" is a **repo-wide** figure. This lane's own
distribution, measured across the 92 scheduled runs:

| percentile | queue before job start |
|---|---|
| median | 0.1 min |
| p75 | 7.2 min |
| **p90** | **23.0 min** |
| p95 | 29.1 min |
| max | 52.1 min |
| **share > 20 min** | **13 / 92 = 14 %** |

Bimodal again: usually instant, sometimes half an hour. A single reserve constant cannot
serve both halves, and 20 min sits *inside* the tail rather than above it.

## 2. The reserve is likely never the binding constraint — and that is the finding

Because the deadline is `21:00 MSK` and the only automatic crons that actually fire are at
**15:00 and 20:00 MSK**, the writer's own margin is already tiny. Computing the budget
`min(420, (21:00 − now) − 1200 s)` at each observed arrival:

| arrival (MSK) | gate wait budget |
|---|---|
| 19:00 / 19:20 / 19:40 | 420 s |
| 20:00 | 420 s |
| **20:20** | **420 s** |
| **20:40** | **0 s** |

**25 of 92 runs arrive with a zero wait budget.** So on this lane the 20-minute reserve is
mostly not subtracting from a healthy 7-minute allowance — it is subtracting from a margin
that has already collapsed. The 420 s cap is rarely reached; the *deadline* is what bites,
and it bites because the trigger fires at 20:00 MSK, not because the reserve is wrong in
isolation.

**Neither constant is wrong on its own.** They are composed with a schedule whose effective
trigger is one hour before the deadline, and the composition — not either constant — is
what leaves no slack.

## 3. The scenario the reserve excludes, and the counterexample that stops me overclaiming

A run arrives at **20:47 MSK** on a day with **no publication yet** and the slot still open —
exactly the case the reserve was written for. Slack = 13 min − 20 min < 0 ⇒ **wait budget 0** ⇒
a hard `expired` within seconds, when 13 minutes were available.

I searched all 92 runs for this combination — inside `[10:00, 21:00) MSK`, day not yet
published, under 20 min of margin:

| run | arrival (MSK) | margin to 21:00 |
|---|---|---|
| `45668483502` | 2026-11-25 20:47 | 12 min |
| `45870861347` | 2026-11-26 20:48 | 11 min |

**Both reached `prepare`, succeeded, and sent nothing** — the silent no-op of that era
(`::notice` instrumentation landed 30.11 in `bf04e166`), so I cannot recover *why* from the
run. Neither day produced a publication.

**I did not manufacture a failure.** Had those two runs wanted the shared writer, the
current logic would have killed them with 11–12 minutes of budget remaining. They did not,
so **2 occurrences in 92 is the measured rate of the scenario, not the damage**. The defect
is that the reserve discards usable time precisely on the rarest and most expensive
occasions — the late, unpublishable-yet day.

## 4. No scheduled run has ever published

Splitting the 92-run history at the instrumentation boundary (30.11) and checking the ledger:

| era | scheduled runs | CI gate failure | green, silent | **published** |
|---|---:|---:|---:|---:|
| A (≤ 30.11) | 17 | 4 | **13** | **0** |
| B (≥ 01.12) | 75 | 6 | 11 | 11 |

**Zero publications in era A came from a scheduled run.** The single 30.11 publication is
`workflow_run_id 46499473942`, `dispatch_mode: manual`. Meanwhile **13 of the 17** era-A
scheduled runs were green and silent.

That is a sharper statement of the previous finding: through most of November, the
automatic path did not deliver *and did not say so*. Every publication in that window was
a human pressing a button, which is why the ledger gap of 19.11 → 30.11 exists — the
automation was never the source of publications, and nobody could see it.

**Evidence boundary:** era A had **no cron at 10:00 MSK** (`0 7`/`23 7` were the only
crons; `0 10`/`0 12` arrived 02.12 in `333a07e0`), so "the schedule was wrong" and "the
publisher silently declined" cannot be separated from run data alone. Both are consistent
with 13 green silent runs. I do not choose between them.

## 5. Findings

### R1 — A fixed 20-minute reserve excludes the lane's own p90 queue · **P2** · Workflow
`telegram_github_quality_gate.py:162-165`. Reserve 20 min vs measured p90 23.0 min; 13/92 runs exceed it.
**Fix direction:** the reserve should not consume *publication* time. Either make it a
function of the observed tail for the calling lane, or — better — hold the runner by
polling to the deadline and let the writer's own `validate_schedule` be the only lateness
authority. Two lateness authorities composed multiplicatively is the root shape here.
**Regression test shape:** given queue samples and a deadline, assert the reserve never
exceeds the p95 of the calling lane *and* never returns 0 while `>0` wall-clock remains.

### R2 — Zero wait budget on 25 of 92 runs · **P2** · Workflow
Composition of a `21:00` deadline with effective triggers at `15:00`/`20:00` MSK. Expected: arrivals inside the permitted window get the full tolerance. Actual: a 20:40 arrival has 0 s.
**Not a call to widen the window** — that trades lateness for misses, which the owner rejected. The fix is the *trigger*, not the deadline.

### R3 — The reserve discards usable time on the very case it was written for · **P3** · Workflow
2 measured occurrences (§3), both silent no-ops, so no observed damage.
**Counterexample honesty:** I cannot show a run that was killed by this and lost a publication. Stated as a design limit with a measured rate, not as an incident.

### R4 — The scheduled path has published nothing in the sampled history · **P1** · Workflow / Audit Harness
Era A: 17 runs, 0 publications, 13 silent greens; the one window publication was manual.
**Severity rationale:** not "P1 because frequent" — the opposite. P1 because for nine days
the automatic path was indistinguishable from working while delivering nothing, and no
artefact said so. That is the failure mode this audit exists to catch.

---

## 6. What I checked and did not find

- No post-merge scheduled run exists yet (`884fced5` landed 06:05Z; last scheduled run
  `49062179086` at 03:34Z). The next cron is `07:00Z`. **Nothing in this report is a claim
  about post-merge behaviour.**
- `admission_wait_seconds` is only reached on the `requires_writer == 'true'` path, so R1/R2
  cannot affect closed days — I verified the guard rather than assuming it.
- The 20-minute constant equals the writer job's `timeout-minutes: 20`
  (`lordchrist-quote-v6-publisher.yml`), which may be the real origin of the number. Recorded
  as a possible explanation, not a claim.

## 7. Evidence boundaries

**Proven:** the reserve arithmetic and its call site; the queue distribution for this lane
(92 runs); the 25-run zero-budget set; the two 20:47/20:48 scenarios and that both were
silent; era-A 0/17 scheduled publications; `46499473942` is `dispatch_mode: manual`.
**UNKNOWN:** why the 13 era-A runs declined (no instrumentation existed); whether era A's
missing `10:00` cron or the publisher's silent path is the primary cause; whether the
reserve has ever actually rejected a run that had budget left — no such run is observed.
**Read-only throughout.**
