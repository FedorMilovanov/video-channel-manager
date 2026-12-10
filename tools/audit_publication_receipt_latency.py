"""Read-only publication-latency and receipt-integrity measurement.

Audit tooling only. It reads a git ref of the protected state branches and the
main-branch release/config files; it performs no provider call, no write and no
workflow dispatch.

Usage (from a repository clone):

    git fetch origin '+refs/heads/state/*:refs/remotes/origin/state/*'
    python tools/audit_publication_receipt_latency.py --json

Design notes, because the numbers are easy to mis-state:

* The denominator is *receipts with a timestamp*, not queue length. They differ.
* Lateness is measured against the lane's own nominal slot, converted to Moscow
  time, because the editorial slots are Moscow-local and the crons are UTC.
* Telegram's public widget renders times in the *viewer's* local time. Never
  compare a widget timestamp to a UTC ledger value; the offset cancels only if
  both sides are converted explicitly. This tool only uses ledger timestamps.
* A receipt existing is not evidence it was on time, and a workflow succeeding
  is not evidence anything was published. Both are reported separately.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

MOSCOW = dt.timezone(dt.timedelta(hours=3))
STATE_REFS = {
    "lordchrist": "origin/state/lordchrist-telegram",
    "milovi": "origin/state/milovi-cake-telegram",
    "svodka": "origin/state/svodka-telegram",
}


def _git_show(ref: str, path: str) -> bytes | None:
    proc = subprocess.run(
        ["git", "show", f"{ref}:{path}"],
        capture_output=True,
        check=False,
    )
    return proc.stdout if proc.returncode == 0 else None


def _load(ref: str, path: str) -> Any | None:
    raw = _git_show(ref, path)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _entries(document: Any) -> list[dict[str, Any]]:
    """Return ledger entries from either list or mapping shaped documents."""
    if not isinstance(document, dict):
        return []
    container = document.get("entries")
    if isinstance(container, dict):
        return [value for value in container.values() if isinstance(value, dict)]
    if isinstance(container, list):
        return [value for value in container if isinstance(value, dict)]
    return []


def _parse(value: Any) -> dt.datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


PUBLISHED_STATES = frozenset({"published", "verified", "verified_by_api", "terminal_success", "sent"})


@dataclass
class LaneReceipt:
    publication_id: str
    message_id: int | None
    published_at: dt.datetime | None
    scheduled_slot: str | None
    dispatch_mode: str | None
    ledger_path: str


@dataclass
class LaneReport:
    lane: str
    ledger_path: str
    counts: Counter[str] = field(default_factory=Counter)
    receipts: list[LaneReceipt] = field(default_factory=list)
    missing_timestamp: list[str] = field(default_factory=list)


def collect_lane(lane: str, ref: str, ledger_path: str) -> LaneReport:
    report = LaneReport(lane=lane, ledger_path=ledger_path)
    document = _load(ref, ledger_path)
    if document is None:
        report.counts["ledger_absent"] = 1
        return report
    for entry in _entries(document):
        state = str(entry.get("state") or entry.get("status") or "none").lower()
        report.counts[state] += 1
        if state not in PUBLISHED_STATES:
            continue
        publication_id = str(entry.get("publication_id") or "")
        message_id = entry.get("message_id") or entry.get("telegram_message_id")
        published_at = _parse(entry.get("published_at_utc"))
        if published_at is None:
            # A published receipt with no timestamp cannot be judged on time.
            report.missing_timestamp.append(publication_id)
        report.receipts.append(
            LaneReceipt(
                publication_id=publication_id,
                message_id=int(message_id) if isinstance(message_id, int) else None,
                published_at=published_at,
                scheduled_slot=entry.get("scheduled_slot"),
                dispatch_mode=entry.get("dispatch_mode"),
                ledger_path=ledger_path,
            )
        )
    return report


def lateness_hours(receipt: LaneReceipt, *, slot_hour: int) -> float | None:
    if receipt.published_at is None:
        return None
    local = receipt.published_at.astimezone(MOSCOW)
    nominal = local.replace(hour=slot_hour, minute=0, second=0, microsecond=0)
    return (local - nominal).total_seconds() / 3600


def load_slot_ceiling() -> dict[str, int]:
    """Read the editorial lateness ceiling per named slot, if the file exists."""
    try:
        with open("content/telegram/lordchrist/production-schedule.json", encoding="utf-8") as handle:
            document = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {}
    slots = document.get("slots") if isinstance(document, dict) else None
    if not isinstance(slots, dict):
        return {}
    result: dict[str, int] = {}
    for name, config in slots.items():
        if isinstance(config, dict) and isinstance(config.get("max_lateness_minutes"), int):
            result[name] = config["max_lateness_minutes"]
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    parser.add_argument("--slot-hour", type=int, default=10, help="nominal Moscow slot hour")
    args = parser.parse_args(argv)

    lanes = [
        (
            "lordchrist/quote-v6",
            STATE_REFS["lordchrist"],
            "content/telegram/lordchrist/quote-v6-publication-ledger.json",
        ),
        ("milovi/feed", STATE_REFS["milovi"], "content/telegram/milovi-cake/feed/index.json"),
    ]

    reports = [collect_lane(lane, ref, path) for lane, ref, path in lanes]
    ceiling = load_slot_ceiling()

    output: dict[str, Any] = {
        "slot_hour_moscow": args.slot_hour,
        "slot_lateness_ceiling_minutes": ceiling,
        "lanes": [],
    }

    for report in reports:
        slips = [
            value for item in report.receipts if (value := lateness_hours(item, slot_hour=args.slot_hour)) is not None
        ]
        off_hours = 0
        for item in report.receipts:
            if item.published_at is not None and item.published_at.astimezone(MOSCOW).hour >= 18:
                off_hours += 1
        lane_output = {
            "lane": report.lane,
            "ledger": report.ledger_path,
            "state_counts": dict(report.counts),
            "receipts": len(report.receipts),
            "receipts_without_timestamp": report.missing_timestamp,
            "lateness_hours": {
                "n": len(slips),
                "median": round(sorted(slips)[len(slips) // 2], 2) if slips else None,
                "min": round(min(slips), 2) if slips else None,
                "max": round(max(slips), 2) if slips else None,
                "within_1h": sum(1 for value in slips if abs(value) <= 1),
                "after_18_moscow": off_hours,
            },
            "scheduled_slot_labels": dict(
                Counter(str(item.scheduled_slot) for item in report.receipts if item.dispatch_mode == "scheduled")
            ),
        }
        output["lanes"].append(lane_output)

    if args.json:
        json.dump(output, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
        return 0

    for lane_output in output["lanes"]:
        print(f"== {lane_output['lane']}  ({lane_output['ledger']})")
        print(f"   states: {lane_output['state_counts']}")
        print(
            f"   receipts: {lane_output['receipts']}  without timestamp: {len(lane_output['receipts_without_timestamp'])}"
        )
        lateness = lane_output["lateness_hours"]
        if lateness["n"]:
            print(
                f"   lateness vs {args.slot_hour:02d}:00 MSK: median {lateness['median']:+.1f}h "
                f"[{lateness['min']:+.1f}h..{lateness['max']:+.1f}h]  within 1h: {lateness['within_1h']}/{lateness['n']}"
                f"  at/after 18:00 MSK: {lateness['after_18_moscow']}"
            )
        print(f"   scheduled_slot labels: {lane_output['scheduled_slot_labels']}")
        print()
    if ceiling:
        print(f"configured lateness ceiling per slot (minutes): {ceiling}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
