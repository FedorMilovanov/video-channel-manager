"""Offline signal tests: no provider, workflow dispatch, live state, or network."""

import json
import subprocess
from datetime import UTC, datetime, timedelta

import pytest
import yaml

from scripts import lordchrist_slot_watch as watch

NOW = datetime(2026, 12, 13, 11, tzinfo=UTC)
SHA = "a" * 40


def _run(**patch):
    name, wid = watch.WORKFLOWS["quiz"]
    return dict(
        {
            "id": 42,
            "path": f".github/workflows/{name}",
            "workflow_id": wid,
            "event": "schedule",
            "head_branch": "main",
            "repository": {"full_name": watch.REPO},
            "created_at": "2026-12-13T10:00:00Z",
            "run_attempt": 1,
            "conclusion": "success",
        },
        **patch,
    )


@pytest.fixture
def quiz():
    release = watch.load_release(watch.ROOT / "content/telegram/lordchrist" / f"{watch.QUIZ}-runtime.json")
    ledger = watch.generic.initialize_ledger(release)
    for item in release.items[:6]:
        ledger.entries[item.publication_id].state = "skipped"
    return ledger


def _stub(monkeypatch, ledger, rows, count=None):
    def get(path):
        if path.startswith("contents/"):
            assert path.endswith("?ref=" + SHA)
            return ledger.model_dump_json()
        assert "branch=main&event=schedule&created=2026-12-13&per_page=100" in path
        return json.dumps({"workflow_runs": rows, "total_count": len(rows) if count is None else count})

    monkeypatch.setattr(watch, "_get", get)


@pytest.mark.parametrize(
    "minute,status",
    [
        (-1, "not_due"),
        (0, "grace"),
        (29, "grace"),
        (30, "pending_without_receipt"),
        (359, "pending_without_receipt"),
        (360, "expired_pending"),
    ],
)
def test_quiz_actual_lag_and_signal_threshold(monkeypatch, quiz, minute, status):
    _stub(monkeypatch, quiz, [])
    result = watch.observe("quiz", SHA, NOW + timedelta(minutes=minute - 60))
    assert result["status"] == status
    assert result["deadline"] == "2026-12-13T19:00:00+03:00"
    assert result.get("coverage") == ("no_creation_observed" if minute >= 30 else None)


def test_successful_run_cannot_silence_alert(monkeypatch, quiz):
    _stub(
        monkeypatch,
        quiz,
        [
            _run(),
            _run(id=43, created_at="2026-12-13T09:59:59Z", run_started_at="2026-12-13T10:02:00Z"),
            _run(id=44, created_at="2026-12-13T16:00:00Z"),
        ],
    )
    result = watch.observe("quiz", SHA, NOW + timedelta(hours=6))
    assert result["status"] == "expired_pending"
    assert result["coverage"] == "created_in_window" and result["run_ids"] == [42]


@pytest.mark.parametrize(
    "rows,count",
    [
        ([], 1),
        ([], False),
        ([_run(), _run()], 2),
        ([_run(run_attempt=True)], 1),
        ([_run(run_attempt=2)], 1),
        ([_run(event="workflow_dispatch")], 1),
        ([_run(repository={})], 1),
        ([_run(path="wrong")], 1),
        ([_run(workflow_id=1)], 1),
        ([_run(head_branch="other")], 1),
        ([_run(created_at="2026-12-13T11:01:00Z")], 1),
        ([_run(created_at="2026-12-13T10:01:00")], 1),
    ],
)
def test_partial_or_unbound_runs_are_unknown(monkeypatch, quiz, rows, count):
    _stub(monkeypatch, quiz, rows, count)
    result = watch.observe("quiz", SHA, NOW)
    assert result["status"] == "pending_without_receipt" and result["coverage"] == "unknown"


def test_attempted_and_skipped_heads_are_not_missing_runs(monkeypatch, quiz):
    _stub(monkeypatch, quiz, [])
    row = list(quiz.entries.values())[6]
    row.provider_effect = "not_dispatched"
    assert watch.observe("quiz", SHA, NOW) == {"status": "blocked"}
    row.provider_effect = "impossible"
    row.state = "skipped"
    assert watch.observe("quiz", SHA, NOW)["status"] == "skipped"
    assert watch.observe("quiz", SHA, NOW + timedelta(days=1))["status"] == "not_due"


def test_quote_daily_limit_real_queue_and_target_binding(monkeypatch):
    queue = watch.build_attribution_spacing_v6_queue(watch.ROOT)
    monkeypatch.setattr(watch, "build_attribution_spacing_v6_queue", lambda root: queue)
    ledger = watch.quotes.initialize_ledger(queue)
    _stub(monkeypatch, ledger, [])
    result = watch.observe("quote", SHA, NOW)
    assert result["opens"] == "2026-12-13T10:00:00+03:00"
    assert result["deadline"] == "2026-12-13T21:00:00+03:00"
    assert result["coverage"] == "no_creation_observed"
    assert watch.observe("quote", SHA, NOW.replace(hour=18))["status"] == "expired_pending"
    row = ledger.entries[result["publication_id"]]
    for field, value in dict(
        state="published",
        provider_effect="verified",
        message_id=123,
        message_url="https://t.me/lordchrist/123",
        published_at_utc=NOW,
        attempted_at_utc=NOW,
        actual_chat_id=-1001295216957,
        actual_chat_username="lordchrist",
        bot_id=8716602202,
        bot_username="preaching_mp3_bot",
        dispatch_mode="scheduled",
        scheduled_slot="morning",
        github_sha=SHA,
        github_workflow_sha=SHA,
        workflow_run_id="777",
        workflow_run_attempt="1",
        intent_id="a" * 32,
    ).items():
        setattr(row, field, value)
    assert watch.observe("quote", SHA, NOW)["status"] == "daily_budget_closed"
    row.actual_chat_id = -9
    with pytest.raises(ValueError, match="unbound"):
        watch.observe("quote", SHA, NOW)


@pytest.mark.parametrize(
    "changed,code", [("main", 2), (watch.STATE, 2), ("bad_ledger", 2), ("unknown_runs", 2), ("alert", 1), ("ok", 0)]
)
def test_one_snapshot_exit_codes_and_no_raw_errors(monkeypatch, capsys, changed, code):
    monkeypatch.setattr(watch, "_check_main", lambda: SHA)
    refs = iter([SHA, "b" * 40 if changed == watch.STATE else SHA, "b" * 40 if changed == "main" else SHA])
    monkeypatch.setattr(watch, "_ref", lambda _: next(refs))

    def observe(lane, sha, now):
        assert sha == SHA
        if lane == "quiz" or changed == "ok":
            return {"status": "not_due"}
        if changed == "bad_ledger":
            raise ValueError("private raw payload")
        return {
            "status": "pending_without_receipt",
            "coverage": "unknown" if changed == "unknown_runs" else "no_creation_observed",
        }

    monkeypatch.setattr(watch, "observe", observe)
    assert watch.main() == code
    output = capsys.readouterr().out
    assert "private raw payload" not in output
    report = json.loads(output)
    assert report["read_only"]
    if changed in ("main", watch.STATE):
        assert "lanes" not in report
    else:
        assert report["lanes"]["quiz"] == {"status": "not_due"}


def test_get_only_and_reject_duplicate_json(monkeypatch):
    def run(cmd, **kwargs):
        assert cmd[:4] == ["gh", "api", "--method", "GET"]
        assert cmd[-1].startswith("repos/" + watch.REPO + "/contents/")
        assert kwargs["check"] and kwargs["timeout"] <= 15
        return subprocess.CompletedProcess(cmd, 0, stdout=b'{"schema_version":1,"state":"unknown","state":"pending"}')

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ValueError, match="duplicate JSON key"):
        watch.observe("quiz", SHA, NOW)


@pytest.mark.parametrize("rc,marker", [(0, None), (1, "Check pending"), (2, "Incomplete evidence")])
def test_backlog_sample_warns_without_hiding_the_rest(tmp_path, rc, marker):
    workflow = yaml.safe_load((watch.ROOT / ".github/workflows/lordchrist-release-backlog.yml").read_text())
    assert workflow["permissions"] == {"contents": "read", "actions": "read"}
    step = next(s for s in workflow["jobs"]["report"]["steps"] if "scripts.lordchrist_slot_watch" in s.get("run", ""))
    binary = tmp_path / "lordchrist-backlog-runtime/bin/python"
    binary.parent.mkdir(parents=True)
    binary.write_text(f'#!/bin/bash\necho "{{}}"\nexit {rc}\n')
    binary.chmod(0o700)
    result = subprocess.run(
        ["bash", "-c", step["run"]],
        cwd=tmp_path,
        env={"RUNNER_TEMP": str(tmp_path), "GITHUB_STEP_SUMMARY": "summary", "PATH": "/usr/bin:/bin"},
        check=True,
        capture_output=True,
        text=True,
    )
    assert "{}" in (tmp_path / "summary").read_text()
    assert (marker in result.stdout) if marker else not result.stdout
