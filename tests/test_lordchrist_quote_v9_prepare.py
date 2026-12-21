"""Offline V9 preparation is fail-closed and never proves real publication."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_lordchrist_quote_batch import _published_entry
from test_lordchrist_quote_v8_publisher import _setup_workspace

from scripts.lordchrist_quote_v9_prepare import prepare_v9_offline
from video_channel_manager.lordchrist_quote_batch import LedgerEntry, QuoteBatchLedger

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def simulated_inputs(tmp_path: Path) -> dict:
    """All receipts here are fabricated in memory for tests only."""
    _, _, v6_queue, v6, raw6, v7_queue, v7, raw7, v8_queue = _setup_workspace(tmp_path)
    entries = {}
    for i, post in enumerate(v8_queue.posts, 1):
        entry = _published_entry(
            post.publication_id, when_utc=datetime(2026, 12, 24, 7, tzinfo=UTC), message_id=3000 + i
        )
        entry.payload_sha256 = post.payload_sha256
        entries[post.publication_id] = entry
    v8 = QuoteBatchLedger(
        schema_name="video-channel-manager.telegram-quote-batch-ledger",
        schema_version=1,
        release_id=v8_queue.release_id,
        predecessor_queue_digest=v8_queue.predecessor_queue_digest,
        predecessor_ledger_sha256=v8_queue.predecessor_ledger_sha256,
        queue_digest=v8_queue.digest,
        entries=entries,
    )
    candidate = json.loads((ROOT / "content/telegram/lordchrist/quote-batch-v9-candidate.json").read_text())
    # This binding is synthetic because the test V6/V7 snapshots are synthetic.
    candidate["predecessor_queue_digest"] = v8_queue.digest
    return {
        "candidate": candidate,
        "v6_queue": v6_queue,
        "v6_ledger": v6,
        "v6_bytes": raw6,
        "v7_queue": v7_queue,
        "v7_ledger": v7,
        "v7_bytes": raw7,
        "v8_queue": v8_queue,
        "v8_ledger": v8,
        "v8_bytes": (v8.model_dump_json(indent=2) + "\n").encode(),
    }


def test_complete_simulated_chain_produces_only_inert_exact_candidate(simulated_inputs: dict) -> None:
    result = prepare_v9_offline(**simulated_inputs)
    assert result["status"] == "offline_candidate_only_not_authorization"
    assert result["provider_writes_authorized"] is result["snapshot_provenance_verified"] is False
    assert result["v8_published_verified_count"] == 6
    assert result["v8_skipped_count"] == 0
    assert result["queue"]["posts"] == simulated_inputs["candidate"]["posts"]
    assert result["calendar"]["slots"] == simulated_inputs["candidate"]["calendar_slots"]


@pytest.mark.parametrize("state", ["pending", "skipped"])
def test_v8_pending_or_skipped_does_not_satisfy_six_verified(simulated_inputs: dict, state: str) -> None:
    ledger = simulated_inputs["v8_ledger"]
    post = simulated_inputs["v8_queue"].posts[-1]
    ledger.entries[post.publication_id] = LedgerEntry(
        publication_id=post.publication_id,
        payload_sha256=post.payload_sha256,
        state=state,
        provider_effect="impossible",
    )
    simulated_inputs["v8_bytes"] = ledger.model_dump_json().encode()
    with pytest.raises(ValueError, match=r"not terminal|required upstream publication lacks"):
        prepare_v9_offline(**simulated_inputs)


@pytest.mark.parametrize("field", ["release_authorized", "provider_writes_authorized"])
def test_candidate_cannot_promote_itself(simulated_inputs: dict, field: str) -> None:
    simulated_inputs["candidate"][field] = True
    with pytest.raises(ValueError, match="V9 candidate"):
        prepare_v9_offline(**simulated_inputs)


def test_stale_raw_snapshot_is_rejected(simulated_inputs: dict) -> None:
    simulated_inputs["v8_ledger"].entries[next(iter(simulated_inputs["v8_ledger"].entries))].payload_sha256 = (
        "sha256:" + "f" * 64
    )
    with pytest.raises(ValueError, match="bytes do not match"):
        prepare_v9_offline(**simulated_inputs)


def test_candidate_replay_and_calendar_drift_are_rejected(simulated_inputs: dict) -> None:
    candidate = simulated_inputs["candidate"]
    original = candidate["posts"][0]["source_span_sha256"]
    candidate["posts"][0]["source_span_sha256"] = simulated_inputs["v8_queue"].posts[0].source_span_sha256
    with pytest.raises(ValueError, match=r"replay|duplicate"):
        prepare_v9_offline(**simulated_inputs)
    candidate["posts"][0]["source_span_sha256"] = original
    candidate["calendar_slots"][0]["publication_id"] = candidate["calendar_slots"][1]["publication_id"]
    with pytest.raises(ValueError, match="calendar"):
        prepare_v9_offline(**simulated_inputs)
