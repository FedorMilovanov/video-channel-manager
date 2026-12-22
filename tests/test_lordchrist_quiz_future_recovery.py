from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

import pytest

from tests.test_lordchrist_quiz_outcome_recovery import (
    ATTEMPT,
    NOW,
    RUN_ID,
    _artifacts,
    _dispatch,
    _outcome,
    _run,
    _zip_bytes,
)
from video_channel_manager import lordchrist_quiz_future_recovery as recovery

PID = "lordchrist-quiz-s05-test-question"


def _data() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], Any, bytes]:
    dispatch = _dispatch(publication_id=PID).model_copy(
        update={"release_id": "lordchrist-quiz-series-05-v1", "dispatch_mode": "manual"}
    )
    outcome = _outcome(publication_id=PID)
    archive = _zip_bytes(recovery.OUTCOME_FILENAME, outcome.model_dump_json().encode())
    artifacts = _artifacts(digest="sha256:" + hashlib.sha256(archive).hexdigest(), size=len(archive))
    artifacts["artifacts"][0]["name"] = f"{recovery.ARTIFACT_PREFIX}{RUN_ID}-{ATTEMPT}"
    jobs = {
        "jobs": [
            {
                "steps": [
                    {"name": recovery.SEND_STEP, "conclusion": "failure"},
                    {"name": recovery.ARCHIVE_STEP, "conclusion": "success"},
                ]
            }
        ]
    }
    run = _run(event="workflow_dispatch")
    run["id"] = int(RUN_ID)
    return run, jobs, artifacts, dispatch, archive


def _proof(run: Any, jobs: Any, artifacts: Any, dispatch: Any) -> Any:
    return recovery.prove_future_outcome_artifact(
        run_payload=run,
        jobs_payload=jobs,
        artifacts_payload=artifacts,
        dispatch=dispatch,
        source_run_id=RUN_ID,
        source_run_attempt=ATTEMPT,
        now=NOW,
    )


def test_future_outcome_artifact_exact_round_trip() -> None:
    run, jobs, artifacts, dispatch, archive = _data()
    proof = _proof(run, jobs, artifacts, dispatch)
    assert proof.persist_step_conclusion == "not_separately_observed"
    result = recovery.validate_future_outcome_archive(archive, proof, dispatch)
    assert result.publication_id == PID
    assert result.receipt and result.receipt.message_id == 2001


@pytest.mark.parametrize(
    "fault",
    [
        "wrong-series",
        "wrong-pid",
        "target",
        "run-id",
        "wrong-run-object",
        "run-attempt",
        "branch",
        "sha",
        "status",
        "conclusion",
        "event",
        "workflow",
        "send",
        "archive",
        "inventory",
        "missing",
        "duplicate",
        "expired",
        "metadata",
        "artifact-run",
        "naive",
    ],
)
def test_future_outcome_proof_rejects_mismatches(fault: str) -> None:
    run, jobs, artifacts, dispatch, _ = _data()
    now = NOW
    if fault == "wrong-series":
        dispatch = dispatch.model_copy(update={"release_id": "lordchrist-quiz-series-04-v1"})
    if fault == "wrong-pid":
        dispatch = dispatch.model_copy(update={"publication_id": "lordchrist-quiz-s06-other"})
    if fault == "target":
        dispatch = dispatch.model_copy(update={"target": dispatch.target.model_copy(update={"chat_id": -100999})})
    if fault == "wrong-run-object":
        run["id"] = 999
    if fault == "run-id":
        dispatch = dispatch.model_copy(update={"workflow_run_id": "999"})
    if fault == "run-attempt":
        run["run_attempt"] = "1"
    if fault == "branch":
        run["head_branch"] = "feature"
    if fault == "sha":
        run["head_sha"] = "0" * 40
    if fault == "status":
        run["status"] = "in_progress"
    if fault == "conclusion":
        run["conclusion"] = "success"
    if fault == "event":
        run["event"] = "pull_request"
    if fault == "workflow":
        run["path"] = ".github/workflows/wrong.yml"
    if fault == "send":
        jobs["jobs"][0]["steps"][0]["conclusion"] = "success"
    if fault == "archive":
        jobs["jobs"][0]["steps"][1]["conclusion"] = "failure"
    if fault == "inventory":
        artifacts["artifacts"] = None
    if fault == "missing":
        artifacts["artifacts"] = []
    if fault == "duplicate":
        artifacts["artifacts"].append(artifacts["artifacts"][0].copy())
    if fault == "expired":
        artifacts["artifacts"][0]["expired"] = True
    if fault == "metadata":
        artifacts["artifacts"][0]["digest"] = "sha256:bad"
    if fault == "artifact-run":
        artifacts["artifacts"][0]["workflow_run"]["head_sha"] = "0" * 40
    if fault == "naive":
        now = datetime(2026, 12, 1)
    with pytest.raises(ValueError):
        recovery.prove_future_outcome_artifact(
            run_payload=run,
            jobs_payload=jobs,
            artifacts_payload=artifacts,
            dispatch=dispatch,
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            now=now,
        )


@pytest.mark.parametrize("fault", ["wrong-proof", "wrong-digest", "zip", "wrong-name", "invalid-json", "wrong-payload"])
def test_future_archive_rejects_mismatch(fault: str) -> None:
    run, jobs, artifacts, dispatch, archive = _data()
    proof = _proof(run, jobs, artifacts, dispatch)
    if fault == "wrong-proof":
        proof = proof.model_copy(update={"head_sha": "f" * 40})
    if fault == "wrong-digest":
        archive += b"x"
    if fault in {"zip", "wrong-name", "invalid-json", "wrong-payload"}:
        if fault == "zip":
            archive = b"not-a-zip"
        if fault == "wrong-name":
            archive = _zip_bytes("../wrong.json", b"{}")
        if fault == "invalid-json":
            archive = _zip_bytes(recovery.OUTCOME_FILENAME, b"invalid json")
        if fault == "wrong-payload":
            archive = _zip_bytes(
                recovery.OUTCOME_FILENAME,
                _outcome(publication_id=PID, payload_sha="sha256:" + "f" * 64).model_dump_json().encode(),
            )
        proof = proof.model_copy(
            update={
                "artifact_size_in_bytes": len(archive),
                "artifact_digest": "sha256:" + hashlib.sha256(archive).hexdigest(),
            }
        )
    with pytest.raises(ValueError):
        recovery.validate_future_outcome_archive(archive, proof, dispatch)


@pytest.mark.parametrize("fault", ["intent", "receipt-target", "receipt-url"])
def test_future_archive_rejects_wrong_intent_or_receipt(fault: str) -> None:
    run, jobs, artifacts, dispatch, _ = _data()
    outcome = _outcome(publication_id=PID)
    if fault == "intent":
        outcome = outcome.model_copy(update={"intent_id": "different-intent-0000000"})
    else:
        assert outcome.receipt is not None
        fields = {"chat_id": -100999} if fault == "receipt-target" else {"message_url": "https://t.me/lordchrist/2002"}
        outcome = outcome.model_copy(update={"receipt": outcome.receipt.model_copy(update=fields)})
    archive = _zip_bytes(recovery.OUTCOME_FILENAME, outcome.model_dump_json().encode())
    artifacts["artifacts"][0]["digest"] = "sha256:" + hashlib.sha256(archive).hexdigest()
    artifacts["artifacts"][0]["size_in_bytes"] = len(archive)
    with pytest.raises(ValueError):
        recovery.validate_future_outcome_archive(archive, _proof(run, jobs, artifacts, dispatch), dispatch)


def test_future_outcome_fetch_uses_fixed_github_and_validates_all_inputs(monkeypatch: pytest.MonkeyPatch) -> None:
    run, jobs, artifacts, dispatch, archive = _data()
    jobs["total_count"] = len(jobs["jobs"])
    artifacts["total_count"] = len(artifacts["artifacts"])
    calls: list[str] = []

    def fake_json(url: str, *, token: str) -> dict[str, Any]:
        assert token == "fixture-only"
        assert url.startswith("https://api.github.com/repos/FedorMilovanov/video-channel-manager/actions/")
        calls.append(url)
        if "/jobs?" in url:
            return jobs
        if "/artifacts?" in url:
            return artifacts
        return run

    from video_channel_manager.telegram_github_outcome_artifact import MAX_OUTCOME_ARCHIVE_BYTES

    def fake_bytes(url: str, *, token: str, max_bytes: int) -> bytes:
        assert token == "fixture-only"
        assert url.endswith("/actions/artifacts/771/zip")
        assert max_bytes == MAX_OUTCOME_ARCHIVE_BYTES
        calls.append(url)
        return archive

    monkeypatch.setattr(recovery, "_safe_github_json", fake_json)
    monkeypatch.setattr(recovery, "_safe_github_bytes", fake_bytes)
    proof, outcome = recovery.fetch_verified_future_outcome(
        dispatch=dispatch, source_run_id=RUN_ID, source_run_attempt=ATTEMPT, token="fixture-only"
    )
    assert len(calls) == 4 and proof.publication_id == outcome.publication_id == PID
    with pytest.raises(ValueError, match="read credentials"):
        recovery.fetch_verified_future_outcome(
            dispatch=dispatch, source_run_id=RUN_ID, source_run_attempt=ATTEMPT, token=" "
        )
    with pytest.raises(ValueError):
        recovery.fetch_verified_future_outcome(
            dispatch=dispatch, source_run_id="../runs/1", source_run_attempt=ATTEMPT, token="fixture-only"
        )
    with pytest.raises(ValueError, match="differs from source"):
        recovery.fetch_verified_future_outcome(
            dispatch=dispatch, source_run_id="999", source_run_attempt=ATTEMPT, token="fixture-only"
        )
    jobs["total_count"] += 1
    with pytest.raises(ValueError, match="inventory is incomplete"):
        recovery.fetch_verified_future_outcome(
            dispatch=dispatch, source_run_id=RUN_ID, source_run_attempt=ATTEMPT, token="fixture-only"
        )
    jobs["total_count"] -= 1
    artifacts["total_count"] = 100
    with pytest.raises(ValueError, match="inventory is incomplete"):
        recovery.fetch_verified_future_outcome(
            dispatch=dispatch, source_run_id=RUN_ID, source_run_attempt=ATTEMPT, token="fixture-only"
        )
