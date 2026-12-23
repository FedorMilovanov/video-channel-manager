from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest

from video_channel_manager.youtube_release_execution import (
    canonical_sha256,
    execute_child,
    execute_next,
    metadata_verdict,
    processing_verdict,
    reconcile,
    status_fields_verdict,
    status_for_update,
)
from video_channel_manager.youtube_release_plan import (
    ABSENCE_EVIDENCE_SCHEMA,
    ABSENCE_EVIDENCE_VERSION,
    EXECUTION_APPROVAL_SCHEMA,
    EXECUTION_APPROVAL_VERSION,
    build_release_plan,
    execution_approval_digest,
    validate_absence_evidence,
)
from video_channel_manager.youtube_release_provider import ReleaseProviderResult
from video_channel_manager.youtube_release_state import (
    build_release_state,
    child_by_id,
    mark_existing_target_absent,
    prepare_child,
    transition_child,
)
from video_channel_manager.youtube_stable_state import read_json, stable_key_mutation_lock, write_json_atomic
from video_channel_manager.youtube_upload_plan import (
    UploadPlanError,
    build_intent,
    journal_path,
    planned_journal,
)

CHANNEL_ID = "UC-78ys2S3cQ3lpqgXfo-SvQ"
SHA_X = "sha256:" + "f" * 64
SESSION = "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=fixture"


def _fixture(
    tmp_path: Path,
    *,
    playlists: list[str] | None = None,
    final_privacy_status: str = "public",
) -> tuple[dict, Path, Path, str]:
    media = tmp_path / "release.mp4"
    media.write_bytes(b"guarded-release-fixture")
    media_sha = "sha256:" + hashlib.sha256(media.read_bytes()).hexdigest()
    spec = {
        "schema_name": "video-manager.youtube-video-upload-spec",
        "schema_version": "2.0",
        "project_key": "legendary-poet",
        "account_alias": "legendary-poet",
        "target_channel_id": CHANNEL_ID,
        "expected_media_sha256": media_sha,
        "title": "Black Man",
        "description": "Exact release",
        "tags": ["Есенин", "Black Man"],
        "privacy_status": "private",
        "contains_synthetic_media": True,
        "self_declared_made_for_kids": False,
    }
    intent = build_intent(spec, media, created_at="2026-08-10T12:00:00+00:00")
    plan = build_release_plan(
        intent,
        playlist_ids=playlists or [],
        final_privacy_status=final_privacy_status,
    )
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    data_dir = tmp_path / "state"
    stable = journal_path(data_dir, plan["upload_key_sha256"])
    absence = {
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
    absence_sha = validate_absence_evidence(absence, plan=plan)
    release = mark_existing_target_absent(
        build_release_state(
            upload_key_sha256=plan["upload_key_sha256"],
            release_plan_sha256=plan["release_plan_sha256"],
            playlist_ids=list(plan["playlist_ids"]),
        ),
        evidence=absence,
    )
    journal = planned_journal(intent)
    journal["release"] = release
    journal["release_plan_sha256"] = plan["release_plan_sha256"]
    journal["release_absence_evidence_sha256"] = absence_sha
    write_json_atomic(stable, journal)
    return plan, plan_path, stable, absence_sha


def _approval(plan: dict, child_id: str, absence_sha: str) -> dict:
    approval = {
        "schema_name": EXECUTION_APPROVAL_SCHEMA,
        "schema_version": EXECUTION_APPROVAL_VERSION,
        "approval_id": "test-execution-approval",
        "release_plan_sha256": plan["release_plan_sha256"],
        "project_key": plan["project_key"],
        "account_alias": plan["account_alias"],
        "target_channel_id": plan["target_channel_id"],
        "upload_key_sha256": plan["upload_key_sha256"],
        "approved_child_ids": [child_id],
        "existing_target_absence_evidence_sha256": absence_sha,
        "provider_writes_authorized": True,
        "reviewed_by": "FedorMilovanov",
        "reviewed_at": "2026-08-10T12:20:00+00:00",
    }
    approval["approval_sha256"] = execution_approval_digest(approval)
    return approval


def _write_approval(tmp_path: Path, approval: dict) -> Path:
    path = tmp_path / "approval.json"
    path.write_text(json.dumps(approval), encoding="utf-8")
    return path


def _advance(
    release: dict,
    child_id: str,
    *,
    remote_id: str | None = None,
    runtime: dict[str, Any] | None = None,
) -> dict:
    release = prepare_child(release, child_id=child_id, payload={"fixture": child_id})
    return transition_child(
        release,
        child_id=child_id,
        provider_effect="verified",
        remote_id=remote_id,
        evidence={"fixture": True},
        runtime_updates=runtime,
    )


def _release(stable: Path) -> dict:
    return read_json(stable)["release"]


def _status_intent_runtime(payload: dict[str, Any]) -> dict[str, Any]:
    status = payload["status"]
    return {
        "status_update_payload": status,
        "status_update_payload_sha256": canonical_sha256(status),
        "status_update_video_id": payload["video_id"],
        "status_update_target_channel_id": payload["target_channel_id"],
        "status_update_intent_sha256": canonical_sha256(payload),
    }


class FakeProvider:
    def __init__(self) -> None:
        self.closed = False
        self.readbacks: list[dict[str, Any]] = []
        self.playlist_answers: list[bool] = []
        self.session_result = ReleaseProviderResult(
            provider_effect="verified",
            evidence={"session": True},
            runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
        )
        self.upload_result = ReleaseProviderResult(
            provider_effect="verified",
            remote_id="video123",
            evidence={"upload": True},
            runtime={"next_offset": 23, "resume_requires_status_query": False},
        )
        self.status_result = ReleaseProviderResult(
            provider_effect="confirmed_absent",
            evidence={"range": "bytes=0-9"},
            runtime={"next_offset": 10, "resume_requires_status_query": False},
        )
        self.metadata_result = ReleaseProviderResult(
            provider_effect="may_exist",
            remote_id="video123",
            evidence={"accepted_response": True},
            runtime={"accepted_response": True},
        )
        self.thumbnail_result = ReleaseProviderResult(
            provider_effect="verified", remote_id="video123", evidence={"thumbnail": True}
        )
        self.playlist_result = ReleaseProviderResult(
            provider_effect="may_exist",
            remote_id="membership-1",
            evidence={"accepted_response": True},
        )
        self.visibility_result = ReleaseProviderResult(
            provider_effect="may_exist",
            remote_id="video123",
            evidence={"accepted_response": True},
        )
        self.comment_result = ReleaseProviderResult(
            provider_effect="verified", remote_id="comment-1", evidence={"comment": True}
        )
        self.calls: list[str] = []
        self.metadata_status_payload: dict[str, Any] | None = None
        self.visibility_status_payload: dict[str, Any] | None = None

    def close(self) -> None:
        self.closed = True

    def read_video(self, video_id: str) -> dict[str, Any]:
        self.calls.append("read_video")
        assert video_id == "video123"
        if not self.readbacks:
            raise AssertionError("missing fake readback")
        raw = dict(self.readbacks.pop(0))
        raw.setdefault("id", video_id)
        snippet = dict(raw.get("snippet") or {})
        snippet.setdefault("channelId", CHANNEL_ID)
        raw["snippet"] = snippet
        return raw

    def playlist_contains_video(self, playlist_id: str, video_id: str) -> bool:
        self.calls.append("playlist_contains")
        assert playlist_id.startswith("PL")
        assert video_id == "video123"
        return self.playlist_answers.pop(0)

    def start_upload_session(self, **kwargs) -> ReleaseProviderResult:
        self.calls.append("start_upload_session")
        return self.session_result

    def upload_media(self, **kwargs) -> ReleaseProviderResult:
        self.calls.append("upload_media")
        return self.upload_result

    def query_upload_status(self, **kwargs) -> ReleaseProviderResult:
        self.calls.append("query_upload_status")
        return self.status_result

    def update_metadata_status(self, **kwargs) -> ReleaseProviderResult:
        self.calls.append("update_metadata_status")
        self.metadata_status_payload = dict(kwargs["status"])
        return self.metadata_result

    def set_thumbnail(self, **kwargs) -> ReleaseProviderResult:
        self.calls.append("set_thumbnail")
        return self.thumbnail_result

    def insert_playlist_item(self, **kwargs) -> ReleaseProviderResult:
        self.calls.append("insert_playlist_item")
        return self.playlist_result

    def update_visibility(self, **kwargs) -> ReleaseProviderResult:
        self.calls.append("update_visibility")
        self.visibility_status_payload = dict(kwargs["status"])
        return self.visibility_result

    def create_top_level_comment(self, **kwargs) -> ReleaseProviderResult:
        self.calls.append("create_top_level_comment")
        return self.comment_result


def test_metadata_verdict_accepts_tag_reordering_but_requires_observed_boolean(tmp_path: Path) -> None:
    plan, _, _, _ = _fixture(tmp_path)
    raw = {
        "snippet": {
            "title": plan["snippet"]["title"],
            "description": plan["snippet"]["description"],
            "categoryId": plan["snippet"]["categoryId"],
            "tags": list(reversed(plan["snippet"]["tags"])),
        },
        "status": {**plan["initial_status"]},
    }
    verified, evidence = metadata_verdict(plan, raw)
    assert verified is True
    assert evidence["contains_synthetic_media_verdict"] == "verified"
    del raw["status"]["containsSyntheticMedia"]
    verified, evidence = metadata_verdict(plan, raw)
    assert verified is False
    assert evidence["contains_synthetic_media_verdict"] == "unobserved"


def test_metadata_verdict_requires_observed_self_declared_made_for_kids(tmp_path: Path) -> None:
    plan, _, _, _ = _fixture(tmp_path)
    raw = {
        "snippet": {
            "title": plan["snippet"]["title"],
            "description": plan["snippet"]["description"],
            "categoryId": plan["snippet"]["categoryId"],
            "tags": list(plan["snippet"]["tags"]),
        },
        "status": {**plan["initial_status"]},
    }
    del raw["status"]["selfDeclaredMadeForKids"]
    verified, evidence = metadata_verdict(plan, raw)
    assert verified is False
    assert evidence["self_declared_made_for_kids_match"] is False


def test_metadata_verdict_preserves_tag_multiplicity(tmp_path: Path) -> None:
    plan, _, _, _ = _fixture(tmp_path)
    raw = {
        "snippet": {
            "title": plan["snippet"]["title"],
            "description": plan["snippet"]["description"],
            "categoryId": plan["snippet"]["categoryId"],
            "tags": [plan["snippet"]["tags"][0], plan["snippet"]["tags"][0]],
        },
        "status": {**plan["initial_status"]},
    }
    assert metadata_verdict(plan, raw)[0] is False


def test_processing_verdict_requires_target_private_and_succeeded(tmp_path: Path) -> None:
    plan, _, _, _ = _fixture(tmp_path)
    good = {
        "snippet": {"channelId": CHANNEL_ID},
        "status": {"privacyStatus": "private"},
        "processingDetails": {"processingStatus": "succeeded"},
    }
    assert processing_verdict(plan, good)[0] == "verified"
    good["processingDetails"]["processingStatus"] = "processing"
    assert processing_verdict(plan, good)[0] == "not_ready"
    good["processingDetails"]["processingStatus"] = "failed"
    assert processing_verdict(plan, good)[0] == "blocked"


def test_execute_requires_explicit_flag_before_provider_builder(tmp_path: Path) -> None:
    plan, plan_path, _, absence_sha = _fixture(tmp_path)
    approval_path = _write_approval(tmp_path, _approval(plan, "upload-session", absence_sha))
    called = False

    def builder(_alias: str):
        nonlocal called
        called = True
        raise AssertionError("provider must not be built")

    with pytest.raises(UploadPlanError, match="explicit --execute"):
        execute_next(
            argparse.Namespace(
                execute=False,
                plan=plan_path,
                approval=approval_path,
                data_dir=tmp_path / "state",
            ),
            provider_builder=builder,
        )
    assert called is False


def test_wrong_approval_is_rejected_before_provider_builder(tmp_path: Path) -> None:
    plan, plan_path, _, absence_sha = _fixture(tmp_path)
    approval_path = _write_approval(tmp_path, _approval(plan, "upload", absence_sha))
    called = False

    def builder(_alias: str):
        nonlocal called
        called = True
        raise AssertionError("provider must not be built")

    with pytest.raises(UploadPlanError, match="does not authorize release child upload-session"):
        execute_next(
            argparse.Namespace(
                execute=True,
                plan=plan_path,
                approval=approval_path,
                data_dir=tmp_path / "state",
            ),
            provider_builder=builder,
        )
    assert called is False


def test_upload_session_is_pessimistically_may_exist_before_provider_call(tmp_path: Path) -> None:
    plan, plan_path, stable, absence_sha = _fixture(tmp_path)
    approval_path = _write_approval(tmp_path, _approval(plan, "upload-session", absence_sha))

    class InspectingProvider(FakeProvider):
        def start_upload_session(self, **kwargs) -> ReleaseProviderResult:
            assert child_by_id(_release(stable), "upload-session")["provider_effect"] == "may_exist"
            return super().start_upload_session(**kwargs)

    fake = InspectingProvider()
    assert (
        execute_next(
            argparse.Namespace(
                execute=True,
                plan=plan_path,
                approval=approval_path,
                data_dir=tmp_path / "state",
            ),
            provider_builder=lambda _alias: fake,
        )
        == 0
    )
    child = child_by_id(_release(stable), "upload-session")
    assert child["provider_effect"] == "verified"
    assert child["runtime"]["session_url"] == SESSION
    assert fake.closed is True


def test_ambiguous_upload_blocks_next_until_reconcile(tmp_path: Path) -> None:
    plan, _, stable, _ = _fixture(tmp_path)
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    journal["release"] = release
    write_json_atomic(stable, journal)
    fake = FakeProvider()
    fake.upload_result = ReleaseProviderResult(
        provider_effect="may_exist",
        evidence={"timeout": True},
        runtime={"resume_requires_status_query": True},
    )
    release = execute_child(
        child_id="upload",
        plan=plan,
        journal=journal,
        release=release,
        stable_journal=stable,
        provider=fake,
    )
    assert child_by_id(release, "upload")["provider_effect"] == "may_exist"
    assert child_by_id(release, "upload")["runtime"]["resume_requires_status_query"] is True


def test_reconcile_upload_uses_status_query_and_persists_exact_offset(tmp_path: Path) -> None:
    _plan, plan_path, stable, _ = _fixture(tmp_path)
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    release = prepare_child(release, child_id="upload", payload={"fixture": "upload"})
    release = transition_child(
        release,
        child_id="upload",
        provider_effect="may_exist",
        runtime_updates={"resume_requires_status_query": True},
    )
    journal["release"] = release
    write_json_atomic(stable, journal)
    fake = FakeProvider()
    assert (
        reconcile(
            argparse.Namespace(plan=plan_path, data_dir=tmp_path / "state"),
            provider_builder=lambda _alias: fake,
        )
        == 0
    )
    upload = child_by_id(_release(stable), "upload")
    assert upload["provider_effect"] == "confirmed_absent"
    assert upload["runtime"]["next_offset"] == 10
    assert fake.calls == ["query_upload_status"]


def test_metadata_exact_readback_skips_mutation(tmp_path: Path) -> None:
    plan, _, stable, _ = _fixture(tmp_path)
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    release = _advance(release, "upload", remote_id="video123")
    release = _advance(release, "processing-private", remote_id="video123")
    journal["release"] = release
    fake = FakeProvider()
    fake.readbacks = [
        {
            "snippet": {
                **plan["snippet"],
                "tags": list(reversed(plan["snippet"]["tags"])),
            },
            "status": {**plan["initial_status"], "publicStatsViewable": False},
        }
    ]
    release = execute_child(
        child_id="metadata-status",
        plan=plan,
        journal=journal,
        release=release,
        stable_journal=stable,
        provider=fake,
    )
    assert child_by_id(release, "metadata-status")["provider_effect"] == "verified"
    assert fake.calls == ["read_video"]


def test_metadata_accepted_but_unobserved_synthetic_stays_may_exist(tmp_path: Path) -> None:
    plan, _, stable, _ = _fixture(tmp_path)
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    release = _advance(release, "upload", remote_id="video123")
    release = _advance(release, "processing-private", remote_id="video123")
    journal["release"] = release
    readback = {
        "snippet": dict(plan["snippet"]),
        "status": {
            **plan["initial_status"],
            "publicStatsViewable": False,
            "publishAt": "2099-12-10T12:00:00Z",
        },
    }
    del readback["status"]["containsSyntheticMedia"]
    fake = FakeProvider()
    fake.readbacks = [readback, readback]
    release = execute_child(
        child_id="metadata-status",
        plan=plan,
        journal=journal,
        release=release,
        stable_journal=stable,
        provider=fake,
    )
    metadata_child = child_by_id(release, "metadata-status")
    assert metadata_child["provider_effect"] == "may_exist"
    assert metadata_child["runtime"]["metadata_readback"]["video_id"] == "video123"
    assert metadata_child["runtime"]["metadata_readback"]["fields_match"] is True
    assert metadata_child["runtime"]["metadata_readback"]["contains_synthetic_media_verdict"] == "unobserved"
    assert fake.calls == ["read_video", "update_metadata_status", "read_video"]
    assert fake.metadata_status_payload is not None
    assert fake.metadata_status_payload["publicStatsViewable"] is False
    assert fake.metadata_status_payload["publishAt"] == "2099-12-10T12:00:00Z"


def test_metadata_status_refuses_to_reapply_expired_publish_at_before_mutation(
    tmp_path: Path,
) -> None:
    plan, _, stable, _ = _fixture(tmp_path)
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    release = _advance(release, "upload", remote_id="video123")
    release = _advance(release, "processing-private", remote_id="video123")
    journal["release"] = release
    readback = {
        "snippet": dict(plan["snippet"]),
        "status": {
            **plan["initial_status"],
            "publicStatsViewable": True,
            "publishAt": "2020-01-01T00:00:00Z",
        },
    }
    del readback["status"]["containsSyntheticMedia"]
    before = stable.read_bytes()
    fake = FakeProvider()
    fake.readbacks = [readback]

    with pytest.raises(UploadPlanError, match="not a future timestamp"):
        execute_child(
            child_id="metadata-status",
            plan=plan,
            journal=journal,
            release=release,
            stable_journal=stable,
            provider=fake,
        )
    assert fake.calls == ["read_video"]
    assert stable.read_bytes() == before


def test_metadata_status_refuses_to_mutate_when_public_stats_readback_is_unobserved(
    tmp_path: Path,
) -> None:
    plan, _, stable, _ = _fixture(tmp_path)
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    release = _advance(release, "upload", remote_id="video123")
    release = _advance(release, "processing-private", remote_id="video123")
    journal["release"] = release
    readback = {"snippet": dict(plan["snippet"]), "status": {**plan["initial_status"]}}
    del readback["status"]["containsSyntheticMedia"]
    before = stable.read_bytes()
    fake = FakeProvider()
    fake.readbacks = [readback]

    with pytest.raises(UploadPlanError, match="publicStatsViewable is unobserved"):
        execute_child(
            child_id="metadata-status",
            plan=plan,
            journal=journal,
            release=release,
            stable_journal=stable,
            provider=fake,
        )
    assert fake.calls == ["read_video"]
    assert stable.read_bytes() == before


def test_playlist_insert_is_verified_only_after_readback(tmp_path: Path) -> None:
    plan, _, stable, _ = _fixture(tmp_path, playlists=["PL-one"])
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    release = _advance(release, "upload", remote_id="video123")
    release = _advance(release, "processing-private", remote_id="video123")
    release = _advance(release, "metadata-status", remote_id="video123")
    release = _advance(release, "thumbnail", remote_id="video123")
    journal["release"] = release
    fake = FakeProvider()
    fake.playlist_answers = [False, True]
    release = execute_child(
        child_id="playlist:PL-one",
        plan=plan,
        journal=journal,
        release=release,
        stable_journal=stable,
        provider=fake,
    )
    child = child_by_id(release, "playlist:PL-one")
    assert child["provider_effect"] == "verified"
    assert child["remote_id"] == "membership-1"
    assert fake.calls == ["playlist_contains", "insert_playlist_item", "playlist_contains"]


def test_preexisting_playlist_membership_skips_insert(tmp_path: Path) -> None:
    plan, _, stable, _ = _fixture(tmp_path, playlists=["PL-one"])
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    for child in ("upload", "processing-private", "metadata-status", "thumbnail"):
        release = _advance(release, child, remote_id="video123")
    journal["release"] = release
    fake = FakeProvider()
    fake.playlist_answers = [True]
    release = execute_child(
        child_id="playlist:PL-one",
        plan=plan,
        journal=journal,
        release=release,
        stable_journal=stable,
        provider=fake,
    )
    assert child_by_id(release, "playlist:PL-one")["provider_effect"] == "verified"
    assert fake.calls == ["playlist_contains"]


@pytest.mark.parametrize(
    ("child_id", "wrong_field"),
    [
        ("metadata-status", "video_id"),
        ("metadata-status", "channel_id"),
        ("visibility-publication", "video_id"),
        ("visibility-publication", "channel_id"),
    ],
)
def test_status_update_requires_exact_video_and_channel_readback_before_dispatch(
    tmp_path: Path,
    child_id: str,
    wrong_field: str,
) -> None:
    plan, _, stable, _ = _fixture(tmp_path)
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    release = _advance(release, "upload", remote_id="video123")
    release = _advance(release, "processing-private", remote_id="video123")
    if child_id == "visibility-publication":
        release = _advance(release, "metadata-status", remote_id="video123")
        release = _advance(release, "thumbnail", remote_id="video123")
    journal["release"] = release
    raw = {"status": dict(plan["initial_status"])}
    if wrong_field == "video_id":
        raw["id"] = "different-video"
    else:
        raw["snippet"] = {"channelId": "different-channel"}
    fake = FakeProvider()
    fake.readbacks = [raw]
    before = stable.read_bytes()

    with pytest.raises(UploadPlanError, match="exact video ID and target channel"):
        execute_child(
            child_id=child_id,
            plan=plan,
            journal=journal,
            release=release,
            stable_journal=stable,
            provider=fake,
        )
    assert fake.calls == ["read_video"]
    assert stable.read_bytes() == before


def test_status_fields_verdict_requires_exact_creator_field_readback() -> None:
    expected = {
        "privacyStatus": "public",
        "license": "youtube",
        "embeddable": True,
        "publicStatsViewable": False,
        "containsSyntheticMedia": True,
        "selfDeclaredMadeForKids": False,
    }
    omitted = {
        "privacyStatus": "public",
        "license": "youtube",
        "embeddable": True,
        "publicStatsViewable": False,
    }
    strict, strict_matches = status_fields_verdict(expected, omitted)
    assert strict is False
    assert strict_matches["containsSyntheticMedia"] is False
    assert strict_matches["selfDeclaredMadeForKids"] is False

    exact = {
        **omitted,
        "containsSyntheticMedia": True,
        "selfDeclaredMadeForKids": False,
    }
    accepted, exact_matches = status_fields_verdict(expected, exact)
    assert accepted is True
    assert exact_matches["containsSyntheticMedia"] is True
    assert exact_matches["selfDeclaredMadeForKids"] is True

    contradictory = {**exact, "containsSyntheticMedia": False, "selfDeclaredMadeForKids": True}
    accepted, contradictory_matches = status_fields_verdict(expected, contradictory)
    assert accepted is False
    assert contradictory_matches["containsSyntheticMedia"] is False
    assert contradictory_matches["selfDeclaredMadeForKids"] is False


def test_status_fields_verdict_rejects_unexpected_publish_at_on_public_video() -> None:
    expected = {
        "privacyStatus": "public",
        "license": "youtube",
        "embeddable": True,
        "publicStatsViewable": False,
    }
    actual = {
        **expected,
        "publishAt": "2099-12-10T12:00:00Z",
    }
    verified, matches = status_fields_verdict(expected, actual)
    assert verified is False
    assert matches["publishAt_absent"] is False


def test_status_fields_verdict_requires_exact_preserved_publish_at() -> None:
    expected = {
        "privacyStatus": "private",
        "license": "youtube",
        "embeddable": True,
        "publicStatsViewable": False,
        "containsSyntheticMedia": True,
        "selfDeclaredMadeForKids": False,
        "publishAt": "2099-12-10T12:00:00Z",
    }
    exact, exact_fields = status_fields_verdict(expected, dict(expected))
    assert exact is True
    assert exact_fields["publishAt"] is True

    different = {**expected, "publishAt": "2099-12-11T12:00:00Z"}
    accepted, fields = status_fields_verdict(expected, different)
    assert accepted is False
    assert fields["publishAt"] is False


def test_status_for_update_clears_existing_publish_at_for_public_and_unlisted() -> None:
    plan_status = {
        "privacyStatus": "private",
        "license": "youtube",
        "embeddable": True,
        "selfDeclaredMadeForKids": False,
        "containsSyntheticMedia": True,
    }
    current_status = {
        **plan_status,
        "publicStatsViewable": False,
        "publishAt": "2099-12-10T12:00:00Z",
    }
    for final_privacy in ("public", "unlisted"):
        updated = status_for_update(
            plan_status,
            current_status,
            final_privacy_status=final_privacy,
        )
        assert updated["privacyStatus"] == final_privacy
        assert "publishAt" not in updated


def test_status_for_update_refuses_to_create_unproven_publish_at() -> None:
    plan_status = {
        "privacyStatus": "private",
        "license": "youtube",
        "embeddable": True,
        "containsSyntheticMedia": True,
        "selfDeclaredMadeForKids": False,
        "publishAt": "2099-12-10T12:00:00Z",
    }
    current_status = {
        "privacyStatus": "private",
        "license": "youtube",
        "embeddable": True,
        "publicStatsViewable": False,
    }
    with pytest.raises(UploadPlanError, match="cannot prove the video has never been published"):
        status_for_update(plan_status, current_status)


@pytest.mark.parametrize(
    ("child_id", "wrong_field"),
    [
        ("metadata-status", "video_id"),
        ("metadata-status", "channel_id"),
        ("visibility-publication", "video_id"),
        ("visibility-publication", "channel_id"),
    ],
)
def test_status_update_postwrite_readback_requires_exact_video_and_channel(
    tmp_path: Path,
    child_id: str,
    wrong_field: str,
) -> None:
    plan, _, stable, _ = _fixture(tmp_path)
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    release = _advance(release, "upload", remote_id="video123")
    release = _advance(release, "processing-private", remote_id="video123")
    if child_id == "visibility-publication":
        release = _advance(release, "metadata-status", remote_id="video123")
        release = _advance(release, "thumbnail", remote_id="video123")
        before = {
            "snippet": dict(plan["snippet"]),
            "status": {**plan["initial_status"], "publicStatsViewable": False},
        }
    else:
        before = {
            "snippet": {**plan["snippet"], "title": "stale title"},
            "status": {**plan["initial_status"], "publicStatsViewable": False},
        }
    journal["release"] = release
    wrong = {"status": {**plan["initial_status"], "publicStatsViewable": False}}
    if wrong_field == "video_id":
        wrong["id"] = "different-video"
    else:
        wrong["snippet"] = {"channelId": "different-channel"}
    fake = FakeProvider()
    fake.readbacks = [before, wrong]
    before_bytes = stable.read_bytes()

    with pytest.raises(UploadPlanError, match="exact video ID and target channel"):
        execute_child(
            child_id=child_id,
            plan=plan,
            journal=journal,
            release=release,
            stable_journal=stable,
            provider=fake,
        )
    assert fake.calls == [
        "read_video",
        "update_metadata_status" if child_id == "metadata-status" else "update_visibility",
        "read_video",
    ]
    assert child_by_id(_release(stable), child_id)["provider_effect"] == "may_exist"
    assert stable.read_bytes() != before_bytes


@pytest.mark.parametrize("missing_field", ["containsSyntheticMedia", "selfDeclaredMadeForKids"])
@pytest.mark.parametrize("missing_stage", ["prewrite", "postwrite"])
def test_visibility_update_preserves_synthetic_but_requires_kids_readback(
    tmp_path: Path,
    missing_field: str,
    missing_stage: str,
) -> None:
    plan, _, stable, _ = _fixture(tmp_path)
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    release = _advance(release, "upload", remote_id="video123")
    release = _advance(release, "processing-private", remote_id="video123")
    release = _advance(release, "metadata-status", remote_id="video123")
    release = _advance(release, "thumbnail", remote_id="video123")
    journal["release"] = release
    before_status = {**plan["initial_status"], "publicStatsViewable": False}
    after_status = {
        **before_status,
        "privacyStatus": "public",
    }
    after_status.pop(missing_field)
    before_status_for_read = dict(before_status)
    if missing_stage == "prewrite":
        before_status_for_read.pop(missing_field)
    fake = FakeProvider()
    fake.readbacks = [
        {"status": before_status_for_read},
        {"status": after_status},
    ]

    release = execute_child(
        child_id="visibility-publication",
        plan=plan,
        journal=journal,
        release=release,
        stable_journal=stable,
        provider=fake,
    )
    expected = "verified" if missing_field == "containsSyntheticMedia" else "may_exist"
    assert child_by_id(release, "visibility-publication")["provider_effect"] == expected
    assert fake.calls == ["read_video", "update_visibility", "read_video"]
    assert fake.visibility_status_payload is not None
    assert "containsSyntheticMedia" not in fake.visibility_status_payload


def test_visibility_publication_requires_verified_metadata_child_before_provider_read(tmp_path: Path) -> None:
    plan, _, stable, _ = _fixture(tmp_path)
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    release = _advance(release, "upload", remote_id="video123")
    release = _advance(release, "processing-private", remote_id="video123")
    release = _advance(release, "metadata-status", remote_id="different-video")
    release = _advance(release, "thumbnail", remote_id="video123")
    journal["release"] = release
    fake = FakeProvider()
    before = stable.read_bytes()

    with pytest.raises(UploadPlanError, match="requires a verified metadata-status child"):
        execute_child(
            child_id="visibility-publication",
            plan=plan,
            journal=journal,
            release=release,
            stable_journal=stable,
            provider=fake,
        )
    assert fake.calls == []
    assert stable.read_bytes() == before


def test_visibility_preexisting_target_state_skips_mutation(tmp_path: Path) -> None:
    plan, _, stable, _ = _fixture(tmp_path)
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    for child in ("upload", "processing-private", "metadata-status", "thumbnail"):
        release = _advance(release, child, remote_id="video123")
    journal["release"] = release
    fake = FakeProvider()
    fake.readbacks = [{"status": {**plan["initial_status"], "privacyStatus": "public", "publicStatsViewable": False}}]
    release = execute_child(
        child_id="visibility-publication",
        plan=plan,
        journal=journal,
        release=release,
        stable_journal=stable,
        provider=fake,
    )
    assert child_by_id(release, "visibility-publication")["provider_effect"] == "verified"
    assert fake.calls == ["read_video"]


def test_visibility_update_requires_converged_readback(tmp_path: Path) -> None:
    plan, _, stable, _ = _fixture(tmp_path)
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    for child in ("upload", "processing-private", "metadata-status", "thumbnail"):
        release = _advance(release, child, remote_id="video123")
    journal["release"] = release
    fake = FakeProvider()
    fake.readbacks = [
        {
            "status": {
                **plan["initial_status"],
                "privacyStatus": "private",
                "publicStatsViewable": False,
                "publishAt": "2099-12-10T12:00:00Z",
            }
        },
        {
            "status": {
                **plan["initial_status"],
                "privacyStatus": "public",
                "publicStatsViewable": False,
            }
        },
    ]
    release = execute_child(
        child_id="visibility-publication",
        plan=plan,
        journal=journal,
        release=release,
        stable_journal=stable,
        provider=fake,
    )
    assert child_by_id(release, "visibility-publication")["provider_effect"] == "verified"
    assert fake.calls == ["read_video", "update_visibility", "read_video"]
    assert fake.visibility_status_payload is not None
    assert fake.visibility_status_payload["publicStatsViewable"] is False
    assert "publishAt" not in fake.visibility_status_payload


@pytest.mark.parametrize("contradiction", ["prewrite", "postwrite", "write-response", "write-response-conflict"])
def test_visibility_preservation_never_ignores_explicit_synthetic_contradiction(
    tmp_path: Path, contradiction: str
) -> None:
    plan, _, stable, _ = _fixture(tmp_path)
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    for child in ("upload", "processing-private", "metadata-status", "thumbnail"):
        release = _advance(release, child, remote_id="video123")
    journal["release"] = release
    before_status = {**plan["initial_status"], "publicStatsViewable": False}
    after_status = {**before_status, "privacyStatus": "public"}
    after_status.pop("containsSyntheticMedia")
    fake = FakeProvider()
    if contradiction == "prewrite":
        before_status["containsSyntheticMedia"] = False
    elif contradiction == "postwrite":
        after_status["containsSyntheticMedia"] = False
    else:
        if contradiction == "write-response-conflict":
            after_status["containsSyntheticMedia"] = True
        fake.visibility_result = ReleaseProviderResult(
            provider_effect="may_exist",
            remote_id="video123",
            evidence={"accepted_response": True},
            runtime={"visibility_synthetic_preserve_write_response_verdict": "mismatch"},
        )
    fake.readbacks = [{"status": before_status}, {"status": after_status}]
    if contradiction == "prewrite":
        with pytest.raises(UploadPlanError, match="contradicts"):
            execute_child(
                child_id="visibility-publication",
                plan=plan,
                journal=journal,
                release=release,
                stable_journal=stable,
                provider=fake,
            )
        assert fake.calls == ["read_video"]
    else:
        release = execute_child(
            child_id="visibility-publication",
            plan=plan,
            journal=journal,
            release=release,
            stable_journal=stable,
            provider=fake,
        )
        assert child_by_id(release, "visibility-publication")["provider_effect"] == "may_exist"


def test_optional_thumbnail_and_comment_are_verified_without_provider_write(tmp_path: Path) -> None:
    plan, _, stable, _ = _fixture(tmp_path)
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    for child in ("upload", "processing-private", "metadata-status"):
        release = _advance(release, child, remote_id="video123")
    fake = FakeProvider()
    release = execute_child(
        child_id="thumbnail",
        plan=plan,
        journal=journal,
        release=release,
        stable_journal=stable,
        provider=fake,
    )
    release = _advance(release, "visibility-publication", remote_id="video123")
    release = execute_child(
        child_id="top-level-comment",
        plan=plan,
        journal=journal,
        release=release,
        stable_journal=stable,
        provider=fake,
    )
    assert child_by_id(release, "thumbnail")["provider_effect"] == "verified"
    assert child_by_id(release, "top-level-comment")["provider_effect"] == "verified"
    assert "set_thumbnail" not in fake.calls
    assert "create_top_level_comment" not in fake.calls


def test_manual_pin_required_never_calls_provider(tmp_path: Path) -> None:
    plan, _, stable, _ = _fixture(tmp_path)
    plan["manual_pin_evidence_required"] = True
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    for child in (
        "upload",
        "processing-private",
        "metadata-status",
        "thumbnail",
        "visibility-publication",
        "top-level-comment",
    ):
        release = _advance(release, child, remote_id="video123")
    fake = FakeProvider()
    with pytest.raises(UploadPlanError, match="Manual pin evidence is required"):
        execute_child(
            child_id="manual-pin-evidence",
            plan=plan,
            journal=journal,
            release=release,
            stable_journal=stable,
            provider=fake,
        )
    assert fake.calls == []


@pytest.mark.parametrize("child_id", ["metadata-status", "visibility-publication"])
@pytest.mark.parametrize("mismatch_field", ["publicStatsViewable", "publishAt"])
def test_reconcile_keeps_status_mutation_ambiguous_when_any_persisted_status_field_mismatches(
    tmp_path: Path,
    child_id: str,
    mismatch_field: str,
) -> None:
    plan, plan_path, stable, _ = _fixture(tmp_path)
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    release = _advance(release, "upload", remote_id="video123")
    release = _advance(release, "processing-private", remote_id="video123")
    if child_id == "visibility-publication":
        release = _advance(release, "metadata-status", remote_id="video123")
        release = _advance(release, "thumbnail", remote_id="video123")
    expected_status = {
        **plan["initial_status"],
        "publicStatsViewable": False,
    }
    if child_id == "visibility-publication":
        expected_status["privacyStatus"] = "public"
    child_payload = {
        "video_id": "video123",
        "target_channel_id": CHANNEL_ID,
        "status": expected_status,
    }
    if child_id == "metadata-status":
        child_payload["snippet"] = plan["snippet"]
    release = prepare_child(
        release,
        child_id=child_id,
        payload=child_payload,
        runtime_updates=_status_intent_runtime(child_payload),
    )
    release = transition_child(
        release,
        child_id=child_id,
        provider_effect="may_exist",
        remote_id="video123",
    )
    journal["release"] = release
    write_json_atomic(stable, journal)
    actual_status = {**expected_status}
    if mismatch_field == "publicStatsViewable":
        actual_status["publicStatsViewable"] = True
    else:
        actual_status["publishAt"] = "2099-12-10T12:00:00Z"
    readback = {"status": actual_status}
    if child_id == "metadata-status":
        readback["snippet"] = dict(plan["snippet"])
    fake = FakeProvider()
    fake.readbacks = [readback]

    assert (
        reconcile(
            argparse.Namespace(plan=plan_path, data_dir=tmp_path / "state"),
            provider_builder=lambda _alias: fake,
        )
        == 0
    )
    assert child_by_id(_release(stable), child_id)["provider_effect"] == "may_exist"
    assert fake.calls == ["read_video"]


@pytest.mark.parametrize("child_id", ["metadata-status", "visibility-publication"])
def test_reconcile_verifies_status_mutation_against_exact_persisted_intent(
    tmp_path: Path,
    child_id: str,
) -> None:
    plan, plan_path, stable, _ = _fixture(tmp_path)
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    release = _advance(release, "upload", remote_id="video123")
    release = _advance(release, "processing-private", remote_id="video123")
    if child_id == "visibility-publication":
        release = _advance(release, "metadata-status", remote_id="video123")
        release = _advance(release, "thumbnail", remote_id="video123")
    expected_status = {
        **plan["initial_status"],
        "publicStatsViewable": False,
    }
    if child_id == "visibility-publication":
        expected_status["privacyStatus"] = "public"
    child_payload = {
        "video_id": "video123",
        "target_channel_id": CHANNEL_ID,
        "status": expected_status,
    }
    if child_id == "metadata-status":
        child_payload["snippet"] = plan["snippet"]
    release = prepare_child(
        release,
        child_id=child_id,
        payload=child_payload,
        runtime_updates=_status_intent_runtime(child_payload),
    )
    release = transition_child(
        release,
        child_id=child_id,
        provider_effect="may_exist",
        remote_id="video123",
    )
    journal["release"] = release
    write_json_atomic(stable, journal)
    readback = {"status": dict(expected_status)}
    if child_id == "metadata-status":
        readback["snippet"] = dict(plan["snippet"])
    fake = FakeProvider()
    fake.readbacks = [readback]

    assert (
        reconcile(
            argparse.Namespace(plan=plan_path, data_dir=tmp_path / "state"),
            provider_builder=lambda _alias: fake,
        )
        == 0
    )
    reconciled = child_by_id(_release(stable), child_id)
    assert reconciled["provider_effect"] == "verified"
    assert reconciled["remote_id"] == "video123"
    assert reconciled["runtime"]["status_update_intent_sha256"] == reconciled["payload_sha256"]
    assert reconciled["runtime"]["status_update_video_id"] == "video123"
    assert reconciled["runtime"]["status_update_target_channel_id"] == CHANNEL_ID
    assert reconciled["evidence_sha256"] is not None
    assert fake.calls == ["read_video"]


@pytest.mark.parametrize("child_id", ["metadata-status", "visibility-publication"])
def test_reconcile_keeps_existing_publish_at_mismatch_ambiguous(
    tmp_path: Path,
    child_id: str,
) -> None:
    plan, plan_path, stable, _ = _fixture(tmp_path, final_privacy_status="private")
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    release = _advance(release, "upload", remote_id="video123")
    release = _advance(release, "processing-private", remote_id="video123")
    if child_id == "visibility-publication":
        release = _advance(release, "metadata-status", remote_id="video123")
        release = _advance(release, "thumbnail", remote_id="video123")
    expected_status = {
        **plan["initial_status"],
        "publicStatsViewable": False,
        "publishAt": "2099-12-10T12:00:00Z",
    }
    child_payload = {
        "video_id": "video123",
        "target_channel_id": CHANNEL_ID,
        "status": expected_status,
    }
    if child_id == "metadata-status":
        child_payload["snippet"] = plan["snippet"]
    release = prepare_child(
        release,
        child_id=child_id,
        payload=child_payload,
        runtime_updates=_status_intent_runtime(child_payload),
    )
    release = transition_child(
        release,
        child_id=child_id,
        provider_effect="may_exist",
        remote_id="video123",
    )
    journal["release"] = release
    write_json_atomic(stable, journal)
    actual_status = {**expected_status, "publishAt": "2099-12-11T12:00:00Z"}
    readback = {"status": actual_status}
    if child_id == "metadata-status":
        readback["snippet"] = dict(plan["snippet"])
    fake = FakeProvider()
    fake.readbacks = [readback]

    assert (
        reconcile(
            argparse.Namespace(plan=plan_path, data_dir=tmp_path / "state"),
            provider_builder=lambda _alias: fake,
        )
        == 0
    )
    assert child_by_id(_release(stable), child_id)["provider_effect"] == "may_exist"
    assert fake.calls == ["read_video"]


@pytest.mark.parametrize("missing_field", ["containsSyntheticMedia", "selfDeclaredMadeForKids"])
@pytest.mark.parametrize("synthetic_in_intent", [True, False])
def test_visibility_reconcile_distinguishes_preservation_from_explicit_update(
    tmp_path: Path,
    missing_field: str,
    synthetic_in_intent: bool,
) -> None:
    plan, plan_path, stable, _ = _fixture(tmp_path)
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    release = _advance(release, "upload", remote_id="video123")
    release = _advance(release, "processing-private", remote_id="video123")
    release = _advance(release, "metadata-status", remote_id="video123")
    release = _advance(release, "thumbnail", remote_id="video123")
    expected_status = {
        **plan["initial_status"],
        "privacyStatus": "public",
        "publicStatsViewable": False,
    }
    if not synthetic_in_intent:
        expected_status.pop("containsSyntheticMedia")
    child_payload = {
        "video_id": "video123",
        "target_channel_id": CHANNEL_ID,
        "status": expected_status,
    }
    release = prepare_child(
        release,
        child_id="visibility-publication",
        payload=child_payload,
        runtime_updates=_status_intent_runtime(child_payload),
    )
    release = transition_child(
        release,
        child_id="visibility-publication",
        provider_effect="may_exist",
        remote_id="video123",
    )
    journal["release"] = release
    write_json_atomic(stable, journal)
    actual_status = dict(expected_status)
    actual_status.pop(missing_field, None)
    fake = FakeProvider()
    fake.readbacks = [{"status": actual_status}]

    assert (
        reconcile(
            argparse.Namespace(plan=plan_path, data_dir=tmp_path / "state"),
            provider_builder=lambda _alias: fake,
        )
        == 0
    )
    expected = "verified" if not synthetic_in_intent and missing_field == "containsSyntheticMedia" else "may_exist"
    assert child_by_id(_release(stable), "visibility-publication")["provider_effect"] == expected
    assert fake.calls == ["read_video"]


def test_reconcile_refuses_unsafe_child_instead_of_replaying_mutation(tmp_path: Path) -> None:
    _plan, plan_path, stable, _ = _fixture(tmp_path)
    journal = read_json(stable)
    release = _advance(
        journal["release"],
        "upload-session",
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    for child in ("upload", "processing-private", "metadata-status"):
        release = _advance(release, child, remote_id="video123")
    release = prepare_child(release, child_id="thumbnail", payload={"thumbnail": True})
    release = transition_child(release, child_id="thumbnail", provider_effect="may_exist")
    journal["release"] = release
    write_json_atomic(stable, journal)
    fake = FakeProvider()
    with pytest.raises(UploadPlanError, match="cannot be safely auto-reconciled"):
        reconcile(
            argparse.Namespace(plan=plan_path, data_dir=tmp_path / "state"),
            provider_builder=lambda _alias: fake,
        )
    assert fake.calls == []
    assert child_by_id(_release(stable), "thumbnail")["provider_effect"] == "may_exist"


def test_youtube_cli_wires_release_prepare_init_execute_reconcile_and_manual_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typer.testing import CliRunner

    import video_channel_manager.youtube_release_execution as exec_mod
    from video_channel_manager.cli.app import app

    runner = CliRunner()
    media = tmp_path / "cli-release.mp4"
    media.write_bytes(b"cli-release-fixture")
    media_sha = "sha256:" + hashlib.sha256(media.read_bytes()).hexdigest()
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(
        json.dumps(
            {
                "schema_name": "video-manager.youtube-video-upload-spec",
                "schema_version": "2.0",
                "project_key": "legendary-poet",
                "account_alias": "legendary-poet",
                "target_channel_id": CHANNEL_ID,
                "expected_media_sha256": media_sha,
                "title": "CLI Release Fixture",
                "description": "CLI release description",
                "tags": ["Есенин"],
                "privacy_status": "private",
                "contains_synthetic_media": True,
                "self_declared_made_for_kids": False,
            }
        ),
        encoding="utf-8",
    )
    data_dir = (tmp_path / "state").resolve()
    intent = build_intent(json.loads(spec_path.read_text(encoding="utf-8")), media)
    intent_path = tmp_path / "intent.json"
    intent_path.write_text(json.dumps(intent), encoding="utf-8")
    stable = journal_path(data_dir, intent["upload_key_sha256"])
    write_json_atomic(stable, planned_journal(intent))

    plan_path = tmp_path / "plan.json"
    prep = runner.invoke(
        app,
        [
            "youtube",
            "release-prepare-plan",
            "--intent",
            str(intent_path),
            "--output",
            str(plan_path),
            "--manual-pin",
        ],
    )
    assert prep.exit_code == 0, prep.output
    plan = json.loads(plan_path.read_text(encoding="utf-8"))

    # Relative data-dir is rejected fail-closed across mutating/state commands
    rel_init = runner.invoke(
        app,
        [
            "youtube",
            "release-init",
            "--plan",
            str(plan_path),
            "--data-dir",
            "relative-state",
            "--output",
            str(tmp_path / "bad.json"),
        ],
    )
    assert rel_init.exit_code == 2
    assert "explicit absolute data directory" in rel_init.output

    absence = {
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
    absence_path = tmp_path / "absence.json"
    absence_path.write_text(json.dumps(absence), encoding="utf-8")
    absence_sha = validate_absence_evidence(absence, plan=plan)

    init_out = tmp_path / "init-receipt.json"
    init_res = runner.invoke(
        app,
        [
            "youtube",
            "release-init",
            "--plan",
            str(plan_path),
            "--data-dir",
            str(data_dir),
            "--intent",
            str(intent_path),
            "--absence-evidence",
            str(absence_path),
            "--output",
            str(init_out),
        ],
    )
    assert init_res.exit_code == 0, init_res.output

    approval_path = _write_approval(tmp_path, _approval(plan, "upload-session", absence_sha))

    fake = FakeProvider()
    fake.session_result = ReleaseProviderResult(
        provider_effect="verified",
        evidence={"session_created": True},
        runtime={"session_url": SESSION, "session_url_sha256": SHA_X},
    )
    monkeypatch.setattr(exec_mod, "build_release_provider", lambda _alias: fake)

    # Without --execute, refuses before touching provider
    no_exec = runner.invoke(
        app,
        [
            "youtube",
            "release-execute-next",
            "--plan",
            str(plan_path),
            "--approval",
            str(approval_path),
            "--data-dir",
            str(data_dir),
        ],
    )
    assert no_exec.exit_code == 2
    assert "explicit --execute" in no_exec.output
    assert fake.calls == []

    # With --execute and exact child-bound approval, processes one child
    ok_exec = runner.invoke(
        app,
        [
            "youtube",
            "release-execute-next",
            "--plan",
            str(plan_path),
            "--approval",
            str(approval_path),
            "--data-dir",
            str(data_dir),
            "--execute",
        ],
    )
    assert ok_exec.exit_code == 0, ok_exec.output
    assert "YOUTUBE RELEASE CHILD PROCESSED: upload-session; NEXT: upload" in ok_exec.stdout

    # Mark upload may_exist and verify release-reconcile CLI path
    journal = read_json(stable)
    release = prepare_child(journal["release"], child_id="upload", payload={"upload": True})
    release = transition_child(release, child_id="upload", provider_effect="may_exist")
    journal["release"] = release
    write_json_atomic(stable, journal)
    fake.status_result = ReleaseProviderResult(
        provider_effect="verified",
        remote_id="video-cli-1",
        evidence={"completed": True},
    )
    rec = runner.invoke(
        app,
        ["youtube", "release-reconcile", "--plan", str(plan_path), "--data-dir", str(data_dir)],
    )
    assert rec.exit_code == 0, rec.output
    assert "YOUTUBE RELEASE RECONCILIATION COMPLETE FOR upload." in rec.stdout

    # Advance intermediate children so manual-pin-evidence is unblocked, then record manual evidence via CLI
    journal = read_json(stable)
    release = journal["release"]
    for prior_child in (
        "processing-private",
        "metadata-status",
        "thumbnail",
        "visibility-publication",
        "top-level-comment",
    ):
        release = _advance(release, prior_child, remote_id="video-cli-1")
    journal["release"] = release
    write_json_atomic(stable, journal)

    manual_ev = tmp_path / "manual-pin.json"
    manual_ev.write_text(
        json.dumps(
            {
                "release_plan_sha256": plan["release_plan_sha256"],
                "child_id": "manual-pin-evidence",
                "provider_effect": "verified",
                "reviewed_by": "FedorMilovanov",
                "reviewed_at": "2026-08-10T12:30:00+00:00",
            }
        ),
        encoding="utf-8",
    )
    man = runner.invoke(
        app,
        [
            "youtube",
            "release-record-manual-evidence",
            "--plan",
            str(plan_path),
            "--data-dir",
            str(data_dir),
            "--child",
            "manual-pin-evidence",
            "--evidence",
            str(manual_ev),
        ],
    )
    assert man.exit_code == 0, man.output
    assert child_by_id(_release(stable), "manual-pin-evidence")["provider_effect"] == "verified"


def test_process_crash_after_upload_session_response_never_replays_dispatch(tmp_path: Path) -> None:
    plan, plan_path, stable, absence_sha = _fixture(tmp_path)
    approval_path = _write_approval(tmp_path, _approval(plan, "upload-session", absence_sha))
    marker = tmp_path / "provider-session-call.txt"
    script = textwrap.dedent(
        """
        import argparse, os, sys
        from pathlib import Path
        import video_channel_manager.youtube_release_execution as execution
        from video_channel_manager.youtube_release_provider import ReleaseProviderResult

        marker = Path(sys.argv[4])

        class FakeProvider:
            def start_upload_session(self, **kwargs):
                marker.write_text("provider called", encoding="utf-8")
                return ReleaseProviderResult(
                    provider_effect="verified",
                    evidence={"fake_provider": True},
                    runtime={
                        "session_url": "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=fake",
                        "session_url_sha256": "sha256:" + "f" * 64,
                    },
                )

            def close(self):
                pass

        original_persist = execution.persist_release
        persist_calls = 0

        def crash_after_provider(stable_journal, journal, release):
            global persist_calls
            persist_calls += 1
            if persist_calls == 2:
                os._exit(39)
            return original_persist(stable_journal, journal, release)

        execution.persist_release = crash_after_provider
        execution.execute_next(
            argparse.Namespace(
                execute=True,
                plan=Path(sys.argv[1]),
                approval=Path(sys.argv[2]),
                data_dir=Path(sys.argv[3]),
            ),
            provider_builder=lambda _alias: FakeProvider(),
        )
        """
    )
    env = os.environ.copy()
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = source + os.pathsep + env.get("PYTHONPATH", "")
    child = subprocess.run(
        [sys.executable, "-c", script, str(plan_path), str(approval_path), str(tmp_path / "state"), str(marker)],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert child.returncode == 39, child.stderr
    assert marker.read_text(encoding="utf-8") == "provider called"

    with stable_key_mutation_lock(stable):
        journal = read_json(stable)
    upload_session = child_by_id(journal["release"], "upload-session")
    assert upload_session["provider_effect"] == "may_exist"
    assert "session_url" not in upload_session.get("runtime", {})

    builder_calls = 0

    def forbidden_builder(_alias: str):
        nonlocal builder_calls
        builder_calls += 1
        raise AssertionError("an ambiguous upload-session must not be dispatched again")

    with pytest.raises(UploadPlanError, match="unresolved provider effect"):
        execute_next(
            argparse.Namespace(
                execute=True,
                plan=plan_path,
                approval=approval_path,
                data_dir=tmp_path / "state",
            ),
            provider_builder=forbidden_builder,
        )
    assert builder_calls == 0
