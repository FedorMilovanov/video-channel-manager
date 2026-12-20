"""Offline contract test for the staged v8 Christmas continuation candidate."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from video_channel_manager.lordchrist_quote_batch import (
    LedgerEntry,
    QuoteBatchCalendar,
    QuoteBatchCalendarSlot,
    QuoteBatchLedger,
    QuoteBatchPost,
    QuoteBatchQueue,
    preview_planned_batch_next,
    quote_calendar_boundary_block_reason,
    sha256_prefixed,
    validate_batch_calendar,
    validate_format_a_html,
    verify_predecessor_terminal,
)

MSK = ZoneInfo("Europe/Moscow")

ROOT = Path(__file__).resolve().parents[1]
STAGING_PATH = ROOT / "docs/audits/2026-12-20-christmas-v8-staging.json"
CANDIDATE_PATH = ROOT / "content/telegram/lordchrist/quote-batch-v8-candidate.json"
W27_PATH = ROOT / "content/research/lordchrist-golden-quotes-20261217/W27-successor-intake.json"
V7_QUEUE_PATH = ROOT / "content/telegram/lordchrist/quote-batch-queue.json"
V7_REVIEW_PATH = ROOT / "content/telegram/lordchrist/quote-batch-review.json"


def test_v8_candidate_binds_reviewed_staging_and_stays_provider_inert() -> None:
    staging = json.loads(STAGING_PATH.read_text(encoding="utf-8"))
    candidate = json.loads(CANDIDATE_PATH.read_text(encoding="utf-8"))
    w27 = json.loads(W27_PATH.read_text(encoding="utf-8"))
    v7_queue = QuoteBatchQueue.model_validate_json(V7_QUEUE_PATH.read_text(encoding="utf-8"))
    v7_review = json.loads(V7_REVIEW_PATH.read_text(encoding="utf-8"))

    # Active v7 stays intact and separate from staged v8.
    assert [post.research_id for post in v7_queue.posts] == ["A01", "A47"]
    assert candidate["release_state"] == "provider_inert_candidate"
    assert candidate["release_authorized"] is False
    assert candidate["provider_writes_authorized"] is False
    assert candidate["predecessor_release_id"] == v7_queue.release_id
    assert candidate["predecessor_queue_digest"] == v7_queue.digest
    assert candidate["predecessor_ledger_status"] == "pending_v7_terminal_receipts"

    staging_by_id = {item["research_id"]: item for item in staging["candidates"]}
    w27_by_id = {item["research_id"]: item for item in w27["items"]}
    posts = tuple(QuoteBatchPost.model_validate(item) for item in candidate["posts"])

    # Exact 6 non-overlapping cards; A01/A47/A13 remain excluded.
    ids = [post.research_id for post in posts]
    assert ids == ["A12", "A58", "A29", "A02", "A56", "A23"]
    assert set(ids).isdisjoint({"A01", "A47", "A13"})
    assert {post.source_span_sha256 for post in posts}.isdisjoint({p.source_span_sha256 for p in v7_queue.posts})

    for post, review in zip(posts, candidate["review_items"], strict=True):
        staged = staging_by_id[post.research_id]
        source = w27_by_id[post.research_id]
        assert post.source_span_sha256 == staged["source_span_sha256"] == source["source_span_sha256"]
        assert post.translation_sha256 == staged["translation_sha256"] == source["translation_sha256"]
        assert post.preview_html_sha256 == staged["html_preview_sha256"] == source["html_preview_sha256"]
        assert sha256_prefixed(source["source_span"]) == post.source_span_sha256
        assert sha256_prefixed(source["russian_translation"]) == post.translation_sha256
        rendered = validate_format_a_html(post.html_text)
        assert sha256_prefixed(rendered.body_text) == post.translation_sha256
        assert review["editorial_verdict"] == "PASS_MEANING"
        assert review["review_evidence_url"].startswith("https://github.com/")

    # Zero adjacent repeated authors across the v7 -> v8 boundary.
    authors = [v7_queue.posts[-1].author] + [post.author for post in posts]
    for prev_author, next_author in zip(authors, authors[1:], strict=False):
        assert prev_author != next_author

    # A02 (Watson, same work as A01) is separated by at least 3 calendar days from A01.
    a01_date = next(
        slot["scheduled_on"]
        for slot in v7_review["calendar"]["slots"]
        if slot["publication_id"] == "lordchrist-christmas-a01"
    )
    a02_date = next(
        slot["scheduled_on"] for slot in candidate["calendar_slots"] if slot["publication_id"].endswith("a02")
    )
    assert a01_date == "2026-12-20"
    assert a02_date == "2026-12-23"

    # Structurally valid QuoteBatchQueue + QuoteBatchCalendar with no #1343 boundary block.
    probe_queue = QuoteBatchQueue(
        schema_name="video-channel-manager.lordchrist-quote-batch-queue",
        schema_version=1,
        release_id=candidate["release_id"],
        predecessor_queue_digest=v7_queue.digest,
        predecessor_ledger_sha256=sha256_prefixed(b"pending-v7-terminal-ledger"),
        posts=posts,
    )
    calendar = QuoteBatchCalendar(
        schema_name="video-channel-manager.lordchrist-quote-batch-calendar",
        schema_version=1,
        release_id=probe_queue.release_id,
        queue_digest=probe_queue.digest,
        slots=tuple(QuoteBatchCalendarSlot.model_validate(item) for item in candidate["calendar_slots"]),
    )
    validate_batch_calendar(calendar, probe_queue)
    assert quote_calendar_boundary_block_reason(calendar.slots) is None


def _make_v7_ledger(
    v7_queue: QuoteBatchQueue,
    *,
    a47_state: str = "published",
    a47_effect: str = "verified",
    a47_mode: str | None = "scheduled",
    a47_slot: str | None = "morning",
) -> tuple[QuoteBatchLedger, bytes]:
    a01_post, a47_post = v7_queue.posts
    a01_entry = LedgerEntry(
        publication_id=a01_post.publication_id,
        payload_sha256=a01_post.payload_sha256,
        state="published",
        provider_effect="verified",
        intent_id="protected-git-v1-a01-test",
        dispatch_mode="scheduled",
        scheduled_slot="evening",
        workflow_run_id="50656593487",
        workflow_run_attempt="1",
        github_sha="21bdfe5f8f1a1b946b3b141467fba27848ff413e",
        github_workflow_sha="21bdfe5f8f1a1b946b3b141467fba27848ff413e",
        attempted_at_utc=datetime(2026, 12, 20, 17, 27, 3, tzinfo=UTC),
        published_at_utc=datetime(2026, 12, 20, 17, 27, 11, tzinfo=UTC),
        message_id=1662,
        message_url="https://t.me/lordchrist/1662",
        actual_chat_id=-1001295216957,
        actual_chat_username="lordchrist",
        bot_id=8716602202,
        bot_username="preaching_mp3_bot",
    )
    if a47_state == "published":
        a47_entry = LedgerEntry(
            publication_id=a47_post.publication_id,
            payload_sha256=a47_post.payload_sha256,
            state="published",
            provider_effect="verified",
            intent_id="protected-git-v1-a47-test",
            dispatch_mode=a47_mode,
            scheduled_slot=a47_slot,
            workflow_run_id="99999999999",
            workflow_run_attempt="1",
            github_sha="bd23de696fd0b85e9604946e9714b6973aa6d2d8",
            github_workflow_sha="bd23de696fd0b85e9604946e9714b6973aa6d2d8",
            attempted_at_utc=datetime(2026, 12, 21, 7, 5, 0, tzinfo=UTC),
            published_at_utc=datetime(2026, 12, 21, 7, 5, 10, tzinfo=UTC),
            message_id=1663,
            message_url="https://t.me/lordchrist/1663",
            actual_chat_id=-1001295216957,
            actual_chat_username="lordchrist",
            bot_id=8716602202,
            bot_username="preaching_mp3_bot",
        )
    else:
        a47_entry = LedgerEntry(
            publication_id=a47_post.publication_id,
            payload_sha256=a47_post.payload_sha256,
            state=a47_state,
            provider_effect=a47_effect,
        )
    ledger = QuoteBatchLedger(
        schema_name="video-channel-manager.telegram-quote-batch-ledger",
        schema_version=1,
        release_id=v7_queue.release_id,
        predecessor_queue_digest=v7_queue.predecessor_queue_digest,
        predecessor_ledger_sha256=v7_queue.predecessor_ledger_sha256,
        queue_digest=v7_queue.digest,
        entries={a01_post.publication_id: a01_entry, a47_post.publication_id: a47_entry},
    )
    return ledger, (ledger.model_dump_json(indent=2) + "\n").encode("utf-8")


def test_v7_batch_predecessor_chains_cleanly_into_v8_planner() -> None:
    candidate = json.loads(CANDIDATE_PATH.read_text(encoding="utf-8"))
    v7_queue = QuoteBatchQueue.model_validate_json(V7_QUEUE_PATH.read_text(encoding="utf-8"))
    v7_ledger, v7_bytes = _make_v7_ledger(v7_queue)
    proof = verify_predecessor_terminal(v7_queue, v7_ledger, raw_ledger_bytes=v7_bytes)

    v8_posts = tuple(QuoteBatchPost.model_validate(item) for item in candidate["posts"])
    v8_queue = QuoteBatchQueue(
        schema_name="video-channel-manager.lordchrist-quote-batch-queue",
        schema_version=1,
        release_id=candidate["release_id"],
        predecessor_queue_digest=proof.predecessor_queue_digest,
        predecessor_ledger_sha256=proof.predecessor_ledger_sha256,
        posts=v8_posts,
    )
    v8_calendar = QuoteBatchCalendar(
        schema_name="video-channel-manager.lordchrist-quote-batch-calendar",
        schema_version=1,
        release_id=v8_queue.release_id,
        queue_digest=v8_queue.digest,
        slots=tuple(QuoteBatchCalendarSlot.model_validate(item) for item in candidate["calendar_slots"]),
    )
    v8_ledger = QuoteBatchLedger(
        schema_name="video-channel-manager.telegram-quote-batch-ledger",
        schema_version=1,
        release_id=v8_queue.release_id,
        predecessor_queue_digest=v8_queue.predecessor_queue_digest,
        predecessor_ledger_sha256=v8_queue.predecessor_ledger_sha256,
        queue_digest=v8_queue.digest,
        entries={
            post.publication_id: LedgerEntry(
                publication_id=post.publication_id,
                payload_sha256=post.payload_sha256,
                state="pending",
                provider_effect="impossible",
            )
            for post in v8_queue.posts
        },
    )

    assert (
        preview_planned_batch_next(
            v8_calendar,
            v8_queue,
            v8_ledger,
            predecessor_queue=v7_queue,
            predecessor_ledger=v7_ledger,
            predecessor_ledger_bytes=v7_bytes,
            now=datetime(2026, 12, 21, 10, 15, tzinfo=MSK),
        ).publication_id
        is None
    )
    evening = preview_planned_batch_next(
        v8_calendar,
        v8_queue,
        v8_ledger,
        predecessor_queue=v7_queue,
        predecessor_ledger=v7_ledger,
        predecessor_ledger_bytes=v7_bytes,
        now=datetime(2026, 12, 21, 20, 15, tzinfo=MSK),
    )
    assert evening.publication_id == "lordchrist-christmas-a12"

    # Manual fallback for A47 closes scheduled slots for the remainder of 2026-12-21.
    manual_v7, manual_bytes = _make_v7_ledger(v7_queue, a47_mode="manual", a47_slot=None)
    manual_proof = verify_predecessor_terminal(v7_queue, manual_v7, raw_ledger_bytes=manual_bytes)
    manual_v8_q = v8_queue.model_copy(update={"predecessor_ledger_sha256": manual_proof.predecessor_ledger_sha256})
    manual_v8_cal = v8_calendar.model_copy(update={"queue_digest": manual_v8_q.digest})
    manual_v8_l = v8_ledger.model_copy(
        update={
            "predecessor_ledger_sha256": manual_proof.predecessor_ledger_sha256,
            "queue_digest": manual_v8_q.digest,
        }
    )
    blocked = preview_planned_batch_next(
        manual_v8_cal,
        manual_v8_q,
        manual_v8_l,
        predecessor_queue=v7_queue,
        predecessor_ledger=manual_v7,
        predecessor_ledger_bytes=manual_bytes,
        now=datetime(2026, 12, 21, 20, 15, tzinfo=MSK),
    )
    assert blocked.publication_id is None
    assert "manual quote publication already verified" in blocked.reason

    # Non-terminal v7 (A47 pending) is rejected.
    pending_v7, pending_bytes = _make_v7_ledger(v7_queue, a47_state="pending", a47_effect="impossible")
    with pytest.raises(ValueError, match="predecessor is not terminal"):
        preview_planned_batch_next(
            v8_calendar,
            v8_queue,
            v8_ledger,
            predecessor_queue=v7_queue,
            predecessor_ledger=pending_v7,
            predecessor_ledger_bytes=pending_bytes,
            now=datetime(2026, 12, 21, 20, 15, tzinfo=MSK),
        )

    # Duplicate source_span_sha256 / translation_sha256 between v7 and v8 is rejected.
    dup_post = v8_posts[0].model_copy(
        update={
            "source_span_sha256": v7_queue.posts[0].source_span_sha256,
            "translation_sha256": v7_queue.posts[0].translation_sha256,
        }
    )
    with pytest.raises(ValueError, match="rendered quote does not match translation"):
        QuoteBatchPost.model_validate(dup_post.model_dump(mode="json"))
    dup_queue = v8_queue.model_copy(update={"posts": (v7_queue.posts[0],) + v8_posts[1:]})
    dup_cal = v8_calendar.model_copy(
        update={
            "queue_digest": dup_queue.digest,
            "slots": (
                QuoteBatchCalendarSlot(
                    scheduled_on=v8_calendar.slots[0].scheduled_on,
                    slot=v8_calendar.slots[0].slot,
                    publication_id=v7_queue.posts[0].publication_id,
                ),
            )
            + v8_calendar.slots[1:],
        }
    )
    dup_entries = {
        post.publication_id: LedgerEntry(
            publication_id=post.publication_id,
            payload_sha256=post.payload_sha256,
            state="pending",
            provider_effect="impossible",
        )
        for post in dup_queue.posts
    }
    dup_ledger = v8_ledger.model_copy(update={"queue_digest": dup_queue.digest, "entries": dup_entries})
    with pytest.raises(ValueError, match="batch candidate duplicates predecessor"):
        preview_planned_batch_next(
            dup_cal,
            dup_queue,
            dup_ledger,
            predecessor_queue=v7_queue,
            predecessor_ledger=v7_ledger,
            predecessor_ledger_bytes=v7_bytes,
            now=datetime(2026, 12, 21, 20, 15, tzinfo=MSK),
        )
