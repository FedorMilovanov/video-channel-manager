"""One-shot consumption of a dispatch intent on its existing protected Git ref."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

Git = Callable[..., str]
REMOTE_CLAIM_INTENT_PREFIX = "protected-git-v1-"
CLAIM_LEASE_SCHEMA = "video-channel-manager.telegram-dispatch-claim-lease"
CLAIM_LEASE_VERSION = 1


def claim_lease_path(claim: Path) -> Path:
    """Immutable lease evidence recorded beside the exact dispatch claim."""

    return claim.with_suffix(".meta.json")


def claim_lease_document(envelope_json: str) -> dict[str, object]:
    """Describe the claimant so a crashed claim can be diagnosed, never replayed."""

    return {
        "schema_name": CLAIM_LEASE_SCHEMA,
        "schema_version": CLAIM_LEASE_VERSION,
        "envelope_sha256": "sha256:" + hashlib.sha256(envelope_json.encode("utf-8")).hexdigest(),
        "pid": os.getpid(),
        "started_at_utc": datetime.now(UTC).isoformat(),
        "nonce": secrets.token_hex(16),
    }


def describe_claim(
    claim: Path,
    envelope_json: str,
    *,
    resolve_pid: bool = False,
) -> dict[str, object]:
    """Read-only diagnosis of a claim/lease pair. Never mutates protected state.

    A claim without a recorded, provably dead claimant is reported as an open
    question; this function never decides that a send may be retried.
    """

    lease_path = claim_lease_path(claim)
    outcome_path = claim.with_name("outcome.json")
    digest = "sha256:" + hashlib.sha256(envelope_json.encode("utf-8")).hexdigest()
    claim_present = claim.is_file() and not claim.is_symlink()
    outcome_present = outcome_path.is_file() or outcome_path.is_symlink()
    claim_matches = False
    if claim_present:
        try:
            claim_matches = claim.read_text(encoding="utf-8").strip() == envelope_json.strip()
        except OSError:
            claim_matches = False

    lease: dict[str, object] | None = None
    pid: int | None = None
    if lease_path.is_file() and not lease_path.is_symlink():
        try:
            raw = json.loads(lease_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw = None
        if isinstance(raw, dict):
            candidate = raw.get("pid")
            if type(candidate) is int and candidate > 0:
                pid = candidate
            lease = raw
    lease_matches = bool(
        lease is not None
        and lease.get("schema_name") == CLAIM_LEASE_SCHEMA
        and lease.get("schema_version") == CLAIM_LEASE_VERSION
        and lease.get("envelope_sha256") == digest
    )

    pid_alive: bool | None = None
    if resolve_pid and pid is not None:
        from video_channel_manager.platforms.vk.lock import _pid_is_running

        pid_alive = _pid_is_running(pid)

    if outcome_present:
        verdict = "outcome_recorded"
    elif not claim_present:
        verdict = "no_claim"
    elif pid is None:
        verdict = "claim_without_lease"
    elif pid_alive is None:
        verdict = "claim_holder_unresolved"
    elif pid_alive:
        verdict = "live_claim"
    else:
        verdict = "stale_claim_proven_dead_holder"

    return {
        "claim_present": claim_present,
        "claim_matches_envelope": claim_matches,
        "outcome_present": outcome_present,
        "lease_present": lease is not None,
        "lease_matches_envelope": lease_matches,
        "claim_pid": pid,
        "claim_pid_alive": pid_alive,
        "started_at_utc": (lease or {}).get("started_at_utc") if isinstance(lease, dict) else None,
        "verdict": verdict,
        "resend_permitted": False,
    }


def verify_committed_dispatch_claim(root: Path, claim: Path, envelope_json: str, expected_head: str, git: Git) -> str:
    """Require HEAD to be the exact, integrity-bound claim/lease commit.

    This is a read-only witness check for consumers that must prove a claim
    already won protected state before recording an outcome. It does not grant
    permission to send or to replay an unresolved attempt.
    """
    from video_channel_manager.telegram_evidence import unique_json_object

    root = root.resolve()
    try:
        relative = claim.relative_to(root).as_posix()
    except ValueError as exc:
        raise ValueError("dispatch claim path is outside its protected checkout") from exc
    if claim.resolve() != claim or not relative.endswith(".json"):
        raise ValueError("dispatch claim path is redirected or invalid")
    lease = claim_lease_path(claim)
    lease_relative = lease.relative_to(root).as_posix()
    if lease.resolve() != lease or not lease_relative.endswith(".json"):
        raise ValueError("dispatch claim lease path is redirected or invalid")
    head = git(root, "rev-parse", "HEAD")
    if head != expected_head:
        raise ValueError("dispatch claim HEAD changed during witness validation")
    parents = git(root, "rev-list", "--parents", "-n", "1", head).split()
    changed = git(root, "diff-tree", "--no-commit-id", "--name-only", "-r", head).splitlines()
    if len(parents) != 2 or parents[0] != head or changed != sorted((relative, lease_relative)):
        raise ValueError("dispatch claim is not the exact claim-and-lease commit")
    if git(root, "show", f"{head}:{relative}") != envelope_json:
        raise ValueError("claim witness differs from the exact envelope")
    try:
        lease_document = json.loads(git(root, "show", f"{head}:{lease_relative}"), object_pairs_hook=unique_json_object)
    except (json.JSONDecodeError, ValueError) as exc:
        raise ValueError("committed dispatch claim lease is invalid JSON") from exc
    required_fields = {
        "schema_name",
        "schema_version",
        "envelope_sha256",
        "pid",
        "started_at_utc",
        "nonce",
    }
    if not isinstance(lease_document, dict) or set(lease_document) != required_fields:
        raise ValueError("committed dispatch claim lease has an invalid schema")
    digest = "sha256:" + hashlib.sha256(envelope_json.encode("utf-8")).hexdigest()
    if (
        lease_document["schema_name"] != CLAIM_LEASE_SCHEMA
        or type(lease_document["schema_version"]) is not int
        or lease_document["schema_version"] != CLAIM_LEASE_VERSION
        or lease_document["envelope_sha256"] != digest
        or type(lease_document["pid"]) is not int
        or lease_document["pid"] <= 0
        or not isinstance(lease_document["nonce"], str)
        or not re.fullmatch(r"[0-9a-f]{32}", lease_document["nonce"])
        or not isinstance(lease_document["started_at_utc"], str)
    ):
        raise ValueError("committed dispatch claim lease does not match its exact envelope")
    try:
        started_at = datetime.fromisoformat(lease_document["started_at_utc"])
    except ValueError as exc:
        raise ValueError("committed dispatch claim lease has an invalid timestamp") from exc
    if started_at.tzinfo is None or started_at.utcoffset() != timedelta(0):
        raise ValueError("committed dispatch claim lease timestamp must be UTC")
    return head


def _remote_head(root: Path, branch: str, git: Git) -> str:
    ref = f"refs/heads/{branch}"
    fields = git(root, "ls-remote", "--exit-code", "origin", ref).split()
    if len(fields) != 2 or fields[1] != ref:
        raise ValueError("dispatch state remote ref is missing or ambiguous")
    return fields[0]


def consume_dispatch_claim(
    root: Path, branch: str, claim: Path, envelope_json: str, expected_head: str, git: Git
) -> str:
    """Win the protected-state update before entering any provider adapter.

    The caller must validate the exact canonical origin, ledger and committed
    envelope before entering this transaction. A lost push, stale checkout or
    interrupted witness is not authority to send, even if a claim now exists.
    The claim is immutable attempt evidence, not a second publication ledger.
    """
    root = root.resolve()
    relative = claim.relative_to(root).as_posix()
    if claim.resolve() != claim or not relative.endswith(".json"):
        raise ValueError("dispatch claim path is redirected or invalid")
    lease = claim_lease_path(claim)
    lease_relative = lease.relative_to(root).as_posix()
    if lease.resolve() != lease or not lease_relative.endswith(".json"):
        raise ValueError("dispatch claim lease path is redirected or invalid")
    base = git(root, "rev-parse", "HEAD")
    if base != expected_head:
        raise ValueError("dispatch state changed after intent validation")
    if git(root, "status", "--porcelain=v1", "--untracked-files=all"):
        raise ValueError("dispatch state checkout must be clean")
    if _remote_head(root, branch, git) != base:
        raise ValueError("dispatch state checkout is not the exact current remote state")
    outcome = claim.with_name("outcome.json")
    if (
        outcome.exists()
        or outcome.is_symlink()
        or git(root, "ls-tree", "--name-only", base, "--", outcome.relative_to(root).as_posix())
    ):
        raise ValueError("Telegram outcome already recorded; reconcile without replay")
    if claim.exists() or git(root, "ls-tree", "--name-only", base, "--", relative):
        raise ValueError("Telegram intent already claimed; reconcile existing outcome, never resend")
    if lease.exists() or lease.is_symlink() or git(root, "ls-tree", "--name-only", base, "--", lease_relative):
        raise ValueError("dispatch claim lease already exists; reconcile existing claim, never resend")
    lease_json = json.dumps(claim_lease_document(envelope_json), ensure_ascii=False, sort_keys=True)
    claim.parent.mkdir(parents=True, exist_ok=True)
    try:
        with claim.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(envelope_json + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError as exc:
        raise ValueError("Telegram intent already claimed; reconcile existing outcome, never resend") from exc
    try:
        with lease.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(lease_json + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError as exc:
        raise ValueError("dispatch claim lease already exists; reconcile existing claim, never resend") from exc
    git(root, "add", "--", relative, lease_relative)
    # Distinct competing commits must not collapse into an identical no-op push.
    nonce = secrets.token_hex(16)
    git(
        root,
        "-c",
        "user.name=telegram-dispatch-state",
        "-c",
        "user.email=telegram-dispatch-state@users.noreply.github.com",
        "commit",
        "--only",
        "-m",
        f"Consume Telegram dispatch intent {nonce}",
        "--",
        relative,
        lease_relative,
    )
    committed = git(root, "rev-parse", "HEAD")
    parents = git(root, "rev-list", "--parents", "-n", "1", committed).split()
    changed = git(root, "diff-tree", "--no-commit-id", "--name-only", "-r", committed).splitlines()
    expected_changed = sorted([relative, lease_relative])
    if parents != [committed, base] or changed != expected_changed:
        raise ValueError("dispatch claim transaction differs from the exact intent base")
    if git(root, "show", f"{committed}:{relative}") != envelope_json:
        raise ValueError("committed dispatch claim differs from exact envelope")
    if git(root, "show", f"{committed}:{lease_relative}") != lease_json:
        raise ValueError("committed dispatch claim lease differs from the recorded claimant")
    git(root, "push", "--no-force", "--no-follow-tags", "origin", f"{committed}:refs/heads/{branch}")
    if _remote_head(root, branch, git) != committed or git(root, "rev-parse", "HEAD") != committed:
        raise ValueError("remote dispatch claim was not verified; reconcile before retrying")
    return committed


def dispatch_state_paths(
    project: str, branch: str, release_id: str, publication_id: str, run_id: str, run_attempt: str
) -> tuple[Path, Path]:
    """Resolve existing non-audio ledger and evidence locations, never a new ledger."""
    if not run_id.isascii() or not run_id.isdecimal() or not run_attempt.isascii() or not run_attempt.isdecimal():
        raise ValueError("dispatch state requires numeric workflow run provenance")
    if run_attempt.startswith("0") or run_id.startswith("0"):
        raise ValueError("dispatch state requires positive workflow run provenance")
    run = f"{run_id}-{run_attempt}"
    if project == "lord-god-strength" and branch == "state/lordchrist-telegram":
        root = Path("content/telegram/lordchrist")
        if release_id in {"lordchrist-quiz-series-04-v1", "lordchrist-quiz-series-04-v2"}:
            return root / "quiz/lordchrist-quiz-series-04-ledger.json", root / "quiz-series-dispatches" / run
        # Resolve future series to their own protected ledger, but never grant
        # authority: editorial HOLD and the verified release/intent remain in
        # force. Both reviewed envelope versions (sealed v1 and the digest-
        # pinned v2 successor) map to the same canonical series ledger; any
        # other version stays an unreviewed lane.
        series = re.fullmatch(r"lordchrist-quiz-series-(0[5-9]|[1-9][0-9])-v[12]", release_id)
        if (
            series
            and re.fullmatch(r"lordchrist-quiz-[a-z0-9][a-z0-9-]{3,80}", publication_id)
            and re.fullmatch(rf"lordchrist-quiz-s{series.group(1)}-[a-z0-9][a-z0-9-]*", publication_id)
        ):
            return (
                root / f"quiz/lordchrist-quiz-series-{series.group(1)}-ledger.json",
                root / "quiz-series-dispatches" / run,
            )
        waves = {"lordchrist-shorts-v1-20261106": "v1", "lordchrist-shorts-v2-20261106": "v2"}
        if release_id in waves:
            wave = waves[release_id]
            return root / f"shorts-{wave}-publication-ledger.json", root / "dispatches" / f"shorts-{wave}" / run
    if project == "svodka" and branch == "state/svodka-telegram":
        root = Path("content/telegram/svodka")
        return root / "publication-ledger.json", root / "dispatches" / run
    if project == "milovi-cake" and branch == "state/milovi-cake-telegram" and release_id == publication_id:
        root = Path("content/telegram/milovi-cake")
        if re.fullmatch(r"milovi-feed-[0-9]{8}-[0-9]{3}", publication_id):
            return root / "feed" / f"{publication_id}.json", root / "feed-dispatches" / run
    if project == "legendary-poet" and branch == "state/legendary-poet-telegram":
        if release_id == "legendary-poet-borodino-mamluks-quiz-20261209":
            root = Path("content/telegram/legendary-poet/quiz-releases") / release_id
            return root / "ledger.json", root / "dispatches" / run
    raise ValueError("dispatch has no reviewed canonical protected state lane")
