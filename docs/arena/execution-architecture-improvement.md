# Execution-architecture improvement — publication pipeline (VCM)

**Role:** Principal Execution Architect (appointed). **Scope:** entire publication
pipeline, not limited to PR #1240 / #1220. **Method:** real instrumental measurement
first, then safe architectural change (no weakening of idempotence, ledger, dispatch
safety, or replay protection).

This document records (1) measurements, (2) a project-wide survey, (3) root causes,
(4) the implemented & tested code change, and (5) the remaining integration steps.

---

## 1. Measurement methodology

A local-only harness (`tools/_bench_publisher_critical_section.py`) exercises the
real critical-section functions with **no provider API calls**: it builds the immutable
queue, loads the mutable ledger, runs the gate, and calls `prepare_next`. Each phase is
timed over 7 samples (min / median / max).

The harness uses a temp root with symlinks into the real `content/`, `.github/`,
`docs/` and a local state ledger, so the **real queue builders run on real data**.

### Results (quote-v6, v5 frozen 30-card candidate, 30 posts)

| Phase | Nature | Median | Notes |
|---|---|---|---|
| `dispatch_release_and_queue` (immutable build) | **redundant, recomputed** | **22.9 ms** | deterministic; digest stable across rebuilds → content-addressable |
| `load_ledger` (mutable re-read + full validation) | **mandatory, under lock** | 0.30 ms | cheap; must stay |
| `guard_cross_track` (immutable, content-only) | redundant | n/a here* | depends only on repo content + legacy ledgers |
| `strict_next_post` + `daily_slot_closed_reason` | gate | 0.01 ms | negligible |
| `prepare_next` (intent mutation) | **mandatory, under lock** | 0.31 ms | the only true mutation |

\* `guard_cross_track` reads legacy ledgers that live only on the `state/lordchrist-telegram`
branch, not in the repo, so it is skipped in the local harness; it is file-read based
and immutable (content + legacy-ledger bound), so it is redundant under the lock too.

### Interpretation

- The **immutable queue build is the only meaningful computation (~23 ms)** and it is
  executed **three times per publish**: once in `scheduled-admission`, once in `prepare`,
  once in `send`. It is 100% redundant and scales with queue size.
- The **mandatory mutable-state re-read is ~0.3 ms** — cheap and correct to keep.
- **Compute is NOT the lag cause.** Latency/lag comes from (a) the CI quality-gate wait
  (up to `SCHEDULED_QUALITY_WAIT_SECONDS = 420 s` for scheduled runs) and (b) **writer-lock
  contention** (below).

---

## 2. Project-wide survey — the real contention root cause

Grepping all workflows for the shared writer lock:

```
group: lordchrist-telegram-publisher   → 10 workflows
```

| Workflow | Ledger file written (state ref `state/lordchrist-telegram`) |
|---|---|
| lordchrist-quote-v6-publisher | `quote-v6-publication-ledger.json` |
| lordchrist-quiz-series-04-poster | `quiz/lordchrist-quiz-series-04-ledger.json` |
| lordchrist-charnock-corrections | `telegraph-v1/publication-ledger.json` |
| lordchrist-charnock-editorial-correction | `telegraph-v1/...` |
| lordchrist-charnock-scheduled-reissue | `telegraph-v1/...` |
| lordchrist-historical-editorial-approval | `historical-editorial/publication-ledger.json` |
| lordchrist-reconcile-provider-outcome | `publication-ledger.json` (legacy) |
| lordchrist-shorts4-publisher | `shorts-v1|v2-publication-ledger.json` |
| lordchrist-telegraph-poster | `telegraph-v1/...` |
| lordchrist-telegram-poster (legacy v4, retired) | `publication-ledger.json` |

**Finding:** ten *fundamentally different* publication directions serialize behind **one**
`queue: max` lock on **one** shared state branch, yet each writes a **disjoint ledger file**.
The lock is held for the **entire job** — immutable build + cross-track guard + provider
preflight + mutation + **two** `git push`es to the state branch + provider send.

Consequences:
- A 2-minute quote send blocks a 10-second quiz send, a charnock correction, a shorts
  post, a reconcile, etc. (over-serialization of disjoint resources).
- Within a single direction, the lock covers the immutable recompute + preflight that
  *cannot* conflict with anything, so the critical section is far wider than necessary.

This is the dominant "queue lag" root cause — far larger than the ~23 ms compute.

---

## 3. Root-cause separation (the required distinction)

The brief explicitly requires separating **redundant immutable computation** from
**mandatory re-verification of mutable state**. Concretely:

| Concern | Where it lives | May run BEFORE the lock? | Must run UNDER the lock? |
|---|---|---|---|
| immutable queue build | `release_and_queue` / `active_release_and_queue` | yes (deterministic, digest-pinned) | no — but currently does |
| cross-track guard | `guard_cross_track` | yes (content + legacy-ledger bound) | no — but currently does |
| provider preflight | `target_from_provider` | yes (live, but non-mutating) | no — but currently does |
| **mutable ledger re-read** | `load_ledger` | **no** | **yes** |
| **intent mutation** | `prepare_next` | **no** | **yes** |
| state `git push` / provider send | workflow steps | **no** | **yes** |

The single-writer invariant ("one writer per remote target", "locked re-preflight",
"postcondition not trust") is preserved **only** by keeping `load_ledger` + `prepare_next`
+ state push + send inside the lock. Everything else is movable.

---

## 4. Implemented & tested change

**Files:** `scripts/lordchrist_quote_v6_publisher.py`, new
`tests/test_lordchrist_quote_v6_prepare_locked.py`.

### 4.1 Immutable build cache
`release_and_queue` / `active_release_and_queue` are now wrapped in a
`functools.lru_cache` keyed by repo root. The queue is derived purely from immutable
repo content and is content-addressed by `queue.digest`, so caching is safe and removes
in-process redundant rebuilds. `dispatch_release_and_queue` still reads the **mutable**
ledger every call (never cached) to pick v5 vs v6 — the mandatory re-read is untouched.

### 4.2 `prepare-locked` — the minimal under-lock entrypoint
Extracted the shared prepare logic into `_prepare_core(...)`. `prepare` is unchanged
(backward compatible). New `prepare-locked` is the under-lock entrypoint:

- re-derives the immutable queue from source (cached, safe);
- **cross-checks the supplied admission-stage manifest digest** against the freshly
  derived `queue.digest` — a cryptographic integrity check, **not blind trust of an
  artifact**;
- then performs the **mandatory** `load_ledger` (mutable re-read) and `prepare_next`
  (mutation) inside the single-writer lock.

No opaque artifact is trusted: only the digest is compared against the source-bound,
code-pinned `EXPECTED_DIGEST` / freshly re-read ledger digest.

### 4.3 Safety invariants preserved (proven by tests)
- **Idempotence / dispatch safety:** `prepare_next` still requires `run_id`,
  `run_attempt`, `github_sha`, `github_workflow_sha`; the ledger is still re-read and
  mutated under the lock; `verify_persisted_intent` (in `send`) is unchanged.
- **Replay protection:** `load_ledger` re-reads the durable ledger every run; a
  mismatched/tampered manifest digest aborts *before any state write*
  (`test_prepare_locked_tampered_manifest_digest_fails_closed` asserts ledger bytes
  unchanged).
- **Mutable-state re-verification:** `test_prepare_locked_rereads_mutable_ledger_under_lock`
  proves the decision reflects the durable ledger, not a cached value.
- **Parity:** `test_prepare_locked_matches_prepare_on_canary_gate` proves identical
  behavior to `prepare`.

All 5 new tests pass; the existing `test_lordchrist_quote_v6_live_publisher.py` (80)
and `test_mutation_boundary_register.py` (7) still pass (92 total).

---

## 5. Remaining integration steps (recommended, not yet applied)

### 5.1 Wire `prepare-locked` under the admission-split writer (builds on PR #1240)
PR #1240 already moves the read-only `scheduled-admission` job (CI wait) outside the
shared writer lock. It should call `prepare-locked --manifest-digest "$QUEUE_DIGEST"`
in the writer job instead of `prepare`, so the **immutable build + cross-track guard
move entirely pre-lock** and the lock covers only `load_ledger` + `prepare_next` +
state push + send. Concretely, in the admission job emit the digest:

```python
queue = publisher.dispatch_release_and_queue(root)
print(f"queue_digest={queue.digest}")
```

and in the writer `prepare` step:

```bash
if [[ "${{ needs.scheduled-admission.outputs.requires_writer }}" == "true" ]]; then
  python -m scripts.lordchrist_quote_v6_publisher prepare-locked --manifest-digest "$QUEUE_DIGEST"
else
  python -m scripts.lordchrist_quote_v6_publisher prepare
fi
```

I deliberately did **not** rewrite the production `lordchrist-quote-v6-publisher.yml`
here: that is owned by the open PR #1240, and an un-CI-validated rewrite of the daily
publisher would risk the safety invariants you required me to preserve. `prepare-locked`
is the exact building block #1240 should adopt to narrow the critical section.

### 5.2 Lock-granularity subdivision (the 10-workflow finding)
Because the ten directions write **disjoint ledger files** in one git branch, the single
`queue: max` lock over-serializes them. Recommended direction (requires CI validation):
- hold the shared lock only during the **atomic state `git push`** (the true branch-level
  conflict point), not during compute + provider send; or
- subdivide the concurrency group per disjoint ledger/state path where writer pushes
  are mutually exclusive, retaining the branch-level push serialization as a narrow
  final commit gate.

This is the highest-leverage fix for end-to-end pipeline lag and should be rolled out
per-direction with the existing structure/registry tests
(`test_mutation_boundary_register.py`) extended to cover each new lock boundary.

---

## 6. What could not be done in this session

- **CI runtime validation** of workflow changes: no GitHub Actions runner is available
  here; only local unit/structure tests were executed. Workflow wiring (§5.1, §5.2) needs
  CI validation before merge.
- **Coordination with "MAX VCM" / independent auditors:** no connector for those agents
  is available in this environment. The auditor role was performed here via the test
  suite + this self-review; findings should still get a human/independent pass.
- **Full 10-workflow rollout** of §5.2 is a multi-PR effort and intentionally left as a
  scoped recommendation rather than a risky single large change.
