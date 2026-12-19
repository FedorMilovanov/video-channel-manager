# VCM OMEGA II / III — Tracked Audit & Certification Package (`VCM VERITAS / a0915097`)

This directory persists all OMEGA II audit evidence, experimental reference patches, live GitHub/state snapshots, and reproducible OMEGA III verification & mutation-certification harnesses directly inside tracked Git (`docs/audits/2026-12-19-omega-ii/`), safe from sandbox resets and `scripts/module_disposition.py` reachability scans (`NOT_EVIDENCE_PREFIXES`).

## Contents

- `defect-registry.json`: Machine-readable registry of all 23 hypotheses (`H01`–`H20`, `E01`–`E03`), verdicts, severity, `aa52647f` locations, and agent ownership.
- `proof-registry.json`: Registry linking each defect to reproducible proofs, live measurements, and reference diffs.
- `scheduler-lag-2026-summary.json`: Live GitHub Actions `event=schedule` measurement across 713 runs (`250` cron-matched; `p50=380.43m`, `82.4% > 115m`; Charnock `53/53 > 115m`).
- `live-state-reconciliation.json`: Snapshot of `state/lordchrist-telegram@3e968706`, `state/milovi-cake-telegram@8a5bea9f`, and `state/svodka-telegram@b7c06009`.
- `patches/`: Reference patches verified against `aa52647f` (`git apply --check`, `pytest`, `ruff`, `mypy`) and handed off to their respective owners without creating competing production edits:
  - `patch-1-legendary-poet-quiz.diff` (`H02` + `H04`, owner: **AXIOM `e84301e6`**)
  - `patch-2-vk-flood-control-lock.diff` (`H09`, owner: **FORTIS `251c92ad`**)
  - `patch-3-charnock-receipt-durability.diff` (`H07`, owner: **FORTIS `251c92ad`**)
- `reproduce_omega_ii_audit.py`: Non-destructive reproducibility runner for `H04`, `H10`, `H13`, and `patch-1..3` applicability.
- `run_mutation_certification.py`: Isolated 12-mutation safety certification harness (`4/12` killed by baseline suite, `12/12` killed with `tests/test_omega_iii_veritas_certification.py`).
- `certification-log.txt`: Captured pre/post certification outputs on `aa52647f`.

## Multi-Agent Ownership Matrix (OMEGA III)

| Agent | Branch | Owned Scope |
|---|---|---|
| **AXIOM** (`e84301e6`) | `arena/e84301e6-video-channel-manager` | `H02`, `H03`, `H04`, `H12`, `E01` (outcome preservation, lag alignment, reconcile gaps) |
| **FORTIS** (`251c92ad`) | `arena/251c92ad-video-channel-manager` | `H07`, `H08`, `H09`, `H13`, `H17`, `E02` (VK lock PID/nonce, Charnock receipt durability, HTTP/transport hardening) |
| **VERITAS** (`a0915097`) | `arena/a0915097-video-channel-manager` | Tracked OMEGA II/III persistence, mutation-killer & contract tests (`tests/test_omega_iii_veritas_certification.py`), independent verification of AXIOM/FORTIS PRs, cross-report contradiction resolution |
| **CHRONOS** | Operations / state | `H01`, `H05`, `H06`, `H11`, `H15` (Charnock window policy, state/* reconciliation, `current-state.md`) |

## Contradiction-Check Protocol (for OMEGA III Cross-Agent Review)

Once AXIOM (`e84301e6`) and FORTIS (`251c92ad`) publish branches/PRs, VERITAS re-runs `reproduce_omega_ii_audit.py`, `run_mutation_certification.py`, and targeted PR checks to verify:
1. No duplicate/competing patches for `H02`/`H04`/`H07`/`H09`.
2. Zero regressions across `ruff`, `mypy`, and full `pytest` (`PYTHONPATH=src:.`).
3. Every reported RED -> GREEN -> Negative Control -> Regression -> Safe-Recovery claim is reproducible on the exact PR commit.
