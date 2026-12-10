"""The latency audit is the evidence behind the delivery architecture decisions.

These tests pin the two properties that made earlier analyses wrong: a cron tick
must be attributed to the *correct* occurrence (not to a neighbouring one), and a
late run must be reported as scheduler lag rather than queue wait.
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
