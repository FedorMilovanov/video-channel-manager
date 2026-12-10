"""Provider-inert measurement of scheduling and publication delivery latency.

Reads GitHub Actions run/job metadata through the authenticated `gh` CLI and the
repository's own workflow cron declarations. It makes no provider calls and
writes no state; the only output is a JSON report.

Why this exists: the repository has repeatedly had to argue about whether a
publication lane is blocked by the GitHub scheduler, by the shared writer lock,
or by an exact-current-main CI gate. Guessing produced backfill hacks. This
script answers those three questions from timestamps for any date window.

Four measured quantities, kept strictly apart:

* ``tick_association``  — which declared cron tick each run belongs to. A run is
  attributed **only** when its creation falls inside the association window of
  exactly one candidate tick. Everything else lands in ``ambiguous`` (two or
  more candidates) or ``unmatched`` (no candidate) and is counted, never guessed.
* ``tick_coverage``     — declared ticks / matched ticks / ticks with no run.
  All three use the same denominator, so they cannot contradict each other.
* ``scheduler_lag``     — run ``created_at`` minus its **attributed** tick. The
  delay happens before any runner exists, so a self-hosted runner cannot fix it.
* ``queue_wait``        — job ``started_at`` minus run ``created_at``. This is
  the part a repository-side change (concurrency, admission, gate placement) can
  affect. Reported separately from ``execution`` (``started_at`` -> ``completed_at``).

Attempt correctness
-------------------

GitHub reports ``run_attempt`` and a ``run_started_at`` that belongs to the
*latest* attempt, while jobs that were not re-run keep the timestamps and
conclusion of the first attempt. Mixing those produces impossible intervals
(negative queue waits, multi-hour "durations" that are really the gap between
attempts). The API exposes ``/runs/<id>/attempts/<n>/jobs`` but the set of
attempt numbers is not discoverable without already knowing ``run_attempt``, and
those jobs are equally contaminated. Therefore this harness does not try to
reconstruct attempt boundaries: it **detects** contamination
(``run_attempt > 1``) and excludes those runs from the aggregates by default,
reporting them in an explicit ``attempt_contaminated`` bucket with their own
counts. ``--include-contaminated`` is available for inspection and is labelled in
the report, never silent.

Gaps between runs are reported as ``gaps``: a matched tick whose predecessor tick
is ``>gap_hours`` earlier gets its lag attributed to the nearest tick **or** the
predecessor, and is flagged rather than silently assigned to one of them.
"""

from __future__ import annotations

import argparse
import glob
import json
import re
import subprocess
import sys
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median

CRON_RE = re.compile(r'-\s*cron:\s*"([^"]+)"')
NAME_RE = re.compile(r"^name:\s*(.+)$", re.MULTILINE)

# A run is attributed to a tick only within this window after it. Set from the
# observed scheduler behaviour: GitHub schedule delivery is routinely minutes to
# hours late, so a narrow window would classify almost everything as unmatched
# (which is honest) while a wide window would let two ticks compete.
DEFAULT_ASSOCIATION_MINUTES = 360
# A run that sits more than this after its tick, with no intervening tick, is
# reported as a gap: the scheduler may have fired a much older tick.
DEFAULT_GAP_HOURS = 12


RESET_RE = re.compile(r"rate limit exceeded.*?([0-9]{10})", re.IGNORECASE | re.DOTALL)


class AuditError(RuntimeError):
    """A measurement could not be taken. Raised instead of returning partial numbers."""


def _gh(path: str) -> dict:
    completed = subprocess.run(["gh", "api", "--paginate", path], check=False, capture_output=True, text=True)
    if completed.returncode != 0:
        # A crashed audit is fine; a half-measured one is not. Say what failed
        # and, for the rate limit, when it clears -- an audit window that
        # silently lost half its runs is worse than no report.
        detail = (completed.stderr or completed.stdout or "").strip().splitlines()
        message = detail[0] if detail else f"gh api exited {completed.returncode}"
        reset = RESET_RE.search(completed.stderr or completed.stdout or "")
        if reset:
            when = datetime.fromtimestamp(int(reset.group(1)), tz=UTC)
            message = f"{message} (core quota resets at {when.isoformat()})"
        raise AuditError(f"gh api {path}: {message}")
    out = completed.stdout
    # --paginate concatenates JSON objects; split them safely.
    decoder = json.JSONDecoder()
    payloads, index = [], 0
    while index < len(out):
        chunk, end = decoder.raw_decode(out, index)
        payloads.append(chunk)
        index = end
        while index < len(out) and out[index] in " \r\n\t":
            index += 1
    merged: dict = {}
    for payload in payloads:
        for key, value in payload.items():
            if isinstance(value, list):
                merged.setdefault(key, []).extend(value)
            else:
                merged[key] = value
    return merged


def workflow_crons(root: Path) -> dict[str, list[str]]:
    """Map workflow display name -> declared cron expressions (schedule only)."""
    mapping: dict[str, list[str]] = {}
    for path in sorted(glob.glob(str(root / ".github" / "workflows" / "*.yml"))):
        text = Path(path).read_text(encoding="utf-8")
        match = NAME_RE.search(text)
        crons = CRON_RE.findall(text)
        if match and crons:
            mapping[match.group(1).strip()] = crons
    return mapping


def _expand(field: str, low: int, high: int) -> list[int]:
    values: list[int] = []
    for part in field.split(","):
        if part == "*":
            values.extend(range(low, high + 1))
        elif "/" in part:
            base, step = part.split("/", 1)
            start = low if base == "*" else int(base)
            values.extend(range(start, high + 1, int(step)))
        elif "-" in part:
            start, end = part.split("-", 1)
            values.extend(range(int(start), int(end) + 1))
        else:
            values.append(int(part))
    return sorted(set(values))


def cron_ticks(cron: str, start: datetime, end: datetime) -> list[datetime]:
    """All UTC fire times of a five-field cron inside [start, end].

    Supports the subset the repository actually uses: ``*``, lists, steps and
    ranges in the minute/hour fields, ``*`` day-of-month/month, and
    ``*``/``N``/lists in day-of-week. Anything richer is rejected loudly rather
    than silently mis-measured.
    """
    minute, hour, dom, month, dow = cron.split()
    if dom != "*" or month != "*":
        raise ValueError(f"unsupported cron day/month fields: {cron}")
    minutes = _expand(minute, 0, 59)
    hours = _expand(hour, 0, 23)
    weekdays = None if dow == "*" else {value % 7 for value in _expand(dow, 0, 7)}
    ticks: list[datetime] = []
    day = start.replace(hour=0, minute=0, second=0, microsecond=0)
    while day <= end:
        if weekdays is None or (day.isoweekday() % 7) in weekdays:
            for hour in hours:
                for minute in minutes:
                    tick = day.replace(hour=hour, minute=minute)
                    if start <= tick <= end:
                        ticks.append(tick)
        day += timedelta(days=1)
    return ticks


def attribute_ticks(
    ticks: list[datetime],
    created: list[datetime],
    *,
    association_minutes: int = DEFAULT_ASSOCIATION_MINUTES,
    gap_hours: int = DEFAULT_GAP_HOURS,
) -> dict[str, object]:
    """Attribute each run creation to a declared tick, twice and explicitly.

    Two assignments are computed because they answer different questions and
    only one of them is ever tight:

    ``strict``
        A run inside the association window of exactly one tick. ``lag_minutes``
        is then a tight measurement. Runs inside two or more windows are
        ``ambiguous``; runs inside none are ``unmatched``. Nothing is snapped to
        the nearest tick -- doing that is what under-reported lag by 1.6x.

    ``interval``
        A run inside ``[tick, next_tick)``. This is always unique, so it always
        yields a number, but on a dense lane (several ticks a day) the true tick
        may be an earlier one, so ``lag_minutes`` is an **upper bound**, not a
        measurement. It exists so a dense lane can still be reported *with a
        caveat* instead of being silently dropped or silently trusted.

    ``assignment_quality`` says which reading a workflow allows: ``tight`` when
    every run was matched strictly, ``upper_bound_only`` when ticks are too dense
    for tick identity to be recoverable, ``mixed`` otherwise.
    """
    window = timedelta(minutes=association_minutes)
    ordered = sorted(ticks)

    strict: list[dict[str, object]] = []
    ambiguous: list[datetime] = []
    unmatched: list[datetime] = []
    strict_ticks: set[datetime] = set()
    interval: list[dict[str, object]] = []
    interval_ticks: set[datetime] = set()

    for stamp in sorted(created):
        candidates = [tick for tick in ordered if tick <= stamp <= tick + window]
        if len(candidates) > 1:
            ambiguous.append(stamp)
        elif not candidates:
            unmatched.append(stamp)
        else:
            tick = candidates[0]
            strict_ticks.add(tick)
            record: dict[str, object] = {
                "created_at": stamp.isoformat(),
                "tick": tick.isoformat(),
                "lag_minutes": round((stamp - tick).total_seconds() / 60, 1),
            }
            earlier = [candidate for candidate in ordered if candidate < tick]
            if earlier:
                predecessor = earlier[-1]
                predecessor_lag = (stamp - predecessor).total_seconds() / 60
                if predecessor_lag > gap_hours * 60:
                    record["gap_flagged"] = True
                    record["predecessor_tick"] = predecessor.isoformat()
                    record["predecessor_lag_minutes"] = round(predecessor_lag, 1)
            strict.append(record)

        enclosing = [tick for tick in ordered if tick <= stamp]
        if enclosing:
            tick = enclosing[-1]
            interval_ticks.add(tick)
            interval.append(
                {
                    "created_at": stamp.isoformat(),
                    "tick": tick.isoformat(),
                    "lag_minutes": round((stamp - tick).total_seconds() / 60, 1),
                }
            )

    if strict and not ambiguous and not unmatched:
        quality = "tight"
    elif strict:
        quality = "mixed"
    else:
        quality = "upper_bound_only"

    return {
        "strict": strict,
        "ambiguous_created_at": [stamp.isoformat() for stamp in ambiguous],
        "unmatched_created_at": [stamp.isoformat() for stamp in unmatched],
        "strict_ticks": sorted(tick.isoformat() for tick in strict_ticks),
        "interval": interval,
        "interval_ticks": sorted(tick.isoformat() for tick in interval_ticks),
        "assignment_quality": quality,
    }


def _stats(values: list[float]) -> dict[str, float | int | None]:
    if not values:
        return {"n": 0, "min": None, "median": None, "p90": None, "max": None}
    ordered = sorted(values)
    return {
        "n": len(ordered),
        "min": round(ordered[0], 1),
        "median": round(median(ordered), 1),
        "p90": round(ordered[min(len(ordered) - 1, int(len(ordered) * 0.9))], 1),
        "max": round(ordered[-1], 1),
    }


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def measure(
    root: Path,
    repo: str,
    since: datetime,
    until: datetime,
    *,
    association_minutes: int = DEFAULT_ASSOCIATION_MINUTES,
    gap_hours: int = DEFAULT_GAP_HOURS,
    include_contaminated: bool = False,
) -> dict:
    crons = workflow_crons(root)
    runs = _gh(f"repos/{repo}/actions/runs?per_page=100&created={since:%Y-%m-%dT%H:%M:%SZ}..{until:%Y-%m-%dT%H:%M:%SZ}")
    scheduled = [r for r in runs.get("workflow_runs", []) if r.get("event") == "schedule"]

    by_name: dict[str, list[dict]] = defaultdict(list)
    for run in scheduled:
        by_name[run["name"]].append(run)

    per_workflow: dict[str, dict] = {}
    for name, declarations in sorted(crons.items()):
        observed = by_name.get(name, [])
        declared_ticks: list[datetime] = []
        for cron in declarations:
            declared_ticks.extend(cron_ticks(cron, since, until))
        declared_ticks.sort()

        clean = [run for run in observed if run.get("run_attempt", 1) == 1]
        contaminated = [run for run in observed if run.get("run_attempt", 1) > 1]
        attributed_pool = observed if include_contaminated else clean

        created_stamps = [stamp for stamp in (_dt(run.get("created_at")) for run in attributed_pool) if stamp]
        association = attribute_ticks(
            declared_ticks,
            created_stamps,
            association_minutes=association_minutes,
            gap_hours=gap_hours,
        )
        strict = association["strict"]
        interval = association["interval"]
        assert isinstance(strict, list) and isinstance(interval, list)
        strict_lags = [float(record["lag_minutes"]) for record in strict]
        interval_lags = [float(record["lag_minutes"]) for record in interval]

        queue_waits: list[float] = []
        executions: list[float] = []
        negative_waits = 0
        for run in attributed_pool:
            jobs = _gh(f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100").get("jobs", [])
            created = _dt(run.get("created_at"))
            if created is None:
                continue
            for job in jobs:
                started = _dt(job.get("started_at"))
                completed = _dt(job.get("completed_at"))
                if started is None:
                    continue
                wait = (started - created).total_seconds() / 60
                if wait < 0:
                    # Impossible by definition: an attempt artefact, not a product bug.
                    negative_waits += 1
                    continue
                queue_waits.append(wait)
                if completed is not None and completed >= started:
                    executions.append((completed - started).total_seconds() / 60)

        strict_ticks = len(association["strict_ticks"])
        interval_ticks = len(association["interval_ticks"])
        per_workflow[name] = {
            "declared_crons": declarations,
            "declared_ticks": len(declared_ticks),
            "runs_created": len(observed),
            "runs_attempt_contaminated": len(contaminated),
            "attributed_runs": len(attributed_pool),
            "assignment_quality": association["assignment_quality"],
            "tick_coverage": {
                # Every field below is a tick count over the SAME denominator
                # (declared_ticks). Run counts are reported separately below and
                # are never divided by the tick denominator.
                "declared_ticks": len(declared_ticks),
                "ticks_answered_interval": interval_ticks,
                "ticks_answered_strict": strict_ticks,
                "ticks_without_run_interval": len(declared_ticks) - interval_ticks,
                "coverage_ratio_interval": (round(interval_ticks / len(declared_ticks), 3) if declared_ticks else None),
                "coverage_ratio_strict": (round(strict_ticks / len(declared_ticks), 3) if declared_ticks else None),
            },
            "tick_association": {
                "runs_matched_strict": len(strict),
                "runs_ambiguous": len(association["ambiguous_created_at"]),
                "runs_unmatched": len(association["unmatched_created_at"]),
                "runs_total": len(attributed_pool),
                "ambiguous_created_at": association["ambiguous_created_at"],
                "unmatched_created_at": association["unmatched_created_at"],
            },
            "scheduler_lag_minutes_strict": _stats(strict_lags),
            "scheduler_lag_minutes_interval_upper_bound": _stats(interval_lags),
            "gap_flagged_runs": [record for record in strict if record.get("gap_flagged")],
            "queue_wait_minutes": _stats(queue_waits),
            "execution_minutes": _stats(executions),
            "negative_queue_waits_excluded": negative_waits,
        }

    # No cross-workflow median-of-medians: it weights a 7-cron lane the same as a
    # 1-cron lane. Per-workflow stats are the only honest aggregate here.

    return {
        "schema": "video-channel-manager.publication-delivery-latency-report",
        "schema_version": 2,
        "repository": repo,
        "window_utc": {"since": since.isoformat(), "until": until.isoformat()},
        "parameters": {
            "association_minutes": association_minutes,
            "gap_hours": gap_hours,
            "include_contaminated": include_contaminated,
        },
        "workflows": per_workflow,
        "summary": {
            "scheduled_runs_observed": len(scheduled),
            "runs_attempt_contaminated": sum(entry["runs_attempt_contaminated"] for entry in per_workflow.values()),
            "workflows_with_schedule": len(per_workflow),
            "ticks_answered_interval": sum(
                entry["tick_coverage"]["ticks_answered_interval"] for entry in per_workflow.values()
            ),
            "declared_ticks": sum(entry["declared_ticks"] for entry in per_workflow.values()),
        },
        "reading_guide": {
            "tick_coverage": (
                "ticks_answered_* / declared_ticks, one denominator for all coverage fields. Run counts live in "
                "tick_association and are never divided by the tick denominator"
            ),
            "scheduler_lag_minutes_strict": (
                "created_at - tick, only where exactly one tick could own the run; a tight measurement"
            ),
            "scheduler_lag_minutes_interval_upper_bound": (
                "created_at - enclosing tick; always defined, but an UPPER BOUND on a dense lane and not a measurement"
            ),
            "assignment_quality": (
                "tight = every run matched strictly; upper_bound_only = ticks too dense, read the interval numbers "
                "as bounds only; mixed = some runs are bounds"
            ),
            "queue_wait_minutes": "job started_at - run created_at; the only part a repository change can reduce",
            "execution_minutes": "job started_at -> completed_at; must stay far below queue_wait_minutes",
            "runs_attempt_contaminated": (
                "run_attempt > 1; excluded from aggregates by default because GitHub mixes latest-attempt "
                "run_started_at with first-attempt job timestamps"
            ),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", default="FedorMilovanov/video-channel-manager")
    parser.add_argument("--since", required=True, help="inclusive UTC date, YYYY-MM-DD")
    parser.add_argument("--until", required=True, help="inclusive UTC date, YYYY-MM-DD")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, help="optional file path; stdout otherwise")
    parser.add_argument(
        "--association-minutes",
        type=int,
        default=DEFAULT_ASSOCIATION_MINUTES,
        help="how long after a tick a run may be attributed to it",
    )
    parser.add_argument(
        "--gap-hours",
        type=int,
        default=DEFAULT_GAP_HOURS,
        help="flag a matched run whose predecessor tick is older than this",
    )
    parser.add_argument(
        "--include-contaminated",
        action="store_true",
        help="include run_attempt > 1 runs in aggregates (labelled, never default)",
    )
    args = parser.parse_args(argv)

    since = datetime.fromisoformat(args.since).replace(tzinfo=UTC)
    until = datetime.fromisoformat(args.until).replace(tzinfo=UTC) + timedelta(hours=23, minutes=59)
    if until <= since:
        parser.error("--until must not precede --since")
    if (until - since) > timedelta(days=14):
        parser.error("keep the measurement window at 14 days or less; the runs API pages per 100")
    if not 1 <= args.association_minutes <= 1440:
        parser.error("--association-minutes must be between 1 and 1440")
    if not 1 <= args.gap_hours <= 72:
        parser.error("--gap-hours must be between 1 and 72")

    try:
        report = measure(
            args.root,
            args.repo,
            since,
            until,
            association_minutes=args.association_minutes,
            gap_hours=args.gap_hours,
            include_contaminated=args.include_contaminated,
        )
    except AuditError as error:
        sys.stderr.write(f"audit aborted, no report written: {error}\n")
        return 2
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    else:
        sys.stdout.write(text + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
