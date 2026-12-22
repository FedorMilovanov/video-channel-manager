"""V9 release-byte inspection is deliberately disconnected from the live writer."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_lordchrist_quote_v8_publisher import _setup_workspace

from scripts import lordchrist_quote_v6_publisher as publisher
from video_channel_manager.lordchrist_quote_batch import QuoteBatchQueue, sha256_prefixed

ROOT = Path(__file__).resolve().parents[1]


def _write(path: Path, data: dict) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
    path.write_bytes(raw)
    return raw


@pytest.fixture
def release_files(tmp_path: Path) -> Path:
    """Synthetic digests and acceptance rows for offline validation only."""
    ws, _, _, _, _, _, _, _, v8 = _setup_workspace(tmp_path, activate_v8=True)
    candidate = json.loads((ROOT / publisher.V9_CANDIDATE_PATH).read_text(encoding="utf-8"))
    candidate["predecessor_queue_digest"] = v8.digest
    _write(ws / publisher.V9_CANDIDATE_PATH, candidate)
    queue = QuoteBatchQueue.model_validate(
        {
            "schema_name": "video-channel-manager.lordchrist-quote-batch-queue",
            "schema_version": 1,
            "release_id": candidate["release_id"],
            "predecessor_queue_digest": v8.digest,
            "predecessor_ledger_sha256": sha256_prefixed("synthetic-not-a-receipt"),
            "posts": candidate["posts"],
        }
    )
    _write(ws / publisher.V9_QUEUE_PATH, queue.model_dump(mode="json"))
    review = {
        "release_id": queue.release_id,
        "calendar": {
            "schema_name": "video-channel-manager.lordchrist-quote-batch-calendar",
            "schema_version": 1,
            "release_id": queue.release_id,
            "queue_digest": queue.digest,
            "slots": candidate["calendar_slots"],
        },
        "items": [{"research_id": post.research_id, "intake_acceptance": {"fixture": True}} for post in queue.posts],
    }
    review_bytes = _write(ws / publisher.V9_REVIEW_PATH, review)
    _write(
        ws / publisher.V9_ACTIVATION_PATH,
        {
            "schema_name": "video-channel-manager.lordchrist-quote-batch-activation",
            "schema_version": 2,
            "release_id": queue.release_id,
            "channel_username": "@lordchrist",
            "queue_digest": queue.digest,
            "review_sha256": sha256_prefixed(review_bytes),
            "automatic_execution": True,
            "intake_schema": "preaccepted-v1",
        },
    )
    return ws


def test_absent_v9_is_inactive(tmp_path: Path) -> None:
    assert publisher.inspect_v9_release_context(tmp_path) is None


def test_v9_fixture_inspects_without_becoming_live_writer_target(release_files: Path) -> None:
    inspected = publisher.inspect_v9_release_context(release_files)
    assert inspected is not None
    assert [post.research_id for post in inspected.queue.posts] == ["A17", "A09", "A25", "A52", "A13", "A50"]
    target = publisher._load_active_batch_target(release_files)
    assert target is not None
    assert target[0] == publisher._V8_BATCH_TRACK
    assert target[1].queue.release_id == "lordchrist-quote-v8-christmas-2026"


@pytest.mark.parametrize("field", ["release_authorized", "provider_writes_authorized"])
def test_v9_staging_cannot_self_authorize(release_files: Path, field: str) -> None:
    path = release_files / publisher.V9_CANDIDATE_PATH
    candidate = json.loads(path.read_text(encoding="utf-8"))
    candidate[field] = True
    _write(path, candidate)
    with pytest.raises(ValueError, match="provider-inert"):
        publisher.inspect_v9_release_context(release_files)


def test_v9_requires_exact_candidate_slots_and_v8_binding(release_files: Path) -> None:
    path = release_files / publisher.V9_CANDIDATE_PATH
    candidate = json.loads(path.read_text(encoding="utf-8"))
    candidate["calendar_slots"][0]["scheduled_on"] = "2026-12-23"
    _write(path, candidate)
    with pytest.raises(ValueError, match="differs from staged candidate or v8"):
        publisher.inspect_v9_release_context(release_files)
    candidate["calendar_slots"][0]["scheduled_on"] = "2026-12-24"
    candidate["predecessor_queue_digest"] = sha256_prefixed("not-the-v8-queue")
    _write(path, candidate)
    with pytest.raises(ValueError, match="differs from staged candidate or v8"):
        publisher.inspect_v9_release_context(release_files)


def test_v9_review_byte_drift_and_missing_v8_fail_closed(release_files: Path) -> None:
    path = release_files / publisher.V9_REVIEW_PATH
    review_bytes = path.read_bytes()
    path.write_bytes(review_bytes + b" ")
    with pytest.raises(ValueError, match="differs from exact queue, review bytes"):
        publisher.inspect_v9_release_context(release_files)
    path.write_bytes(review_bytes)
    (release_files / publisher.V8_ACTIVATION_PATH).unlink()
    with pytest.raises(ValueError, match="requires intact v8"):
        publisher.inspect_v9_release_context(release_files)
