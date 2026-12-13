"""Observe the quote-v6 lane's drain transition without mutating any state.

The lane drains when its last pending card is published.  The first scheduled
run that observes an empty queue is the transition; every later run is the
steady state.  The distinction is derived from durable evidence only -- the
ledger's last publication time and the previous workflow run's start time -- so
no new protected state is written and the annotation is emitted once.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

DRAIN_TITLE = "lordchrist-quote-v6-drained"
COUNTDOWN_TITLE = "lordchrist-quote-v6-countdown"
NEAR_DRAIN_THRESHOLD = 7


def parse_utc_timestamp(value: str | None) -> datetime | None:
    """Parse a GitHub or ledger timestamp into an aware UTC datetime."""

    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def last_published_at(entries: dict[str, Any]) -> datetime | None:
    """Latest ``published_at_utc`` across published ledger entries."""

    stamps: list[datetime] = []
    for entry in entries.values():
        if not isinstance(entry, dict) or entry.get("state") != "published":
            continue
        stamp = parse_utc_timestamp(entry.get("published_at_utc"))
        if stamp is not None:
            stamps.append(stamp)
    return max(stamps) if stamps else None


def pending_count(entries: dict[str, Any]) -> int:
    return sum(1 for entry in entries.values() if isinstance(entry, dict) and entry.get("state") == "pending")


def drain_notice_level(
    *,
    drained: bool,
    last_published_at: datetime | None,
    previous_run_started_at: datetime | None,
) -> str:
    """``warning`` once on the transition into drained, ``notice`` afterwards.

    A previous run that started *before* the last publication could not have
    observed the empty queue, so this run is the transition.  A previous run
    that started after it already saw the drained lane.
    """

    if not drained:
        return "notice"
    if last_published_at is None or previous_run_started_at is None:
        return "warning"
    return "warning" if last_published_at > previous_run_started_at else "notice"


def near_drain(pending: int) -> bool:
    """The actionable countdown: the lane is days from emptying."""

    return 0 < pending <= NEAR_DRAIN_THRESHOLD
