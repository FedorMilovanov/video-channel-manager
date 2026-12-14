"""Measure how much of a declared cron schedule actually becomes runs.

The operational question this answers is narrow and was expensive to learn:
*can this workflow be planned against its declared minutes?*  For the two
Lordchrist lanes the answer differed by a factor of two with no visible cause
(43 % vs 91 % of declared triggers delivered per day), so the ratio has to be
measured per workflow rather than assumed.

Three measurements, deliberately kept apart because they fail differently:

1. **Delivery ratio** — runs per day divided by declared trigger instants per
   day.  This is the only number that answers "can I count on this slot".
2. **Queue structure** — the share of gaps between consecutive runs that match
   a declared inter-trigger interval.  If the scheduler simply *queued* events
   and dropped the overflow, surviving runs would keep the declared spacing.
   A low share falsifies the queue hypothesis and says the runs land at
   minutes the schedule never named.
3. **Delay distribution** — lateness of each run against the nearest preceding
   declared instant, reported as quantiles rather than a mean.  Lateness is not
   a constant: a single late cron was once misread as an 8-17 h "drift" and a
   table of "impossible" triggers was published on top of it, so the summary
   here always carries the sample size and refuses to extrapolate.

Read-only: every function takes already-fetched data (run timestamps and the
declared cron minutes) and returns a measurement.  Nothing contacts GitHub.
Nothing here decides whether a publication was correct; a run is not a send.
"""

from __future__ import annotations

import datetime as dt
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

#: Runs are matched to a declared instant no sooner than it and no later than
#: this horizon.  Anything beyond it is treated as unmatched rather than being
#: force-fitted, because force-fitting is what produced the retracted figures.
MATCH_HORIZON = dt.timedelta(hours=20)

#: A gap counts as "declared" when it is within this relative tolerance of one
#: of the intervals the schedule itself produces.  GitHub records no exact
#: firing time, so exact equality would find nothing even in the ideal case.
SPACING_TOLERANCE = 0.08


def _aware(value: dt.datetime) -> dt.datetime:
    if value.tzinfo is None:
        raise ValueError("every timestamp must carry an explicit offset")
    return value.astimezone(dt.UTC)


def declared_instants(crons: Sequence[tuple[int, int]], *, since: dt.date, until: dt.date) -> list[dt.datetime]:
    """Every declared fire time in ``[since, until]`` as naive UTC minutes.

    ``crons`` is the minute/hour pairs a workflow declares; day-of-week and
    month restrictions are the caller's job, so that this module cannot quietly
    invent a calendar.  Returning instants (not intervals) is what makes the
    ratio comparable across workflows with different cron shapes.
    """
    if not crons:
        raise ValueError("at least one declared cron instant is required")
    if until < since:
        raise ValueError("until must not precede since")
    # Two cron lines naming the same minute are one firing, not two.  Counting
    # them twice would inflate the denominator and deflate the ratio for a
    # clerical reason, which is exactly the kind of artefact this module exists
    # to avoid.
    unique = sorted({(hour, minute) for hour, minute in crons})
    out: list[dt.datetime] = []
    day = since
    while day <= until:
        for hour, minute in unique:
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                raise ValueError(f"declared cron {hour}:{minute} is out of range")
            out.append(dt.datetime(day.year, day.month, day.day, hour, minute, tzinfo=dt.UTC))
        day += dt.timedelta(days=1)
    return sorted(out)


def declared_intervals(crons: Sequence[tuple[int, int]]) -> tuple[float, ...]:
    """Intervals, in hours, between consecutive declared instants within a day.

    Consecutive *equal* instants are deduplicated: two cron lines naming the
    same minute are one firing, not two, and counting them twice would inflate
    the denominator (and so deflate the ratio) for a purely clerical reason.
    """
    unique = sorted({(hour, minute) for hour, minute in crons})
    if len(unique) < 2:
        return ()
    return tuple(
        round((b[0] * 60 + b[1] - (a[0] * 60 + a[1])) / 60, 4) for a, b in zip(unique, unique[1:], strict=False)
    )


@dataclass(frozen=True)
class DeliveryRatio:
    """Delivered runs against declared instants over a stated window."""

    days: int
    declared_instants: int
    runs: int

    @property
    def declared_per_day(self) -> float:
        return self.declared_instants / self.days if self.days else 0.0

    @property
    def runs_per_day(self) -> float:
        return self.runs / self.days if self.days else 0.0

    @property
    def ratio(self) -> float:
        """Share of declared instants that produced a run.

        Read this as an upper bound on reliability, not a measurement of loss:
        a run can arrive at an instant the schedule never named (see
        ``declared_spacing_share``), in which case the numerator comes from
        somewhere other than the denominator.
        """
        return self.runs / self.declared_instants if self.declared_instants else 0.0

    def plan_note(self) -> str:
        """One sentence a reader can act on without redoing the arithmetic."""
        if not self.declared_instants:
            return "no declared instants; nothing to plan against"
        pct = round(self.ratio * 100)
        return (
            f"{pct}% of declared instants produced a run "
            f"({self.runs_per_day:.2f}/day of {self.declared_per_day:.2f}); "
            "plan against observed delivery, never against the declaration"
        )


def delivery_ratio(
    runs: Iterable[dt.datetime], crons: Sequence[tuple[int, int]], *, since: dt.date, until: dt.date
) -> DeliveryRatio:
    """Count runs inside the window against the instants the workflow declares."""
    days = (until - since).days + 1
    if days <= 0:
        raise ValueError("empty measurement window")
    instants = declared_instants(crons, since=since, until=until)
    low = dt.datetime(since.year, since.month, since.day, tzinfo=dt.UTC)
    high = dt.datetime(until.year, until.month, until.day, tzinfo=dt.UTC) + dt.timedelta(days=1)
    inside = [t for t in (_aware(run) for run in runs) if low <= t < high]
    return DeliveryRatio(days=days, declared_instants=len(instants), runs=len(inside))


def delay_hours(
    runs: Iterable[dt.datetime], crons: Sequence[tuple[int, int]], *, horizon: dt.timedelta = MATCH_HORIZON
) -> list[float]:
    """Lateness of each run against the nearest declared instant at or before it.

    A run is matched to the *closest preceding* instant within ``horizon``; runs
    with no such instant are dropped and reported by the caller via the length
    difference.  Matching forward-only matters: allowing a run to be assigned to
    a later instant is how a routine morning delivery gets recorded as a
    ten-hour delay.
    """
    if horizon <= dt.timedelta(0):
        raise ValueError("horizon must be positive")
    if not crons:
        raise ValueError("at least one declared cron instant is required")
    out: list[float] = []
    for run in sorted(_aware(run) for run in runs):
        best: float | None = None
        days = {run.date(), (run - dt.timedelta(days=1)).date()}
        for day in days:
            for hour, minute in crons:
                inst = dt.datetime(day.year, day.month, day.day, hour, minute, tzinfo=dt.UTC)
                delta = run - inst
                if dt.timedelta(0) <= delta <= horizon:
                    hours = delta.total_seconds() / 3600
                    if best is None or hours < best:
                        best = hours
        if best is not None:
            out.append(best)
    return out


def delay_summary(delays: Sequence[float]) -> dict[str, float | int]:
    """Quantiles plus the sample size; a mean alone once hid a fake drift."""
    if not delays:
        return {"count": 0}
    values = sorted(delays)
    return {
        "count": len(values),
        "min_hours": round(values[0], 2),
        "p10_hours": round(values[len(values) // 10], 2),
        "median_hours": round(statistics.median(values), 2),
        "p90_hours": round(values[9 * len(values) // 10], 2),
        "max_hours": round(values[-1], 2),
        "within_one_hour": sum(1 for v in values if v < 1),
    }


def declared_spacing_share(runs: Iterable[dt.datetime], crons: Sequence[tuple[int, int]]) -> float:
    """Share of observed run gaps that reproduce a declared interval.

    The falsification test for "the scheduler queued the events and dropped the
    overflow": a thinned queue keeps the intervals it was fed.  A low share
    means the runs do not come from the declared instants at all, so loss
    cannot be explained by queue depth.
    """
    ordered = sorted(_aware(run) for run in runs)
    if len(ordered) < 2:
        return 0.0
    declared = declared_intervals(crons)
    if not declared:
        return 0.0
    gaps = [(b - a).total_seconds() / 3600 for a, b in zip(ordered, ordered[1:], strict=False)]
    near = sum(1 for gap in gaps if any(abs(gap - d) <= SPACING_TOLERANCE * d for d in declared))
    return near / len(gaps)


def report(
    runs: Iterable[dt.datetime], crons: Sequence[tuple[int, int]], *, since: dt.date, until: dt.date
) -> Mapping[str, object]:
    """All three measurements for one workflow; the unit a caller prints."""
    materialised = sorted(_aware(run) for run in runs)
    ratio = delivery_ratio(materialised, crons, since=since, until=until)
    inside = [
        t
        for t in materialised
        if dt.datetime(since.year, since.month, since.day, tzinfo=dt.UTC)
        <= t
        < dt.datetime(until.year, until.month, until.day, tzinfo=dt.UTC) + dt.timedelta(days=1)
    ]
    delays = delay_hours(inside, crons)
    return {
        "days": ratio.days,
        "declared_per_day": round(ratio.declared_per_day, 2),
        "runs_per_day": round(ratio.runs_per_day, 2),
        "ratio": round(ratio.ratio, 3),
        "plan_note": ratio.plan_note(),
        "unmatched_runs": len(inside) - len(delays),
        "delay": delay_summary(delays),
        "declared_spacing_share": round(declared_spacing_share(inside, crons), 3),
    }
