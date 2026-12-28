"""Provider-inert pre-intent checks for a future LordChrist QUIZ.

This is not execution authority. A receiver must independently verify that its
runtime SHA is the current main SHA, its state checkout is current protected
state, and that it holds the existing channel writer lock. Call this before
persisting an intent; do not re-run network provenance after an intent exists.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from video_channel_manager import lordchrist_quiz as quiz
from video_channel_manager.telegram_evidence import parse_evidence
from video_channel_manager.telegram_editorial_hold import SEQUENTIAL_ROLLOUT_SERIES_IDS, QuizRolloutExecution
from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue
from video_channel_manager.telegram_multichannel_state import (
    GenericDispatchEnvelope,
    GenericPublicationLedger,
    initialize_ledger,
    load_ledger,
    verify_persisted_intent,
)
from video_channel_manager.telegram_publication_freshness import next_publication_freshness

_SERIES = re.compile(r"lordchrist-quiz-series-(?:0[5-9]|[1-9][0-9])\Z")
_SHA = re.compile(r"[0-9a-f]{40}\Z")


def _canonical_activation_path(runtime: Path) -> Path:
    canonical = quiz.QUIZ_DIR / "active-series.json"
    return canonical if canonical.is_absolute() else runtime / canonical


def _state_activation_path(state_checkout: Path) -> Path:
    return Path(state_checkout) / quiz.STATE_LEDGER_PREFIX / "active-series.json"


def _read_activation_pointer(path: Path) -> dict[str, Any] | None:
    """Parse an activation pointer strictly enough for routing decisions.

    Returns None for any malformed/missing pointer; authoritative callers
    still run the full ``_checked_active_release`` validation afterwards.
    """
    try:
        data = parse_evidence(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (
        not isinstance(data, dict)
        or data.get("schema_name") != "video-channel-manager.lordchrist-quiz-activation"
        or data.get("schema_version") != 1
        or data.get("automatic_execution") is not True
        or not isinstance(data.get("series_id"), str)
        or _SERIES.fullmatch(data["series_id"]) is None
        or not isinstance(data.get("release_digest"), str)
    ):
        return None
    return data


def _series_ledger_terminal(series_id: str, state_checkout: Path) -> bool:
    """True when the series ledger in protected state is fully terminal.

    Detection only: full history/identity validation remains in
    ``check_future_quiz_history`` and the receiver preflight.
    """
    ledger_path = Path(state_checkout) / quiz.series_ledger_relative_path(series_id)
    if ledger_path.is_symlink() or not ledger_path.is_file():
        return False
    try:
        release = quiz.load_quiz_release(quiz._select_future_series_runtime_path(series_id, Path(state_checkout)))
        ledger = load_ledger(ledger_path, release)
    except Exception:
        return False
    return bool(ledger.entries) and all(
        entry.state in {"published", "skipped"} and entry.provider_effect != "may_exist"
        for entry in ledger.entries.values()
    )


def resolve_activation_path(*, runtime: Path, state_checkout: Path) -> Path:
    """Resolve the authoritative activation pointer for scheduled routing.

    The main-checkout pointer wins until its series ledger is terminal in
    protected state. After that, a writer-prepared successor pointer tracked
    in protected state (its digest still re-derived against the main bundle
    by ``_checked_active_release``) takes over, so series succession needs
    no manual main flip and never silently stalls.
    """
    main_path = _canonical_activation_path(runtime)
    pointer = _read_activation_pointer(main_path)
    if pointer is None or not _series_ledger_terminal(pointer["series_id"], state_checkout):
        return main_path
    state_path = _state_activation_path(state_checkout)
    if _read_activation_pointer(state_path) is None:
        return main_path
    return state_path


def activation_pointer_bytes(series_id: str, release_digest: str) -> bytes:
    """Canonical bytes for a prepared successor activation pointer."""
    payload = {
        "schema_name": "video-channel-manager.lordchrist-quiz-activation",
        "schema_version": 1,
        "series_id": series_id,
        "release_digest": release_digest,
        "automatic_execution": True,
    }
    return (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def future_series_preparation(*, state_checkout: Path, now: datetime) -> dict[str, Any] | None:
    """Detect the next future series awaiting activation after a terminal predecessor.

    Returns ``{"status": "prepare", ...}`` when the resolved current series
    ledger is terminal, the successor bundle is authorized on main with a
    fully future schedule, and no successor ledger exists yet. Returns
    ``{"status": "blocked", "reason": ...}`` when the predecessor is
    terminal but preparation cannot proceed (scheduled admission surfaces
    this loudly instead of stalling silently). Returns None when the
    current series is not terminal or the successor is already registered.
    Read-only: never writes state or grants authority.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("quiz successor preparation requires a timezone-aware clock")
    state_checkout = Path(state_checkout)
    resolved = resolve_activation_path(runtime=Path.cwd(), state_checkout=state_checkout)
    pointer = _read_activation_pointer(resolved)
    if pointer is None:
        return None
    current = pointer["series_id"]
    if not _series_ledger_terminal(current, state_checkout):
        return None
    number = int(current[-2:])
    if number >= 99:
        return {"status": "blocked", "reason": "quiz series 99 is terminal; no successor series id exists"}
    successor = f"lordchrist-quiz-series-{number + 1:02d}"
    successor_ledger = state_checkout / quiz.series_ledger_relative_path(successor)
    if successor_ledger.exists() or successor_ledger.is_symlink():
        return None
    try:
        _, release = quiz._load_series_bundle(successor)
    except Exception as exc:
        return {"status": "blocked", "reason": f"successor bundle unavailable: {exc}"[:300]}
    if release.items[0].scheduled_at <= now:
        return {
            "status": "blocked",
            "reason": "successor first slot is not fully future; manual reconcile required",
        }
    try:
        quiz.check_future_quiz_history(successor, release, state_checkout)
    except Exception as exc:
        return {"status": "blocked", "reason": f"successor history check failed: {exc}"[:300]}
    return {
        "status": "prepare",
        "series_id": successor,
        "release_digest": release.digest,
        "confirm": f"REGISTER:@lordchrist:{successor}:{release.digest}",
    }


@dataclass(frozen=True)
class QuizPreflight:
    series_id: str
    release_digest: str
    publication_id: str
    source_main_sha: str


def preflight_future_quiz(
    *,
    series_id: str,
    publication_id: str,
    release_digest: str,
    source_main_sha: str,
    verified_main_sha: str,
    confirm: str,
    activation_path: Path,
    state_checkout: Path,
    now: datetime,
    recover_stale_predecessors: bool = False,
) -> QuizPreflight:
    """Validate exact activation, review, history and strict-next before intent.

    ``verified_main_sha`` is an externally verified current main checkout, not
    a value to trust merely because it came from the dispatch request. The
    caller must verify it and protect the state checkout as described above.
    Success does not bypass the transport HOLD or authorize a provider write.

    ``recover_stale_predecessors`` only previews the explicit manual
    exact-slot recovery semantics (deadline-expired predecessors may be
    skipped); this function stays read-only and never mutates the ledger.
    """
    if confirm != f"PUBLISH-SLOT:@lordchrist:{series_id}:{publication_id}":
        raise ValueError("quiz dispatch does not match the exact slot")
    release = _checked_active_release(
        series_id=series_id,
        release_digest=release_digest,
        source_main_sha=source_main_sha,
        verified_main_sha=verified_main_sha,
        activation_path=activation_path,
        state_checkout=state_checkout,
    )
    quiz.check_future_quiz_history(series_id, release, state_checkout)
    ledger_path = state_checkout / quiz.series_ledger_relative_path(series_id)
    if ledger_path.is_symlink():
        raise ValueError("quiz ledger may not be a symlink")
    ledger = load_ledger(ledger_path, release)
    if any(
        entry.state in {"unknown", "dispatching"} or entry.provider_effect == "may_exist"
        for entry in ledger.entries.values()
    ):
        raise ValueError("quiz state has an unresolved provider effect")
    due = next_publication_freshness(
        release,
        ledger,
        now=now,
        max_lag_minutes=360,
        expected_publication_id=publication_id if recover_stale_predecessors else None,
        recover_stale_predecessors=recover_stale_predecessors,
    )
    if not due.eligible or due.publication_id != publication_id:
        raise ValueError(f"quiz exact slot is not fresh strict-next: {due.reason}")
    return QuizPreflight(series_id, release_digest, publication_id, source_main_sha)


def _is_local_quiz_dispatch_cache_file(root: Path, relative: str) -> bool:
    """Recognize only the non-Git local claim/outcome cache used by the CLI.

    The canonical claim and outcome live in protected Git evidence.  The generic
    runtime additionally keeps a hidden local cache beside its ledger for
    restart/reconciliation.  That cache is deliberately untracked, but it is not
    protected state and must never make an otherwise exact checkout look dirty.
    Every other untracked path remains a fail-closed condition.
    """
    path = Path(relative)
    if path.is_absolute() or ".." in path.parts or (root / path).is_symlink():
        return False
    try:
        relative_to_quiz = path.relative_to(Path("content/telegram/lordchrist/quiz"))
    except ValueError:
        return False
    if len(relative_to_quiz.parts) != 2:
        return False
    directory, filename = relative_to_quiz.parts
    if re.fullmatch(r"\.lordchrist-quiz-[a-z0-9-]+-ledger\.json\.dispatch-claims", directory) is None:
        return False
    return re.fullmatch(r"[0-9a-f]{64}(?:\.outcome)?\.json", filename) is not None


def verify_quiz_state_checkout(state_checkout: Path, series_id: str) -> str:
    """Witness the exact canonical Git state before QUIZ history checks.

    This is read-only and does not establish the shared writer lock, prevent a
    later remote advance, or grant execution authority. The receiver must hold
    the existing lock and use a non-forced protected state update for any write.
    The CLI's hidden local dispatch cache is excluded only by its exact path
    shape; tracked changes and every other untracked path still fail closed.
    """
    from video_channel_manager.telegram_multichannel_cli import _remote_state_head, _require_state_origin, _state_git

    if not _SERIES.fullmatch(series_id):
        raise ValueError("quiz state check requires an exact future series")
    root = state_checkout.absolute()
    if root.resolve() != root or not root.is_dir():
        raise ValueError("quiz state checkout must be a canonical directory")
    if Path(_state_git(root, "rev-parse", "--show-toplevel")).resolve() != root:
        raise ValueError("quiz state checkout must be the Git root")
    _require_state_origin(root)
    status = _state_git(root, "status", "--porcelain=v1", "--untracked-files=all")
    unexpected = [
        line
        for line in status.splitlines()
        if not line.startswith("?? ") or not _is_local_quiz_dispatch_cache_file(root, line[3:])
    ]
    if unexpected:
        raise ValueError("quiz state checkout must be clean")
    head = _state_git(root, "rev-parse", "HEAD")
    if not _SHA.fullmatch(head) or head != _remote_state_head(root, "state/lordchrist-telegram"):
        raise ValueError("quiz state checkout is not the current protected state")
    number = int(series_id[-2:])
    history = ["lordchrist-quiz-city-of-palms"] + [f"lordchrist-quiz-series-{n:02d}" for n in range(1, number)]
    for old_id in history:
        relative = quiz.series_ledger_relative_path(old_id)
        path = root / relative
        if path.resolve() != path or not path.is_file():
            raise ValueError(f"quiz historical ledger is unavailable or redirected: {old_id}")
        if _state_git(root, "ls-files", "-v", "--", relative) != f"H {relative}":
            raise ValueError(f"quiz historical ledger is not tracked normally: {old_id}")
    return head


@dataclass(frozen=True)
class QuizRegistrationPreview:
    """Read-only transition assessment, never permission to mutate state."""

    series_id: str
    release_digest: str
    source_main_sha: str
    first_scheduled_at: datetime


def _checked_active_release(
    *,
    series_id: str,
    release_digest: str,
    source_main_sha: str,
    verified_main_sha: str,
    activation_path: Path,
    state_checkout: Path | None = None,
) -> GenericReleaseQueue:
    if not _SERIES.fullmatch(series_id) or not _SHA.fullmatch(source_main_sha) or source_main_sha != verified_main_sha:
        raise ValueError("quiz activation does not match the verified source")
    canonical_activation = quiz.QUIZ_DIR / "active-series.json"
    allowed_activations = {canonical_activation.absolute()}
    if state_checkout is not None:
        # Writer-prepared successor pointer tracked in protected state; its
        # digest is still re-derived against the main bundle below.
        allowed_activations.add(_state_activation_path(Path(state_checkout)).absolute())
    if activation_path.absolute() not in allowed_activations:
        raise ValueError("quiz activation must be the canonical active-series path")
    if activation_path.is_symlink():
        raise ValueError("quiz activation may not be a symlink")
    try:
        activation = parse_evidence(activation_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("quiz activation is unavailable or invalid") from exc
    if (
        not isinstance(activation, dict)
        or set(activation) != {"schema_name", "schema_version", "series_id", "release_digest", "automatic_execution"}
        or activation.get("schema_name") != "video-channel-manager.lordchrist-quiz-activation"
        or type(activation.get("schema_version")) is not int
        or activation["schema_version"] != 1
        or activation.get("automatic_execution") is not True
        or activation.get("series_id") != series_id
        or activation.get("release_digest") != release_digest
    ):
        raise ValueError("quiz dispatch differs from the exact active series")

    # This verifies rebuilt candidate, target binding and real GitHub review.
    # It is intentionally before state changes and before intent persistence.
    v2_runtime_path = quiz.series_v2_runtime_path(series_id)
    use_v2 = (
        v2_runtime_path.is_file()
        and not v2_runtime_path.is_symlink()
        and quiz.load_quiz_release(v2_runtime_path).digest == release_digest
    )
    if use_v2:
        quiz.validate_series(series_id, require_release_authorized=True, release_version=2)
        _, release = quiz._load_series_bundle(series_id, release_version=2)
    else:
        quiz.validate_series(series_id, require_release_authorized=True)
        _, release = quiz._load_series_bundle(series_id)
    if (
        not release.release_authorized
        or release.release_id not in {f"{series_id}-v1", f"{series_id}-v2"}
        or release.digest != release_digest
        or release.project_key != "lord-god-strength"
        or release.channel_username.casefold() != "@lordchrist"
        or release.chat_id != -1001295216957
        or release.target_binding_sha256 is None
        or any(
            re.fullmatch(rf"lordchrist-quiz-s{series_id[-2:]}-[a-z0-9][a-z0-9-]*", item.publication_id) is None
            for item in release.items
        )
    ):
        raise ValueError("quiz dispatch release or target differs from the activation")
    return release


def preview_future_quiz_registration(
    *,
    series_id: str,
    release_digest: str,
    source_main_sha: str,
    verified_main_sha: str,
    activation_path: Path,
    state_checkout: Path,
    now: datetime,
) -> QuizRegistrationPreview:
    """Check a first registration without writing a ledger or granting authority.

    As with dispatch preflight the caller must independently prove exact main,
    current protected checkout and ownership of the existing shared writer lock.
    An already existing ledger, including a broken symlink, is never overwritten.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("quiz registration requires a timezone-aware clock")
    release = _checked_active_release(
        series_id=series_id,
        release_digest=release_digest,
        source_main_sha=source_main_sha,
        verified_main_sha=verified_main_sha,
        activation_path=activation_path,
        state_checkout=state_checkout,
    )
    quiz.check_future_quiz_history(series_id, release, state_checkout)
    ledger_path = state_checkout / quiz.series_ledger_relative_path(series_id)
    if ledger_path.is_symlink() or ledger_path.exists():
        raise ValueError("quiz registration cannot overwrite an existing ledger")
    if release.items[0].scheduled_at <= now:
        raise ValueError("quiz registration requires a fully future schedule")
    return QuizRegistrationPreview(series_id, release_digest, source_main_sha, release.items[0].scheduled_at)


def require_tracked_future_source(
    runtime: Path, series_id: str, activation_path: Path, state_checkout: Path | None = None
) -> None:
    """Bind every admission input to the clean checked-out main commit.

    A clean tracked status alone does not exclude untracked or ignored files.
    Call only after the caller verifies exact current main and canonical origin.
    """
    from video_channel_manager.telegram_multichannel_cli import _state_git

    if not _SERIES.fullmatch(series_id):
        raise ValueError("quiz source check requires an exact future series")
    root = runtime.resolve()
    activation_absolute = activation_path.absolute()
    state_activation = _state_activation_path(Path(state_checkout)).absolute() if state_checkout is not None else None
    if state_activation is not None and activation_absolute == state_activation:
        # Writer-prepared pointer: tracked in the protected-state checkout;
        # every other input remains bound to the exact main checkout.
        from video_channel_manager.telegram_multichannel_cli import _state_git as _tracked_state_git

        assert state_checkout is not None
        state_root = Path(state_checkout).absolute()
        relative = quiz.series_ledger_relative_path(series_id).rsplit("/", 1)[0] + "/active-series.json"
        if (
            activation_absolute.resolve() != activation_absolute
            or not activation_absolute.is_file()
            or _tracked_state_git(state_root, "ls-files", "-v", "--", relative) != f"H {relative}"
        ):
            raise ValueError("quiz state activation pointer is missing, redirected or not normally tracked")
        activation_path = _canonical_activation_path(root)
    paths = (
        activation_path,
        quiz.series_spec_path(series_id),
        quiz.series_runtime_path(series_id),
        quiz.QUIZ_DIR / f"{series_id}-editorial-signoff.json",
        quiz.PROFILE_PATH,
        quiz.BINDING_PATH,
        # Unlike past releases, this retired question has no ledger digest to
        # bind its bytes; history comparisons must read the exact main copy.
        quiz.spec_path("lordchrist-quiz-book-without-gods-name"),
    )
    for candidate in paths:
        path = candidate.absolute()
        try:
            relative = path.relative_to(root).as_posix()
        except ValueError as exc:
            raise ValueError("quiz source input is outside the exact runtime") from exc
        if (
            path.resolve() != path
            or not path.is_file()
            or _state_git(root, "ls-files", "-v", "--", relative) != f"H {relative}"
        ):
            raise ValueError("quiz source input is missing, redirected or not normally tracked")


def _require_pristine_future_registration(state_checkout: Path, series_id: str) -> None:
    """Never recreate a series whose protected ledger existed in reachable history.

    The caller verifies this is the exact clean canonical protected checkout.
    Complete history is required: file absence in a shallow clone is not proof
    that a release has never been initialized or sent.
    """
    from video_channel_manager.telegram_multichannel_cli import _state_git

    if not _SERIES.fullmatch(series_id):
        raise ValueError("quiz registration requires an exact future series")
    root = state_checkout.absolute()
    if _state_git(root, "rev-parse", "--is-shallow-repository") != "false":
        raise ValueError("quiz registration requires complete protected history")
    relative = quiz.series_ledger_relative_path(series_id)
    path = root / relative
    if path.exists() or path.is_symlink():
        raise ValueError("quiz registration cannot overwrite an existing ledger")
    if _state_git(root, "log", "--full-history", "--format=%H", "HEAD", "--", relative):
        raise ValueError("quiz ledger existed in protected history; never reinitialize")


def register_future_quiz_protected(
    *,
    series_id: str,
    release_digest: str,
    source_main_sha: str,
    activation_path: Path,
    state_checkout: Path,
    now: datetime,
) -> str:
    """Register a first ledger on the protected ref, never send a poll.

    The caller MUST hold the existing channel writer lock throughout. Runtime
    and protected state are independently checked against their canonical remote
    refs, review/history are checked before writing, and the state update is a
    non-forced push. A failed push or witness must be inspected, not retried
    blindly. Existing editorial HOLD is not bypassed by this function.
    """
    from video_channel_manager.telegram_multichannel_cli import _remote_state_head, _require_state_origin, _state_git

    runtime = Path.cwd().resolve()
    if Path(_state_git(runtime, "rev-parse", "--show-toplevel")).resolve() != runtime:
        raise ValueError("quiz registration runtime must be the Git root")
    _require_state_origin(runtime)
    if _state_git(runtime, "status", "--porcelain=v1", "--untracked-files=no"):
        raise ValueError("quiz registration runtime has tracked changes")
    current = _state_git(runtime, "rev-parse", "HEAD")
    if not _SHA.fullmatch(current) or current != source_main_sha or _remote_state_head(runtime, "main") != current:
        raise ValueError("quiz registration runtime is not exact current main")
    require_tracked_future_source(runtime, series_id, activation_path, state_checkout)
    base = verify_quiz_state_checkout(state_checkout, series_id)
    _require_pristine_future_registration(state_checkout, series_id)
    preview = preview_future_quiz_registration(
        series_id=series_id,
        release_digest=release_digest,
        source_main_sha=source_main_sha,
        verified_main_sha=current,
        activation_path=activation_path,
        state_checkout=state_checkout,
        now=now,
    )
    _, release = quiz._load_series_bundle(series_id)
    if release.digest != preview.release_digest or release.release_id != f"{preview.series_id}-v1":
        raise ValueError("quiz registration release changed after preview")
    if series_id in SEQUENTIAL_ROLLOUT_SERIES_IDS:
        quiz_execution = QuizRolloutExecution(
            series_id=series_id,
            release_digest=release_digest,
            activation_path=activation_path,
            state_checkout=state_checkout,
        )
        ledger = initialize_ledger(release, quiz_execution=quiz_execution)
    else:
        ledger = initialize_ledger(release)  # Keeps the existing execution HOLD.
    if _remote_state_head(runtime, "main") != current:
        raise ValueError("quiz registration main advanced after review")
    if verify_quiz_state_checkout(state_checkout, series_id) != base:
        raise ValueError("quiz registration protected state advanced after review")
    _require_pristine_future_registration(state_checkout, series_id)
    root = state_checkout.absolute()
    path = root / quiz.series_ledger_relative_path(series_id)
    if path.resolve() != path or not path.parent.is_dir():
        raise ValueError("quiz registration ledger path is redirected or unavailable")
    try:
        with path.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(ledger.model_dump_json(indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError as exc:
        raise ValueError("quiz registration cannot overwrite an existing ledger") from exc
    relative = path.relative_to(root).as_posix()
    _state_git(root, "add", "--", relative)
    _state_git(
        root,
        "-c",
        "user.name=lordchrist-quiz[bot]",
        "-c",
        "user.email=lordchrist-quiz@users.noreply.github.com",
        "commit",
        "--no-gpg-sign",
        "-m",
        f"Register {series_id} ledger",
        "--",
        relative,
    )
    head = _state_git(root, "rev-parse", "HEAD")
    if _state_git(root, "rev-parse", "HEAD^") != base:
        raise ValueError("quiz registration commit has an unexpected parent")
    _state_git(root, "push", "origin", "HEAD:refs/heads/state/lordchrist-telegram")
    if _remote_state_head(root, "state/lordchrist-telegram") != head:
        raise ValueError("quiz registration push witness differs; inspect before retrying")
    return head


def verify_preflight_intent_binding(
    preflight: QuizPreflight,
    release: GenericReleaseQueue,
    ledger: GenericPublicationLedger,
    envelope: GenericDispatchEnvelope,
) -> None:
    """Check a prepared intent against a prior preflight without remote I/O.

    This checks integrity only: a caller-created preflight object is not proof
    of GitHub approval or authority to send. The caller must preserve a genuine
    preflight and the canonical protected claim. No GitHub review lookup occurs
    after the intent has been persisted.
    """
    target = envelope.target
    if (
        not _SERIES.fullmatch(preflight.series_id)
        or not _SHA.fullmatch(preflight.source_main_sha)
        or release.release_id not in {f"{preflight.series_id}-v1", f"{preflight.series_id}-v2"}
        or release.digest != preflight.release_digest
        or envelope.release_digest != preflight.release_digest
        or envelope.publication_id != preflight.publication_id
        or envelope.github_sha != preflight.source_main_sha
        or envelope.project_key != release.project_key
        or envelope.channel_username.casefold() != release.channel_username.casefold()
        or envelope.profile_sha256 != release.profile_sha256
        or target.project_key != release.project_key
        or target.channel_username.casefold() != release.channel_username.casefold()
        or target.profile_sha256 != release.profile_sha256
        or target.chat_id != release.chat_id
        or target.chat_username.casefold() != release.channel_username.removeprefix("@").casefold()
        or target.bot_id != release.bot_id
        or target.bot_username.casefold() != (release.bot_username or "").casefold()
        or release.target_binding_sha256 is None
    ):
        raise ValueError("quiz intent differs from preflight source, payload or target binding")
    verify_persisted_intent(release, ledger, envelope)


def main(argv: list[str] | None = None) -> int:
    """Register through the existing serialized writer, never publish a poll."""
    parser = argparse.ArgumentParser(description="Protected future LordChrist QUIZ registration")
    parser.add_argument("--series-id", required=True)
    parser.add_argument("--release-digest", required=True)
    parser.add_argument("--source-main-sha", required=True)
    parser.add_argument("--confirm", required=True)
    parser.add_argument("--state-checkout", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.confirm != f"REGISTER:@lordchrist:{args.series_id}:{args.release_digest}":
        raise ValueError("quiz registration confirmation differs from the exact series and digest")
    head = register_future_quiz_protected(
        series_id=args.series_id,
        release_digest=args.release_digest,
        source_main_sha=args.source_main_sha,
        activation_path=resolve_activation_path(runtime=Path.cwd(), state_checkout=args.state_checkout),
        state_checkout=args.state_checkout,
        now=datetime.now(UTC),
    )
    print(json.dumps({"registered": True, "series_id": args.series_id, "protected_state_sha": head}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
