"""Serialized future QUIZ receiver using the existing protected Telegram writer.

The workflow must hold ``lordchrist-telegram-publisher`` for the entire call.
The live editorial HOLD is deliberately not bypassed by this module.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from video_channel_manager import lordchrist_quiz as quiz
from video_channel_manager.lordchrist_quiz_preflight import (
    _SHA,
    preflight_future_quiz,
    require_tracked_future_source,
    resolve_activation_path,
    verify_preflight_intent_binding,
    verify_quiz_state_checkout,
)
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_dispatch_claim import dispatch_state_paths
from video_channel_manager.telegram_editorial_hold import (
    SEQUENTIAL_ROLLOUT_SERIES_IDS,
    QuizRolloutExecution,
    require_execution_not_held,
)
from video_channel_manager.telegram_multichannel_cli import (
    _preflight_release_target,
    _remote_state_head,
    _require_state_origin,
    _send_persisted_once,
    _state_git,
    _write_model,
)
from video_channel_manager.telegram_multichannel_outcome import GenericProviderOutcome, apply_provider_outcome
from video_channel_manager.telegram_multichannel_state import (
    GenericDispatchMode,
    load_ledger,
    prepare_next,
    save_ledger,
)
from video_channel_manager.telegram_publication_freshness import (
    next_publication_freshness,
    skip_expired_pending_by_freshness,
)


def _now() -> datetime:
    return datetime.now(UTC)


def _commit_paths(root: Path, message: str, *paths: Path) -> str:
    relatives = [p.relative_to(root).as_posix() for p in paths]
    _state_git(root, "add", "--", *relatives)
    _state_git(
        root,
        "-c",
        "user.name=lordchrist-quiz[bot]",
        "-c",
        "user.email=lordchrist-quiz@users.noreply.github.com",
        "commit",
        "--no-gpg-sign",
        "-m",
        message,
        "--",
        *relatives,
    )
    return _state_git(root, "rev-parse", "HEAD")


def _push_exact_state(root: Path, expected: str) -> None:
    _state_git(root, "push", "origin", "HEAD:refs/heads/state/lordchrist-telegram")
    if _remote_state_head(root, "state/lordchrist-telegram") != expected:
        raise ValueError("quiz state push witness differs; reconcile without replay")


def dispatch_future_quiz(
    *,
    series_id: str,
    publication_id: str,
    release_digest: str,
    source_main_sha: str,
    confirm: str,
    state_checkout: Path,
    run_id: str,
    run_attempt: str,
    workflow_sha: str,
    outcome_path: Path,
    dispatch_mode: GenericDispatchMode = "manual",
    recover_stale_predecessors: bool = False,
) -> GenericProviderOutcome:
    """Send at most once after exact preflight and durable protected intent.

    Call only under the shared workflow lock. Any failure after the intent is
    committed is recovery-only, not permission to retry. No remote editorial
    review is fetched after intent persistence. HOLD remains in force.

    ``recover_stale_predecessors`` is an explicit manual opt-in: only
    deadline-expired strict-next predecessors are marked skipped, and that
    mutation persists solely together with a successfully prepared exact
    intent for the requested publication.
    """
    runtime = Path.cwd().resolve()
    if Path(_state_git(runtime, "rev-parse", "--show-toplevel")).resolve() != runtime:
        raise ValueError("quiz receiver runtime must be the Git root")
    _require_state_origin(runtime)
    if _state_git(runtime, "status", "--porcelain=v1", "--untracked-files=no"):
        raise ValueError("quiz receiver runtime has tracked changes")
    current = _state_git(runtime, "rev-parse", "HEAD")
    if not _SHA.fullmatch(current) or source_main_sha != current or _remote_state_head(runtime, "main") != current:
        raise ValueError("quiz receiver runtime is not exact current main")
    root = state_checkout.absolute()
    resolved_activation = resolve_activation_path(runtime=runtime, state_checkout=root)
    require_tracked_future_source(runtime, series_id, resolved_activation, root)
    base = verify_quiz_state_checkout(root, series_id)
    proof = preflight_future_quiz(
        series_id=series_id,
        publication_id=publication_id,
        release_digest=release_digest,
        source_main_sha=source_main_sha,
        verified_main_sha=current,
        confirm=confirm,
        activation_path=resolved_activation,
        state_checkout=root,
        now=_now(),
        recover_stale_predecessors=recover_stale_predecessors,
    )
    v2_runtime_path = quiz.series_v2_runtime_path(series_id)
    if (
        v2_runtime_path.is_file()
        and not v2_runtime_path.is_symlink()
        and quiz.load_quiz_release(v2_runtime_path).digest == proof.release_digest
    ):
        _, release = quiz._load_series_bundle(series_id, release_version=2)
    else:
        _, release = quiz._load_series_bundle(series_id)
    if release.digest != proof.release_digest or release.release_id not in {f"{series_id}-v1", f"{series_id}-v2"}:
        raise ValueError("quiz release changed after preflight")
    quiz_execution = None
    if series_id in SEQUENTIAL_ROLLOUT_SERIES_IDS:
        if release.release_id != f"{series_id}-v1":
            raise ValueError("sequential S06/S07 execution requires the exact v1 release")
        quiz_execution = QuizRolloutExecution(
            series_id=series_id,
            release_digest=release_digest,
            activation_path=resolved_activation,
            state_checkout=root,
        )
        require_execution_not_held(release, quiz_execution=quiz_execution)
    else:
        require_execution_not_held(release)
    profile = load_channel_profile(quiz.PROFILE_PATH)
    target = _preflight_release_target(profile, release, quiz.BINDING_PATH)
    if outcome_path.exists() or outcome_path.is_symlink() or outcome_path.resolve().is_relative_to(root):
        raise ValueError("quiz outcome must be a new file outside protected state")
    if _remote_state_head(runtime, "main") != current or verify_quiz_state_checkout(root, series_id) != base:
        raise ValueError("quiz main or protected state advanced after preflight")
    ledger_rel, evidence_rel = dispatch_state_paths(
        profile.project_key,
        profile.state_branch,
        release.release_id,
        publication_id,
        run_id,
        run_attempt,
    )
    ledger_path = root / ledger_rel
    evidence = root / evidence_rel
    if ledger_rel.as_posix() != quiz.series_ledger_relative_path(series_id) or ledger_path.resolve() != ledger_path:
        raise ValueError("quiz receiver requires the canonical ledger")
    relative = ledger_rel.as_posix()
    if _state_git(root, "ls-files", "-v", "--", relative) != f"H {relative}":
        raise ValueError("quiz receiver requires the normally tracked protected ledger")
    if evidence.resolve() != evidence or evidence.exists() or evidence.is_symlink():
        raise ValueError("quiz dispatch evidence already exists or is redirected")
    ledger = load_ledger(ledger_path, release)
    now = _now()
    due = next_publication_freshness(
        release,
        ledger,
        now=now,
        max_lag_minutes=360,
        expected_publication_id=publication_id if recover_stale_predecessors else None,
        recover_stale_predecessors=recover_stale_predecessors,
    )
    if not due.eligible or due.publication_id != publication_id:
        raise ValueError("quiz slot is no longer fresh strict-next")
    if recover_stale_predecessors:
        if quiz_execution is None:
            skip_expired_pending_by_freshness(release, ledger, now=now, max_lag_minutes=360)
        else:
            skip_expired_pending_by_freshness(
                release, ledger, now=now, max_lag_minutes=360, quiz_execution=quiz_execution
            )
    if quiz_execution is None:
        prepared = prepare_next(
            profile,
            release,
            ledger,
            run_id=run_id,
            run_attempt=run_attempt,
            github_sha=current,
            github_workflow_sha=workflow_sha,
            mode=dispatch_mode,
            target=target,
            expected_publication_id=publication_id if dispatch_mode == "manual" else None,
            now=now,
        )
    else:
        prepared = prepare_next(
            profile,
            release,
            ledger,
            run_id=run_id,
            run_attempt=run_attempt,
            github_sha=current,
            github_workflow_sha=workflow_sha,
            mode=dispatch_mode,
            target=target,
            expected_publication_id=publication_id if dispatch_mode == "manual" else None,
            now=now,
            quiz_execution=quiz_execution,
        )
    if prepared.envelope is None:
        raise ValueError(f"quiz intent was not prepared: {prepared.reason}")
    envelope = prepared.envelope
    if envelope.publication_id != publication_id:
        raise ValueError("prepared quiz slot differs from exact preflight publication_id")
    verify_preflight_intent_binding(proof, release, ledger, envelope)
    evidence.mkdir(parents=True, exist_ok=False)
    dispatch_path = evidence / "dispatch.json"
    target_path = evidence / "target-proof.json"
    _write_model(dispatch_path, envelope)
    _write_model(target_path, target)
    save_ledger(ledger_path, ledger)
    commit = _commit_paths(
        root, f"Record future quiz intent {run_id}/{run_attempt}", ledger_path, dispatch_path, target_path
    )
    if _state_git(root, "rev-parse", "HEAD^") != base:
        raise ValueError("quiz intent commit parent changed; reconcile without replay")
    _push_exact_state(root, commit)
    verify_preflight_intent_binding(proof, release, load_ledger(ledger_path, release), envelope)
    if _remote_state_head(runtime, "main") != current:
        raise ValueError("main advanced after quiz intent; reconcile without replay")
    if quiz_execution is None:
        outcome = _send_persisted_once(profile, release, ledger_path, envelope, outcome_path)
    else:
        outcome = _send_persisted_once(
            profile, release, ledger_path, envelope, outcome_path, quiz_execution=quiz_execution
        )
    # The protected claim has already won before the adapter; a lost outcome or
    # failed state push is an incident, not permission for another provider call.
    ledger = load_ledger(ledger_path, release)
    apply_provider_outcome(ledger, envelope, outcome)
    save_ledger(ledger_path, ledger)
    recorded = evidence / "outcome.json"
    if recorded.exists() or recorded.is_symlink():
        raise ValueError("quiz outcome evidence already exists; reconcile without replay")
    _write_model(recorded, outcome)
    outcome_commit = _commit_paths(root, f"Record future quiz outcome {run_id}/{run_attempt}", ledger_path, recorded)
    _push_exact_state(root, outcome_commit)
    return outcome


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Exact protected future LordChrist QUIZ receiver")
    for flag in (
        "series-id",
        "publication-id",
        "release-digest",
        "source-main-sha",
        "confirm",
        "run-id",
        "run-attempt",
        "workflow-sha",
    ):
        parser.add_argument(f"--{flag}", required=True)
    parser.add_argument("--state-checkout", required=True, type=Path)
    parser.add_argument("--outcome", required=True, type=Path)
    parser.add_argument("--dispatch-mode", choices=("manual", "scheduled"), default="manual")
    parser.add_argument("--recover-stale-predecessors", action="store_true")
    args = parser.parse_args(argv)
    outcome = dispatch_future_quiz(
        series_id=args.series_id,
        publication_id=args.publication_id,
        release_digest=args.release_digest,
        source_main_sha=args.source_main_sha,
        confirm=args.confirm,
        state_checkout=args.state_checkout,
        run_id=args.run_id,
        run_attempt=args.run_attempt,
        workflow_sha=args.workflow_sha,
        outcome_path=args.outcome,
        dispatch_mode=args.dispatch_mode,
        recover_stale_predecessors=args.recover_stale_predecessors,
    )
    print(
        json.dumps(
            {
                "publication_id": outcome.publication_id,
                "provider_effect": outcome.provider_effect,
                "message_url": outcome.receipt.message_url if outcome.receipt else None,
            }
        )
    )
    return 0 if outcome.provider_effect == "verified" else 4


if __name__ == "__main__":
    raise SystemExit(main())
