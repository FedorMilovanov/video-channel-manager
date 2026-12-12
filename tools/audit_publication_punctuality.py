"""Read-only punctuality measurement for the lordchrist quote-v6 lane.

Why this exists
---------------
The lane has one configured slot (10:00 Europe/Moscow) and a very wide
publication window. Because the window is wide, *lateness is never measured*:
anything that lands before the window closes is recorded as an ordinary
publication. The audit found that only 1 of 37 observed days had any trigger
arrive within an hour of the nominal slot, and that 19 of 24 publications were
delivered by a fallback cron rather than the target cron.

This module turns that into a repeatable measurement so the owner can track the
three distinct times -- target, tolerance, deadline -- instead of a single
window that hides all three.

It only reads: GitHub run metadata (passed in) and the publication ledger. It
never dispatches, writes state, or calls a provider.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

MOSCOW = timezone(timedelta(hours=3))

# The seven crons configured in .github/workflows/lordchrist-quote-v6-publisher.yml.
# Target slot is 07:00Z == 10:00 Europe/Moscow.
CONFIGURED_CRONS_UTC: tuple[tuple[int, int], ...] = (
    (1, 7),
    (3, 37),
    (5, 13),
    (7, 0),  # target: 10:00 Moscow
    (7, 23),
    (10, 0),
    (12, 0),
)

TARGET_MOSCOW_HOUR = 10
# Seconds-of-the-hour offset that GitHub documents as the worst case: the docs
# warn that delays cluster "at the start of every hour" and advise running at a
# different minute.
TOP_OF_HOUR_MINUTE = 0


@dataclass(frozen=True)
class DayPunctuality:
    """One Moscow calendar day of scheduled runs."""

    day: str
    runs: int
    earliest_moscow: datetime | None
    first_in_window_moscow: datetime | None
    delay_minutes: float | None

    @property
    def on_time(self) -> bool:
        return self.delay_minutes is not None and self.delay_minutes <= 60.0


@dataclass(frozen=True)
class CronHit:
    """Which configured cron a run is attributable to, and how late it was."""

    cron: tuple[int, int]
    delay_minutes: float


def attribute_cron(created_at: datetime, crons: Sequence[tuple[int, int]] = CONFIGURED_CRONS_UTC) -> CronHit | None:
    """Return the nearest configured cron at or before ``created_at``.

    A scheduled run carries no field saying which cron produced it, so the
    nearest preceding cron on the same UTC day is the only available
    attribution. Returns ``None`` when the run precedes every cron that day.
    """
    if created_at.tzinfo is None:
        raise ValueError("created_at must be timezone-aware")
    moment = created_at.astimezone(UTC)
    best: CronHit | None = None
    for hour, minute in crons:
        candidate = moment.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate > moment:
            continue
        delay = (moment - candidate).total_seconds() / 60.0
        if best is None or delay < best.delay_minutes:
            best = CronHit(cron=(hour, minute), delay_minutes=delay)
    return best


def schedule_runs(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract completed-or-not ``schedule`` runs from a workflow-runs payload."""
    runs = payload.get("workflow_runs")
    if not isinstance(runs, list):
        raise ValueError("workflow-runs payload has no workflow_runs list")
    return [r for r in runs if isinstance(r, dict) and r.get("event") == "schedule"]


def _created(run: dict[str, Any]) -> datetime:
    raw = run.get("created_at")
    if not isinstance(raw, str):
        raise ValueError("run has no created_at")
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


def daily_punctuality(runs: Iterable[dict[str, Any]]) -> list[DayPunctuality]:
    """Group runs by Moscow calendar day and locate the first in-window arrival.

    The window here is the *scheduling* window (target hour onward within the
    same Moscow day); it deliberately does not encode the publication deadline,
    which is a separate policy decision.
    """
    by_day: dict[str, list[datetime]] = {}
    for run in runs:
        moment = _created(run).astimezone(MOSCOW)
        by_day.setdefault(moment.date().isoformat(), []).append(moment)

    out: list[DayPunctuality] = []
    for day in sorted(by_day):
        moments = sorted(by_day[day])
        year, month, daynum = (int(part) for part in day.split("-"))
        target = datetime(year, month, daynum, TARGET_MOSCOW_HOUR, 0, tzinfo=MOSCOW)
        in_window = [m for m in moments if m >= target]
        first = in_window[0] if in_window else None
        delay = (first - target).total_seconds() / 60.0 if first is not None else None
        out.append(
            DayPunctuality(
                day=day,
                runs=len(moments),
                earliest_moscow=moments[0],
                first_in_window_moscow=first,
                delay_minutes=delay,
            )
        )
    return out


def on_time_ratio(days: Sequence[DayPunctuality], *, tolerance_minutes: float = 60.0) -> tuple[int, int]:
    """Return (days within tolerance, days with any arrival)."""
    observed = [d for d in days if d.delay_minutes is not None]
    within = [d for d in observed if d.delay_minutes is not None and d.delay_minutes <= tolerance_minutes]
    return len(within), len(observed)


def crons_on_top_of_hour(crons: Sequence[tuple[int, int]] = CONFIGURED_CRONS_UTC) -> list[tuple[int, int]]:
    """Crons placed at the minute GitHub documents as the worst case."""
    return [c for c in crons if c[1] == TOP_OF_HOUR_MINUTE]


def publication_lateness(
    ledger_entries: Iterable[dict[str, Any]],
    *,
    target_hour_moscow: int = TARGET_MOSCOW_HOUR,
) -> list[tuple[int, datetime, float]]:
    """Per-publication minutes after the target slot, from ledger timestamps only.

    Uses ``published_at_utc``. A publication before the target belongs to the
    previous day's slot, which is the same convention the publisher uses.
    """
    out: list[tuple[int, datetime, float]] = []
    for entry in ledger_entries:
        raw = entry.get("published_at_utc")
        if not isinstance(raw, str):
            continue
        published = datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(MOSCOW)
        target = published.replace(hour=target_hour_moscow, minute=0, second=0, microsecond=0)
        if published < target:
            target -= timedelta(days=1)
        message_id = entry.get("message_id")
        if not isinstance(message_id, int):
            continue
        out.append((message_id, published, (published - target).total_seconds() / 60.0))
    out.sort(key=lambda row: row[1])
    return out
