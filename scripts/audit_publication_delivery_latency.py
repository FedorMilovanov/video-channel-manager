"""Provider-inert measurement of scheduling and publication delivery latency.

Reads GitHub Actions run/job/step metadata through the authenticated `gh` CLI and
the repository's own workflow cron declarations. It makes no provider calls and
writes no state; the only output is a JSON report on stdout.

Why this exists: the repository has repeatedly had to argue about whether a
publication lane is blocked by the GitHub scheduler, by the shared writer lock,
or by an exact-current-main CI gate. Guessing produced backfill hacks. This
script answers those three questions from timestamps for any date window.

Three measured quantities, kept strictly apart:

* ``delivery_ratio``      — runs created / cron ticks declared. This is the
  platform silently dropping ticks, not a workflow defect.
* ``scheduler_lag``       — run ``created_at`` minus the cron tick it belongs to.
  The delay happens before any runner exists, so a self-hosted runner cannot fix it.
* ``queue_and_lock_wait`` — job ``started_at`` minus run ``created_at``. This is
  the part a repository-side change (concurrency, admission, gate placement) can fix.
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


def _gh(path: str) -> dict:
    out = subprocess.run(["gh", "api", "--paginate", path], check=True, capture_output=True, text=True).stdout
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


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def measure(root: Path, repo: str, since: datetime, until: datetime) -> dict:
    crons = workflow_crons(root)
    runs = _gh(f"repos/{repo}/actions/runs?per_page=100&created={since:%Y-%m-%dT%H:%M:%SZ}..{until:%Y-%m-%dT%H:%M:%SZ}")
    scheduled = [r for r in runs.get("workflow_runs", []) if r.get("event") == "schedule"]

    per_workflow: dict[str, dict] = {}
    by_name: dict[str, list[dict]] = defaultdict(list)
    for run in scheduled:
        by_name[run["name"]].append(run)

    for name, declarations in sorted(crons.items()):
        observed = by_name.get(name, [])
        declared_ticks = []
        for cron in declarations:
            declared_ticks.extend(cron_ticks(cron, since, until))
        declared_ticks.sort()
        lags, waits = [], []
        matched = set()
        for run in observed:
            created = _dt(run["created_at"])
            assert created is not None
            prior = [t for t in declared_ticks if t <= created]
            if prior:
                matched.add(prior[-1])
                lags.append((created - prior[-1]).total_seconds() / 60)
            jobs = _gh(f"repos/{repo}/actions/runs/{run['id']}/jobs").get("jobs", [])
            for job in jobs:
                started = _dt(job.get("started_at"))
                if started:
                    waits.append((started - created).total_seconds() / 60)
        entry = {
            "declared_crons": declarations,
            "declared_ticks": len(declared_ticks),
            "runs_created": len(observed),
            "delivery_ratio": round(len(observed) / len(declared_ticks), 3) if declared_ticks else None,
            "ticks_without_run": len(declared_ticks) - len(matched),
            "scheduler_lag_minutes": {
                "n": len(lags),
                "min": round(min(lags), 1) if lags else None,
                "median": round(median(lags), 1) if lags else None,
                "p90": round(sorted(lags)[int(len(lags) * 0.9)], 1) if lags else None,
                "max": round(max(lags), 1) if lags else None,
            },
            "queue_and_lock_wait_minutes": {
                "n": len(waits),
                "median": round(median(waits), 1) if waits else None,
                "max": round(max(waits), 1) if waits else None,
            },
        }
        per_workflow[name] = entry

    all_lags = [v for e in per_workflow.values() for v in [e["scheduler_lag_minutes"]["median"]] if v is not None]
    return {
        "schema": "video-channel-manager.publication-delivery-latency-report",
        "schema_version": 1,
        "repository": repo,
        "window_utc": {"since": since.isoformat(), "until": until.isoformat()},
        "workflows": per_workflow,
        "summary": {
            "scheduled_runs_observed": len(scheduled),
            "workflows_with_schedule": len(per_workflow),
            "median_of_median_scheduler_lag_minutes": round(median(all_lags), 1) if all_lags else None,
        },
        "reading_guide": {
            "delivery_ratio": "runs created per declared cron tick; a low value is the platform dropping ticks, not a workflow bug",
            "scheduler_lag_minutes": "created_at - cron tick; happens before a runner exists, so a self-hosted runner cannot reduce it",
            "queue_and_lock_wait_minutes": "job started_at - run created_at; the only part a repository change can reduce",
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", default="FedorMilovanov/video-channel-manager")
    parser.add_argument("--since", required=True, help="inclusive UTC date, YYYY-MM-DD")
    parser.add_argument("--until", required=True, help="inclusive UTC date, YYYY-MM-DD")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, help="optional file path; stdout otherwise")
    args = parser.parse_args(argv)

    since = datetime.fromisoformat(args.since).replace(tzinfo=UTC)
    until = datetime.fromisoformat(args.until).replace(tzinfo=UTC) + timedelta(hours=23, minutes=59)
    if until <= since:
        parser.error("--until must not precede --since")
    if (until - since) > timedelta(days=14):
        parser.error("keep the measurement window at 14 days or less; the runs API pages per 100")

    report = measure(args.root, args.repo, since, until)
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    else:
        sys.stdout.write(text + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
