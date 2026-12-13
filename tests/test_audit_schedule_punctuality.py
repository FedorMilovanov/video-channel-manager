"""Tests for the schedule-stage measurement; no network, no repository state."""

from __future__ import annotations

import datetime as dt

import pytest

from tools.audit_schedule_punctuality import (
    MOSCOW,
    PublicationLateness,
    RunRecord,
    lateness_summary,
    lateness_windows,
    publication_lateness,
    runs_before_slot_opens,
    runs_past_tolerance,
    scheduled_runs,
    unmatched_triggers,
    zero_lag_runs,
)

CRONS = [(1, 7), (3, 37), (5, 13), (7, 0), (7, 23), (10, 0), (12, 0)]


def run(at: str, *, event: str = "schedule", conclusion: str = "success", run_id: int = 1) -> RunRecord:
    return RunRecord(
        run_id=run_id,
        event=event,
        conclusion=conclusion,
        created_at=dt.datetime.fromisoformat(at.replace("Z", "+00:00")),
    )


def test_only_schedule_runs_count_and_they_are_ordered():
    runs = [
        run("2026-12-13T12:00:00Z", event="push", run_id=1),
        run("2026-12-13T07:00:00Z", event="workflow_dispatch", run_id=2),
        run("2026-12-13T06:00:00Z", run_id=3),
        run("2026-12-13T05:00:00Z", run_id=4),
    ]
    got = scheduled_runs(runs)
    assert [r.run_id for r in got] == [4, 3]


def test_early_runs_are_excluded_from_availability_not_treated_as_success():
    """A run at 06:34 MSK is green and structurally unable to publish."""
    runs = [run("2026-12-13T03:34:10Z"), run("2026-12-13T07:05:00Z")]
    early = runs_before_slot_opens(runs)
    assert [r.moscow.strftime("%H:%M") for r in early] == ["06:34"]
    # 10:05 MSK is not early
    assert len(early) == 1


def test_run_past_the_660_minute_tolerance_is_separated():
    in_window = run("2026-12-13T10:40:00Z")  # 13:40 MSK
    too_late = run("2026-12-14T07:10:00Z", run_id=2)  # 10:10 MSK next day, fine
    assert runs_past_tolerance([in_window, too_late]) == []
    refused = run("2026-12-13T14:55:00Z", run_id=3)  # 17:55 MSK >= 21:00? no: 7h55
    assert runs_past_tolerance([refused]) == []
    beyond = run("2026-12-13T18:05:00Z", run_id=4)  # 21:05 MSK >= 10:00+660m
    assert runs_past_tolerance([beyond]) == [beyond]


def test_zero_lag_detects_the_observed_reality_of_no_boundary_hits():
    delayed = run("2026-12-13T03:34:10Z")
    assert zero_lag_runs([delayed], CRONS) == []
    exact = run("2026-12-13T07:00:30Z", run_id=2)
    assert zero_lag_runs([exact], CRONS) == [exact]


def test_unmatched_triggers_small_window_counts_a_delayed_run_as_unmatched():
    since = dt.datetime(2026, 12, 2, tzinfo=dt.UTC)
    until = dt.datetime(2026, 12, 2, 23, 59, tzinfo=dt.UTC)
    runs = [run("2026-12-02T03:56:37Z")]  # 19.6 min after the 03:37 cron
    expected, unmatched = unmatched_triggers(runs, CRONS, dt.timedelta(minutes=10), since=since, until=until)
    assert expected == len(CRONS)
    assert unmatched == expected, "a 19.6 min delay cannot match a 10 min window"
    _, wide = unmatched_triggers(runs, CRONS, dt.timedelta(hours=4), since=since, until=until)
    assert wide == expected - 1


def test_lateness_windows_reports_the_assumption_beside_the_number():
    since = dt.datetime(2026, 12, 2, tzinfo=dt.UTC)
    until = dt.datetime(2026, 12, 3, 23, 59, tzinfo=dt.UTC)
    # One run 8h05m after the 12:00 cron: reachable by a 12h window, not by a 4h one.
    runs = [run("2026-12-02T03:56:37Z"), run("2026-12-02T20:05:44Z", run_id=2)]
    rows = lateness_windows(runs, CRONS, [4, 12], since=since, until=until)
    assert [r[0] for r in rows] == [4, 12]
    narrow_share, wide_share = rows[0][3], rows[1][3]
    assert wide_share < narrow_share, "the wider the attribution window, the fewer misses"
    # and the same runs cannot both be credited to one trigger
    single = [run("2026-12-02T13:11:00Z")]
    _, unmatched = unmatched_triggers(single, CRONS, dt.timedelta(hours=12), since=since, until=until)
    assert unmatched == 13, "one run may deliver at most one trigger"


def test_publication_lateness_uses_moscow_not_utc():
    ledger = {
        "entries": {
            "a": {"state": "published", "published_at_utc": "2026-12-04T07:05:35Z", "dispatch_mode": "scheduled"},
            "b": {"state": "published", "published_at_utc": "2026-12-12T15:32:51Z", "dispatch_mode": "scheduled"},
            "c": {"state": "pending", "published_at_utc": None},
        }
    }
    items = publication_lateness(ledger)
    assert len(items) == 2, "pending entries have unbounded lateness and must be excluded"
    assert items[0].lateness_minutes == pytest.approx(5.583, abs=0.01)
    assert items[0].within_target is True
    assert items[1].lateness_minutes == pytest.approx(513, abs=0.5)
    assert items[1].within_target is False


def test_publication_lateness_rejects_naive_and_missing_timestamps():
    with pytest.raises(ValueError, match="published_at_utc"):
        publication_lateness({"entries": {"a": {"state": "published", "published_at_utc": "2026-12-04T07:05:35"}}})
    with pytest.raises(ValueError, match="no published_at_utc"):
        publication_lateness({"entries": {"a": {"state": "published"}}})


def test_lateness_summary_counts_on_time_against_zero_not_median():
    items = [
        PublicationLateness("a", dt.datetime(2026, 12, 4, 7, 5, tzinfo=dt.UTC), "scheduled"),
        PublicationLateness("b", dt.datetime(2026, 12, 12, 15, 32, tzinfo=dt.UTC), "scheduled"),
    ]
    summary = lateness_summary(items)
    assert summary["count"] == 2
    assert summary["within_30_minutes"] == 1
    assert summary["later_than_six_hours"] == 1
    assert summary["median_minutes"] > 30, "the median is late, so the median must not be the target"


def test_moscow_offset_is_three_hours_and_timezone_aware():
    assert MOSCOW.utcoffset(None) == dt.timedelta(hours=3)
