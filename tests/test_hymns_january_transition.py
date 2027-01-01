"""Offline transition tests. All receipts here are synthetic and local."""

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from video_channel_manager import hymns_january_transition as jan
from video_channel_manager.telegram_multichannel_state import initialize_ledger, load_ledger, save_ledger

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "content/telegram/hymnsforgod"
PREVIOUS = BASE / "cycle-2027-01-review/predecessor-2026-12-28.json"
LIVE = BASE / "cycle-2027-01-redated/release-2027.json"
EARLY = datetime(2027, 1, 1, 1, tzinfo=UTC)
DUE = datetime(2027, 1, 1, 16, 30, tzinfo=UTC)


@pytest.fixture
def directory(tmp_path, monkeypatch):
    old = jan.load_release(PREVIOUS)
    directory = tmp_path / "cycle"
    directory.mkdir()
    (directory / "release.json").write_bytes(PREVIOUS.read_bytes())
    ledger = initialize_ledger(old)
    for index, item in enumerate(old.items[:3]):
        mid = 192 + 2 * index
        data = ledger.entries[item.publication_id].model_dump()
        when = item.scheduled_at.astimezone(UTC)
        data.update(
            state="published",
            provider_effect="verified",
            workflow_run_id=str(1000 + index),
            workflow_run_attempt="1",
            intent_id="protected-git-v1-" + str(index) * 32,
            dispatch_mode="manual",
            github_sha="b" * 40,
            github_workflow_sha="b" * 40,
            attempted_at_utc=when,
            published_at_utc=when,
            actual_chat_username="hymnsforgod",
            actual_chat_id=old.chat_id,
            bot_id=old.bot_id,
            bot_username=old.bot_username,
            message_id=mid,
            message_url=f"https://t.me/hymnsforgod/{mid}",
        )
        if index == 2:
            data.update(
                state="unknown",
                provider_effect="may_exist",
                dispatch_mode="scheduled",
                workflow_run_id="53002589875",
                attempted_at_utc=datetime(2026, 12, 31, 16, 48, 46, tzinfo=UTC),
                message_id=None,
                message_url=None,
                published_at_utc=None,
                last_error="Telegram returned rich text that differs from the exact provider payload",
            )
        ledger.entries[item.publication_id] = type(ledger.entries[item.publication_id]).model_validate(data)
    save_ledger(directory / "ledger.json", ledger)
    monkeypatch.setattr(jan, "SNAPSHOT", jan._snapshot(directory))
    return directory


def test_rebind_exact_tail_once_without_replaying_verified_history(directory):
    before = load_ledger(directory / "ledger.json", jan.load_release(PREVIOUS))
    assert jan.maintain(directory, LIVE, now=EARLY) == (True, False)
    assert jan._snapshot(directory) == jan.SNAPSHOT
    assert jan.maintain(directory, LIVE, now=EARLY, write=True) == (True, False)
    assert jan.maintain(directory, LIVE, now=DUE, write=True) == (False, True)
    result = load_ledger(directory / "ledger.json", jan.load_release(LIVE))
    assert list(before.entries.values())[:2] == list(result.entries.values())[:2]
    assert [r.message_id for r in result.entries.values()] == [192, 194, 196, None, None, None]
    assert result.entries[jan.ARTICLE].workflow_run_id == "53002589875"
    assert result.entries[jan.ARTICLE].published_at_utc == jan.PUBLISHED
    assert all(not e.pending_blocker() for e in list(result.entries.values())[3:])
    assert json.loads((directory / jan.PROOF).read_bytes())["new_provider_requests"] == 0


def test_closed_windows_advance_without_backfill(directory):
    assert jan.maintain(directory, LIVE, now=datetime(2027, 1, 1, 22, 30, tzinfo=UTC), write=True) == (True, False)
    states = load_ledger(directory / "ledger.json", jan.load_release(LIVE)).entries
    assert [r.state for r in states.values()] == ["published"] * 3 + ["skipped", "pending", "pending"]
    assert jan.maintain(directory, LIVE, now=DUE.replace(day=3), write=True) == (True, True)
    assert jan.maintain(directory, LIVE, now=DUE.replace(day=4), write=True) == (True, False)
    assert jan.maintain(directory, LIVE, now=DUE.replace(day=4)) == (False, False)


@pytest.mark.parametrize(
    "damage", ["wrong_run", "touched", "extra", "bad_time", "wrong_release", "wrong_text", "wrong_previous"]
)
def test_damage_refuses_without_side_effects(directory, damage, monkeypatch):
    journal = directory / "ledger.json"
    values = json.loads(journal.read_bytes())
    live, now = LIVE, DUE
    if damage == "extra":
        (directory / "outcome.json").write_text("{}", encoding="utf-8")
    elif damage == "bad_time":
        now = DUE.replace(tzinfo=None)
    elif damage == "wrong_release":
        live = PREVIOUS
    elif damage == "wrong_text":
        monkeypatch.setattr(jan, "TEXT_SHA", "0" * 64)
    elif damage == "wrong_previous":
        monkeypatch.setattr(jan, "PREVIOUS", "sha256:" + "0" * 64)
    else:
        if damage == "wrong_run":
            values["entries"][jan.ARTICLE]["workflow_run_id"] = "10002"
        else:
            list(values["entries"].values())[5]["last_error"] = "attempted before"
        journal.write_text(json.dumps(values), encoding="utf-8")
        monkeypatch.setattr(jan, "SNAPSHOT", jan._snapshot(directory))
    pinned = jan._snapshot(directory)
    with pytest.raises(ValueError):
        jan.maintain(directory, live, now=now, write=True)
    assert jan._snapshot(directory) == pinned


@pytest.mark.parametrize("damage", ["proof", "attempt", "history", "timestamp"])
def test_drift_after_transition_blocks_dispatch(directory, damage):
    jan.maintain(directory, LIVE, now=EARLY, write=True)
    path = directory / "ledger.json"
    values = json.loads(path.read_bytes())
    if damage == "proof":
        (directory / jan.PROOF).write_text("{}", encoding="utf-8")
    elif damage == "attempt":
        list(values["entries"].values())[4]["last_error"] = "unresolved"
    elif damage == "history":
        next(iter(values["entries"].values())).update(message_id=185, message_url="https://t.me/hymnsforgod/185")
    else:
        values["entries"][jan.ARTICLE]["published_at_utc"] = "2026-12-31T16:48:56Z"
    path.write_text(json.dumps(values), encoding="utf-8")
    with pytest.raises(ValueError):
        jan.maintain(directory, LIVE, now=DUE, write=True)


def test_cli_default_only_plans(directory, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["hymns", "--directory", str(directory), "--release", str(LIVE)])
    jan.main()
    assert "changed=true" in capsys.readouterr().out
    assert jan._snapshot(directory) == jan.SNAPSHOT


def test_transition_is_inside_one_writer_before_telegram():
    wf = yaml.safe_load((ROOT / ".github/workflows/hymnsforgod-scheduled-poster.yml").read_bytes())
    assert wf[True]["workflow_dispatch"]["inputs"]["operation"]["options"] == [
        "validate",
        "reconcile-january",
        "publish",
    ]
    for k in ["scheduled-publish", "manual-control"]:
        job = wf["jobs"][k]
        assert job["concurrency"]["group"] == "lordchrist-telegram-publisher"
        migration = next(s for s in job["steps"] if s.get("id") == "january")
        assert "TELEGRAM_BOT_TOKEN" not in str(migration)
        assert "--stage" in migration["run"] and "push --no-force" in migration["run"]
        assert "initialize-ledger" not in str(job)
        if k == "scheduled-publish":
            intent = next(s for s in job["steps"] if s.get("id") == "persist_intent")
            assert "steps.january.outputs.eligible == 'true'" in intent["if"]
            assert job["steps"].index(migration) < job["steps"].index(intent)
        else:
            assert migration["if"] == "inputs.operation == 'reconcile-january'"


def test_january_ticks_cover_delays_without_more_events_or_later_deadlines():
    workflow = yaml.safe_load((ROOT / ".github/workflows/hymnsforgod-scheduled-poster.yml").read_text())
    events = workflow.get("on", workflow.get(True))["schedule"]
    assert len(events) == 9
    ticks = []
    for event in events:
        minute, hour, *calendar = event["cron"].split()
        assert calendar == ["*", "*", "*"]
        ticks.append(DUE.replace(hour=int(hour), minute=int(minute)))
    assert DUE + timedelta(minutes=1) in ticks
    release = jan.load_release(LIVE)
    assert [item.scheduled_at.astimezone(UTC) for item in release.items[3:]] == [
        DUE + timedelta(days=day) for day in range(3)
    ]
    # A sensitivity check, not an SLA. Reserve ten minutes for the writer.
    # All three days share the same daily UTC triggers and freshness limit.
    lag = int(workflow["jobs"]["scheduled-admission"]["env"]["MAX_PUBLICATION_LAG_MINUTES"])
    assert lag == 360
    for minutes in range(12 * 60 + 1):
        arrival = timedelta(minutes=minutes)
        assert any(DUE <= t + arrival < DUE + timedelta(minutes=lag - 10) for t in ticks), minutes
