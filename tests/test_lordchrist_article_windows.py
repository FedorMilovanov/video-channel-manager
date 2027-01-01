"""Rehearse the deployed calendars without credentials, network or state writes."""

import json
import runpy
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import yaml

from video_channel_manager import lordchrist_article_windows as windows

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"
ARCHIVAL = WORKFLOWS / "lordchrist-telegram-poster.yml"
HISTORY = [ARCHIVAL, *sorted(WORKFLOWS.glob("lordchrist-historical-*-poster.yml"))]
CHARNOCK = WORKFLOWS / "lordchrist-charnock-scheduled-reissue.yml"


def _job(path):
    doc = yaml.safe_load(path.read_bytes())
    job = next(
        v
        for k, v in doc["jobs"].items()
        if k == "scheduled-reissue" or (k.startswith("historical-") and k != "historical-rich")
    )
    return doc, job


@pytest.mark.parametrize("path", [CHARNOCK, *HISTORY], ids=lambda p: p.stem)
def test_inert_tick_stops_before_runtime_setup_ci_and_credentials(path):
    doc, job = _job(path)
    steps = job["steps"]
    assert doc.get("env", {}).get("PYTHONPATH", job["env"].get("PYTHONPATH")) == "src"
    assert steps[1]["run"] == "python3 -m video_channel_manager.lordchrist_article_windows"
    assert steps[1]["id"] == "calendar"
    last = "due" if path == CHARNOCK else "historical_prepare"
    stop = next(i for i, step in enumerate(steps) if step.get("id") == last)
    assert all(step["if"] == "steps.calendar.outputs.check == 'true'" for step in steps[2 : stop + 1])
    assert all(step.get("if") for step in steps[stop + 1 :])


@pytest.mark.parametrize("path", HISTORY, ids=lambda p: p.stem)
def test_actual_release_dates_and_delay_envelope(monkeypatch, path):
    doc, job = _job(path)
    release_path = ROOT / job["env"]["HISTORICAL_RELEASE_PATH"]
    release = json.loads(release_path.read_bytes())
    monkeypatch.setenv("HISTORICAL_RELEASE_PATH", str(release_path))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    assert release["schedule"]["local_time"] == "19:17"
    assert release["schedule"]["freshness_minutes"] == 120
    ticks = []
    for row in doc[True]["schedule"]:
        minute, hour, *tail = row["cron"].split()
        assert tail == ["*", "*", "1,3,6"]
        ticks.append(60 * int(hour) + int(minute))
    assert len(ticks) == (6 if path == ARCHIVAL else 2)
    assert 16 * 60 + 17 in ticks
    delays = range(505) if path == ARCHIVAL else range(387, 493)
    for lag in delays:
        assert any(16 * 60 + 17 <= t + lag <= 18 * 60 + 7 for t in ticks)
    ids = release.get("recurring_publication_ids", release["publication_ids"])
    dates = release.get("recurring_scheduled_dates_moscow", release["scheduled_dates_moscow"])
    for pid, day in zip(ids, dates, strict=True):
        intent = {"publication_id": pid, "dispatch_mode": "scheduled", "scheduled_date_moscow": day}
        opens, closes = windows.historical_intent_window(release, intent)
        assert opens.isoweekday() in (1, 3, 6)
        assert opens.isoformat() == day + "T19:17:00+03:00"
        assert closes.isoformat() == day + "T21:17:00+03:00"
        assert not windows.needs_checks(opens - timedelta(seconds=1))
        assert windows.needs_checks(opens) and windows.needs_checks(closes)
        assert not windows.needs_checks(closes + timedelta(microseconds=1))
        assert not windows.needs_checks(opens + timedelta(days=1))
        with pytest.raises(ValueError, match="exact scheduled date"):
            windows.historical_intent_window(release, dict(intent, scheduled_date_moscow="2027-01-01"))
        with pytest.raises(ValueError, match="exact scheduled date"):
            windows.historical_intent_window(release, dict(intent, publication_id="not-a-card"))


def test_receipt_recovery_and_manual_checks_keep_their_own_authority(monkeypatch, tmp_path):
    monkeypatch.chdir(ROOT)
    monkeypatch.delenv("HISTORICAL_RELEASE_PATH", raising=False)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    monkeypatch.setenv("RECOVERY_READBACK_ONLY", "false")
    now = datetime.fromisoformat("2027-01-01T09:05:00+00:00")
    assert windows.needs_checks(now)
    assert not windows.needs_checks(now + timedelta(hours=2))
    assert not windows.needs_checks(now + timedelta(days=1))
    with pytest.raises(ValueError, match="clock"):
        windows.needs_checks(now.replace(tzinfo=None))
    monkeypatch.setenv("RECOVERY_READBACK_ONLY", "true")
    assert windows.needs_checks(now + timedelta(days=1))
    output = tmp_path / "github-output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("HISTORICAL_RELEASE_PATH", str(tmp_path / "empty.json"))
    (tmp_path / "empty.json").write_text('{"publication_ids":[],"scheduled_dates_moscow":[]}')
    runpy.run_path(windows.__file__, run_name="__main__")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    runpy.run_path(windows.__file__, run_name="__main__")
    assert output.read_text().splitlines() == ["check=false", "check=true"]
