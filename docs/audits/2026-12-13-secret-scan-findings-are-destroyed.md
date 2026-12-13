# The security gate nobody can read: a full-history secret scan whose findings are destroyed on failure

**Auditor:** independent, read-only. **HEAD audited:** `884fced5` (`main`, 2026-12-13T06:05Z).
**Area:** repository-wide CI, not the publication lane — reached because the publisher's own gate can never see this result.
**Tool:** `tools/audit_workflow_artifacts.py` (new, read-only, 14 tests).

---

## 0. The finding in one sentence

`Secret scanning` runs `gitleaks detect --report-path=gitleaks-full-history.sarif --exit-code=2`
and **never uploads that report**, so on the one event where the report matters — a
finding — the SARIF is written to an ephemeral runner, the step exits non-zero, the
job ends, and the evidence is deleted with the runner. I have the failure: run
`49073195943` (2026-12-13T05:45:21Z, `3c09387d`), `Scan all reachable Git history`
**failure in 6 s**, annotation `Process completed with exit code 2.` — and **no way
to know what was found**, because nothing was preserved.

I am reporting this rather than closing it, because "secrets found" and "gate broken"
are indistinguishable in the only artefact that survives.

---

## 1. Two independent defects in one step

### 1.1 A failing security gate destroys its own evidence (P1, reproducibility, not "secrets leaked")

`.github/workflows/secret-scan.yml:60-69`:

```yaml
- name: Scan all reachable Git history
  run: |
    set -euo pipefail
    gitleaks version
    gitleaks detect --redact --exit-code=2 \
      --report-format=sarif --report-path=gitleaks-full-history.sarif \
      --log-opts="--all --full-history --sparse"
```

- `--redact` masks the secret in *logs*. Good.
- `--report-path` writes to the runner's ephemeral workspace. The workflow has **no
  `upload-artifact` step** and deliberately disables the action's own upload
  (`GITLEAKS_ENABLE_UPLOAD_ARTIFACT: false`, `:56`) to avoid needing `actions: write`.
- `--exit-code=2` makes the step fail exactly when a finding exists.

So the only artefact that could explain the failure is created inside the same job
that fails because of it, and then discarded. **Every future occurrence is equally
unreadable.** This is not a one-off — it is the standing behaviour of the gate.

### 1.2 Success is not evidence that a scan happened (P1, same root cause)

The same step, on the next push (`884fced5`, run `49074871393`):

| push commit | `gitleaks version`+detect total (step 3) | full-history scan (step 4) | verdict |
|---|---|---|---|
| `3c09387d` | 3 s | **6 s → exit 2** | reported a finding |
| `884fced5` | 2 s | **4 s → success** | reported nothing |

A four-second "scan of all reachable Git history" is not a measurement I can
reconcile with the repository's size — **4 131 commits, 27 483 objects, 82 MB of
packfiles** (`git rev-list --all --count`; `git rev-list --objects --all`;
`du -sh .git`). Either the scan is not reading what the step name claims, or gitleaks
is far faster here than I can demonstrate.

**I could not execute gitleaks in this sandbox** (no binary, not on PyPI), so this
stays a **contradiction, not a proven defect**. What is proven is the asymmetry:
identical step, identical history, 6 s → finding, 4 s → clean. If the difference is
a genuine finding I cannot see it; if it is tool behaviour I cannot audit it. Both
outcomes are unacceptable for a security gate, and the fix is the same either way.

---

## 2. Why this matters to the publication lane specifically

The publisher's quality gate asks GitHub for the `CI` workflow only
(`telegram_github_quality_gate.py`, `--workflow ci.yml`; `ALLOWED_QUALITY_EVENTS =
{push, workflow_dispatch}`). I checked every caller:

| workflow | quality gate call |
|---|---|
| `lordchrist-quote-v6-publisher.yml:100,318` | `--workflow ci.yml` |
| `lordchrist-quiz-series-04-poster.yml:194,499` | `--workflow ci.yml` |
| `lordchrist-charnock-scheduled-reissue.yml:99` | `--workflow ci.yml` |
| `lordchrist-charnock-corrections.yml:62` | `--workflow ci.yml` |
| `lordchrist-charnock-editorial-correction.yml:65` | `--workflow ci.yml` |
| `lordchrist-jude-telegraph-readonly.yml:44` | `--workflow ci.yml` |
| `lordchrist-historical-editorial-approval.yml:78` | `--workflow ci.yml` |
| `lordchrist-telegram-poster.yml:423` | `--workflow ci.yml` |

**Not one publisher consults `Secret scanning`.** On `3c09387d`, `CI` was green
(`49073195910`, conclusion `success`) while `Secret scanning` was failing
(`49073195943`) — the publisher would have been allowed to send. I am **not**
claiming that is wrong: making a security scan a send blocker is an owner policy
decision with a real availability cost, and "exact-main CI green" is a coherent
contract. But it should be a **decision**, and today it is an accident of which
workflow filename is in the flag. Nobody has written down that the secret scan does
not block publication.

---

## 3. A suppression that reaches beyond `main`

`.gitleaksignore` gained one entry on `main` (`884fced5`, from #1246):

```
# Queue reporting label successor_depth_v3 (queue_lifecycle.by_report_key), not a credential.
14ff0f04f5007ae281162910e39f459b3bc86aeb:docs/operations/queue-lifecycle-registry-v1.json:generic-api-key:114
```

I verified the claim: line 114 of that blob is `"report_key": "successor_depth_v3",`
— a queue label, **not a credential**. The suppression is justified and its comment
explains why. Good practice, and I want to say so.

But two properties of that mechanism deserve the owner's attention:

1. **The suppressed commit is not on `main`.** `git merge-base --is-ancestor 14ff0f04 origin/main`
   → false; the file has never existed on `main` (`git log origin/main -- docs/operations/queue-lifecycle-registry-v1.json` is empty).
   It lives on `origin/arena/712d5bb1-video-channel-manager`. A finding fingerprinted
   from a *feature branch* was added to the default branch's ignore list.
2. **gitleaks reads `.gitleaksignore` from the checked-out ref, not from `main`.** In a
   `pull_request` run the checkout is the PR merge ref, so a PR carries its own
   suppression list. A branch can silence a finding about itself, and the
   `pull_request` scan — 29 successes and 1 failure in the last 60 runs — is exactly
   where that matters.

This is a **design observation with a proven instance**, not an accusation of abuse:
the entry is correct. It is recorded because "add a line to `.gitleaksignore`" is
currently the only way to clear a red security gate, and it can be done from inside
the change being scanned.

---

## 4. The second, quieter casualty: the weekly schedule

`secret-scan.yml:22` runs `cron: "0 4 * * 1"` — **Monday 04:00Z**. The stated purpose
(`:10-13`) is the case a diff cannot see: *"a secret added and removed in the same PR
is only visible to a full-history scan."* But `pull_request` and `push` are also
configured, and — per §3 — those read the branch's own ignore list, while the weekly
run reads `main`'s.

**Zero `schedule` runs appear in the 60 most recent `secret-scan` runs.** As of
2026-12-13 (a Saturday) that is not yet overdue, so this is **not** a missed-trigger
finding — I checked rather than assumed, and I am explicitly not claiming one. It is
flagged as the thing to watch on Monday.

---

## 5. Findings

### S1 — A failing secret scan cannot be reviewed · **P1** · CI
`secret-scan.yml:60-69`. Expected: a failed security scan produces evidence of *what* it found. Actual: report written to the ephemeral runner, never uploaded, deleted on job end; `--redact` removes it from logs too. Observed: run `49073195943`, 6 s, exit 2, **no recoverable detail**.
**Regression test:** a failure path that asserts an uploaded artefact exists (see `tools/audit_workflow_artifacts.py`, `missing_evidence_steps`).
**Acceptance:** on a deliberately-planted canary secret in a scratch branch, the failing run publishes a redacted finding summary as a build artefact or step summary, and the run is reviewable without the log.
**Fix direction:** persist the report before failing (`if: failure()` + upload, or `--report-path` to `$GITHUB_STEP_SUMMARY`-adjacent output). No change to the rules — this is evidence plumbing only.

### S2 — "Scan all reachable Git history" completes in 4 s · **P1** · CI (contradiction, unproven)
`secret-scan.yml:60-69` against 4 131 commits / 27 483 objects / 82 MB. 6 s → finding, 4 s → clean, same history.
**Evidence boundary:** no gitleaks binary in this sandbox; I cannot time a reference scan. Stated as a contradiction requiring an owner-side check (`gitleaks detect --log-opts=... --verbose` locally, compare commit count scanned against `git rev-list --all --count`).
**Fix direction:** print the number of commits scanned and fail if it is less than `git rev-list --all --count`. That converts a fast-but-unverifiable success into a proven one — the same principle as requiring raw `success` instead of "absence of `failure`" in `ci.yml`.

### S3 — Secret scanning does not block publication, and this is undocumented · **P2** · Product / CI (policy)
All 8 publisher callers pass `--workflow ci.yml`; on `3c09387d` CI was green while the scan was red.
**Not a defect claim** — a policy gap. **Fix direction:** the owner writes the contract down (either "scan does not gate sends" explicitly, or the gate is extended). Either answer is fine; the current silence is the risk.

### S4 — Suppression can be authored by the change being scanned · **P2** · CI / Workflow
`.gitleaksignore` entry for `14ff0f04` suppresses a finding in a commit that is **not an ancestor of `main`** (§3, verified). The entry is factually correct; the mechanism is the concern.
**Fix direction:** load the ignore file from `origin/main` in `pull_request` runs (`--gitleaks-ignore-path` pointing at a checked-out `main` copy), so a branch cannot clear its own finding. Cheap, no new checks.

---

## 6. Positive findings (this audit reports those too)

- The `--redact` choice is correct and deliberate; secrets do not reach public logs.
- `fetch-depth: 0` with an explicit comment about why a diff-only scan is worthless —
  the right instinct, and better documentation than most steps in this repository.
- The `.gitleaksignore` entry added today carries a written justification
  (`:113`), which is exactly what a suppression file should look like.
- `ci.yml` in `#1246` now requires each gate's raw `success` rather than "no
  `failure`" — the correct direction, and the same fix S2 wants.

---

## 7. Evidence boundaries

- **Proven by observation:** the failure (`49073195943`, 6 s, exit 2, step-level
  timestamps), the absence of any upload step (`secret-scan.yml` full read), the
  success on the next push (`49074871393`, 4 s), the 8 publisher call sites (grep),
  the CI-green/scan-red split on `3c09387d`, and that `14ff0f04` is not an ancestor
  of `main` (`git merge-base --is-ancestor`).
- **UNKNOWN:** what the 6 s failure actually found; whether the 4 s success scanned
  the whole history; whether `pull_request` runs genuinely resolve `.gitleaksignore`
  from the merge ref (behaviour inferred from gitleaks' documented
  "(target path)/.gitleaksignore" precedence, not executed here); the content of any
  gitleaks log (workflow logs are not retrievable in this environment).
- **Read-only throughout:** no dispatch, no re-run, no state write, no source change.
  Nothing in this document proposes weakening the scan; S1–S2 make it *more*
  trustworthy, which is the opposite of what a suppression does.
