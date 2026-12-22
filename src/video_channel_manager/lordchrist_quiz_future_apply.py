"""Provider-free, protected reconciliation of an exact future QUIZ outcome."""

from __future__ import annotations

import os
import re
from pathlib import Path

from video_channel_manager import lordchrist_quiz as quiz
from video_channel_manager.lordchrist_quiz_future_recovery import (
    fetch_verified_future_outcome,
    verify_protected_future_claim,
)
from video_channel_manager.lordchrist_quiz_receiver import _commit_paths, _push_exact_state
from video_channel_manager.telegram_dispatch_claim import dispatch_state_paths
from video_channel_manager.telegram_evidence import parse_evidence
from video_channel_manager.telegram_multichannel_cli import _remote_state_head, _require_state_origin, _state_git
from video_channel_manager.telegram_multichannel_outcome import GenericProviderOutcome, apply_provider_outcome
from video_channel_manager.telegram_multichannel_state import GenericDispatchEnvelope, load_ledger, save_ledger


def recover_future_quiz(
    *,
    series_id: str,
    publication_id: str,
    source_run_id: str,
    source_run_attempt: str,
    confirm: str,
    state_checkout: Path,
    token: str,
) -> GenericProviderOutcome:
    """Apply a proved archived outcome once; the caller holds the shared lock.

    No Telegram calls or approval lookup occur. Protected claim, still-live
    intent, GitHub run and digest-bound archive must all match exactly. A failed
    push or missing artifact requires inspection, never a provider resend.
    """
    if confirm != f"RECOVER-LORDCHRIST-QUIZ:{source_run_id}:{source_run_attempt}:{publication_id}":
        raise ValueError("future quiz recovery confirmation does not match exact source")
    if not re.fullmatch(r"lordchrist-quiz-series-(?:0[5-9]|[1-9][0-9])", series_id):
        raise ValueError("future quiz recovery requires an exact future series")
    runtime = Path.cwd().resolve()
    if Path(_state_git(runtime, "rev-parse", "--show-toplevel")).resolve() != runtime:
        raise ValueError("future quiz recovery runtime must be the Git root")
    _require_state_origin(runtime)
    if _state_git(runtime, "status", "--porcelain=v1", "--untracked-files=no"):
        raise ValueError("future quiz recovery runtime has tracked changes")
    current = _state_git(runtime, "rev-parse", "HEAD")
    if not re.fullmatch(r"[0-9a-f]{40}", current) or _remote_state_head(runtime, "main") != current:
        raise ValueError("future quiz recovery requires exact current main")
    root = state_checkout.absolute()
    ledger_probe = root / quiz.series_ledger_relative_path(series_id)
    v2_runtime_path = quiz.series_v2_runtime_path(series_id)
    if (
        ledger_probe.is_file()
        and not ledger_probe.is_symlink()
        and v2_runtime_path.is_file()
        and not v2_runtime_path.is_symlink()
        and quiz._parse_quiz_ledger(ledger_probe.read_bytes()).release_id == f"{series_id}-v2"
    ):
        _, release = quiz._load_series_bundle(series_id, release_version=2)
    else:
        _, release = quiz._load_series_bundle(series_id)
    ledger_rel, evidence_rel = dispatch_state_paths(
        release.project_key,
        "state/lordchrist-telegram",
        release.release_id,
        publication_id,
        source_run_id,
        source_run_attempt,
    )
    if release.release_id not in {f"{series_id}-v1", f"{series_id}-v2"}:
        raise ValueError("future quiz recovery release differs from requested series")
    dispatch_path = root / evidence_rel / "dispatch.json"
    if dispatch_path.resolve() != dispatch_path or not dispatch_path.is_file():
        raise ValueError("future quiz recovery dispatch is missing or redirected")
    dispatch = GenericDispatchEnvelope.model_validate(parse_evidence(dispatch_path.read_text(encoding="utf-8")))
    if (
        dispatch.publication_id != publication_id
        or dispatch.workflow_run_id != source_run_id
        or dispatch.workflow_run_attempt != source_run_attempt
    ):
        raise ValueError("future quiz recovery dispatch differs from exact request")
    base, claim_commit = verify_protected_future_claim(state_checkout=root, release=release, dispatch=dispatch)
    proof, outcome = fetch_verified_future_outcome(
        dispatch=dispatch, source_run_id=source_run_id, source_run_attempt=source_run_attempt, token=token
    )
    if outcome.provider_effect not in {"verified", "may_exist"}:
        raise ValueError("future quiz recovery cannot reopen a dispatch for replay")
    if _remote_state_head(runtime, "main") != current:
        raise ValueError("main advanced during future quiz recovery")
    if verify_protected_future_claim(state_checkout=root, release=release, dispatch=dispatch) != (base, claim_commit):
        raise ValueError("protected state advanced during future quiz recovery")
    ledger_path = root / ledger_rel
    ledger = load_ledger(ledger_path, release)
    apply_provider_outcome(ledger, dispatch, outcome)
    evidence = root / evidence_rel
    proof_path, result_path = evidence / "outcome-recovery-proof.json", evidence / "outcome.json"
    for path, document in ((proof_path, proof), (result_path, outcome)):
        if path.resolve() != path:
            raise ValueError("future quiz recovery output is redirected")
        try:
            with path.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(document.model_dump_json(indent=2) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        except FileExistsError as exc:
            raise ValueError("future quiz recovery evidence already exists") from exc
    save_ledger(ledger_path, ledger)
    commit = _commit_paths(
        root, f"Recover future quiz outcome {source_run_id}/{source_run_attempt}", ledger_path, proof_path, result_path
    )
    if _state_git(root, "rev-parse", "HEAD^") != base:
        raise ValueError("future quiz recovery parent changed; inspect without replay")
    _push_exact_state(root, commit)
    return outcome


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Reconcile a proved future quiz outcome without provider access")
    for flag in ("series-id", "publication-id", "source-run-id", "source-run-attempt", "confirm"):
        parser.add_argument(f"--{flag}", required=True)
    parser.add_argument("--state-checkout", type=Path, required=True)
    args = parser.parse_args(argv)
    outcome = recover_future_quiz(
        series_id=args.series_id,
        publication_id=args.publication_id,
        source_run_id=args.source_run_id,
        source_run_attempt=args.source_run_attempt,
        confirm=args.confirm,
        state_checkout=args.state_checkout,
        token=os.environ.get("GITHUB_TOKEN", ""),
    )
    print(json.dumps({"publication_id": outcome.publication_id, "provider_effect": outcome.provider_effect}))
    return 0 if outcome.provider_effect == "verified" else 4


if __name__ == "__main__":
    raise SystemExit(main())
