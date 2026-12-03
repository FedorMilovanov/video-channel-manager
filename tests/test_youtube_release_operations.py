from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from video_channel_manager.youtube_release_operations import (
    adopt_existing,
    initialize_release,
    prepare_plan,
    read_release_status,
    record_manual_evidence,
    release_from_journal,
    release_status_summary,
    status,
    verify_remote_against_evidence,
    video_id_from_release,
)
from video_channel_manager.youtube_release_plan import (
    ABSENCE_EVIDENCE_SCHEMA,
    ABSENCE_EVIDENCE_VERSION,
    build_release_plan,
)
from video_channel_manager.youtube_release_state import (
    build_release_state,
    child_by_id,
    mark_existing_target_absent,
    mark_existing_target_adopted,
    prepare_child,
    transition_child,
)
from video_channel_manager.youtube_stable_state import read_json, write_json_atomic
from video_channel_manager.youtube_upload_plan import (
    LIVE_STATE_EVIDENCE_SCHEMA,
    UploadPlanError,
    adopted_journal,
    build_intent,
    canonical_sha256,
    journal_path,
    planned_journal,
    stable_upload_key,
)

CHANNEL_ID = "UC-78ys2S3cQ3lpqgXfo-SvQ"
VIDEO_ID = "x-puy27S2qs"
REMOTE_REVISION = "sha256:" + "d" * 64
METADATA_READBACK_SHA256 = "sha256:" + "a" * 64


def _intent(tmp_path: Path) -> dict:
    media = tmp_path / "release.mp4"
    media.write_bytes(b"release-operations-fixture")
    media_sha = "sha256:" + hashlib.sha256(media.read_bytes()).hexdigest()
    spec = {
        "schema_name": "video-manager.youtube-video-upload-spec",
        "schema_version": "2.0",
        "project_key": "legendary-poet",
        "account_alias": "legendary-poet",
        "target_channel_id": CHANNEL_ID,
        "expected_media_sha256": media_sha,
        "title": "Black Man",
        "description": "Exact release description",
        "tags": ["Есенин", "Black Man"],
        "privacy_status": "private",
        "contains_synthetic_media": True,
        "self_declared_made_for_kids": False,
    }
    return build_intent(spec, media, created_at="2026-08-10T12:00:00+00:00")


def _plan(tmp_path: Path, *, manual_pin: bool = False) -> dict:
    return build_release_plan(
        _intent(tmp_path),
        final_privacy_status="public",
        manual_pin_evidence_required=manual_pin,
    )


def _live_evidence(plan: dict) -> dict:
    return {
        "schema_name": LIVE_STATE_EVIDENCE_SCHEMA,
        "schema_version": 1,
        "project_key": plan["project_key"],
        "account_alias": plan["account_alias"],
        "channel_id": plan["target_channel_id"],
        "execution_authority": False,
        "provider_writes_authorized": False,
        "video": {
            "video_id": VIDEO_ID,
            "title": "Black Man",
            "privacy_status": "public",
            "uploaded_media_sha256": plan["media"]["sha256"],
        },
    }


def _absence(plan: dict) -> dict:
    return {
        "schema_name": ABSENCE_EVIDENCE_SCHEMA,
        "schema_version": ABSENCE_EVIDENCE_VERSION,
        "project_key": plan["project_key"],
        "account_alias": plan["account_alias"],
        "target_channel_id": plan["target_channel_id"],
        "upload_key_sha256": plan["upload_key_sha256"],
        "media_sha256": plan["media"]["sha256"],
        "provider_effect": "confirmed_absent",
        "provider_writes_performed": 0,
        "reviewed_by": "FedorMilovanov",
        "reviewed_at": "2026-08-10T12:10:00+00:00",
    }


class FakeReadClient:
    def __init__(self, *, channel_id: str = CHANNEL_ID, video_id: str = VIDEO_ID) -> None:
        self.closed = False
        self.video = SimpleNamespace(
            title="Black Man",
            privacy_status="public",
            revision=REMOTE_REVISION,
            ref=SimpleNamespace(channel_id=channel_id, remote_id=video_id),
        )

    def get_video(self, video_id: str):
        assert video_id == VIDEO_ID
        return self.video

    def close(self) -> None:
        self.closed = True


def test_adoption_validates_identity_before_client_builder(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    evidence = _live_evidence(plan)
    evidence["channel_id"] = "UC-wrong"
    evidence_path = tmp_path / "evidence.json"
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
    called = False

    def builder(_alias: str):
        nonlocal called
        called = True
        raise AssertionError("client must not be built")

    with pytest.raises(ValueError):
        adopt_existing(
            argparse.Namespace(
                evidence=evidence_path,
                data_dir=tmp_path / "state",
                output=tmp_path / "result.json",
            ),
            client_builder=builder,
        )
    assert called is False


def test_adoption_reads_exact_target_and_writes_verified_stable_journal(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    evidence = _live_evidence(plan)
    evidence_path = tmp_path / "evidence.json"
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
    client = FakeReadClient()
    result_path = tmp_path / "result.json"
    assert (
        adopt_existing(
            argparse.Namespace(
                evidence=evidence_path,
                data_dir=tmp_path / "state",
                output=result_path,
            ),
            client_builder=lambda _alias: client,
        )
        == 0
    )
    assert client.closed is True
    result = json.loads(result_path.read_text(encoding="utf-8"))
    assert result["provider_writes"] == 0
    assert result["remote_video_id"] == VIDEO_ID
    stable = journal_path(tmp_path / "state", plan["upload_key_sha256"])
    journal = read_json(stable)
    assert journal["provider_effect"] == "verified"
    assert journal["adopted_existing_target"] is True


def test_adoption_is_idempotent_for_same_remote_revision(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    evidence = _live_evidence(plan)
    evidence_path = tmp_path / "evidence.json"
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
    first = FakeReadClient()
    second = FakeReadClient()
    for index, client in enumerate((first, second), start=1):
        assert (
            adopt_existing(
                argparse.Namespace(
                    evidence=evidence_path,
                    data_dir=tmp_path / "state",
                    output=tmp_path / f"result-{index}.json",
                ),
                client_builder=lambda _alias, client=client: client,
            )
            == 0
        )
    result = json.loads((tmp_path / "result-2.json").read_text(encoding="utf-8"))
    assert result["journal_write_performed"] is False


def test_adoption_refuses_provider_channel_mismatch(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    evidence = _live_evidence(plan)
    evidence_path = tmp_path / "evidence.json"
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
    with pytest.raises(UploadPlanError, match="Provider channel mismatch"):
        adopt_existing(
            argparse.Namespace(
                evidence=evidence_path,
                data_dir=tmp_path / "state",
                output=tmp_path / "result.json",
            ),
            client_builder=lambda _alias: FakeReadClient(channel_id="UC-other"),
        )


def test_verify_remote_against_evidence_checks_title_and_privacy(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    evidence = _live_evidence(plan)
    remote = FakeReadClient().video
    verify_remote_against_evidence(evidence=evidence, remote=remote)
    remote.title = "Wrong"
    with pytest.raises(UploadPlanError, match="title"):
        verify_remote_against_evidence(evidence=evidence, remote=remote)


def test_prepare_plan_writes_inert_exact_plan(tmp_path: Path) -> None:
    intent = _intent(tmp_path)
    intent_path = tmp_path / "intent.json"
    intent_path.write_text(json.dumps(intent), encoding="utf-8")
    output = tmp_path / "plan.json"
    assert (
        prepare_plan(
            argparse.Namespace(
                intent=intent_path,
                output=output,
                thumbnail=None,
                playlist=["PL-one"],
                final_privacy="public",
                comment_file=None,
                manual_pin=False,
            )
        )
        == 0
    )
    plan = json.loads(output.read_text(encoding="utf-8"))
    assert plan["provider_write_authorized"] is False
    assert plan["playlist_ids"] == ["PL-one"]


def test_initialize_new_upload_requires_reviewed_absence_evidence(tmp_path: Path) -> None:
    intent = _intent(tmp_path)
    plan = build_release_plan(intent)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    stable = journal_path(tmp_path / "state", plan["upload_key_sha256"])
    write_json_atomic(stable, planned_journal(intent))
    with pytest.raises(UploadPlanError, match="requires --intent"):
        initialize_release(
            argparse.Namespace(
                plan=plan_path,
                data_dir=tmp_path / "state",
                output=tmp_path / "init.json",
                intent=None,
                absence_evidence=None,
            )
        )


def test_initialize_new_upload_binds_absence_proof_and_unlocks_session(tmp_path: Path) -> None:
    intent = _intent(tmp_path)
    plan = build_release_plan(intent)
    plan_path = tmp_path / "plan.json"
    intent_path = tmp_path / "intent.json"
    absence_path = tmp_path / "absence.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    intent_path.write_text(json.dumps(intent), encoding="utf-8")
    absence = _absence(plan)
    absence_path.write_text(json.dumps(absence), encoding="utf-8")
    stable = journal_path(tmp_path / "state", plan["upload_key_sha256"])
    write_json_atomic(stable, planned_journal(intent))
    assert (
        initialize_release(
            argparse.Namespace(
                plan=plan_path,
                data_dir=tmp_path / "state",
                output=tmp_path / "init.json",
                intent=intent_path,
                absence_evidence=absence_path,
            )
        )
        == 0
    )
    journal = read_json(stable)
    assert journal["release_absence_evidence_sha256"] == canonical_sha256(absence)
    assert child_by_id(journal["release"], "existing-target")["provider_effect"] == "confirmed_absent"
    assert child_by_id(journal["release"], "upload-session")["provider_effect"] == "not_dispatched"


def test_initialize_adopted_target_skips_upload_children(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    evidence = _live_evidence(plan)
    journal = adopted_journal(
        evidence,
        remote_video_id=VIDEO_ID,
        remote_channel_id=CHANNEL_ID,
        remote_revision=REMOTE_REVISION,
    )
    stable = journal_path(tmp_path / "state", plan["upload_key_sha256"])
    write_json_atomic(stable, journal)
    assert (
        initialize_release(
            argparse.Namespace(
                plan=plan_path,
                data_dir=tmp_path / "state",
                output=tmp_path / "init.json",
                intent=None,
                absence_evidence=None,
            )
        )
        == 0
    )
    release = read_json(stable)["release"]
    assert child_by_id(release, "existing-target")["provider_effect"] == "verified"
    assert child_by_id(release, "upload-session")["provider_effect"] == "verified"
    assert child_by_id(release, "upload")["provider_effect"] == "verified"
    assert video_id_from_release(read_json(stable), release) == VIDEO_ID


def test_initialize_is_idempotent_for_same_release_plan(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    evidence = _live_evidence(plan)
    stable = journal_path(tmp_path / "state", plan["upload_key_sha256"])
    write_json_atomic(
        stable,
        adopted_journal(
            evidence,
            remote_video_id=VIDEO_ID,
            remote_channel_id=CHANNEL_ID,
            remote_revision=REMOTE_REVISION,
        ),
    )
    first = argparse.Namespace(
        plan=plan_path,
        data_dir=tmp_path / "state",
        output=tmp_path / "init-1.json",
        intent=None,
        absence_evidence=None,
    )
    second = argparse.Namespace(**{**vars(first), "output": tmp_path / "init-2.json"})
    initialize_release(first)
    before = read_json(stable)["release"]
    initialize_release(second)
    after = read_json(stable)["release"]
    assert after == before


def test_release_from_journal_rejects_wrong_plan_binding(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    journal = {
        "release": build_release_state(
            upload_key_sha256=plan["upload_key_sha256"],
            release_plan_sha256="sha256:" + "e" * 64,
        )
    }
    with pytest.raises(UploadPlanError, match="exact release plan"):
        release_from_journal(journal, plan=plan)


def _advance_to_manual_pin(plan: dict) -> dict:
    release = mark_existing_target_adopted(
        build_release_state(
            upload_key_sha256=plan["upload_key_sha256"],
            release_plan_sha256=plan["release_plan_sha256"],
        ),
        video_id=VIDEO_ID,
        remote_revision=REMOTE_REVISION,
        evidence={"adopted": True},
    )
    for child_id in (
        "processing-private",
        "metadata-status",
        "thumbnail",
        "visibility-publication",
        "top-level-comment",
    ):
        release = prepare_child(release, child_id=child_id, payload={"fixture": child_id})
        release = transition_child(
            release,
            child_id=child_id,
            provider_effect="verified",
            remote_id=VIDEO_ID,
            evidence={"fixture": True},
        )
    return release


def test_record_manual_pin_evidence_is_provider_free_and_terminal(tmp_path: Path) -> None:
    plan = _plan(tmp_path, manual_pin=True)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    stable = journal_path(tmp_path / "state", plan["upload_key_sha256"])
    journal = adopted_journal(
        _live_evidence(plan),
        remote_video_id=VIDEO_ID,
        remote_channel_id=CHANNEL_ID,
        remote_revision=REMOTE_REVISION,
    )
    journal["release"] = _advance_to_manual_pin(plan)
    journal["release_plan_sha256"] = plan["release_plan_sha256"]
    write_json_atomic(stable, journal)
    evidence = {
        "release_plan_sha256": plan["release_plan_sha256"],
        "child_id": "manual-pin-evidence",
        "provider_effect": "verified",
        "remote_id": VIDEO_ID,
        "reviewed_by": "FedorMilovanov",
        "reviewed_at": "2026-08-10T12:30:00+00:00",
        "manual_observation": "comment pinned in Studio",
    }
    evidence_path = tmp_path / "manual.json"
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
    assert (
        record_manual_evidence(
            argparse.Namespace(
                plan=plan_path,
                data_dir=tmp_path / "state",
                child="manual-pin-evidence",
                evidence=evidence_path,
            )
        )
        == 0
    )
    child = child_by_id(read_json(stable)["release"], "manual-pin-evidence")
    assert child["provider_effect"] == "verified"
    assert child["evidence_sha256"] == canonical_sha256(evidence)


def _unresolved_metadata_release(
    plan: dict,
    *,
    adopted: bool = True,
    include_readback: bool = True,
    fields_match: bool = True,
    write_response_actual: bool | None = True,
    synthetic_verdict: str = "unobserved",
    synthetic_actual: bool | None = None,
) -> dict:
    release = build_release_state(
        upload_key_sha256=plan["upload_key_sha256"],
        release_plan_sha256=plan["release_plan_sha256"],
    )
    if adopted:
        release = mark_existing_target_adopted(
            release,
            video_id=VIDEO_ID,
            remote_revision=REMOTE_REVISION,
            evidence={"adopted": True},
        )
    else:
        release = mark_existing_target_absent(release, evidence={"reviewed_absent": True})
        release = prepare_child(
            release,
            child_id="upload-session",
            payload={"video_id": VIDEO_ID, "fixture": "new upload session"},
        )
        release = transition_child(
            release,
            child_id="upload-session",
            provider_effect="verified",
            evidence={"session_created": True},
        )
        release = prepare_child(
            release,
            child_id="upload",
            payload={"video_id": VIDEO_ID, "fixture": "new upload"},
        )
        release = transition_child(
            release,
            child_id="upload",
            provider_effect="verified",
            remote_id=VIDEO_ID,
            evidence={"upload_completed": True},
        )
    release = prepare_child(
        release,
        child_id="processing-private",
        payload={"video_id": VIDEO_ID, "fixture": "processing succeeded"},
    )
    release = transition_child(
        release,
        child_id="processing-private",
        provider_effect="verified",
        remote_id=VIDEO_ID,
        evidence={"processing_status": "succeeded", "fixture": True},
    )
    release = prepare_child(
        release,
        child_id="metadata-status",
        payload={"video_id": VIDEO_ID, "status": plan["initial_status"], "snippet": plan["snippet"]},
    )
    metadata_readback = {
        "video_id": VIDEO_ID,
        "fields_match": fields_match,
        "self_declared_made_for_kids_match": fields_match,
        "contains_synthetic_media_verdict": synthetic_verdict,
        "contains_synthetic_media_actual": synthetic_actual,
        "provider_readback_sha256": METADATA_READBACK_SHA256,
    }
    write_response_verdict = (
        "verified" if write_response_actual is True else "mismatch" if write_response_actual is False else "unobserved"
    )
    runtime_updates = {
        "accepted_response": True,
        "metadata_readback": metadata_readback,
        "metadata_write_response": {
            "expected": True,
            "actual": write_response_actual,
            "verdict": write_response_verdict,
        },
    }
    return transition_child(
        release,
        child_id="metadata-status",
        provider_effect="may_exist",
        remote_id=VIDEO_ID,
        evidence={"write_response": runtime_updates["metadata_write_response"], "readback": metadata_readback},
        runtime_updates=runtime_updates if include_readback else {"accepted_response": True},
    )


def _manual_metadata_evidence(plan: dict) -> dict:
    return {
        "release_plan_sha256": plan["release_plan_sha256"],
        "child_id": "metadata-status",
        "provider_effect": "verified",
        "remote_id": VIDEO_ID,
        "reviewed_by": "FedorMilovanov",
        "reviewed_at": "2026-08-10T12:30:00+00:00",
        "evidence_type": "youtube_studio_ai_use",
        "surface": "YouTube Studio",
        "field": "AI use",
        "observed_value": True,
        "manual_observation": "Exact adopted video opened in Studio; Attributes shows AI use = Yes.",
        "provider_readback_sha256": METADATA_READBACK_SHA256,
    }


def test_record_manual_metadata_evidence_requires_exact_studio_binding(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    stable = journal_path(tmp_path / "state", plan["upload_key_sha256"])
    journal = adopted_journal(
        _live_evidence(plan),
        remote_video_id=VIDEO_ID,
        remote_channel_id=CHANNEL_ID,
        remote_revision=REMOTE_REVISION,
    )
    journal["release"] = _unresolved_metadata_release(plan)
    journal["release_plan_sha256"] = plan["release_plan_sha256"]
    write_json_atomic(stable, journal)
    evidence = _manual_metadata_evidence(plan)
    evidence_path = tmp_path / "manual-metadata.json"
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")

    assert (
        record_manual_evidence(
            argparse.Namespace(
                plan=plan_path,
                data_dir=tmp_path / "state",
                child="metadata-status",
                evidence=evidence_path,
            )
        )
        == 0
    )
    child = child_by_id(read_json(stable)["release"], "metadata-status")
    assert child["provider_effect"] == "verified"
    assert child["remote_id"] == VIDEO_ID
    assert child["evidence_sha256"] == canonical_sha256(evidence)


@pytest.mark.parametrize(
    ("field", "invalid_value", "message"),
    [
        ("remote_id", "wrong-video", "exact adopted video ID"),
        ("remote_id", None, "exact adopted video ID"),
        ("evidence_type", "freeform", "evidence_type"),
        ("surface", "browser", "YouTube Studio"),
        ("field", "containsSyntheticMedia", "AI use field"),
        ("observed_value", False, "boolean AI use value Yes"),
        ("manual_observation", "", "manual_observation"),
        ("provider_readback_sha256", "sha256:" + "b" * 64, "same exact-video independent readback"),
    ],
)
def test_record_manual_metadata_evidence_rejects_unbound_or_incomplete_proof(
    tmp_path: Path,
    field: str,
    invalid_value: object,
    message: str,
) -> None:
    plan = _plan(tmp_path)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    stable = journal_path(tmp_path / "state", plan["upload_key_sha256"])
    journal = adopted_journal(
        _live_evidence(plan),
        remote_video_id=VIDEO_ID,
        remote_channel_id=CHANNEL_ID,
        remote_revision=REMOTE_REVISION,
    )
    journal["release"] = _unresolved_metadata_release(plan)
    journal["release_plan_sha256"] = plan["release_plan_sha256"]
    write_json_atomic(stable, journal)
    before = stable.read_bytes()
    evidence = _manual_metadata_evidence(plan)
    evidence[field] = invalid_value
    evidence_path = tmp_path / "manual-metadata.json"
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")

    with pytest.raises(UploadPlanError, match=message):
        record_manual_evidence(
            argparse.Namespace(
                plan=plan_path,
                data_dir=tmp_path / "state",
                child="metadata-status",
                evidence=evidence_path,
            )
        )
    assert stable.read_bytes() == before


def test_record_manual_metadata_evidence_rejects_non_adopted_new_upload(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    stable = journal_path(tmp_path / "state", plan["upload_key_sha256"])
    journal = planned_journal(_intent(tmp_path))
    journal.update(
        {
            "state": "verified",
            "provider_effect": "verified",
            "remote_video_id": VIDEO_ID,
            "remote_revision": REMOTE_REVISION,
            "release_plan_sha256": plan["release_plan_sha256"],
            "release": _unresolved_metadata_release(plan, adopted=False),
        }
    )
    write_json_atomic(stable, journal)
    evidence_path = tmp_path / "manual-metadata.json"
    evidence_path.write_text(json.dumps(_manual_metadata_evidence(plan)), encoding="utf-8")

    before = stable.read_bytes()
    with pytest.raises(UploadPlanError, match="verified adopted existing target"):
        record_manual_evidence(
            argparse.Namespace(
                plan=plan_path,
                data_dir=tmp_path / "state",
                child="metadata-status",
                evidence=evidence_path,
            )
        )
    assert stable.read_bytes() == before


def test_record_manual_metadata_evidence_requires_verified_existing_target_child(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    stable = journal_path(tmp_path / "state", plan["upload_key_sha256"])
    journal = adopted_journal(
        _live_evidence(plan),
        remote_video_id=VIDEO_ID,
        remote_channel_id=CHANNEL_ID,
        remote_revision=REMOTE_REVISION,
    )
    journal["release"] = _unresolved_metadata_release(plan)
    journal["release_plan_sha256"] = plan["release_plan_sha256"]
    existing_target = next(child for child in journal["release"]["children"] if child["child_id"] == "existing-target")
    existing_target["provider_effect"] = "confirmed_absent"
    existing_target["remote_id"] = None
    write_json_atomic(stable, journal)
    evidence_path = tmp_path / "manual-metadata.json"
    evidence_path.write_text(json.dumps(_manual_metadata_evidence(plan)), encoding="utf-8")

    before = stable.read_bytes()
    with pytest.raises(UploadPlanError, match="verified adopted existing target"):
        record_manual_evidence(
            argparse.Namespace(
                plan=plan_path,
                data_dir=tmp_path / "state",
                child="metadata-status",
                evidence=evidence_path,
            )
        )
    assert stable.read_bytes() == before


def test_record_manual_metadata_evidence_rejects_readback_for_another_video(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    stable = journal_path(tmp_path / "state", plan["upload_key_sha256"])
    journal = adopted_journal(
        _live_evidence(plan),
        remote_video_id=VIDEO_ID,
        remote_channel_id=CHANNEL_ID,
        remote_revision=REMOTE_REVISION,
    )
    journal["release"] = _unresolved_metadata_release(plan)
    journal["release_plan_sha256"] = plan["release_plan_sha256"]
    metadata_child = next(child for child in journal["release"]["children"] if child["child_id"] == "metadata-status")
    metadata_child["runtime"]["metadata_readback"]["video_id"] = "different-video"
    write_json_atomic(stable, journal)
    evidence_path = tmp_path / "manual-metadata.json"
    evidence_path.write_text(json.dumps(_manual_metadata_evidence(plan)), encoding="utf-8")

    before = stable.read_bytes()
    with pytest.raises(UploadPlanError, match="exact-video independent readback"):
        record_manual_evidence(
            argparse.Namespace(
                plan=plan_path,
                data_dir=tmp_path / "state",
                child="metadata-status",
                evidence=evidence_path,
            )
        )
    assert stable.read_bytes() == before


def test_record_manual_metadata_evidence_rejects_false_synthetic_readback(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    stable = journal_path(tmp_path / "state", plan["upload_key_sha256"])
    journal = adopted_journal(
        _live_evidence(plan),
        remote_video_id=VIDEO_ID,
        remote_channel_id=CHANNEL_ID,
        remote_revision=REMOTE_REVISION,
    )
    journal["release"] = _unresolved_metadata_release(
        plan,
        synthetic_verdict="mismatch",
        synthetic_actual=False,
    )
    journal["release_plan_sha256"] = plan["release_plan_sha256"]
    write_json_atomic(stable, journal)
    evidence_path = tmp_path / "manual-metadata.json"
    evidence_path.write_text(json.dumps(_manual_metadata_evidence(plan)), encoding="utf-8")

    before = stable.read_bytes()
    with pytest.raises(UploadPlanError, match="unobserved synthetic field"):
        record_manual_evidence(
            argparse.Namespace(
                plan=plan_path,
                data_dir=tmp_path / "state",
                child="metadata-status",
                evidence=evidence_path,
            )
        )
    assert stable.read_bytes() == before


def test_record_manual_metadata_evidence_rejects_missing_independent_readback(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    stable = journal_path(tmp_path / "state", plan["upload_key_sha256"])
    journal = adopted_journal(
        _live_evidence(plan),
        remote_video_id=VIDEO_ID,
        remote_channel_id=CHANNEL_ID,
        remote_revision=REMOTE_REVISION,
    )
    journal["release"] = _unresolved_metadata_release(plan, include_readback=False)
    journal["release_plan_sha256"] = plan["release_plan_sha256"]
    write_json_atomic(stable, journal)
    evidence_path = tmp_path / "manual-metadata.json"
    evidence_path.write_text(json.dumps(_manual_metadata_evidence(plan)), encoding="utf-8")

    before = stable.read_bytes()
    with pytest.raises(UploadPlanError, match="saved independent metadata readback"):
        record_manual_evidence(
            argparse.Namespace(
                plan=plan_path,
                data_dir=tmp_path / "state",
                child="metadata-status",
                evidence=evidence_path,
            )
        )
    assert stable.read_bytes() == before


def test_record_manual_metadata_evidence_rejects_other_metadata_mismatch(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    stable = journal_path(tmp_path / "state", plan["upload_key_sha256"])
    journal = adopted_journal(
        _live_evidence(plan),
        remote_video_id=VIDEO_ID,
        remote_channel_id=CHANNEL_ID,
        remote_revision=REMOTE_REVISION,
    )
    journal["release"] = _unresolved_metadata_release(plan, fields_match=False)
    journal["release_plan_sha256"] = plan["release_plan_sha256"]
    write_json_atomic(stable, journal)
    evidence_path = tmp_path / "manual-metadata.json"
    evidence_path.write_text(json.dumps(_manual_metadata_evidence(plan)), encoding="utf-8")

    before = stable.read_bytes()
    with pytest.raises(UploadPlanError, match="unobserved synthetic field"):
        record_manual_evidence(
            argparse.Namespace(
                plan=plan_path,
                data_dir=tmp_path / "state",
                child="metadata-status",
                evidence=evidence_path,
            )
        )
    assert stable.read_bytes() == before


def test_record_manual_metadata_evidence_rejects_false_write_response(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    stable = journal_path(tmp_path / "state", plan["upload_key_sha256"])
    journal = adopted_journal(
        _live_evidence(plan),
        remote_video_id=VIDEO_ID,
        remote_channel_id=CHANNEL_ID,
        remote_revision=REMOTE_REVISION,
    )
    journal["release"] = _unresolved_metadata_release(plan, write_response_actual=False)
    journal["release_plan_sha256"] = plan["release_plan_sha256"]
    write_json_atomic(stable, journal)
    evidence_path = tmp_path / "manual-metadata.json"
    evidence_path.write_text(json.dumps(_manual_metadata_evidence(plan)), encoding="utf-8")

    before = stable.read_bytes()
    with pytest.raises(UploadPlanError, match="cannot override a contradictory synthetic disclosure write response"):
        record_manual_evidence(
            argparse.Namespace(
                plan=plan_path,
                data_dir=tmp_path / "state",
                child="metadata-status",
                evidence=evidence_path,
            )
        )
    assert stable.read_bytes() == before


def test_record_manual_evidence_rejects_unreviewed_or_wrong_child(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    evidence_path = tmp_path / "manual.json"
    evidence_path.write_text(
        json.dumps(
            {
                "release_plan_sha256": plan["release_plan_sha256"],
                "child_id": "upload",
                "provider_effect": "verified",
                "reviewed_by": "FedorMilovanov",
                "reviewed_at": "2026-08-10T12:30:00+00:00",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(UploadPlanError, match="not allowed"):
        record_manual_evidence(
            argparse.Namespace(
                plan=plan_path,
                data_dir=tmp_path / "state",
                child="upload",
                evidence=evidence_path,
            )
        )


def test_status_prints_safe_release_summary(capsys, tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    stable = journal_path(tmp_path / "state", plan["upload_key_sha256"])
    journal = adopted_journal(
        _live_evidence(plan),
        remote_video_id=VIDEO_ID,
        remote_channel_id=CHANNEL_ID,
        remote_revision=REMOTE_REVISION,
    )
    journal["release"] = mark_existing_target_adopted(
        build_release_state(
            upload_key_sha256=plan["upload_key_sha256"],
            release_plan_sha256=plan["release_plan_sha256"],
        ),
        video_id=VIDEO_ID,
        remote_revision=REMOTE_REVISION,
        evidence={"adopted": True},
    )
    journal["release_plan_sha256"] = plan["release_plan_sha256"]
    write_json_atomic(stable, journal)
    before = stable.read_bytes()
    assert status(argparse.Namespace(plan=plan_path, data_dir=tmp_path / "state")) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["release_plan_sha256"] == plan["release_plan_sha256"]
    assert printed["disposition"] == "review_pending_child"
    assert printed["next_child_id"] == "processing-private"
    assert printed["grants_execution_authority"] is False
    assert stable.read_bytes() == before
    assert printed["project_key"] == "legendary-poet"
    assert printed["target_channel_id"] == CHANNEL_ID

    from typer.testing import CliRunner

    from video_channel_manager.cli.app import app

    runner = CliRunner()
    command = ["youtube", "release-status", "--plan", str(plan_path), "--data-dir"]
    result = runner.invoke(app, [*command, str(tmp_path / "state")])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == printed
    assert stable.read_bytes() == before
    relative = runner.invoke(app, [*command, "state"])
    assert relative.exit_code == 2
    assert "absolute data directory" in relative.output

    journal["target_channel_id"] = "UC-other"
    write_json_atomic(stable, journal)
    with pytest.raises(UploadPlanError, match="identity mismatch: target_channel_id"):
        read_release_status(plan_path, tmp_path / "state")
    rejected = runner.invoke(app, [*command, str(tmp_path / "state")])
    assert rejected.exit_code == 2
    assert "identity mismatch: target_channel_id" in rejected.output


def test_release_status_distinguishes_uninitialized_plan(tmp_path: Path) -> None:
    intent = _intent(tmp_path)
    plan = build_release_plan(intent)
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    data_dir = tmp_path / "state"
    stable = journal_path(data_dir, plan["upload_key_sha256"])
    journal = planned_journal(intent)
    write_json_atomic(stable, journal)
    before = stable.read_bytes()
    summary = read_release_status(plan_path, data_dir)
    assert summary["disposition"] == "initialization_required"
    assert summary["next_child_id"] is None
    assert summary["children"] == []
    assert summary["grants_execution_authority"] is False
    assert stable.read_bytes() == before

    journal["active_intent_sha256"] = "sha256:" + "e" * 64
    write_json_atomic(stable, journal)
    with pytest.raises(UploadPlanError, match="uninitialized planned journal"):
        read_release_status(plan_path, data_dir)

    journal["active_intent_sha256"] = intent["intent_sha256"]
    journal["schema_version"] = "1.0"
    write_json_atomic(stable, journal)
    with pytest.raises(UploadPlanError, match="Unsupported release status journal schema"):
        read_release_status(plan_path, data_dir)


def test_release_status_rejects_different_playlist_children(tmp_path: Path) -> None:
    intent = _intent(tmp_path)
    plan = build_release_plan(intent, playlist_ids=["PL-one"])
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    data_dir = tmp_path / "state"
    stable = journal_path(data_dir, plan["upload_key_sha256"])
    journal = planned_journal(intent)
    journal["release"] = build_release_state(
        upload_key_sha256=plan["upload_key_sha256"],
        release_plan_sha256=plan["release_plan_sha256"],
        playlist_ids=["PL-other"],
    )
    write_json_atomic(stable, journal)
    with pytest.raises(UploadPlanError, match="playlist children differ"):
        read_release_status(plan_path, data_dir)


def test_release_status_summary_never_exposes_runtime(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    state = mark_existing_target_absent(
        build_release_state(
            upload_key_sha256=plan["upload_key_sha256"],
            release_plan_sha256=plan["release_plan_sha256"],
        ),
        evidence={"reviewed": True},
    )
    state = prepare_child(state, child_id="upload-session", payload={"start": True})
    state = transition_child(
        state,
        child_id="upload-session",
        provider_effect="verified",
        evidence={"session_created": True},
        runtime_updates={"session_url": "https://example.invalid/private-session", "future": {"secret": "private"}},
    )
    snapshot = json.dumps(state, sort_keys=True)
    summary = release_status_summary(state)
    assert summary["next_child_id"] == "upload"
    assert summary["disposition"] == "review_pending_child"
    assert summary["provider_writes_performed"] == 0
    assert all("runtime" not in child for child in summary["children"])
    assert "private-session" not in json.dumps(summary)
    assert "secret" not in json.dumps(summary)
    assert json.dumps(state, sort_keys=True) == snapshot


def test_release_status_summary_reports_ambiguous_effect(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    state = mark_existing_target_absent(
        build_release_state(
            upload_key_sha256=plan["upload_key_sha256"],
            release_plan_sha256=plan["release_plan_sha256"],
        ),
        evidence={"reviewed": True},
    )
    state = prepare_child(state, child_id="upload-session", payload={"start": True})
    state = transition_child(state, child_id="upload-session", provider_effect="may_exist")
    summary = release_status_summary(state)
    assert summary["disposition"] == "reconcile_read_only"
    assert summary["blocking_child_ids"] == ["upload-session"]
    assert summary["next_child_id"] is None
    assert summary["grants_execution_authority"] is False


def test_release_status_summary_complete_does_not_authorize_writes(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    state = mark_existing_target_absent(
        build_release_state(
            upload_key_sha256=plan["upload_key_sha256"],
            release_plan_sha256=plan["release_plan_sha256"],
        ),
        evidence={"reviewed": True},
    )
    for child in state["children"][1:]:
        child_id = child["child_id"]
        state = prepare_child(state, child_id=child_id, payload={"fixture": child_id})
        state = transition_child(state, child_id=child_id, provider_effect="verified", evidence={"fixture": True})
    summary = release_status_summary(state)
    assert summary["disposition"] == "complete"
    assert summary["next_child_id"] is None
    assert summary["blocking_child_ids"] == []
    assert summary["verified_child_count"] == summary["child_count"] - 1
    assert summary["grants_execution_authority"] is False


def test_stable_upload_key_for_live_evidence_matches_release_plan(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    assert plan["upload_key_sha256"] == stable_upload_key(
        project_key=plan["project_key"],
        target_channel_id=plan["target_channel_id"],
        media_sha256=plan["media"]["sha256"],
    )
