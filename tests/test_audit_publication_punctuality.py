"""Tests for the read-only punctuality measurement tool.

These pin the arithmetic that the audit's punctuality claims rest on, so the
numbers cannot silently drift if the tool is edited later.
"""

from __future__ import annotations

from datetime import UTC, datetime

from tools.audit_publication_punctuality import (
    CONFIGURED_CRONS_UTC,
    attribute_cron,
    crons_on_top_of_hour,
    daily_punctuality,
    on_time_ratio,
    publication_lateness,
    schedule_runs,
)


def _run(created_at: str, event: str = "schedule") -> dict[str, object]:
    return {"created_at": created_at, "event": event}


def test_schedule_runs_filters_and_rejects_malformed_payload() -> None:
    payload = {"workflow_runs": [_run("2026-12-12T07:05:00Z"), _run("2026-12-12T09:00:00Z", "push")]}
    assert len(schedule_runs(payload)) == 1
    try:
        schedule_runs({"workflow_runs": "nope"})
    except ValueError:
        return
    raise AssertionError("malformed payload must raise")


def test_attribute_cron_picks_nearest_preceding_trigger() -> None:
    # 15:32Z on 12 Dec: the nearest preceding cron is 12:00Z, 212 minutes earlier.
    hit = attribute_cron(datetime(2026, 12, 12, 15, 32, tzinfo=UTC))
    assert hit is not None
    assert hit.cron == (12, 0)
    assert round(hit.delay_minutes) == 212


def test_attribute_cron_on_the_trigger_itself_is_zero() -> None:
    hit = attribute_cron(datetime(2026, 12, 12, 7, 0, tzinfo=UTC))
    assert hit is not None
    assert hit.cron == (7, 0)
    assert hit.delay_minutes == 0.0


def test_attribute_cron_before_first_trigger_of_day_returns_none() -> None:
    assert attribute_cron(datetime(2026, 12, 12, 0, 30, tzinfo=UTC)) is None


def test_top_of_hour_crons_are_exactly_the_documented_risk() -> None:
    # GitHub documents delays clustering "at the start of every hour".
    assert crons_on_top_of_hour() == [(7, 0), (10, 0), (12, 0)]
    assert len(CONFIGURED_CRONS_UTC) == 7


def test_daily_punctuality_measures_delay_from_the_moscow_target() -> None:
    # 15:32Z == 18:32 Moscow, so 512 minutes after the 10:00 Moscow target.
    days = daily_punctuality([_run("2026-12-12T15:32:00Z"), _run("2026-12-12T18:50:00Z")])
    assert len(days) == 1
    day = days[0]
    assert day.day == "2026-12-12"
    assert day.runs == 2
    assert day.delay_minutes is not None
    assert round(day.delay_minutes) == 512
    assert day.on_time is False


def test_daily_punctuality_flags_an_on_time_day() -> None:
    # 07:04Z == 10:04 Moscow -> 4 minutes late, on time.
    days = daily_punctuality([_run("2026-12-04T07:04:00Z")])
    assert days[0].delay_minutes is not None
    assert round(days[0].delay_minutes) == 4
    assert days[0].on_time is True


def test_daily_punctuality_marks_a_day_with_no_in_window_arrival() -> None:
    # 00:30Z == 03:30 Moscow: before the target, so the day has no arrival in window.
    days = daily_punctuality([_run("2026-12-02T00:30:00Z")])
    assert days[0].first_in_window_moscow is None
    assert days[0].delay_minutes is None


def test_on_time_ratio_ignores_days_without_arrival() -> None:
    days = daily_punctuality(
        [
            _run("2026-12-04T07:04:00Z"),  # on time
            _run("2026-12-05T18:32:00Z"),  # late
            _run("2026-12-06T00:30:00Z"),  # no arrival in window
        ]
    )
    within, observed = on_time_ratio(days)
    assert (within, observed) == (1, 2)


def test_publication_lateness_uses_previous_slot_before_target() -> None:
    entries = [
        {"message_id": 1640, "published_at_utc": "2026-12-04T07:05:35+00:00"},
        {"message_id": 1604, "published_at_utc": "2026-11-06T03:50:44+00:00"},
        {"message_id": None, "published_at_utc": "2026-12-04T07:05:35+00:00"},
        {"message_id": 99},  # no timestamp -> skipped
    ]
    rows = publication_lateness(entries)
    assert [m for m, _, _ in rows] == [1604, 1640]
    # 1640 landed 5 minutes after its own slot; 1604 was before the target, so it
    # is measured against the previous day's 10:00 slot.
    by_id = {m: delay for m, _, delay in rows}
    assert round(by_id[1640]) == 6  # 07:05:35Z = 10:05:35 MSK
    assert by_id[1604] > 0
