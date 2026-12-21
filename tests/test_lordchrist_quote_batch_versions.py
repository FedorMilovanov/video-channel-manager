"""Successor numbering must not block the future 10th/11th quote batch."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from video_channel_manager.lordchrist_quote_batch import (
    QuoteBatchActivation,
    QuoteBatchAdmissionError,
    QuoteBatchApprovalPointer,
    QuoteBatchLedger,
    QuoteBatchPost,
    QuoteBatchQueue,
    require_successor_item_admission,
    validate_preaccepted_item_offline,
)

ROOT = Path(__file__).resolve().parents[1]
V10 = ROOT / "content/telegram/lordchrist/quote-batch-v10-candidate.json"
MODELS = (QuoteBatchQueue, QuoteBatchLedger, QuoteBatchApprovalPointer, QuoteBatchActivation)


@pytest.mark.parametrize("model", MODELS)
@pytest.mark.parametrize("version", ["7", "8", "9", "10", "11", "70", "100"])
def test_all_batch_contracts_accept_successor_numbers_from_seven(model: type, version: str) -> None:
    adapter = TypeAdapter(model.model_fields["release_id"].rebuild_annotation())
    release = f"lordchrist-quote-v{version}-christmas-2026"
    assert adapter.validate_python(release) == release


@pytest.mark.parametrize("model", MODELS)
@pytest.mark.parametrize("version", ["0", "1", "6", "00", "07", "09", "010", "-1", "1a", ""])
def test_all_batch_contracts_reject_legacy_and_malformed_versions(model: type, version: str) -> None:
    adapter = TypeAdapter(model.model_fields["release_id"].rebuild_annotation())
    with pytest.raises(ValidationError):
        adapter.validate_python(f"lordchrist-quote-v{version}-christmas-2026")


def test_real_v10_candidate_can_form_inert_model_without_authorizing_send() -> None:
    candidate = json.loads(V10.read_text(encoding="utf-8"))
    # Synthetic predecessor hashes prove model compatibility only; never real admission.
    queue = QuoteBatchQueue.model_validate(
        {
            "schema_name": "video-channel-manager.lordchrist-quote-batch-queue",
            "schema_version": 1,
            "release_id": candidate["release_id"],
            "predecessor_queue_digest": "sha256:" + "a" * 64,
            "predecessor_ledger_sha256": "sha256:" + "b" * 64,
            "posts": candidate["posts"],
        }
    )
    assert queue.provider_writes_authorized is False
    assert queue.release_state == "provider_inert_candidate"
    assert len(queue.posts) == 2


@pytest.mark.parametrize("version", ["9", "10", "11"])
def test_successor_number_alone_never_grants_admission(version: str) -> None:
    release = f"lordchrist-quote-v{version}-christmas-2026"
    candidate = json.loads(V10.read_text(encoding="utf-8"))
    post = QuoteBatchPost.model_validate(candidate["posts"][0])
    with pytest.raises(QuoteBatchAdmissionError, match="item is not admitted"):
        require_successor_item_admission({}, expected_release_id=release)
    with pytest.raises(QuoteBatchAdmissionError, match="acceptance register release mismatch"):
        validate_preaccepted_item_offline(
            {}, expected_release_id=release, register_bytes=b"{}", expected_post=post, now=datetime.now(UTC)
        )


@pytest.mark.parametrize("version", ["6", "07", "010"])
def test_admission_still_rejects_invalid_release_versions(version: str) -> None:
    release = f"lordchrist-quote-v{version}-christmas-2026"
    candidate = json.loads(V10.read_text(encoding="utf-8"))
    post = QuoteBatchPost.model_validate(candidate["posts"][0])
    with pytest.raises(QuoteBatchAdmissionError, match="successor release_id must be explicit"):
        require_successor_item_admission({}, expected_release_id=release)
    with pytest.raises(QuoteBatchAdmissionError, match="invalid successor release"):
        validate_preaccepted_item_offline(
            {}, expected_release_id=release, register_bytes=b"{}", expected_post=post, now=datetime.now(UTC)
        )
