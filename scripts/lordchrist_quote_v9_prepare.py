"""Offline V9 preparation from caller-supplied predecessor snapshots; never dispatches.

A successful result is not activation, trusted state provenance, or send authority.
The writer must recheck fresh protected history under its existing shared lock.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from scripts import lordchrist_quote_v6_publisher as publisher
from video_channel_manager.lordchrist_quote_batch import (
    LedgerEntry,
    QuoteBatchCalendar,
    QuoteBatchLedger,
    QuoteBatchPost,
    QuoteBatchQueue,
    quote_calendar_boundary_block_reason,
    sha256_prefixed,
    validate_batch_calendar,
    verify_quote_chain_no_replay,
)
from video_channel_manager.telegram_evidence import unique_json_object
from video_channel_manager.telegram_models import TelegramLedger

V9_RELEASE = "lordchrist-quote-v9-christmas-2026"
V8_RELEASE = "lordchrist-quote-v8-christmas-2026"
V8_IDS = ("A12", "A58", "A29", "A02", "A56", "A23")
V9_IDS = ("A17", "A09", "A25", "A52", "A13", "A50")
V7_REQUIRED = ("lordchrist-christmas-a01", "lordchrist-christmas-a47")


def prepare_v9_offline(
    candidate: dict[str, Any],
    *,
    v6_queue: Any,
    v6_ledger: TelegramLedger,
    v6_bytes: bytes,
    v7_queue: QuoteBatchQueue,
    v7_ledger: QuoteBatchLedger,
    v7_bytes: bytes,
    v8_queue: QuoteBatchQueue,
    v8_ledger: QuoteBatchLedger,
    v8_bytes: bytes,
) -> dict[str, Any]:
    """Bind exact candidate to a terminal chain, without accepting snapshot provenance."""
    if (
        candidate.get("schema_name") != "video-channel-manager.lordchrist-quote-batch-staged-candidate"
        or type(candidate.get("schema_version")) is not int
        or candidate["schema_version"] != 1
        or candidate.get("release_id") != V9_RELEASE
        or candidate.get("release_state") != "provider_inert_candidate"
        or candidate.get("release_authorized") is not False
        or candidate.get("provider_writes_authorized") is not False
        or candidate.get("predecessor_ledger_sha256") is not None
        or candidate.get("predecessor_release_id") != V8_RELEASE
        or v8_queue.release_id != V8_RELEASE
        or tuple(post.research_id for post in v8_queue.posts) != V8_IDS
        or candidate.get("predecessor_queue_digest") != v8_queue.digest
    ):
        raise ValueError("V9 candidate or exact V8 predecessor binding differs")
    posts = tuple(QuoteBatchPost.model_validate(item) for item in candidate["posts"])
    if tuple(post.research_id for post in posts) != V9_IDS:
        raise ValueError("V9 candidate must retain the exact six research IDs in order")
    queue = QuoteBatchQueue(
        schema_name="video-channel-manager.lordchrist-quote-batch-queue",
        schema_version=1,
        release_id=V9_RELEASE,
        predecessor_queue_digest=v8_queue.digest,
        predecessor_ledger_sha256=sha256_prefixed(v8_bytes),
        posts=posts,
    )
    ledger = QuoteBatchLedger(
        schema_name="video-channel-manager.telegram-quote-batch-ledger",
        schema_version=1,
        release_id=queue.release_id,
        predecessor_queue_digest=queue.predecessor_queue_digest,
        predecessor_ledger_sha256=queue.predecessor_ledger_sha256,
        queue_digest=queue.digest,
        entries={
            post.publication_id: LedgerEntry(publication_id=post.publication_id, payload_sha256=post.payload_sha256)
            for post in posts
        },
    )
    proof = verify_quote_chain_no_replay(
        queue,
        ledger,
        ancestors=((v6_queue, v6_ledger, v6_bytes), (v7_queue, v7_ledger, v7_bytes), (v8_queue, v8_ledger, v8_bytes)),
        require_verified_publications=(*V7_REQUIRED, *(post.publication_id for post in v8_queue.posts)),
    )
    calendar = QuoteBatchCalendar.model_validate(
        {
            "schema_name": "video-channel-manager.lordchrist-quote-batch-calendar",
            "schema_version": 1,
            "release_id": queue.release_id,
            "queue_digest": queue.digest,
            "slots": candidate["calendar_slots"],
        }
    )
    validate_batch_calendar(calendar, queue)
    return {
        "status": "offline_candidate_only_not_authorization",
        "provider_writes_authorized": False,
        "snapshot_provenance_verified": False,
        "v8_published_verified_count": proof.ancestor_proofs[-1].published_count,
        "v8_skipped_count": proof.ancestor_proofs[-1].skipped_count,
        "boundary_block_reason": quote_calendar_boundary_block_reason(calendar.slots),
        "queue": queue.model_dump(mode="json"),
        "calendar": calendar.model_dump(mode="json"),
    }


def _load(path: Path, model: type[TelegramLedger] | type[QuoteBatchLedger]) -> tuple[Any, bytes]:
    raw = path.read_bytes()
    return model.model_validate(json.loads(raw, object_pairs_hook=unique_json_object)), raw


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--v6-ledger", type=Path, required=True)
    parser.add_argument("--v7-ledger", type=Path, required=True)
    parser.add_argument("--v8-ledger", type=Path, required=True)
    args = parser.parse_args()
    v7_context = publisher.load_batch_release_context(args.root)
    v8_context = publisher.load_v8_release_context(args.root)
    if v7_context is None or v8_context is None:
        raise ValueError("intact V7 and V8 release inputs required")
    candidate_path = args.root / "content/telegram/lordchrist/quote-batch-v9-candidate.json"
    candidate = json.loads(candidate_path.read_bytes(), object_pairs_hook=unique_json_object)
    v6, v6_raw = _load(args.v6_ledger, TelegramLedger)
    v7, v7_raw = _load(args.v7_ledger, QuoteBatchLedger)
    v8, v8_raw = _load(args.v8_ledger, QuoteBatchLedger)
    if v6.queue_digest == publisher.EXPECTED_DIGEST:
        v6_queue = publisher.release_and_queue(args.root)
    elif v6.queue_digest == publisher.SPACING_V6_DIGEST:
        v6_queue = publisher.active_release_and_queue(args.root)
    else:
        raise ValueError("unrecognized quote-v6 supplied ledger digest")
    result = prepare_v9_offline(
        candidate,
        v6_queue=v6_queue,
        v6_ledger=v6,
        v6_bytes=v6_raw,
        v7_queue=v7_context.queue,
        v7_ledger=v7,
        v7_bytes=v7_raw,
        v8_queue=v8_context.queue,
        v8_ledger=v8,
        v8_bytes=v8_raw,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
