"""Measure the schedule stage of the quote-v6 lane from published evidence only.

Two questions, deliberately kept apart:

1. **Delivery** — did a queued cron trigger actually produce a workflow run, and
   how late was that run relative to the trigger?  Answerable only from the
   workflow-run list.
2. **Punctuality** — was the *publication* on time against the 10:00 Europe/Moscow
   target?  Answerable from the ledger alone.

The point of separating them is that a run which starts after the slot closed can
never publish, no matter how green it is.  Counting those runs as "attempts"
inflates availability and hides the trigger problem.

Read-only: every function takes already-fetched data (a run list, a ledger dict)
and returns a measurement.  Nothing here contacts GitHub or Telegram.

Design note on cron matching: GitHub does not record which cron fired a run.  The
only honest inference is a *window*, and the window has to be stated with the
answer.  ``lateness_windows`` returns the trigger count that stays unmatched at
several window widths so a reader can see how much the answer depends on the
assumption rather than on the data.
"""

from __future__ import annotations

import datetime as dt
import statistics
from dataclasses import dataclass
from collections.abc import Iterable, Mapping, Sequence

MOSCOW = dt.timezone(dt.timedelta(hours=3))
SLOT_HOUR_MSK = 10
# Mirrors ``validate_schedule`` in scripts/lordchrist_quote_v6_publisher.py:
# a scheduled run is refused at or after slot_start + 660 minutes.
TOLERATED_LATENESS_MINUTES = 660


def _as_int(value: object) -> int:
    """Accept only a real integer id; a string or float id is a schema drift, not a cast."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"expected an integer id, got {type(value).__name__}")
    return value


@dataclass(frozen=True)
class RunRecord:
    """One workflow run, reduced to what the schedule stage needs."""

    run_id: int
    event: str
    conclusion: str
    created_at: dt.datetime

    @classmethod
    def from_api(cls, payload: Mapping[str, object]) -> "RunRecord":
        raw = str(payload["created_at"]).replace("Z", "+00:00")
        created = dt.datetime.fromisoformat(raw)
        if created.tzinfo is None:
            raise ValueError("run created_at must carry an explicit offset")
        return cls(
            run_id=_as_int(payload["id"]),
            event=str(payload["event"]),
            conclusion=str(payload.get("conclusion") or ""),
            created_at=created.astimezone(dt.UTC),
        )

    @property
    def moscow(self) -> dt.datetime:
        return self.created_at.astimezone(MOSCOW)


def scheduled_runs(runs: Iterable[RunRecord]) -> list[RunRecord]:
    """Only schedule-triggered runs; push and dispatch are different lanes."""
    return sorted((r for r in runs if r.event == "schedule"), key=lambda r: r.created_at)


def runs_before_slot_opens(runs: Sequence[RunRecord]) -> list[RunRecord]:
    """Runs that start before 10:00 MSK cannot publish; the slot is still closed.

    These are not failures — they are early attempts by design.  They are,
    however, not *availability* either, so any "N green runs" figure that counts
    them is measuring noise.
    """
    return [r for r in runs if r.moscow.hour < SLOT_HOUR_MSK]


def runs_past_tolerance(runs: Sequence[RunRecord]) -> list[RunRecord]:
    """Runs starting at/after slot_start + 660 min, which ``validate_schedule`` refuses."""
    out = []
    for run in runs:
        local = run.moscow
        slot = local.replace(hour=SLOT_HOUR_MSK, minute=0, second=0, microsecond=0)
        if (local - slot) >= dt.timedelta(minutes=TOLERATED_LATENESS_MINUTES):
            out.append(run)
    return out


def zero_lag_runs(
    runs: Sequence[RunRecord], crons: Sequence[tuple[int, int]], *, tolerance_seconds: int = 120
) -> list[RunRecord]:
    """Schedule runs created within ``tolerance_seconds`` of a declared cron boundary.

    Observed value is zero.  A non-zero result means GitHub actually honoured the
    declared minutes, which would make cron lateness a coherent quantity; a zero
    result means every run is queue-delayed and the declared minutes are not
    observable in the run list at all.
    """
    hits = []
    for run in runs:
        day = run.created_at.date()
        for hour, minute in crons:
            boundary = dt.datetime(day.year, day.month, day.day, hour, minute, tzinfo=dt.UTC)
            if abs((run.created_at - boundary).total_seconds()) <= tolerance_seconds:
                hits.append(run)
                break
    return hits


def unmatched_triggers(
    runs: Sequence[RunRecord],
    crons: Sequence[tuple[int, int]],
    window: dt.timedelta,
    *,
    since: dt.datetime,
    until: dt.datetime,
) -> tuple[int, int]:
    """Count declared triggers that no run can be attributed to.

    Returns ``(expected, unmatched)``.  A trigger counts as delivered when a
    schedule run was created inside ``(trigger, trigger + window]``.

    Attribution is **one-to-one**: a single run can deliver at most one trigger.
    Without that rule a wide window lets one late run "rescue" several triggers
    and the miss count collapses toward zero for a purely arithmetic reason, which
    would have flattered the very hypothesis this function exists to test.
    """
    ordered = sorted(runs, key=lambda r: r.created_at)
    consumed: set[int] = set()
    triggers: list[dt.datetime] = []
    day = since.date()
    while day <= until.date():
        for hour, minute in crons:
            trigger = dt.datetime(day.year, day.month, day.day, hour, minute, tzinfo=dt.UTC)
            if since <= trigger <= until:
                triggers.append(trigger)
        day += dt.timedelta(days=1)

    unmatched = 0
    for trigger in sorted(triggers):
        for index, candidate in enumerate(ordered):
            if index in consumed:
                continue
            delta = candidate.created_at - trigger
            if dt.timedelta(0) < delta <= window:
                consumed.add(index)
                break
        else:
            unmatched += 1
    return len(triggers), unmatched


def lateness_windows(
    runs: Sequence[RunRecord],
    crons: Sequence[tuple[int, int]],
    windows_hours: Sequence[int],
    *,
    since: dt.datetime,
    until: dt.datetime,
) -> list[tuple[int, int, int, float]]:
    """``(window_hours, expected, unmatched, share)`` for each window width.

    The share is the honest part: it is how much of the "cron is unreliable"
    claim survives each attribution assumption.
    """
    rows = []
    for hours in windows_hours:
        expected, unmatched = unmatched_triggers(runs, crons, dt.timedelta(hours=hours), since=since, until=until)
        rows.append((hours, expected, unmatched, (unmatched / expected) if expected else 0.0))
    return rows


@dataclass(frozen=True)
class PublicationLateness:
    publication_id: str
    published_at: dt.datetime
    mode: str

    @property
    def lateness_minutes(self) -> float:
        local = self.published_at.astimezone(MOSCOW)
        slot = local.replace(hour=SLOT_HOUR_MSK, minute=0, second=0, microsecond=0)
        return (local - slot).total_seconds() / 60

    @property
    def within_target(self) -> bool:
        """Target is the slot itself; anything after is lateness, not punctuality."""
        return 0 <= self.lateness_minutes <= 30


def publication_lateness(ledger: Mapping[str, object]) -> list[PublicationLateness]:
    """Published entries only; ``published_at_utc`` must already be proved.

    Entries still in ``pending``/``failed`` are deliberately excluded: their
    lateness is unbounded and including them would make the median meaningless.
    """
    entries = ledger.get("entries")
    if not isinstance(entries, Mapping):
        raise ValueError("ledger must contain an entries mapping")
    out = []
    for publication_id, entry in entries.items():
        if not isinstance(entry, Mapping) or entry.get("state") != "published":
            continue
        raw = entry.get("published_at_utc")
        if not raw:
            raise ValueError(f"published entry {publication_id} has no published_at_utc")
        stamp = dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            raise ValueError(f"published_at_utc for {publication_id} must be timezone-aware")
        out.append(
            PublicationLateness(
                publication_id=str(publication_id),
                published_at=stamp.astimezone(dt.UTC),
                mode=str(entry.get("dispatch_mode") or ""),
            )
        )
    return sorted(out, key=lambda p: p.published_at)


def lateness_summary(items: Sequence[PublicationLateness]) -> dict[str, float | int]:
    """Median/quantiles plus the only number that is defensible as "on time"."""
    if not items:
        return {"count": 0}
    values = sorted(i.lateness_minutes for i in items)
    return {
        "count": len(values),
        "median_minutes": round(statistics.median(values), 1),
        "min_minutes": round(values[0], 1),
        "max_minutes": round(values[-1], 1),
        "within_30_minutes": sum(1 for v in values if 0 <= v <= 30),
        "early": sum(1 for v in values if v < 0),
        "later_than_six_hours": sum(1 for v in values if v > 360),
    }
