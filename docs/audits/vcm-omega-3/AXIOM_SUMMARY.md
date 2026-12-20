# VCM OMEGA III — AXIOM (`e84301e6`) Production Remediation & Handoff

**Branch:** `arena/e84301e6-video-channel-manager` (branched from `0fd98ad1fc3ee7ab91d968da440d6dbdaece1c6f`)  
**Synced against `origin/main`:** `aa52647f8b7feaa909e11a613d8d62b150488ed4` (PR #1313, CI `50534522817` `success`)  
**Overlap check:** `0` files overlapping PR #1313; `0` files overlapping open draft PR #1311.

## 1. Preserved OMEGA II Artifacts (Tracked in Git)
- `docs/audits/vcm-omega-2/REPORT.md` — full qualification audit report (`H01–H20`, disproved registry, 5 new defect classes, scheduler lag decomposition, self-attacks)
- `docs/audits/vcm-omega-2/registry.json` — machine-readable JSON registry
- `docs/audits/vcm-omega-2/patches/01-workflow-outcome-and-lag.patch` — superseded by AXIOM production commit below
- `docs/audits/vcm-omega-2/patches/02-vk-flood-control-lock-pid-liveness.patch` — **handed off untouched to FORTIS (`251c92ad`)**; do NOT duplicate
- `docs/audits/vcm-omega-2/patches/03-shorts-retirement-cross-track-scope.patch` — superseded by AXIOM production commit below

## 2. AXIOM Production Fixes Applied (9 files, `+197 / -23`)

| Defect | Files Changed | Fix |
| --- | --- | --- |
| **H01** (`P0`): Quote V6 drops `Archive`/`Persist` on non-zero `send` exit (`6`) | `.github/workflows/lordchrist-quote-v6-publisher.yml`, `tests/test_lordchrist_quote_v6_live_publisher.py` | Gate `Archive` and `Persist` on `${{ !cancelled() && steps.send.outputs.result != '' }}`; fail closed (`exit 4`) if `.runtime/lordchrist-v6-outcome.json` is missing; update 2 legacy test assertions (`:230`, `:577`) that previously codified `steps.send.outcome == 'success'`. |
| **H02, H04** (`P0`): Legendary Poet drops `Archive`/`Apply` on non-zero `send-once` exit (`4`) and sets `MAX_PUBLICATION_LAG_MINUTES: 720` (`> 360` cap) | `.github/workflows/legendary-poet-illustrated-quiz.yml` | Gate `Archive` and `Apply` on `${{ !cancelled() && steps.send.outputs.exit_code != '' }}`; set `MAX_PUBLICATION_LAG_MINUTES: 360`. |
| **H03, NEW-2, H19** (`P1`): Historical Rich `historical_send` lacks `set +e` status capture; `historical_archive`/`Apply` gated on `outcome == 'success'` and `historical_archive.outcome == 'success'` | `.github/workflows/lordchrist-telegram-poster.yml` | Capture `exit_code=$status` and re-raise non-zero status; gate `historical_archive` and `Apply archived historical outcome` on `${{ !cancelled() && steps.historical_send.outputs.exit_code != '' }}`; fail closed (`exit 4`) if `$HISTORICAL_OUTCOME_PATH` is missing. |
| **H11, NEW-1** (`P1`): Cross-track retirement bleed in `lordchrist_shorts.py` | `src/video_channel_manager/lordchrist_shorts.py`, `tests/test_lordchrist_shorts.py` | Replace global `dict.fromkeys(tracks, retired_publication_ids)` and global `rglob` retirement set with strict per-track sibling scoping (`ledger{i+1}` and `(path.parent / "publication-ledger.json")`). |
| **H11** (`P1`): Retired `unknown/may_exist` falsely appended to `unknown_ids` | `scripts/lordchrist_telegraph_backlog.py`, `tests/test_lordchrist_telegraph_backlog.py` | Handle `pid in retired_publication_ids and state == "unknown" and effect == "may_exist"` before `unknown_ids.append(pid)` with `continue`. |
| **H15** (`P1`): Weak regression test allowed broken downstream `if:` gates | `tests/test_workflow_provider_exit_status.py` | Add `historical_send` to `PROVIDER_STEPS`; assert all 6 downstream outcome steps use `outputs.<key> != ''` + `!cancelled()` (never `outcome == 'success'`); assert `MAX_PUBLICATION_LAG_MINUTES` satisfies `1..360` on the real `borodino-mamluks` release. |

## 3. Verification Evidence (Tracked Logs)
- `docs/audits/vcm-omega-3/axiom-pytest-affected.log`: **518 / 518 passed** (`PYTEST_RC=0`) across 27 affected test files.
- `docs/audits/vcm-omega-3/axiom-verification.log`:
  - Safe recovery: Quote V6 missing outcome `rc=4`; Historical Rich missing outcome `rc=4`.
  - Shell contract: `historical_send` preserves `exit_code=0` (`rc=0`) and `exit_code=6` (`rc=6`, no silent swallow).
  - Mutation score: **6 / 6 mutants killed (100%)** (`qv6_archive_if_false`, `qv6_archive_outcome_success`, `lp_archive_if_false`, `lp_lag_720`, `hist_archive_if_false`, `hist_send_swallow`).
  - Negative control: `max_lag_minutes=720` still raises `ValueError: max publication lag must be between 1 and 360 minutes`; `360` succeeds.
- `ruff check` on all 6 modified Python files: **All checks passed!**
- YAML parse check on all 3 modified workflows: **YAML OK**.

## 4. Explicit Residual Scope / Handoffs
- **Completed in AXIOM Pass 2:**
  - **Strict `retirement.json` verification (`H11`, `NEW-1`):** `lordchrist_shorts._retired_publication_id()` now verifies the sibling `publication-ledger.json` via `GenericPublicationLedger.model_validate()` + `load_lordchrist_research_retirement()`. Verified read-only against **live `state/lordchrist-telegram`** `research-v2/` (`5 entries, retired_present=True`). Stub/forged `retirement.json` rejected fail-closed even inside `research-v2/`. Updated 2 synthetic fixtures (`tests/test_lordchrist_shorts.py`, `tests/test_lordchrist_shorts_backlog.py`) to the canonical Issue #286 record.
  - **`publish-next :: capture_outcome` (`H03` residual edge):** `.github/workflows/lordchrist-telegram-poster.yml:840` switched from `steps.send.outcome == 'success'` to `steps.send.outputs.exit_code != ''` with `!cancelled()`. Mutant reverting it is **killed** (`1 failed, 14 passed`).
  - **Instagram table import-order bug (`H10`):** `Database.create_schema()` now imports `video_channel_manager.instagram.local_resumable` before `Base.metadata.create_all()`. Proven in fresh-subprocess regression test (`tests/test_database.py`).
  - **Clean-environment pytest (`H18`):** Added `pythonpath = ["."]` under `[tool.pytest.ini_options]` in `pyproject.toml`. Proven via `env -i` pytest (`499 / 499` passed, `PYTEST_RC=0`, log: `docs/audits/vcm-omega-3/axiom-pytest-pass2.log`).
- **Completed in AXIOM Pass 3:**
  - **Atomic unique temp files & dir fsync (`NEW-3`):** `telegram_state.save_ledger()` and `telegram_multichannel_state.save_ledger()` now use `tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False)` + `os.fsync` + `os.replace` + cleanup on error + best-effort directory `fsync`. Proven under 8-thread concurrency (`32` writes, zero stray `.tmp` files).
  - **Proxy environment hardening (`H17`, non-VK scope):** Added `trust_env=False` in `cli/instagram_production.py:230` and `telegram_historical_media.py:420` (left `instagram/production.py:699` untouched where ambient proxy may be intentional when `meta_proxy_url is None`, and left `platforms/vk/milovi_gap_thumbnail_evidence.py:480` untouched for **FORTIS**).
  - **CI parity:** Ran `ruff format` on `tests/test_lordchrist_shorts.py` and `tests/test_workflow_provider_exit_status.py`; verified `ruff check` (`All checks passed!`), `ruff format --check` (`15 files already formatted`), `mypy` (`Success: no issues found in 6 source files`), and `test_module_disposition.py` (`7/7`). Clean `env -i` pytest (`docs/audits/vcm-omega-3/axiom-pytest-pass3.log`): **`199 / 199` passed**.
  - **Explicitly held out:** `H13` (`telegram_transport.py` 429 retry semantics) held untouched per open owner decision **Issue #1308**; `H08` (`docs/operations/current-state.md`) held untouched to preserve `0` conflicts with PR #1313.
- **Completed in AXIOM Pass 4 (Full-Repo CI Qualification & Digest Pin Fix):**
  - **Wave executor digest pin (`scripts/wave-executors.json:1569`):** Full-repo pytest (`env -i`) caught the **1** stale SHA-256 pin across all **7,392** executed tests (`scripts/lordchrist_telegraph_backlog.py`: `d28ccc93...` -> `eb52aee2...`). Updated and re-verified `tests/test_wave_executor_inventory.py` (**8/8 passed**).
  - **Full-repository CI parity:** `ruff check . --output-format=concise` (**All checks passed!**), `ruff format --check .` (**1596 files already formatted**), `mypy src --show-error-codes` (**Success: no issues found in 354 source files**), `git merge-tree` vs `origin/main` (`aa52647f`): **0 conflicts**.
  - **Full-repo pytest log:** `docs/audits/vcm-omega-3/axiom-pytest-full.log` (`7,391 passed, 7 skipped, 1 failed` — sole failure was `test_wave_executor_inventory.py`, fixed immediately above).
  - **Reconciliation vs VERITAS PR #1314 (`patch-1-legendary-poet-quiz.diff`):** Both fix `MAX_PUBLICATION_LAG_MINUTES: 720 -> 360` and unblock `Archive`/`Apply` on non-zero `send`. `VERITAS` returns `exit 0` from `send` when `outcome.json` exists and defers failing to `Apply`; `AXIOM` keeps `send` failing non-zero (`[[ "$status" == "0" ]] || exit "$status"`) while gating `Archive`/`Apply` on `!cancelled() && steps.send.outputs.exit_code != ''`, so `send` stays red even if `upload-artifact` or `Apply` breaks AND satisfies `test_workflow_provider_exit_status.py`.
- **VERITAS (`a0915097` / PR #1314):** PR #1314 is **10/10 CI green**; zero file overlap with `arena/e84301e6-video-channel-manager` (`0` files). Ready for cross-verification.
- **FORTIS (`251c92ad`):** Reference patch for `VkFloodControlGate._mutation_lock` (`H09`) is preserved at `docs/audits/vcm-omega-2/patches/02-vk-flood-control-lock-pid-liveness.patch` (note: use lazy import of `_pid_is_running` to avoid circular import via `vk.writer`). Charnock (`H05`–`H07`) remains untouched for coordination with **CHRONOS**.
- **PR status:** No PR opened automatically pending coordinator/owner authorization; branch is clean, pushed to `origin`, and ready for PR creation & independent review.
