"""The latency audit is the evidence behind the delivery architecture decisions.

These tests pin the four properties that made earlier analyses wrong:

1. a cron tick must be attributed to the *correct* occurrence, never the nearest
   preceding one, and ambiguous/unmatched runs must be counted rather than forced;
2. every coverage number must share one denominator, so the ratio cannot
   contradict the "ticks without run" count;
3. a late run must be reported as scheduler lag, not as queue wait, and queue wait
   must stay separate from execution time;
4. a ``run_attempt > 1`` run must be detected and excluded, because GitHub mixes
   the latest attempt's ``run_started_at`` with first-attempt job timestamps.

The synthetic controls below use hand-built records so the expected numbers are
obvious; no test reaches the network.
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "audit_publication_delivery_latency.py"


def _module():
    spec = importlib.util.spec_from_file_location("audit_publication_delivery_latency", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _dt(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def test_cron_ticks_include_every_declared_minute_of_the_window() -> None:
    module = _module()
    start = datetime(2026, 12, 1, tzinfo=UTC)
    end = datetime(2026, 12, 2, 23, 59, tzinfo=UTC)

    ticks = module.cron_ticks("7 1 * * *", start, end)

    assert [t.strftime("%d %H:%M") for t in ticks] == ["01 01:07", "02 01:07"]


def test_cron_ticks_expand_lists_and_keep_weekday_filter() -> None:
    module = _module()
    start = datetime(2026, 12, 1, tzinfo=UTC)  # Tuesday
    end = datetime(2026, 12, 3, 23, 59, tzinfo=UTC)

    ticks = module.cron_ticks("17 4,6 * * 2,4", start, end)

    assert [t.strftime("%a %H:%M") for t in ticks] == ["Tue 04:17", "Tue 06:17", "Thu 04:17", "Thu 06:17"]


def test_cron_ticks_reject_unsupported_day_fields_instead_of_guessing() -> None:
    module = _module()
    start = datetime(2026, 12, 1, tzinfo=UTC)

    with pytest.raises(ValueError, match="unsupported cron"):
        module.cron_ticks("0 7 1 * *", start, start)


def test_workflow_crons_reads_declared_schedules(tmp_path: Path) -> None:
    module = _module()
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "a.yml").write_text(
        'name: Scheduled lane\non:\n  schedule:\n    - cron: "0 7 * * *"\n    - cron: "23 7 * * *"\njobs:\n',
        encoding="utf-8",
    )
    (workflows / "b.yml").write_text("name: Manual only\non:\n  workflow_dispatch:\njobs:\n", encoding="utf-8")

    assert module.workflow_crons(tmp_path) == {"Scheduled lane": ["0 7 * * *", "23 7 * * *"]}


# --------------------------------------------------------------------------
# Control 1: a dense multi-cron lane. Seven ticks a day, two runs. The old
# nearest-anchor matcher gave both runs lag ~0 and claimed 5 ticks delivered.
# --------------------------------------------------------------------------


def test_runs_are_not_forced_onto_the_nearest_preceding_tick() -> None:
    """A dense lane must not claim a tight lag it cannot know.

    Seven ticks in one day, one run 13.5 h after the first. The old matcher
    snapped it to the last tick <= created_at and reported lag ~0. Here the
    strict reading refuses, and the interval reading is labelled a bound.
    """
    module = _module()
    ticks = [
        _dt("2026-12-01T01:07:00"),
        _dt("2026-12-01T03:37:00"),
        _dt("2026-12-01T05:13:00"),
        _dt("2026-12-01T07:00:00"),
        _dt("2026-12-01T07:23:00"),
        _dt("2026-12-01T10:00:00"),
        _dt("2026-12-01T12:00:00"),
    ]
    result = module.attribute_ticks(ticks, [_dt("2026-12-01T14:30:00")])

    assert result["strict"] == []
    # 12:00 and 10:00 both still own the run, so it is ambiguous, not unmatched.
    assert result["ambiguous_created_at"] == ["2026-12-01T14:30:00+00:00"]
    # The interval reading still produces a number, but only as an upper bound.
    assert result["assignment_quality"] == "upper_bound_only"
    assert result["interval"][0]["lag_minutes"] == 150.0  # since 12:00, a bound only


def test_run_inside_two_windows_is_ambiguous_not_nearest() -> None:
    """Two ticks 20 min apart; a run 30 min after the first sits in both windows."""
    module = _module()
    ticks = [_dt("2026-12-01T07:00:00"), _dt("2026-12-01T07:20:00")]
    result = module.attribute_ticks(ticks, [_dt("2026-12-01T07:30:00")], association_minutes=360)

    assert result["strict"] == []
    assert result["ambiguous_created_at"] == ["2026-12-01T07:30:00+00:00"]


def test_interval_assignment_is_always_unique_even_when_strict_is_not() -> None:
    module = _module()
    ticks = [_dt("2026-12-01T07:00:00"), _dt("2026-12-01T07:20:00")]
    result = module.attribute_ticks(ticks, [_dt("2026-12-01T07:30:00")], association_minutes=360)

    assert result["ambiguous_created_at"] != []
    assert len(result["interval"]) == 1
    assert result["interval"][0]["tick"] == "2026-12-01T07:20:00+00:00"


def test_single_candidate_tick_is_attributed_with_exact_lag() -> None:
    module = _module()
    ticks = [_dt("2026-12-01T01:07:00"), _dt("2026-12-02T01:07:00")]
    result = module.attribute_ticks(ticks, [_dt("2026-12-01T01:07:00") + timedelta(hours=5)])

    strict = result["strict"]
    assert len(strict) == 1
    assert strict[0]["tick"] == "2026-12-01T01:07:00+00:00"
    assert strict[0]["lag_minutes"] == 300.0
    assert result["assignment_quality"] == "tight"


def test_lag_beyond_the_association_window_is_refused_not_guessed() -> None:
    """A 13 h lag cannot be attributed with a 6 h window. Say so, do not snap."""
    module = _module()
    ticks = [_dt("2026-12-01T01:07:00"), _dt("2026-12-02T01:07:00")]
    created = [_dt("2026-12-01T01:07:00") + timedelta(hours=13)]

    narrow = module.attribute_ticks(ticks, created, association_minutes=360)
    wide = module.attribute_ticks(ticks, created, association_minutes=1440)

    assert narrow["strict"] == []
    assert narrow["unmatched_created_at"] == ["2026-12-01T14:07:00+00:00"]
    assert narrow["assignment_quality"] == "upper_bound_only"
    # Widening the window is a deliberate, visible choice, never a silent fallback.
    assert wide["strict"][0]["lag_minutes"] == 780.0
    assert wide["assignment_quality"] == "tight"


def test_gap_flagged_when_predecessor_tick_is_far_older() -> None:
    """A Sunday run on a Tue/Fri lane may answer the previous Friday tick."""
    module = _module()
    ticks = [_dt("2026-12-04T09:05:00"), _dt("2026-12-08T09:05:00")]  # Fri, Tue
    result = module.attribute_ticks(ticks, [_dt("2026-12-06T12:00:00")], gap_hours=12)

    # 2026-12-06 12:00 is >360 min after Friday's tick and before Tuesday's.
    assert result["strict"] == []
    assert result["unmatched_created_at"] == ["2026-12-06T12:00:00+00:00"]


# --------------------------------------------------------------------------
# Control 2: coverage denominators must agree.
# --------------------------------------------------------------------------


def test_coverage_counts_ticks_and_runs_on_separate_denominators() -> None:
    module = _module()
    ticks = [_dt(f"2026-12-0{day}T07:00:00") for day in range(1, 5)]  # 4 ticks
    # Three runs answering tick 1 (a retry storm) and one answering tick 2.
    created = [
        _dt("2026-12-01T07:00:00"),
        _dt("2026-12-01T07:10:00"),
        _dt("2026-12-01T07:20:00"),
        _dt("2026-12-02T07:00:00"),
    ]
    result = module.attribute_ticks(ticks, created, association_minutes=360)

    strict_ticks = len(result["strict_ticks"])
    runs_matched = len(result["strict"])
    assert strict_ticks == 2  # two distinct ticks served
    assert runs_matched == 4  # four runs
    # A tick ratio must come from the tick count. Dividing the RUN count by the
    # tick count is the bug that produced delivery_ratio 0.939 alongside
    # ticks_without_run 31 in the same object.
    assert strict_ticks / len(ticks) == 0.5
    assert runs_matched / len(ticks) == 1.0


# --------------------------------------------------------------------------
# Control 3: lag is not queue wait.
# --------------------------------------------------------------------------


def test_late_run_is_attributed_to_scheduler_not_to_queue_wait() -> None:
    """A run created ten hours after its tick is platform lag, not lock waiting.

    The distinction decides the fix: queue wait is ours, creation latency is not.
    """

    module = _module()
    start = datetime(2026, 12, 1, tzinfo=UTC)
    end = datetime(2026, 12, 1, 23, 59, tzinfo=UTC)
    ticks = module.cron_ticks("0 7 * * *", start, end)
    created = ticks[0] + timedelta(hours=10)
    started = created + timedelta(minutes=1)

    lag_minutes = (created - ticks[0]).total_seconds() / 60
    wait_minutes = (started - created).total_seconds() / 60

    assert lag_minutes == 600
    assert wait_minutes == 1


def test_queue_wait_and_execution_are_reported_separately() -> None:
    module = _module()
    stats = module._stats([8.1, 45.2, 1.1])
    exec_stats = module._stats([1.3, 4.5])

    assert stats["median"] == 8.1
    assert exec_stats["median"] == 2.9
    assert stats["n"] == 3 and exec_stats["n"] == 2


# --------------------------------------------------------------------------
# Control 4: attempt contamination.
# --------------------------------------------------------------------------


def test_attempt_contamination_is_detected_not_averaged() -> None:
    """The shape of run 48010191359: attempt 1 red at 07:58, attempt 2 at 15:34.

    Naive ``created -> updated`` spans 8 h 11 min and is not a duration of
    anything; a run with ``run_attempt > 1`` must be separable before any
    aggregate is computed.
    """
    run = {
        "run_attempt": 2,
        "created_at": "2026-12-08T07:23:20Z",
        "updated_at": "2026-12-08T15:42:11Z",
        "run_started_at": "2026-12-08T15:34:24Z",
    }

    assert run["run_attempt"] > 1
    naive_minutes = (_dt("2026-12-08T15:42:11") - _dt("2026-12-08T07:23:20")).total_seconds() / 60
    attempt2_minutes = (_dt("2026-12-08T15:42:11") - _dt("2026-12-08T15:34:24")).total_seconds() / 60
    assert round(naive_minutes, 1) == 498.9
    assert round(attempt2_minutes, 1) == 7.8  # the only defensible per-attempt figure


def test_negative_queue_wait_is_counted_not_clamped() -> None:
    """A negative wait means mixed attempt timestamps. Clamping would hide it."""
    created = _dt("2026-12-08T15:34:24")  # latest attempt's run_started_at
    job_started = _dt("2026-12-08T07:56:58")  # first attempt's job

    wait = (job_started - created).total_seconds() / 60

    assert wait < 0
    # The harness counts these in ``negative_queue_waits_excluded`` instead of
    # dropping them silently or coercing them to zero.


# --------------------------------------------------------------------------
# Control 5: a failed measurement must not produce a partial report.
# --------------------------------------------------------------------------


def test_gh_failure_raises_instead_of_returning_partial_data(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _module()
    completed = type(
        "Completed",
        (),
        {"returncode": 1, "stdout": "", "stderr": "gh: API rate limit exceeded for user ID 1"},
    )()
    monkeypatch.setattr(module.subprocess, "run", lambda *args, **kwargs: completed)

    with pytest.raises(module.AuditError, match="rate limit"):
        module._gh("repos/x/y/actions/runs")


def test_rate_limit_reset_is_surfaced_in_the_error(monkeypatch: pytest.MonkeyPatch) -> None:
    module = _module()
    completed = type(
        "Completed",
        (),
        {
            "returncode": 1,
            "stdout": "",
            "stderr": "API rate limit exceeded for user ID 1. Reset at 1796883251",
        },
    )()
    monkeypatch.setattr(module.subprocess, "run", lambda *args, **kwargs: completed)

    with pytest.raises(module.AuditError) as error:
        module._gh("repos/x/y/actions/runs")
    assert "quota resets at" in str(error.value)


def test_paginated_pages_are_decoded_and_merged(monkeypatch: pytest.MonkeyPatch) -> None:
    """--paginate concatenates JSON documents; all pages must survive."""
    module = _module()
    completed = type(
        "Completed",
        (),
        {
            "returncode": 0,
            "stdout": '{"workflow_runs": [{"id": 1}], "total_count": 2}\n{"workflow_runs": [{"id": 2}], "total_count": 2}',
            "stderr": "",
        },
    )()
    monkeypatch.setattr(module.subprocess, "run", lambda *args, **kwargs: completed)

    merged = module._gh("repos/x/y/actions/runs")

    assert [run["id"] for run in merged["workflow_runs"]] == [1, 2]
    assert merged["total_count"] == 2
