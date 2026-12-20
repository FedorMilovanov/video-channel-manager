"""Offline contract test for the staged v8 Christmas continuation candidate."""

from __future__ import annotations

import json
from pathlib import Path

from video_channel_manager.lordchrist_quote_batch import (
    QuoteBatchCalendar,
    QuoteBatchCalendarSlot,
    QuoteBatchPost,
    QuoteBatchQueue,
    quote_calendar_boundary_block_reason,
    sha256_prefixed,
    validate_batch_calendar,
    validate_format_a_html,
)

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
