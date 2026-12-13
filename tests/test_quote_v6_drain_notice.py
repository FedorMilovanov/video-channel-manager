"""The quote-v6 drain transition is loud once, then quiet."""

from __future__ import annotations

from datetime import UTC, datetime

from video_channel_manager.quote_v6_drain_notice import (
    drain_notice_level,
    last_published_at,
    near_drain,
    parse_utc_timestamp,
    pending_count,
)


def _entries(pending: int, last: str | None) -> dict[str, dict]:
    rows = {
        f"pub-{index}": {
            "publication_id": f"pub-{index}",
            "state": "published",
            "published_at_utc": last,
        }
        for index in range(3)
    }
    for index in range(pending):
        rows[f"pending-{index}"] = {"publication_id": f"pending-{index}", "state": "pending"}
    return rows


def test_parse_utc_accepts_z_and_naive_ledger_stamps() -> None:
    assert parse_utc_timestamp("2026-12-13T03:34:10Z") == datetime(2026, 12, 13, 3, 34, 10, tzinfo=UTC)
    assert parse_utc_timestamp("2026-12-12T15:32:51") == datetime(2026, 12, 12, 15, 32, 51, tzinfo=UTC)
    assert parse_utc_timestamp(None) is None
    assert parse_utc_timestamp("not-a-timestamp") is None


def test_pending_and_last_publication_come_from_the_ledger() -> None:
    entries = _entries(pending=2, last="2026-12-12T15:32:51")
    assert pending_count(entries) == 2
    assert last_published_at(entries) == datetime(2026, 12, 12, 15, 32, 51, tzinfo=UTC)


def test_drained_lane_warns_once_on_the_transition_then_notices() -> None:
    drained_at = datetime(2026, 12, 12, 15, 32, 51, tzinfo=UTC)
    before = datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)
    after = datetime(2026, 12, 12, 18, 0, 0, tzinfo=UTC)

    # The previous run started before the last publication: it could not have
    # seen the empty queue, so this run is the transition.
    assert drain_notice_level(drained=True, last_published_at=drained_at, previous_run_started_at=before) == "warning"
    # A later run started after the drain and already observed it.
    assert drain_notice_level(drained=True, last_published_at=drained_at, previous_run_started_at=after) == "notice"
    # A live lane is never a drain warning.
    assert drain_notice_level(drained=False, last_published_at=drained_at, previous_run_started_at=before) == "notice"
    # Missing evidence fails loud rather than silently quiet.
    assert drain_notice_level(drained=True, last_published_at=None, previous_run_started_at=after) == "warning"
    assert drain_notice_level(drained=True, last_published_at=drained_at, previous_run_started_at=None) == "warning"


def test_countdown_is_the_actionable_remaining_number() -> None:
    assert near_drain(1) is True
    assert near_drain(7) is True
    assert near_drain(8) is False
    assert near_drain(0) is False
