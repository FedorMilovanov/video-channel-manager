"""The historical Black Man target must bind to the exact stable upload identity.

The live-state evidence is a historical record. It is still the only durable proof
that the public video `x-puy27S2qs` is the adopted target for the exact media bytes,
so it must satisfy the current non-authorizing evidence contract and produce the
stable key the v2 journal namespace uses. A mismatch means a future planner could
legitimately mint a second upload for the same media.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from video_channel_manager.youtube_upload_plan import (
    LIVE_STATE_EVIDENCE_SCHEMA,
    UploadPlanError,
    stable_upload_key,
    validate_live_state_evidence,
)

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "docs/operations/black-man-youtube-live-state-2026-08-09.json"
VIDEO_ID = "x-puy27S2qs"
CHANNEL_ID = "UC-78ys2S3cQ3lpqgXfo-SvQ"
MEDIA_SHA256 = "sha256:e5450342249e95882136af35976ee3ab08bc85bba626a061be9944b28d8310a0"


def _evidence() -> dict:
    return json.loads(EVIDENCE.read_text(encoding="utf-8"))


def test_recorded_live_state_binds_the_exact_stable_upload_key() -> None:
    evidence = _evidence()
    assert evidence["schema_name"] == LIVE_STATE_EVIDENCE_SCHEMA
    assert evidence["schema_version"] == 1
    assert evidence["video"]["video_id"] == VIDEO_ID
    assert evidence["channel_id"] == CHANNEL_ID
    assert evidence["video"]["uploaded_media_sha256"] == MEDIA_SHA256

    identity = validate_live_state_evidence(evidence)
    assert identity["video_id"] == VIDEO_ID
    assert identity["target_channel_id"] == CHANNEL_ID
    assert identity["media_sha256"] == MEDIA_SHA256
    assert identity["upload_key_sha256"] == stable_upload_key(
        project_key=identity["project_key"],
        target_channel_id=CHANNEL_ID,
        media_sha256=MEDIA_SHA256,
    )


def test_evidence_refuses_to_authorize_a_provider_write() -> None:
    evidence = _evidence()
    assert evidence["execution_authority"] is False
    assert evidence["provider_writes_authorized"] is False
    validate_live_state_evidence(evidence)  # accepted only because it is non-authorizing

    authorizing = dict(evidence, provider_writes_authorized=True)
    with pytest.raises(UploadPlanError, match="non-authorizing"):
        validate_live_state_evidence(authorizing)


@pytest.mark.parametrize(
    "mutation",
    (
        {"channel_id": "UC-other-known-channel"},
        {"video": {"video_id": "other-video"}},
    ),
)
def test_identity_drift_is_rejected_before_it_can_mint_a_second_upload(mutation: dict) -> None:
    evidence = _evidence()
    for key, value in mutation.items():
        evidence[key] = value
    with pytest.raises((UploadPlanError, ValueError)):
        validate_live_state_evidence(evidence)


def test_the_guard_document_still_treats_the_target_as_an_external_collision_guard() -> None:
    text = (ROOT / "docs/operations/youtube-upload-stable-key-guard.md").read_text(encoding="utf-8")
    assert "video_id = x-puy27S2qs" in text
    assert "collision guard" in text
    assert "Adoption is not upload, replacement or re-publication." in text
