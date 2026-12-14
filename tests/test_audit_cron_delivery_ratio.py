"""Tests for the cron-delivery ratio; no network, no repository state.

The numbers here are the ones that replaced a retracted claim, so each test is
written to fail if the measurement silently reverts to the shape that produced
the retraction: a forward-only match (no "10 h delay" from a later instant), a
stated sample size, and a spacing test that can actually come out low.
"""

from __future__ import annotations

import datetime as dt

import pytest

from tools.audit_cron_delivery_ratio import (
    declared_instants,
    declared_intervals,
    declared_spacing_share,
    delay_hours,
    delay_summary,
    delivery_ratio,
    report,
)

DAY = dt.date(2026, 12, 1)
QUOTE = [(1, 7), (3, 37), (5, 13), (7, 0), (7, 23), (10, 0), (12, 0)]


def at(day: int, hour: int, minute: int = 0) -> dt.datetime:
    return dt.datetime(2026, 12, day, hour, minute, tzinfo=dt.UTC)


def test_naive_timestamps_are_rejected():
    with pytest.raises(ValueError, match="explicit offset"):
        delay_hours([dt.datetime(2026, 12, 1, 7, 0)], QUOTE)


def test_declared_instants_expand_every_day_in_the_window():
    instants = declared_instants(QUOTE, since=DAY, until=dt.date(2026, 12, 3))
    assert len(instants) == 7 * 3
    assert instants[0] == at(1, 1, 7)
    assert instants[-1] == at(3, 12, 0)


def test_duplicate_cron_lines_are_one_firing():
    doubled = QUOTE + [(10, 0)]
    assert declared_instants(doubled, since=DAY, until=DAY) == declared_instants(QUOTE, since=DAY, until=DAY)


def test_out_of_range_cron_is_a_schema_drift_not_a_cast():
    with pytest.raises(ValueError, match="out of range"):
        declared_instants([(24, 0)], since=DAY, until=DAY)


def test_declared_intervals_are_within_day_only():
    assert declared_intervals([(1, 7), (3, 37)]) == (2.5,)
    assert declared_intervals([(7, 0)]) == ()


def test_ratio_is_runs_over_declared_instants():
    runs = [at(1, 1, 7), at(1, 3, 40), at(2, 7, 2)]
    measured = delivery_ratio(runs, QUOTE, since=DAY, until=dt.date(2026, 12, 2))
    assert measured.days == 2
    assert measured.declared_instants == 14
    assert measured.runs == 3
    assert measured.ratio == pytest.approx(3 / 14)
    assert "plan against observed delivery" in measured.plan_note()


def test_runs_outside_the_window_are_not_counted():
    measured = delivery_ratio([at(1, 1, 7), at(5, 1, 7)], QUOTE, since=DAY, until=dt.date(2026, 12, 2))
    assert measured.runs == 1


def test_delay_matches_forward_only():
    """A run two minutes BEFORE a declared instant is not a delay of that instant."""
    delays = delay_hours([at(1, 6, 58)], QUOTE)
    assert delays == [pytest.approx((6 * 60 + 58 - (5 * 60 + 13)) / 60)]


def test_delay_never_reaches_back_to_a_later_instant():
    """The exact error that produced a fake 10 h drift: assigning a run backwards."""
    delays = delay_hours([at(1, 1, 30)], QUOTE)
    assert delays == [pytest.approx(23 / 60)]  # 23 min after 01:07, not 5.5 h before 07:00


def test_runs_further_than_the_horizon_are_dropped_not_force_fitted():
    """A run 23 h before the only declared instant has no preceding trigger at all.

    Without a horizon the matcher would reach back to the previous day's instant
    and report a ~1 h delay for a run that no declared instant produced.
    """
    assert delay_hours([at(1, 1, 7)], [(23, 0)], horizon=dt.timedelta(hours=2)) == []
    # ...and the same run IS matched when the horizon honestly reaches it.
    # 01:07 on 1 Dec is 2 h 07 min after 23:00 on 30 Nov.
    assert delay_hours([at(1, 1, 7)], [(23, 0)], horizon=dt.timedelta(hours=20)) == [pytest.approx(127 / 60)]


def test_delay_summary_states_its_own_sample_size():
    summary = delay_summary([0.1, 0.5, 4.0, 9.0])
    assert summary["count"] == 4
    assert summary["min_hours"] == 0.1
    assert summary["max_hours"] == 9.0
    assert summary["within_one_hour"] == 2
    assert delay_summary([]) == {"count": 0}


def test_declared_spacing_share_is_high_when_runs_follow_the_schedule():
    runs = [at(1, 1, 7), at(1, 3, 37), at(1, 5, 13)]
    assert declared_spacing_share(runs, QUOTE) == 1.0


def test_declared_spacing_share_is_low_when_runs_land_off_schedule():
    """The queue hypothesis predicts ~1.0 here; the observed lanes give 0.17-0.29."""
    runs = [at(1, 2, 10), at(1, 5, 40), at(1, 9, 5), at(1, 13, 50)]
    assert declared_spacing_share(runs, QUOTE) < 0.5


def test_declared_spacing_share_needs_two_runs():
    assert declared_spacing_share([at(1, 1, 7)], QUOTE) == 0.0


def test_report_never_presents_a_ratio_without_its_window():
    runs = [at(1, 1, 7), at(1, 3, 40), at(2, 8, 50)]
    out = report(runs, QUOTE, since=DAY, until=dt.date(2026, 12, 2))
    assert out["days"] == 2
    assert out["declared_per_day"] == pytest.approx(7.0)
    assert out["runs_per_day"] == pytest.approx(1.5)
    assert out["delay"]["count"] == 3
    assert "plan_note" in out
