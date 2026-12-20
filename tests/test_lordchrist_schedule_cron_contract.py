from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "lordchrist-telegram-poster.yml"
SCHEDULE = ROOT / "content" / "telegram" / "lordchrist" / "production-schedule.json"
MOSCOW = ZoneInfo("Europe/Moscow")
CRON_PATTERN = re.compile(r'- cron: "(?P<cron>[^"]+)"')


def _workflow() -> str:
    return WORKFLOW.read_text(encoding="utf-8")


def _schedule() -> dict[str, object]:
    return json.loads(SCHEDULE.read_text(encoding="utf-8"))


def _workflow_crons() -> list[str]:
    return [match.group("cron") for match in CRON_PATTERN.finditer(_workflow())]


def _utc_fire_time(cron: str, *, day: datetime) -> datetime:
    minute, hour = (int(part) for part in cron.split()[:2])
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0)


def _eligible_day(cron: str) -> datetime:
    """Return the first Monday-based week day matching the cron weekday field."""

    weekdays = cron.split()[4]
    allowed = {int(part) for part in weekdays.split(",")} if weekdays != "*" else set(range(7))
    day = datetime(2026, 10, 26, tzinfo=UTC)  # Monday, well past not_before
    while day.isoweekday() % 7 not in allowed:
        day += timedelta(days=1)
    return day


def test_expired_historical_cycle_is_manual_only_until_a_new_release() -> None:
    workflow = _workflow()
    release_path = (
        ROOT
        / "content"
        / "telegram"
        / "lordchrist"
        / "historical-editorial"
        / "v1"
        / "production-release-2026-09-cycle-02.json"
    )
    release = json.loads(release_path.read_text(encoding="utf-8"))

    assert _workflow_crons() == []
    assert "workflow_dispatch:" in workflow
    assert "- cron:" not in workflow
    assert release["backfill_policy"] == "none"
    assert max(release["scheduled_dates_moscow"]) == "2026-10-03"
    assert release["schedule"]["freshness_minutes"] == 120


def _job_condition(job: str) -> str:
    """Return the ``if:`` expression of one job, as written in the workflow."""

    jobs = _workflow().split("\njobs:", 1)[1]
    block = jobs.split(f"\n  {job}:", 1)[1]
    block = block.split("\n    runs-on:", 1)[0]
    return block


def test_historical_rich_job_is_manual_only_for_the_exact_canary() -> None:
    workflow = _workflow()
    historical = _job_condition("historical-rich")
    publish_next = _job_condition("publish-next")

    assert _workflow_crons() == []
    assert "github.event_name == 'workflow_dispatch'" in historical
    assert "github.event_name == 'schedule'" not in historical
    assert "inputs.action == 'publish'" in historical
    assert "inputs.publication_id == 'lordchrist-history-spurgeon-down-grade-1887-v3'" in historical
    assert "startsWith(" not in historical
    assert re.search(r"(?m)^\s+false &&\s*$", publish_next)
    assert "workflow_dispatch:" in workflow


def test_cron_fire_time_matches_the_declared_moscow_slot_time() -> None:
    """Each cron must fire exactly at the Moscow slot boundary it represents."""

    from video_channel_manager.telegram_schedule import load_production_schedule

    schedule = load_production_schedule(SCHEDULE)

    for name, slot in schedule.slots.items():
        fire = _utc_fire_time(slot.cron, day=_eligible_day(slot.cron))
        local = fire.astimezone(MOSCOW)

        assert local.strftime("%H:%M") == slot.time, (name, slot.cron, slot.time, local)
        # The cron weekday set must match the runtime ISO weekday guard.
        cron_weekdays = slot.cron.split()[4]
        if cron_weekdays != "*":
            assert local.isoweekday() in slot.iso_weekdays, (name, slot.cron)


def test_runtime_accepts_each_cron_at_its_exact_utc_fire_time() -> None:
    """The scheduled event must map to one active slot, without lateness hacks."""

    from video_channel_manager.telegram_schedule import (
        decide_scheduled_slot,
        load_production_schedule,
    )

    schedule = load_production_schedule(SCHEDULE)

    for name, slot in schedule.slots.items():
        fire = _utc_fire_time(slot.cron, day=_eligible_day(slot.cron))
        decision = decide_scheduled_slot(schedule, event_schedule=slot.cron, now=fire)

        assert decision.active is True, (name, decision.reason)
        assert decision.slot == name


def test_timezone_key_would_break_publication_at_the_shifted_fire_time() -> None:
    """Proves why the timezone key is forbidden instead of merely unused."""

    from video_channel_manager.telegram_schedule import (
        decide_scheduled_slot,
        load_production_schedule,
    )

    schedule = load_production_schedule(SCHEDULE)
    morning = schedule.slots["morning"]
    evening = schedule.slots["evening"]

    # A timezone key would fire the morning cron at 07:00 Moscow, i.e. three
    # hours earlier in UTC than the configured 10:00 boundary.
    shifted_morning = _utc_fire_time(morning.cron, day=_eligible_day(morning.cron)) - timedelta(hours=3)
    morning_decision = decide_scheduled_slot(schedule, event_schedule=morning.cron, now=shifted_morning)
    assert morning_decision.active is False
    assert "not due yet" in morning_decision.reason

    # The evening cron would move to 15:17 UTC, outside its bounded same-day
    # lease, so the run would be silently discarded as stale.
    shifted_evening = _utc_fire_time(evening.cron, day=_eligible_day(evening.cron)) - timedelta(hours=3)
    evening_decision = decide_scheduled_slot(schedule, event_schedule=evening.cron, now=shifted_evening)
    assert evening_decision.active is False
    assert evening_decision.reason


def test_manual_historical_canary_is_bound_to_its_expired_release() -> None:
    workflow = _workflow()
    match = re.search(r"(?m)^  HISTORICAL_RELEASE_PATH: (content/[^\s]+)$", workflow)
    assert match is not None
    release = json.loads((ROOT / match.group(1)).read_text(encoding="utf-8"))
    assert match.group(1).endswith("/production-release-spurgeon-v3-media-canary.json")
    assert release["canary_publication_id"] == "lordchrist-history-spurgeon-down-grade-1887-v3"
    assert release["publication_ids"] == [release["canary_publication_id"]]
    assert release["canary_not_after_moscow"] == "2026-09-13T23:59:59+03:00"
    assert release["recurring_publication_ids"] == []
    assert release["recurring_scheduled_dates_moscow"] == []
    assert release["backfill_policy"] == "none"
    assert release["max_provider_attempts_per_publication"] == 1
    assert release["blind_mutation_retries"] == 0
    historical = workflow.split("\n  historical-rich:", 1)[1]
    assert "SCHEDULE_EVENT" not in historical
