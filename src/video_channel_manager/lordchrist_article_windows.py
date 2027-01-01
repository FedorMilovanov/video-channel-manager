"""Calendar filters for shared Telegram jobs. No ledger, network or dispatch authority."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

MOSCOW = ZoneInfo("Europe/Moscow")
CHARNOCK = Path("content/telegram/lordchrist/telegraph-v1/charnock/charnock-recovery-calendar-v4-20261219.json")


def historical_window(day: str) -> tuple[datetime, datetime]:
    start = datetime.fromisoformat(day + "T19:17:00").replace(tzinfo=MOSCOW)
    return start, start + timedelta(minutes=120)


def _recurring(release: dict[str, Any]) -> dict[str, str]:
    # The Christmas canary has a separate date. Never zip the full list of
    # identities with the recurring calendar or shift the remainder by one.
    prefix = "recurring_" if release.get("canary_out_of_band") else ""
    ids = release[prefix + "publication_ids"]
    dates = release[prefix + "scheduled_dates_moscow"]
    return dict(zip(ids, dates, strict=True))


def historical_intent_window(release: dict[str, Any], intent: dict[str, Any]) -> tuple[datetime, datetime]:
    pid = intent["publication_id"]
    mode = intent["dispatch_mode"]
    if mode == "manual_canary" and pid == release["canary_publication_id"]:
        return datetime.fromisoformat(release["canary_not_before_moscow"]), datetime.fromisoformat(
            release["canary_not_after_moscow"]
        )
    day = _recurring(release).get(pid)
    if mode != "scheduled" or day is None or day != intent["scheduled_date_moscow"]:
        raise ValueError("historical intent is not bound to its exact scheduled date")
    return historical_window(day)


def needs_checks(now: datetime) -> bool:
    """Skip expensive work on irrelevant ticks. Existing writer rechecks every gate."""
    if os.environ["GITHUB_EVENT_NAME"] == "workflow_dispatch":
        return True
    if os.environ["GITHUB_EVENT_NAME"] != "schedule" or now.tzinfo is None:
        raise ValueError("expected a scheduled job and an aware clock")
    local = now.astimezone(MOSCOW)
    day = local.date().isoformat()
    path = os.environ.get("HISTORICAL_RELEASE_PATH")
    if path:
        calendar = _recurring(json.loads(Path(path).read_bytes()))
        start, end = historical_window(day)
        return day in calendar.values() and start <= local <= end
    if os.environ["RECOVERY_READBACK_ONLY"] == "true":
        return True
    entries = json.loads(CHARNOCK.read_bytes())["slots"]
    return local.hour in (12, 13) and any(row["scheduled_on_moscow"] == day for row in entries)


def main() -> None:
    needed = needs_checks(datetime.now(MOSCOW))
    if not needed:
        print("No matching article window. Skipping CI wait, state and provider work.")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        print(f"check={str(needed).lower()}", file=output)


if __name__ == "__main__":
    main()
