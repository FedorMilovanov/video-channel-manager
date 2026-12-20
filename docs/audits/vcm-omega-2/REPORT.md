# VCM OMEGA II — Adversarial Verification & Engineering Qualification Report

**Generated:** `2026-12-19T20:25:00Z`  
**Repository:** `FedorMilovanov/video-channel-manager`  
**Working branch:** `arena/e84301e6-video-channel-manager` (production code untouched)  
**Machine-readable registry:** `docs/audits/vcm-omega-2/registry.json`  
**Patches:** `docs/audits/vcm-omega-2/patches/*.patch`

## 1. Tracked Baselines (Strict Separation)

| Baseline | Exact Commit SHA | Notes |
| --- | --- | --- |
| Local checkout / Phase I baseline | `0fd98ad1fc3ee7ab91d968da440d6dbdaece1c6f` | PR #1312, clean working tree |
| Current `origin/main` | `aa52647f8b7feaa909e11a613d8d62b150488ed4` | PR #1313 merged `2026-12-19T20:14:22Z` (head `79bae31b`); CI run `50534522817` completed/`success` at `2026-12-19T20:19:37Z` |

All three experimental patches pass `git apply --check` cleanly on **both** `0fd98ad1` and `aa52647f`.

## 2. H01–H20 Independent Verification Matrix

| ID | Status | Severity | HEAD(s) | Core Evidence / Outcome |
| --- | --- | --- | --- | --- |
| H01 | **CONFIRMED** | P0 | both | `lordchrist-quote-v6-publisher.yml` gates `Archive` and `Persist` on `steps.send.outcome == 'success'`, dropping outcomes when `qv6.send` returns `6`. |
| H02 | **CONFIRMED** | P0 | both | `legendary-poet-illustrated-quiz.yml` gates `Archive` and `Apply` on `steps.send.outcome == 'success'`, dropping outcomes when `send-once` returns `4` (`telegram_multichannel_cli.py:1079`). |
| H03 | **CONFIRMED** | P1 | both | `lordchrist-telegram-poster.yml` has identical gating in `historical-rich` (`historical_send`, lines `1149–1177`, `set -euo pipefail`) and `publish-next` `capture_outcome` (line `840`, exposed on SIGTERM/timeout). |
| H04 | **CONFIRMED** | P0 | both | `legendary-poet-illustrated-quiz.yml:43` sets `MAX_PUBLICATION_LAG_MINUTES: 720`. Real `borodino-mamluks` release raises `ValueError: max publication lag must be between 1 and 360 minutes` at `720`, succeeds at `360`. |
| H05 | **CONFIRMED** | P0 | both | `charnock_send` (`n=45`, `2026-11-06..2026-12-19`): lag `min=4.84h`, `p50=8.97h`, `p90=18.55h`, `max=21.70h`; **`0/45` fit 114-min MSK window** (`41` failure / `4` success). |
| H06 | **CONFIRMED** | P0 | `aa52647f` | `git diff 0fd98ad1..origin/main` confirms PR #1313 switches Charnock to V4 calendar while keeping identical 4 crons (`5 9`, `11 9`, `37 9`, `11 10 * * 2,5`), daily readback (`19 8 * * *`), and `12:05–13:59 MSK` window. |
| H07 | **CONFIRMED** | P1 | both | `scripts/lordchrist_charnock_reschedule.sh:74-78` runs `stage send` -> `persist` with no artifact upload or retry loop (unchanged in PR #1313). |
| H08 | **CONFIRMED** | P2 | both | `docs/operations/current-state.md` lags live `state/lordchrist-telegram` (`3e968706`: `quote-v6` is `30/30` published/verified, last `2026-12-18T09:59:48Z` msg `1661`). |
| H09 | **CONFIRMED** | P1 | both | 2-process repro: live holder `PID=2629` (mtime age `32s`) lost lock to attacker `PID=2630` (`('STOLE_LIVE_LOCK', 2630)`). Short-hold 2x15 control: exact `10/10/10`. |
| H10 | **CONFIRMED** | P1 | both | 3-process repro: `database` only -> `12` tables (`instagram_resumable_uploads` **absent**); `local_resumable` then `database` -> `13` tables (**present**); `alembic upgrade head` -> `14` tables (both **present**). |
| H11 | **CONFIRMED** | P1 | both | `lordchrist_shorts.py:1206` applies `retired_publication_ids` to all tracks (`dict.fromkeys`), `:1249-1255` builds a global `rglob` set. Empirical repro silently passed `{'victim-id'}` across unrelated track. `backlog.py:319` appends retired `unknown/may_exist` to `unknown_ids` before counting `retired`. |
| H12 | **PARTIAL** | P2 | both | Claim-only state (`claim.json` without `outcome.json`) is fail-closed and blocks until manual reconcile; not reproduced against live GitHub API. |
| H13 | **CONFIRMED** | P2 | both | `quote_v6.send` records `rejection.{code,retryable,retry_after_seconds}` and returns `6`, diverging from `telegram_transport.dispatch_prepared` resetting HTTP 429 & `ConnectError` to `pending`. |
| H14 | **DISPROVED** | NONE | both | Official GitHub Docs confirm `queue: max` is valid official syntax (up to 100 pending runs; incompatible only with `cancel-in-progress: true`). All 10 `lordchrist-telegram-publisher` workflows set `queue: max` + `cancel-in-progress: false`. |
| H15 | **CONFIRMED** | P1 | both | Mutation test replacing downstream `Archive`/`Persist` `if:` with `if: false` still passed `tests/test_workflow_provider_exit_status.py` (`5/5`, `rc=0`) on baseline. Patch 1 kills the mutant (`5 failed, 5 passed`, `rc=1`). |
| H16 | **DISPROVED** | NONE | `0fd98ad1` | All-import graph has 4 SCCs (`[12, 11, 2, 2]`), but top-level-only graph (excl. `TYPE_CHECKING`) has **1 SCC** (`editorial` <-> `editorial.youtube_copy_safe`). Fresh-process import of all 27 SCC modules: **`0 failures`**. |
| H17 | **CONFIRMED** | P2 | both | Local proxy mock proved default `httpx.Client` (`trust_env=True`) leaked `('http://api.example.invalid/bot123456:FAKE_SECRET_TOKEN/getMe', 'Bearer FAKE_TOKEN')`; `trust_env=False` blocked (`ConnectError`). |
| H18 | **CONFIRMED** | P2 | `0fd98ad1` | `env -i` pytest on `tests/test_lordchrist_quote_v6_live_publisher.py` failed collection: `ModuleNotFoundError: No module named 'scripts'` (`rc=2`). |
| H19 | **PARTIAL** | P1 | both | `telegram_historical_production.py:590` delegates `send` to `_core.main`; workflow `historical_send` uses `set -euo pipefail` gating `historical_archive`/`Apply` on `outcome == 'success'`. Mocked full `send` execution not run. |
| H20 | **CONFIRMED** | P2 | both | `lordchrist-release-backlog.yml` reported `27/27` `success` (`2026-11-22..2026-12-19`) while Charnock failed `41/45` scheduled runs (`0/45` in-window). |

## 3. Disproved Hypotheses Registry

- **H14 (`concurrency.queue: max` invalid):** Disproved via official GitHub Actions docs (`https://docs.github.com/actions/writing-workflows/choosing-what-your-workflow-does/control-the-concurrency-of-workflows-and-jobs`) and grep across `.github/workflows/*.yml` (`26` occurrences; all `10` `lordchrist-telegram-publisher` workflows use `queue: max` + `cancel-in-progress: false`).
- **H16 (import cycles cause runtime failures):** Disproved via top-level AST SCC extraction (`1` SCC, `editorial` <-> `editorial.youtube_copy_safe`) and 27 fresh-process imports (`0` failures). Note: structural coupling remains real — our initial draft of Patch 2 triggered a lazy-avoidable circular import via `vk.flood_control -> vk.lock -> vk.writer -> vk.flood_control`.

## 4. Five New Defect Classes Outside H01–H20

1. **NEW-1 (`P1`) — Global cross-track unverified retirement bleed (`lordchrist_shorts.py:1206,1249-1255`):** Any minimal `retirement.json` matching `schema_name`/`disposition`/`provider_retry_forbidden` anywhere under `state_root` suppresses `unknown/may_exist` entries sharing the same `publication_id` across **all** tracks without digest/intent/run_id verification.
2. **NEW-2 (`P1`) — `historical-rich` non-zero `send` drops outcome archive/apply (`lordchrist-telegram-poster.yml:1149-1177`):** `set -euo pipefail` with `steps.historical_send.outcome == 'success'` skips `historical_archive` and `Apply archived historical outcome`.
3. **NEW-3 (`P2`) — Fixed `.tmp` suffix collision & missing dir fsync (`telegram_state.py:108`, `telegram_multichannel_state.py:345`):** Concurrent writers in the same directory overwrite each other's temporary file prior to `os.replace()`.
4. **NEW-4 (`P2`) — `run.run_started_at` hides real queue/concurrency wait (`run=48923910607`):** Run-level `run_started_at == created_at` (`0.0s`), while `job.started_at - run.created_at` was **`6,251s` (`104.2 min`)** for a `13s` job.
5. **NEW-5 (`P2`) — Misaligned VK `state_ref` & stale statuses (`docs/operations/queue-lifecycle-registry-v1.json:251`):** `lord-god-vk-postponed-wave` (`platform: "vk"`) points `state_ref` to `state/lordchrist-telegram`; `quote-v6` remains `"active"` and `charnock-recovery-v3` `"blocked"`.

## 5. Scheduler Lag Decomposition (Max Available History)

| Workflow | `n` | Date Range | Lag Min | Lag p50 | Lag p90 | Lag Max | Conclusions | Window Fit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `charnock_send` (Tue/Fri) | 45 | `2026-11-06..2026-12-19` | `4.84h` | `8.97h` | `18.55h` | `21.70h` | `41` fail / `4` ok | **`0/45`** (114 min) |
| `charnock_daily_readback` | 53 | `2026-11-06..2026-12-19` | `5.89h` | `11.11h` | `20.41h` | `23.57h` | `43` fail / `10` ok | — |
| `quote_v6` | 169 | `2026-11-06..2026-12-19` | `0.02h` | `4.08h` | `10.00h` | `12.97h` | `14` fail / `155` ok | — |
| `release_backlog` | 27 | `2026-11-22..2026-12-19` | `1.10h` | `10.97h` | `17.24h` | `20.27h` | `27` ok | — |

Longest observed run-to-job queue hold: Charnock `run=48923910607` (`created=03:14:16Z`, `job.started_at=04:58:27Z`, `job.completed_at=04:58:40Z` -> **`6,251s` wait, `13s` runtime**).

## 6. Three Minimal Experimental Patches (Isolated Sandbox, RED/GREEN/REGRESSION/SELF-ATTACK)

| Patch | File | Covers | RED (`0fd98ad1`) | GREEN (patched) | Regression Pytest | `git apply --check` |
| --- | --- | --- | --- | --- | --- | --- |
| **PATCH-1** | `patches/01-workflow-outcome-and-lag.patch` | H01, H02, H04, H15 | `rc=1` (4 gates `False`, `lag=720` crash) | `rc=0` (4 gates `True`, `lag=360` OK) | `10/10` passed | `0fd98ad1` OK, `aa52647f` OK |
| **PATCH-2** | `patches/02-vk-flood-control-lock-pid-liveness.patch` | H09 | `rc=1` (live lock stolen `>30s`; dead lock `TimeoutError`) | `rc=0` (`live=BLOCKED`, `dead=RECOVERED`, `foreign=BLOCKED_FOREIGN`, `empty=BLOCKED_EMPTY`, stress `10/10/10`) | `28/28` passed | `0fd98ad1` OK, `aa52647f` OK |
| **PATCH-3** | `patches/03-shorts-retirement-cross-track-scope.patch` | H11, NEW-1 | `rc=1` (`cross_track=BLEED_PASSED`) | `rc=0` (`cross_track=BLOCKED`, `own_track_neg_ctrl=['shared-id']`) | `10/10` test files passed | `0fd98ad1` OK, `aa52647f` OK |

### Honest Self-Attack Findings on Own Patches
- **PATCH-1:** Verified missing outcome file after non-zero send fails closed (`rc=4`, `"Durable intent remains blocking; do not retry."`). Mutation test (`if: false` on Archive/Persist) is now **killed** (`5 failed, 5 passed`, `rc=1`). Residual risk: if GitHub kills the `send` step via timeout/SIGTERM before writing `$GITHUB_OUTPUT`, downstream steps still skip (intent remains blocking fail-closed).
- **PATCH-2:** Initial draft put `from video_channel_manager.platforms.vk.lock import _pid_is_running` at module top level, which caused a real circular `ImportError` (`flood_control -> lock -> writer -> flood_control`). Resolved with a lazy import inside `_is_reclaimable_stale_lock()`. Residual risk: Windows `kernel32` path not live-tested on Linux.
- **PATCH-3:** An initial stricter version enforcing full `GenericPublicationLedger` + `load_lordchrist_research_retirement()` inside `_retired_publication_id()` **failed 2 existing tests** using minimal synthetic fixtures (`test_state_root_discovers_all_tracks_and_honors_exact_retirement`, `test_lordchrist_shorts_cli_lifecycle_and_probe_helpers`). We intentionally shipped minimal per-track scoping so all `10` test files pass, and explicitly flag full digest/intent verification as a follow-up requiring those 2 fixtures to be updated.

## 7. Residual Risks & Recommended Integration Order

1. **PATCH-1 (`P0`)** — immediately stops silent outcome loss in Quote V6 and Legendary Poet and fixes the `720 > 360` crash.
2. **PATCH-3 (`P1`)** — stops cross-track retirement bleed; follow up with strict `load_lordchrist_research_retirement()` + test fixture update.
3. **PATCH-2 (`P1`)** — stops live VK flood-control lock theft.
4. **Separate PRs:**
   - Charnock cron/window redesign (PR #1313 did **not** resolve the `0/45` window mismatch).
   - `lordchrist-telegram-poster.yml` `historical-rich` outcome gating (`NEW-2`).
   - Register `InstagramResumableUploadEntity` in `persistence/models.py` (`H10`).
   - Fix `lordchrist_telegraph_backlog.py:319` `unknown_ids` ordering and `queue-lifecycle-registry-v1.json` (`H11`, `NEW-5`).
   - Add `pythonpath = ["."]` (or install `scripts`) for clean-env pytest (`H18`).
   - Audit remaining `16` `httpx.Client` calls without `trust_env=False` (`H17`).

## 8. Exact Reproduction Commands

```bash
# Verify all 3 patches apply cleanly to HEAD (and to origin/main)
git apply --check docs/audits/vcm-omega-2/patches/01-workflow-outcome-and-lag.patch
git apply --check docs/audits/vcm-omega-2/patches/02-vk-flood-control-lock-pid-liveness.patch
git apply --check docs/audits/vcm-omega-2/patches/03-shorts-retirement-cross-track-scope.patch

# H04: real release 720 vs 360
/tmp/vcm-audit-venv/bin/python -c "from datetime import UTC,datetime; from pathlib import Path; from video_channel_manager.telegram_multichannel_release import load_release; from video_channel_manager.telegram_publication_freshness import publication_freshness; r=load_release(Path('content/telegram/legendary-poet/quiz/borodino-mamluks/release.json')); print(publication_freshness(r,r.items[0].publication_id,now=datetime.now(tz=UTC),max_lag_minutes=720))"

# H18: clean-env pytest failure
env -i PATH="/tmp/vcm-audit-venv/bin:/usr/bin:/bin" HOME=/tmp /tmp/vcm-audit-venv/bin/pytest -q tests/test_lordchrist_quote_v6_live_publisher.py
```

## 9. Inaccessible Areas

- GitHub Actions ZIP logs (`results-receiver.actions.githubusercontent.com` EOF in sandbox); job metadata inspected via `/actions/runs/<id>/jobs` API.
- Live provider credentials and real Telegram/VK/YouTube/Instagram publishing endpoints (strictly read-only audit).
- `state/legendary-poet-telegram` branch (`HTTP 404`).
- Windows `kernel32` live PID probing path (audited on Linux sandbox).
