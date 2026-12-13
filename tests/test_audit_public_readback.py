"""Tests for the read-only ledger-vs-public reconciliation."""

from __future__ import annotations

from tools.audit_public_readback import (
    Receipt,
    duplicate_receipts,
    gaps,
    id_order_matches_time,
    missing_public,
    parse_public_ids,
)


def test_viewer_links_are_parsed_and_deduplicated() -> None:
    markup = "[10:18](https://t.me/lordchrist/1651) ... [t.me/lordchrist/1651](https://t.me/lordchrist/1651)"
    assert parse_public_ids(markup) == [1651]


def test_viewer_parses_multiple_posts_in_page_order() -> None:
    markup = "https://t.me/lordchrist/1651 https://t.me/lordchrist/1652 https://t.me/lordchrist/1653"
    assert parse_public_ids(markup) == [1651, 1652, 1653]


def test_duplicate_message_id_is_reported_not_resolved() -> None:
    receipts = [
        Receipt("a", 1651, "2026-12-10T15:18:00Z"),
        Receipt("b", 1651, "2026-12-11T16:19:00Z"),
    ]
    assert duplicate_receipts(receipts) == [1651]


def test_distinct_receipts_are_clean() -> None:
    receipts = [Receipt("a", 1651, "2026-12-10T15:18:00Z"), Receipt("b", 1652, "2026-12-11T16:19:00Z")]
    assert duplicate_receipts(receipts) == []


def test_id_order_must_match_time_order() -> None:
    good = [Receipt("a", 1651, "2026-12-10T15:18:00Z"), Receipt("b", 1652, "2026-12-11T16:19:00Z")]
    bad = [Receipt("a", 1652, "2026-12-10T15:18:00Z"), Receipt("b", 1651, "2026-12-11T16:19:00Z")]
    assert id_order_matches_time(good) is True
    assert id_order_matches_time(bad) is False


def test_receipt_absent_from_the_public_view_is_reported() -> None:
    receipts = [Receipt("a", 1651, "x"), Receipt("b", 1653, "y")]
    assert missing_public(receipts, [1651, 1652]) == [1653]


def test_gaps_size_messages_written_by_other_lanes() -> None:
    # 1607 -> 1609 means one message between them came from another lane.
    assert gaps([1607, 1609, 1612]) == [(1607, 1609, 1), (1609, 1612, 2)]


def test_consecutive_ids_produce_no_gaps() -> None:
    assert gaps([1651, 1652, 1653]) == []
