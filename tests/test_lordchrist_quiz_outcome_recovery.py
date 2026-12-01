from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from _workflow_actions import assert_actions_pinned

import video_channel_manager.telegram_lordchrist_quiz_outcome_artifact as quiz_recovery
from video_channel_manager.telegram_lordchrist_quiz_outcome_artifact import (
    ARCHIVE_STEP,
    FINAL_STATE_STEP,
    OUTCOME_FILENAME,
    PERSIST_STEP,
    SEND_STEP,
    WORKFLOW_PATH,
    artifact_name,
    download_verified_provider_outcome,
    fetch_provider_outcome_artifact_proof,
    main,
    prove_provider_outcome_artifact,
    verify_provider_outcome_archive,
)
from video_channel_manager.telegram_multichannel_outcome import GenericProviderOutcome
from video_channel_manager.telegram_multichannel_state import GenericDispatchEnvelope
from video_channel_manager.telegram_multichannel_transport import GenericSendReceipt, GenericTargetProof

RUN_ID = "46550000001"
ATTEMPT = "1"
PUBLICATION_ID = "lordchrist-quiz-s04-melchizedek-greater"
HEAD_SHA = "1" * 40
WORKFLOW_SHA = "2" * 40
PAYLOAD_SHA = "sha256:" + "3" * 64
PROFILE_SHA = "sha256:" + "4" * 64
RELEASE_SHA = "sha256:" + "5" * 64
NOW = datetime(2026, 12, 1, 10, 17, tzinfo=UTC)


def _dispatch(*, publication_id: str = PUBLICATION_ID) -> GenericDispatchEnvelope:
    target = GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key="lord-god-strength",
        channel_username="@lordchrist",
        profile_sha256=PROFILE_SHA,
        bot_id=8716602202,
        bot_username="preaching_mp3_bot",
        chat_id=-1001295216957,
        chat_username="lordchrist",
        chat_title="Господь Бог — Сила Моя",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=NOW,
    )
    return GenericDispatchEnvelope(
        schema_name="video-channel-manager.telegram-generic-dispatch",
        schema_version=1,
        release_digest=RELEASE_SHA,
        release_id="lordchrist-quiz-series-04-v1",
        project_key="lord-god-strength",
        channel_username="@lordchrist",
        profile_sha256=PROFILE_SHA,
        publication_id=publication_id,
        sequence=1,
        provider_payload_sha256=PAYLOAD_SHA,
        intent_id="intent-lordchrist-quiz-s04-test",
        dispatch_mode="scheduled",
        workflow_run_id=RUN_ID,
        workflow_run_attempt=ATTEMPT,
        github_sha=HEAD_SHA,
        github_workflow_sha=WORKFLOW_SHA,
        target=target,
        prepared_at_utc=NOW,
    )


def _outcome(*, publication_id: str = PUBLICATION_ID, payload_sha: str = PAYLOAD_SHA) -> GenericProviderOutcome:
    return GenericProviderOutcome(
        schema_name="video-channel-manager.telegram-generic-provider-outcome",
        schema_version=1,
        publication_id=publication_id,
        provider_payload_sha256=payload_sha,
        intent_id="intent-lordchrist-quiz-s04-test",
        provider_effect="verified",
        receipt=GenericSendReceipt(
            schema_name="video-channel-manager.telegram-generic-send-receipt",
            schema_version=1,
            project_key="lord-god-strength",
            publication_id=publication_id,
            provider_payload_sha256=payload_sha,
            message_id=2001,
            message_url="https://t.me/lordchrist/2001",
            chat_id=-1001295216957,
            chat_username="lordchrist",
            verified_at_utc=NOW,
        ),
    )


def _zip_bytes(filename: str, body: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(filename, body)
    return buf.getvalue()


def _run(
    *,
    path: str = WORKFLOW_PATH,
    event: str = "schedule",
    conclusion: str = "failure",
    attempt: Any = 1,
    branch: str = "main",
    status: str = "completed",
    head_sha: str = HEAD_SHA,
) -> dict[str, Any]:
    return {
        "run_attempt": attempt,
        "head_branch": branch,
        "head_sha": head_sha,
        "status": status,
        "conclusion": conclusion,
        "path": f"{path}@main",
        "event": event,
    }


def _jobs(
    *,
    persist: str = "success",
    send: str = "success",
    archive: str = "success",
    final_conclusion: str = "failure",
) -> dict[str, Any]:
    return {
        "jobs": [
            {
                "steps": [
                    {"name": PERSIST_STEP, "conclusion": persist},
                    {"name": SEND_STEP, "conclusion": send},
                    {"name": ARCHIVE_STEP, "conclusion": archive},
                    {"name": FINAL_STATE_STEP, "conclusion": final_conclusion},
                ]
            }
        ]
    }


def _artifacts(*, digest: str, size: int, expired: bool = False, run_id: Any = int(RUN_ID)) -> dict[str, Any]:
    return {
        "artifacts": [
            {
                "id": 771,
                "name": artifact_name(RUN_ID, ATTEMPT),
                "expired": expired,
                "digest": digest,
                "size_in_bytes": size,
                "workflow_run": {"id": run_id, "head_sha": HEAD_SHA},
            }
        ]
    }


@pytest.mark.parametrize("event", ["schedule", "workflow_dispatch"])
def test_series04_quiz_outcome_proof_and_archive_round_trip(tmp_path: Path, event: str) -> None:
    outcome_bytes = (_outcome().model_dump_json(indent=2) + "\n").encode("utf-8")
    archive_bytes = _zip_bytes(OUTCOME_FILENAME, outcome_bytes)
    digest = "sha256:" + hashlib.sha256(archive_bytes).hexdigest()

    proof = prove_provider_outcome_artifact(
        run_payload=_run(event=event),
        jobs_payload=_jobs(),
        artifacts_payload=_artifacts(digest=digest, size=len(archive_bytes)),
        dispatch=_dispatch(),
        source_run_id=RUN_ID,
        source_run_attempt=ATTEMPT,
        requested_publication_id=PUBLICATION_ID,
        now=NOW,
    )
    assert proof.workflow_path == WORKFLOW_PATH
    assert proof.event == event
    assert proof.artifact_name == f"lordchrist-quiz-series-outcome-{RUN_ID}-{ATTEMPT}"
    assert verify_provider_outcome_archive(archive_bytes, proof) == outcome_bytes


@pytest.mark.parametrize(
    ("run_payload", "jobs_payload", "message"),
    [
        (_run(attempt="bad"), _jobs(), "run attempt differs"),
        (_run(branch="feature"), _jobs(), "not executed from main"),
        (_run(status="in_progress"), _jobs(), "not completed"),
        (_run(conclusion="success"), _jobs(), "already succeeded"),
        (_run(path=".github/workflows/lordchrist-telegram-poster.yml"), _jobs(), "not the Series 04 quiz"),
        (_run(event="push"), _jobs(), "event does not match"),
        (_run(head_sha="9" * 40), _jobs(), "head SHA differs"),
        (_run(), _jobs(persist="failure"), "durable intent step"),
        (_run(), _jobs(send="failure"), "provider send step"),
        (_run(), _jobs(archive="failure"), "artifact was not archived"),
        (_run(), _jobs(final_conclusion="success"), "already succeeded"),
    ],
)
def test_series04_quiz_outcome_proof_rejects_invalid_run_or_steps(
    run_payload: dict[str, Any], jobs_payload: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        prove_provider_outcome_artifact(
            run_payload=run_payload,
            jobs_payload=jobs_payload,
            artifacts_payload=_artifacts(digest="sha256:" + "6" * 64, size=128),
            dispatch=_dispatch(),
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            requested_publication_id=PUBLICATION_ID,
            now=NOW,
        )


def test_series04_quiz_outcome_proof_rejects_bad_dispatch_and_artifact_metadata() -> None:
    base_art = _artifacts(digest="sha256:" + "6" * 64, size=128)
    with pytest.raises(ValueError, match="not exact @lordchrist"):
        prove_provider_outcome_artifact(
            run_payload=_run(),
            jobs_payload=_jobs(),
            artifacts_payload=base_art,
            dispatch=_dispatch().model_copy(update={"project_key": "other"}),
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            requested_publication_id=PUBLICATION_ID,
            now=NOW,
        )
    with pytest.raises(ValueError, match="run id differs"):
        prove_provider_outcome_artifact(
            run_payload=_run(),
            jobs_payload=_jobs(),
            artifacts_payload=base_art,
            dispatch=_dispatch().model_copy(update={"workflow_run_id": "999"}),
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            requested_publication_id=PUBLICATION_ID,
            now=NOW,
        )
    with pytest.raises(ValueError, match="run attempt differs"):
        prove_provider_outcome_artifact(
            run_payload=_run(),
            jobs_payload=_jobs(),
            artifacts_payload=base_art,
            dispatch=_dispatch().model_copy(update={"workflow_run_attempt": "2"}),
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            requested_publication_id=PUBLICATION_ID,
            now=NOW,
        )
    with pytest.raises(ValueError, match="publication differs"):
        prove_provider_outcome_artifact(
            run_payload=_run(),
            jobs_payload=_jobs(),
            artifacts_payload=base_art,
            dispatch=_dispatch(),
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            requested_publication_id="lordchrist-quiz-s04-other",
            now=NOW,
        )
    with pytest.raises(ValueError, match="not a Series 04 quiz item"):
        prove_provider_outcome_artifact(
            run_payload=_run(),
            jobs_payload=_jobs(),
            artifacts_payload=base_art,
            dispatch=_dispatch(publication_id="lordchrist-quiz-s03-held"),
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            requested_publication_id="lordchrist-quiz-s03-held",
            now=NOW,
        )
    with pytest.raises(ValueError, match="expired"):
        prove_provider_outcome_artifact(
            run_payload=_run(),
            jobs_payload=_jobs(),
            artifacts_payload=_artifacts(digest="sha256:" + "6" * 64, size=128, expired=True),
            dispatch=_dispatch(),
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            requested_publication_id=PUBLICATION_ID,
            now=NOW,
        )
    with pytest.raises(ValueError, match="provenance differs"):
        prove_provider_outcome_artifact(
            run_payload=_run(),
            jobs_payload=_jobs(),
            artifacts_payload=_artifacts(digest="sha256:" + "6" * 64, size=128, run_id=123),
            dispatch=_dispatch(),
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            requested_publication_id=PUBLICATION_ID,
            now=NOW,
        )
    with pytest.raises(ValueError, match="no artifacts list"):
        prove_provider_outcome_artifact(
            run_payload=_run(),
            jobs_payload=_jobs(),
            artifacts_payload={"artifacts": "bad"},
            dispatch=_dispatch(),
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            requested_publication_id=PUBLICATION_ID,
            now=NOW,
        )
    with pytest.raises(ValueError, match="exactly one archived"):
        prove_provider_outcome_artifact(
            run_payload=_run(),
            jobs_payload=_jobs(),
            artifacts_payload={"artifacts": []},
            dispatch=_dispatch(),
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            requested_publication_id=PUBLICATION_ID,
            now=NOW,
        )

    # Archive verification fail-closed guards.
    outcome_bytes = (_outcome().model_dump_json(indent=2) + "\n").encode("utf-8")
    good_zip = _zip_bytes(OUTCOME_FILENAME, outcome_bytes)
    good_digest = "sha256:" + hashlib.sha256(good_zip).hexdigest()
    proof = prove_provider_outcome_artifact(
        run_payload=_run(),
        jobs_payload=_jobs(),
        artifacts_payload=_artifacts(digest=good_digest, size=len(good_zip)),
        dispatch=_dispatch(),
        source_run_id=RUN_ID,
        source_run_attempt=ATTEMPT,
        requested_publication_id=PUBLICATION_ID,
        now=NOW,
    )
    with pytest.raises(ValueError, match="size differs"):
        verify_provider_outcome_archive(good_zip + b"x", proof)
    with pytest.raises(ValueError, match="digest differs"):
        verify_provider_outcome_archive(b"0" * len(good_zip), proof)

    not_zip = b"not-a-zip-archive"
    bad_proof = proof.model_copy(
        update={
            "artifact_size_in_bytes": len(not_zip),
            "artifact_digest": "sha256:" + hashlib.sha256(not_zip).hexdigest(),
        }
    )
    with pytest.raises(ValueError, match="not a valid ZIP"):
        verify_provider_outcome_archive(not_zip, bad_proof)

    wrong_file_zip = _zip_bytes("evil.json", outcome_bytes)
    wrong_file_proof = proof.model_copy(
        update={
            "artifact_size_in_bytes": len(wrong_file_zip),
            "artifact_digest": "sha256:" + hashlib.sha256(wrong_file_zip).hexdigest(),
        }
    )
    with pytest.raises(ValueError, match="unexpected file path"):
        verify_provider_outcome_archive(wrong_file_zip, wrong_file_proof)

    bad_json_zip = _zip_bytes(OUTCOME_FILENAME, b"{not-json")
    bad_json_proof = proof.model_copy(
        update={
            "artifact_size_in_bytes": len(bad_json_zip),
            "artifact_digest": "sha256:" + hashlib.sha256(bad_json_zip).hexdigest(),
        }
    )
    with pytest.raises(ValueError, match="valid outcome JSON"):
        verify_provider_outcome_archive(bad_json_zip, bad_json_proof)


def test_series04_quiz_cli_prove_fetch_and_validate_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outcome_bytes = (_outcome().model_dump_json(indent=2) + "\n").encode("utf-8")
    archive_bytes = _zip_bytes(OUTCOME_FILENAME, outcome_bytes)
    digest = "sha256:" + hashlib.sha256(archive_bytes).hexdigest()

    dispatch_path = tmp_path / "dispatch.json"
    dispatch_path.write_text(_dispatch().model_dump_json(indent=2), encoding="utf-8")
    proof_path = tmp_path / "proof.json"
    outcome_path = tmp_path / "outcome.json"

    def fake_json(url: str, *, token: str) -> dict[str, Any]:
        assert token == "gh-token"
        if "/jobs?" in url:
            return _jobs()
        if "/artifacts?" in url:
            return _artifacts(digest=digest, size=len(archive_bytes))
        return _run()

    monkeypatch.setattr(quiz_recovery, "_safe_github_json", fake_json)
    monkeypatch.setattr(quiz_recovery, "_safe_github_bytes", lambda url, *, token, max_bytes: archive_bytes)
    monkeypatch.setenv("GITHUB_REPOSITORY", "FedorMilovanov/video-channel-manager")
    monkeypatch.setenv("GH_TOKEN", "gh-token")

    assert (
        main(
            [
                "prove",
                "--dispatch",
                str(dispatch_path),
                "--source-run-id",
                RUN_ID,
                "--source-run-attempt",
                ATTEMPT,
                "--publication-id",
                PUBLICATION_ID,
                "--proof-output",
                str(proof_path),
            ]
        )
        == 0
    )
    assert (
        main(
            [
                "fetch",
                "--proof",
                str(proof_path),
                "--outcome-output",
                str(outcome_path),
            ]
        )
        == 0
    )
    assert (
        main(
            [
                "validate",
                "--dispatch",
                str(dispatch_path),
                "--outcome",
                str(outcome_path),
                "--publication-id",
                PUBLICATION_ID,
            ]
        )
        == 0
    )
    assert json.loads(outcome_path.read_text(encoding="utf-8"))["publication_id"] == PUBLICATION_ID

    # Reject wrong repository slug or missing token in direct helper calls.
    with pytest.raises(ValueError, match="exact owner/repository"):
        fetch_provider_outcome_artifact_proof(
            api_url="https://api.github.com",
            repository="../bad",
            token="gh-token",
            dispatch=_dispatch(),
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            requested_publication_id=PUBLICATION_ID,
        )
    with pytest.raises(ValueError, match="read credentials"):
        download_verified_provider_outcome(
            api_url="https://api.github.com",
            repository="FedorMilovanov/video-channel-manager",
            token="  ",
            proof=quiz_recovery.ProviderOutcomeArtifactProof.model_validate_json(
                proof_path.read_text(encoding="utf-8")
            ),
            output=tmp_path / "unused.json",
        )


def test_series04_poster_workflow_integrates_provider_free_reconcile_outcome_mode() -> None:
    workflow = Path(WORKFLOW_PATH).read_text(encoding="utf-8")
    pins = assert_actions_pinned(workflow, source="lordchrist-quiz-series-04-poster.yml")
    assert any(pin.action == "actions/upload-artifact" for pin in pins)
    assert "- reconcile-outcome" in workflow
    assert "RECOVER-LORDCHRIST-QUIZ:$SOURCE_RUN_ID:$SOURCE_RUN_ATTEMPT:$PUBLICATION_ID" in workflow
    assert "telegram_lordchrist_quiz_outcome_artifact prove" in workflow
    assert "telegram_lordchrist_quiz_outcome_artifact fetch" in workflow
    assert "telegram_lordchrist_quiz_outcome_artifact validate" in workflow
    assert 'QUIZ_STATE_BASE_SHA=$(git -C "$STATE_DIR" rev-parse HEAD)' in workflow
    assert "steps.gate.outputs.operation == 'initialize-state' || steps.gate.outputs.operation == 'publish'" in workflow
    # Ensure reconcile-outcome step never receives LORDCHRIST_TELEGRAM_BOT_TOKEN.
    reconcile_section = workflow.split("- name: Reconcile archived quiz outcome without provider access", 1)[1].split(
        "- name: Initialize exact quiz series state", 1
    )[0]
    assert "LORDCHRIST_TELEGRAM_BOT_TOKEN" not in reconcile_section
    assert "secrets." not in reconcile_section
