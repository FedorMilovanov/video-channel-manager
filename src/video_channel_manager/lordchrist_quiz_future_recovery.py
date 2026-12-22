"""Read-only provenance of a future QUIZ receiver's archived outcome.

An artifact is evidence, not permission to send, retry or mutate state. Recovery
must also prove the protected claim and exact still-dispatching ledger entry.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from video_channel_manager.telegram_evidence import parse_evidence
from video_channel_manager.telegram_github_outcome_artifact import (
    MAX_OUTCOME_ARCHIVE_BYTES,
    MAX_OUTCOME_JSON_BYTES,
    ProviderOutcomeArtifactProof,
    _positive_integer,
    _safe_github_bytes,
    _safe_github_json,
    _single_named_step,
    validate_recovered_outcome,
)
from video_channel_manager.telegram_lordchrist_quiz_outcome_artifact import WORKFLOW_PATH
from video_channel_manager.telegram_multichannel_outcome import GenericProviderOutcome
from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue
from video_channel_manager.telegram_multichannel_state import GenericDispatchEnvelope

SEND_STEP = "Dispatch exact future quiz through the existing writer"
ARCHIVE_STEP = "Preserve exact future quiz outcome if available"
ARTIFACT_PREFIX = "lordchrist-quiz-future-outcome-"
OUTCOME_FILENAME = "lordchrist-quiz-future-outcome.json"


def prove_future_outcome_artifact(
    *,
    run_payload: dict[str, Any],
    jobs_payload: dict[str, Any],
    artifacts_payload: dict[str, Any],
    dispatch: GenericDispatchEnvelope,
    source_run_id: str,
    source_run_attempt: str,
    now: datetime,
) -> ProviderOutcomeArtifactProof:
    """Bind one archived result to one completed failed receiver invocation."""
    _positive_integer(source_run_id, field_name="source_run_id")
    attempt = _positive_integer(source_run_attempt, field_name="source_run_attempt")
    series = re.fullmatch(r"lordchrist-quiz-series-(0[5-9]|[1-9][0-9])-v[12]", dispatch.release_id)
    if (
        not series
        or not dispatch.publication_id.startswith(f"lordchrist-quiz-s{series.group(1)}-")
        or dispatch.project_key != "lord-god-strength"
        or dispatch.channel_username.casefold() != "@lordchrist"
        or dispatch.target.chat_id != -1001295216957
        or dispatch.target.project_key != dispatch.project_key
        or dispatch.target.profile_sha256 != dispatch.profile_sha256
        or dispatch.target.channel_username.casefold() != dispatch.channel_username.casefold()
        or dispatch.target.chat_username.casefold() != "lordchrist"
    ):
        raise ValueError("future quiz recovery requires an exact future series and target")
    if dispatch.workflow_run_id != source_run_id or dispatch.workflow_run_attempt != source_run_attempt:
        raise ValueError("future quiz dispatch differs from source run")
    if (
        type(run_payload.get("id")) is not int
        or str(run_payload["id"]) != source_run_id
        or type(run_payload.get("run_attempt")) is not int
        or run_payload["run_attempt"] != attempt
        or run_payload.get("head_branch") != "main"
        or run_payload.get("head_sha") != dispatch.github_sha
        or run_payload.get("status") != "completed"
        or run_payload.get("conclusion") not in {"failure", "cancelled"}
        or run_payload.get("event") not in {"workflow_dispatch", "schedule"}
        or str(run_payload.get("path") or "").split("@", 1)[0] != WORKFLOW_PATH
    ):
        raise ValueError("future quiz source run provenance does not match the dispatch")
    send = _single_named_step(jobs_payload, SEND_STEP)
    archive = _single_named_step(jobs_payload, ARCHIVE_STEP)
    if send.get("conclusion") not in {"failure", "cancelled"} or archive.get("conclusion") != "success":
        raise ValueError("future quiz receiver or outcome archive step is inconsistent")
    name = f"{ARTIFACT_PREFIX}{source_run_id}-{source_run_attempt}"
    artifacts = artifacts_payload.get("artifacts")
    if not isinstance(artifacts, list):
        raise ValueError("future quiz artifact inventory unavailable")
    matches = [x for x in artifacts if isinstance(x, dict) and x.get("name") == name]
    if len(matches) != 1:
        raise ValueError("future quiz outcome artifact is missing or ambiguous")
    artifact = matches[0]
    aid, size, digest = artifact.get("id"), artifact.get("size_in_bytes"), artifact.get("digest")
    run = artifact.get("workflow_run")
    if (
        artifact.get("expired") is not False
        or type(aid) is not int
        or aid <= 0
        or type(size) is not int
        or not 0 < size <= MAX_OUTCOME_ARCHIVE_BYTES
        or not isinstance(digest, str)
        or re.fullmatch(r"sha256:[0-9a-f]{64}", digest) is None
        or not isinstance(run, dict)
        or str(run.get("id")) != source_run_id
        or run.get("head_sha") != dispatch.github_sha
    ):
        raise ValueError("future quiz artifact metadata differs from the exact source run")
    if now.utcoffset() is None:
        raise ValueError("future quiz artifact proof requires a timezone")
    return ProviderOutcomeArtifactProof(
        source_run_id=source_run_id,
        source_run_attempt=source_run_attempt,
        workflow_path=WORKFLOW_PATH,
        event="workflow_dispatch",
        run_status="completed",
        run_conclusion=run_payload["conclusion"],
        head_sha=dispatch.github_sha,
        publication_id=dispatch.publication_id,
        artifact_id=aid,
        artifact_name=name,
        artifact_digest=digest,
        artifact_size_in_bytes=size,
        persist_step_conclusion="not_separately_observed",
        send_step_conclusion=send["conclusion"],
        archive_step_conclusion="success",
        final_state_step_conclusion=None,
        checked_at_utc=now.astimezone(UTC),
    )


def validate_future_outcome_archive(
    archive_bytes: bytes,
    proof: ProviderOutcomeArtifactProof,
    dispatch: GenericDispatchEnvelope,
) -> GenericProviderOutcome:
    """Read a digest-bound single-file artifact; never call a sender."""
    if (
        proof.workflow_path != WORKFLOW_PATH
        or proof.publication_id != dispatch.publication_id
        or proof.head_sha != dispatch.github_sha
        or proof.source_run_id != dispatch.workflow_run_id
        or proof.source_run_attempt != dispatch.workflow_run_attempt
        or proof.artifact_name != f"{ARTIFACT_PREFIX}{dispatch.workflow_run_id}-{dispatch.workflow_run_attempt}"
    ):
        raise ValueError("future quiz proof differs from the exact dispatch")
    if (
        len(archive_bytes) != proof.artifact_size_in_bytes
        or "sha256:" + hashlib.sha256(archive_bytes).hexdigest() != proof.artifact_digest
    ):
        raise ValueError("future quiz outcome archive digest or size differs")
    try:
        archive = zipfile.ZipFile(io.BytesIO(archive_bytes))
    except zipfile.BadZipFile as exc:
        raise ValueError("future quiz outcome archive is invalid") from exc
    with archive:
        files = [entry for entry in archive.infolist() if not entry.is_dir()]
        if len(files) != 1:
            raise ValueError("future quiz artifact requires exactly one file")
        member = files[0]
        path = PurePosixPath(member.filename)
        if (
            path.is_absolute()
            or ".." in path.parts
            or path.name != OUTCOME_FILENAME
            or not 0 < member.file_size <= MAX_OUTCOME_JSON_BYTES
        ):
            raise ValueError("future quiz outcome file path or size is invalid")
        raw = archive.read(member)
    if len(raw) != member.file_size:
        raise ValueError("future quiz outcome file size differs")
    try:
        outcome = GenericProviderOutcome.model_validate(parse_evidence(raw.decode("utf-8")))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("future quiz outcome JSON is invalid") from exc
    validate_recovered_outcome(dispatch, outcome, requested_publication_id=dispatch.publication_id)
    if outcome.intent_id != dispatch.intent_id:
        raise ValueError("future quiz outcome intent differs from the protected dispatch")
    receipt = outcome.receipt
    if receipt is not None and (
        receipt.project_key != dispatch.project_key
        or receipt.publication_id != dispatch.publication_id
        or receipt.provider_payload_sha256 != dispatch.provider_payload_sha256
        or receipt.chat_id != dispatch.target.chat_id
        or receipt.chat_username.casefold() != dispatch.target.chat_username.casefold()
        or receipt.message_url != f"https://t.me/{receipt.chat_username}/{receipt.message_id}"
    ):
        raise ValueError("future quiz receipt differs from the exact protected target")
    return outcome


def fetch_verified_future_outcome(
    *,
    dispatch: GenericDispatchEnvelope,
    source_run_id: str,
    source_run_attempt: str,
    token: str,
) -> tuple[ProviderOutcomeArtifactProof, GenericProviderOutcome]:
    """Read exact run evidence from canonical GitHub; never mutate or resend.

    The result still requires proof of the protected claim and dispatching
    ledger before any recovery transaction. Inaccessible evidence fails closed.
    """
    if not token.strip():
        raise ValueError("future quiz outcome proof requires GitHub read credentials")
    _positive_integer(source_run_id, field_name="source_run_id")
    _positive_integer(source_run_attempt, field_name="source_run_attempt")
    if dispatch.workflow_run_id != source_run_id or dispatch.workflow_run_attempt != source_run_attempt:
        raise ValueError("future quiz dispatch differs from source run")
    base = "https://api.github.com/repos/FedorMilovanov/video-channel-manager/actions"
    run_path = f"{base}/runs/{source_run_id}"
    run = _safe_github_json(f"{run_path}/attempts/{source_run_attempt}", token=token)
    jobs = _safe_github_json(f"{run_path}/attempts/{source_run_attempt}/jobs?per_page=100", token=token)
    artifacts = _safe_github_json(
        f"{run_path}/artifacts?name={ARTIFACT_PREFIX}{source_run_id}-{source_run_attempt}&per_page=100", token=token
    )
    for payload, key in ((jobs, "jobs"), (artifacts, "artifacts")):
        entries, count = payload.get(key), payload.get("total_count")
        if not isinstance(entries, list) or type(count) is not int or count != len(entries) or count >= 100:
            raise ValueError(f"future quiz {key} inventory is incomplete or ambiguous")
    proof = prove_future_outcome_artifact(
        run_payload=run,
        jobs_payload=jobs,
        artifacts_payload=artifacts,
        dispatch=dispatch,
        source_run_id=source_run_id,
        source_run_attempt=source_run_attempt,
        now=datetime.now(UTC),
    )
    archive = _safe_github_bytes(
        f"{base}/artifacts/{proof.artifact_id}/zip", token=token, max_bytes=MAX_OUTCOME_ARCHIVE_BYTES
    )
    return proof, validate_future_outcome_archive(archive, proof, dispatch)


def verify_protected_future_claim(
    *,
    state_checkout: Path,
    release: GenericReleaseQueue,
    dispatch: GenericDispatchEnvelope,
) -> tuple[str, str]:
    """Witness an unchanged protected claim and its exact dispatching ledger.

    The caller must hold the shared channel lock. This is read-only and does
    not itself authenticate an archived outcome or authorize a resend.
    """
    from video_channel_manager.lordchrist_quiz_preflight import verify_quiz_state_checkout
    from video_channel_manager.telegram_dispatch_claim import (
        claim_lease_path,
        dispatch_state_paths,
        verify_committed_dispatch_claim,
    )
    from video_channel_manager.telegram_evidence import unique_json_object
    from video_channel_manager.telegram_multichannel_cli import _remote_state_head, _state_git
    from video_channel_manager.telegram_multichannel_state import load_ledger, verify_persisted_intent

    match = re.fullmatch(r"(lordchrist-quiz-series-(?:0[5-9]|[1-9][0-9]))-v[12]", release.release_id)
    if match is None or dispatch.release_id != release.release_id:
        raise ValueError("future quiz claim requires an exact series release")
    root = state_checkout.absolute()
    head = verify_quiz_state_checkout(root, match.group(1))
    ledger_rel, evidence_rel = dispatch_state_paths(
        release.project_key,
        "state/lordchrist-telegram",
        release.release_id,
        dispatch.publication_id,
        dispatch.workflow_run_id,
        dispatch.workflow_run_attempt,
    )
    ledger_path, dispatch_path = root / ledger_rel, root / evidence_rel / "dispatch.json"
    claim = root / evidence_rel / "claim.json"
    lease = claim_lease_path(claim)
    for path in (ledger_path, dispatch_path, claim, lease):
        relative = path.relative_to(root).as_posix()
        if (
            path.resolve() != path
            or not path.is_file()
            or _state_git(root, "ls-files", "-v", "--", relative) != f"H {relative}"
        ):
            raise ValueError("future quiz claim evidence is missing, redirected or untracked")
    result_path = root / evidence_rel / "outcome.json"
    if result_path.exists() or result_path.is_symlink():
        raise ValueError("future quiz outcome already recorded; inspect without replay")
    try:
        persisted = GenericDispatchEnvelope.model_validate(
            json.loads(dispatch_path.read_text(encoding="utf-8"), object_pairs_hook=unique_json_object)
        )
    except (OSError, ValueError) as exc:
        raise ValueError("future quiz protected dispatch is invalid") from exc
    if persisted != dispatch:
        raise ValueError("future quiz protected dispatch differs from recovery request")
    verify_persisted_intent(release, load_ledger(ledger_path, release), dispatch)
    claim_rel, lease_rel = claim.relative_to(root).as_posix(), lease.relative_to(root).as_posix()
    revisions = _state_git(root, "log", "--format=%H", "HEAD", "--", claim_rel, lease_rel).splitlines()
    if len(revisions) != 1 or re.fullmatch(r"[0-9a-f]{40}", revisions[0]) is None:
        raise ValueError("future quiz claim history was changed or is ambiguous")
    claim_commit = revisions[0]

    # Reuse the existing exact claim+lease commit verifier against the unique
    # ancestor, while every object is still read from this canonical checkout.
    def historical_git(directory: Path, *args: str) -> str:
        if args == ("rev-parse", "HEAD"):
            return claim_commit
        return _state_git(directory, *args)

    verify_committed_dispatch_claim(root, claim, dispatch.model_dump_json(), claim_commit, historical_git)
    committed_dispatch = _state_git(root, "show", f"{claim_commit}^:{dispatch_path.relative_to(root).as_posix()}")
    if GenericDispatchEnvelope.model_validate(parse_evidence(committed_dispatch)) != dispatch:
        raise ValueError("future quiz claim parent differs from the exact dispatch")
    if _remote_state_head(root, "state/lordchrist-telegram") != head:
        raise ValueError("future quiz protected state advanced during claim proof")
    return head, claim_commit
