"""Offline signal tests: no provider, workflow dispatch, live state, or network."""

import json
import subprocess
from datetime import UTC, datetime, timedelta

import pytest
import yaml

from scripts import lordchrist_slot_metrics as metrics
from scripts import lordchrist_slot_watch as watch

NOW = datetime(2026, 12, 13, 11, tzinfo=UTC)
SHA = "a" * 40
BATCH_ACTIVATION_PRESENT = watch._batch_activation_present
ACTIVE_QUIZ_SERIES_ID = watch._active_quiz_series_id


@pytest.fixture(autouse=True)
def legacy_release_by_default(monkeypatch):
    # Most historical tests exercise V6/Series 04 specifically, not active successors.
    monkeypatch.setattr(watch, "_batch_activation_present", lambda: False)
    monkeypatch.setattr(watch, "_active_quiz_series_id", lambda: None)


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
        row = ledger.entries[item.publication_id]
        row.state = "skipped"
        deadline = watch.publication_deadline(release, item.publication_id, max_lag_minutes=360)
        row.last_error = f"publication freshness deadline expired at {deadline.isoformat()} before dispatch"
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
    blocked = watch.observe("quiz", SHA, NOW)
    assert blocked["status"] == "blocked"
    assert blocked["recovery"]["items"][-1]["next_action"] == "reconcile_first"
    row.provider_effect = "impossible"
    row.state = "skipped"
    assert watch.observe("quiz", SHA, NOW)["status"] == "skipped"
    assert watch.observe("quiz", SHA, NOW + timedelta(days=1))["status"] == "not_due"


def test_active_batch_is_never_reported_as_legacy_complete(monkeypatch, tmp_path):
    activation = tmp_path / "content/telegram/lordchrist/quote-batch-activation.json"
    activation.parent.mkdir(parents=True)
    activation.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(watch, "ROOT", tmp_path)
    monkeypatch.setattr(watch, "_batch_activation_present", BATCH_ACTIVATION_PRESENT)
    monkeypatch.setattr(watch, "_get", lambda _path: pytest.fail("legacy ledger must not be read"))
    result = watch.observe("quote", SHA, NOW)
    assert result == {"status": "unknown", "reason": "invalid or incomplete quote batch evidence"}
    assert watch.incomplete(result)


def test_invalid_batch_activation_is_incomplete_not_legacy(monkeypatch, tmp_path):
    activation = tmp_path / "content/telegram/lordchrist/quote-batch-activation.json"
    activation.parent.mkdir(parents=True)
    activation.write_text("invalid", encoding="utf-8")
    monkeypatch.setattr(watch, "ROOT", tmp_path)
    monkeypatch.setattr(watch, "_batch_activation_present", BATCH_ACTIVATION_PRESENT)
    monkeypatch.setattr(watch, "_get", lambda _path: pytest.fail("legacy ledger must not be read"))
    assert watch.observe("quote", SHA, NOW)["status"] == "unknown"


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
    for other in ledger.entries.values():
        if other is not row:
            other.state = "skipped"
    assert watch.observe("quote", SHA, NOW) == {
        "status": "daily_budget_closed",
        "stock": {"remaining": 0, "status": "empty"},
    }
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
@pytest.mark.parametrize("stock", ["low", "empty", "above_threshold", "unknown"])
def test_backlog_sample_warns_without_hiding_the_rest(tmp_path, rc, marker, stock):
    recovery = {"items": [{"publication_id": "private-id"}]} if rc else {}
    payload = json.dumps({"lanes": {"quote": {"stock": {"status": stock}}, "quiz": {"recovery": recovery}}})
    result = _run_sample_step(tmp_path, payload, rc)
    assert payload in (tmp_path / "summary").read_text()
    assert ("lordchrist-quiz-recovery" in result.stdout) == bool(rc)
    assert "private-id" not in result.stdout
    assert ("lordchrist-quote-stock" in result.stdout) == (stock in {"low", "empty"})
    assert (marker in result.stdout) if marker else "lordchrist-slot-watch" not in result.stdout


@pytest.mark.parametrize(
    "payload,rc",
    [
        ("", 1),
        ("  ", 0),
        ("broken", 1),
        ("{} {}", 0),
        ("null", 0),
        ("{}", 1),
        ('{"lanes":{}}', 0),
        ('{"status":"snapshot_unavailable"}', 2),
    ],
)
def test_missing_report_is_not_a_slot_or_stock_warning(tmp_path, payload, rc):
    result = _run_sample_step(tmp_path, payload, rc)
    assert "Incomplete evidence" in result.stdout
    assert result.stdout.count("::warning") == 1
    assert "Check pending" not in result.stdout


def _run_sample_step(tmp_path, payload, rc):
    workflow = yaml.safe_load((watch.ROOT / ".github/workflows/lordchrist-release-backlog.yml").read_text())
    assert workflow["permissions"] == {"contents": "read", "actions": "read"}
    step = next(s for s in workflow["jobs"]["report"]["steps"] if "scripts.lordchrist_slot_watch" in s.get("run", ""))
    binary = tmp_path / "lordchrist-backlog-runtime/bin/python"
    binary.parent.mkdir(parents=True)
    binary.write_text(f"#!/bin/bash\necho '{payload}'\nexit {rc}\n")
    binary.chmod(0o700)
    return subprocess.run(
        ["bash", "-c", step["run"]],
        cwd=tmp_path,
        env={"RUNNER_TEMP": str(tmp_path), "GITHUB_STEP_SUMMARY": "summary", "PATH": "/usr/bin:/bin"},
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture(scope="module")
def stock_queue():
    return watch.build_attribution_spacing_v6_queue(watch.ROOT)


@pytest.mark.parametrize("remaining,level", [(0, "empty"), (1, "low"), (6, "low"), (7, "low"), (8, "above_threshold")])
@pytest.mark.parametrize("hour", [5, 7, 11, 18])
def test_stock_is_independent_of_window_and_skips(monkeypatch, stock_queue, remaining, level, hour):
    monkeypatch.setattr(watch, "build_attribution_spacing_v6_queue", lambda root: stock_queue)
    ledger = watch.quotes.initialize_ledger(stock_queue)
    for entry in list(ledger.entries.values())[remaining:]:
        entry.state = "skipped"
    _stub(monkeypatch, ledger, [])
    row = watch.observe("quote", SHA, NOW.replace(hour=hour))
    assert row["stock"] == {"status": level, "remaining": remaining}
    assert row["status"] == (
        {5: "not_due", 7: "grace", 11: "pending_without_receipt", 18: "expired_pending"}[hour]
        if remaining
        else "complete"
    )
    assert watch.needs_attention(row) == (remaining > 0 and hour >= 11)


@pytest.mark.parametrize(
    "change",
    [
        {"provider_effect": "not_dispatched"},
        {"provider_effect": "confirmed_absent"},
        {"workflow_run_id": "9"},
        {"attempted_at_utc": NOW.isoformat()},
        {},
    ],
)
def test_unresolved_tail_never_reports_usable_stock(monkeypatch, stock_queue, change):
    monkeypatch.setattr(watch, "build_attribution_spacing_v6_queue", lambda root: stock_queue)
    doc = watch.quotes.initialize_ledger(stock_queue).model_dump(mode="json")
    tail = list(doc["entries"].values())[-1]
    if change:
        tail.update(change)
    else:
        del tail["intent_id"]
    monkeypatch.setattr(watch, "_get", lambda path: json.dumps(doc))
    row = watch.observe("quote", SHA, NOW.replace(hour=5))
    assert row["status"] == "not_due" and row["stock"] == {"status": "unknown"}
    assert watch.incomplete(row)


def test_failed_last_card_is_not_an_empty_release(monkeypatch, stock_queue):
    monkeypatch.setattr(watch, "build_attribution_spacing_v6_queue", lambda root: stock_queue)
    ledger = watch.quotes.initialize_ledger(stock_queue)
    for entry in ledger.entries.values():
        entry.state = "skipped"
    tail = list(ledger.entries.values())[-1]
    tail.state = "failed"
    tail.provider_effect = "confirmed_absent"
    _stub(monkeypatch, ledger, [])
    assert watch.observe("quote", SHA, NOW) == {"status": "blocked", "stock": {"status": "unknown"}}


@pytest.mark.parametrize("lane,end_hour", [("quiz", 16), ("quote", 18)])
@pytest.mark.parametrize("inventory", ["empty", "success", "incomplete"])
def test_expiry_metric_follows_exact_slot_boundary(monkeypatch, quiz, stock_queue, lane, end_hour, inventory):
    monkeypatch.setattr(watch, "build_attribution_spacing_v6_queue", lambda root: stock_queue)
    ledger = quiz if lane == "quiz" else watch.quotes.initialize_ledger(stock_queue)
    name, wid = watch.WORKFLOWS[lane]
    rows = [_run(workflow_id=wid, path=f".github/workflows/{name}")] if inventory == "success" else []
    _stub(monkeypatch, ledger, rows, 1 if inventory == "incomplete" else None)
    deadline = NOW.replace(hour=end_hour)
    for offset in (-1, 0, 1):
        now = deadline + timedelta(microseconds=offset)
        result = watch.observe(lane, SHA, now)
        assert result["status"] == ("expired_pending" if offset >= 0 else "pending_without_receipt")
        report = {"observed_at": now.isoformat(), "lanes": {lane: result}}
        lines = metrics.render(report).splitlines()
        assert f'vcm_slot_attention_required{{lane="{lane}"}} 1' in lines
        assert f'vcm_slot_expired_pending{{lane="{lane}"}} {int(offset >= 0)}' in lines
        assert f'vcm_slot_evidence_unknown{{lane="{lane}"}} {int(inventory == "incomplete")}' in lines


def _receipts(quiz):
    release = watch.load_release(watch.ROOT / "content/telegram/lordchrist" / f"{watch.QUIZ}-runtime.json")
    for i, item in enumerate(release.items):
        if i in (0, 5):
            continue
        quiz.entries[item.publication_id] = quiz.entries[item.publication_id].model_copy(
            update={
                "state": "published",
                "provider_effect": "verified",
                "intent_id": f"test-unique-intent-{i}",
                "dispatch_mode": "scheduled",
                "workflow_run_id": str(100 + i),
                "workflow_run_attempt": "1",
                "github_sha": SHA,
                "github_workflow_sha": SHA,
                "attempted_at_utc": item.scheduled_at,
                "published_at_utc": item.scheduled_at,
                "message_id": 100 + i,
                "message_url": f"https://t.me/lordchrist/{100 + i}",
                "actual_chat_id": release.chat_id,
                "actual_chat_username": "lordchrist",
                "bot_id": release.bot_id,
                "bot_username": release.bot_username,
                "last_error": None,
            }
        )


@pytest.mark.parametrize("day,status", [(15, "published"), (16, "complete")])
def test_misses_survive_success_and_calendar_end(monkeypatch, quiz, day, status):
    _receipts(quiz)
    _stub(monkeypatch, quiz, [])
    now = NOW.replace(day=day)
    row = watch.observe("quiz", SHA, now)
    assert row["status"] == status and not watch.needs_attention(row)
    items = row["recovery"]["items"]
    assert [i["publication_id"] for i in items] == [
        "lordchrist-quiz-s04-melchizedek-greater",
        "lordchrist-quiz-s04-one-sacrifice",
    ]
    for i, d in zip(items, (1, 11), strict=True):
        assert i["reason"] == "expired_before_dispatch" and i["next_action"] == "review_missed_slot"
        assert i["deadline"] == f"2026-12-{d:02d}T19:00:00+03:00"
        assert i["overdue_seconds"] == (now - NOW.replace(day=d, hour=16)).total_seconds()
    report = {"observed_at": now.isoformat(), "lanes": {"quote": {"status": "complete"}, "quiz": row}}
    monkeypatch.setattr(watch, "sample", lambda: report)
    assert watch.main() == 1
    text = metrics.render(report)
    assert 'vcm_slot_recovery_open{lane="quiz"} 2\n' in text and "melchizedek" not in text
    assert 'vcm_slot_attention_required{lane="quiz"} 0' in text


@pytest.mark.parametrize("change", ["attempt", "missing", "error", "tail"])
def test_incomplete_history_never_becomes_no_effect(monkeypatch, quiz, change):
    doc = quiz.model_dump(mode="json")
    rows = list(doc["entries"].values())
    if change == "attempt":
        rows[0]["workflow_run_id"] = "123"
    elif change == "missing":
        del rows[0]["provider_effect"]
    elif change == "error":
        rows[0]["last_error"] = "private error before dispatch"
    else:
        rows[-1]["provider_effect"] = "confirmed_absent"
    monkeypatch.setattr(watch, "_get", lambda path: json.dumps(doc))
    monkeypatch.setattr(watch, "_created_runs", lambda *args: [])
    row = watch.observe("quiz", SHA, NOW)
    assert watch.incomplete(row) and "private error" not in str(row)
    assert row["recovery"]["items"][-1 if change == "tail" else 0]["next_action"] == "reconcile_first"
    monkeypatch.setattr(watch, "sample", lambda: {"lanes": {"quiz": row, "quote": {"status": "complete"}}})
    assert watch.main() == 2


def test_deadline_and_unknown_inventory_preserve_misses(monkeypatch, quiz):
    _stub(monkeypatch, quiz, [], 1)
    before = watch.observe("quiz", SHA, NOW.replace(hour=15, minute=59))
    after = watch.observe("quiz", SHA, NOW.replace(hour=16))
    assert len(before["recovery"]["items"]) == 6
    assert after["coverage"] == "unknown" and after["status"] == "expired_pending"
    assert len(after["recovery"]["items"]) == 7
    last = after["recovery"]["items"][-1]
    assert last["reason"] == "expired_pending" and last["overdue_seconds"] == 0


def test_pinned_successor_preserves_skips_but_is_not_live(quiz):
    release = watch.load_release(watch.ROOT / "content/telegram/lordchrist" / f"{watch.QUIZ}-v2-runtime.json")
    new = quiz.model_copy(deep=True, update={"release_id": release.release_id, "release_digest": release.digest})
    for item in release.items:
        row = new.entries[item.publication_id]
        if row.state == "pending":
            row.provider_payload_sha256 = item.payload.provider_payload_sha256
    row = watch._quiz_slot(new.model_dump(mode="json"), NOW)
    assert row["status"] == "unknown" and watch.incomplete(row)
    assert row["recovery"]["items"] == watch._quiz_slot(quiz.model_dump(mode="json"), NOW)["recovery"]["items"]
    new.release_digest = quiz.release_digest
    with pytest.raises(ValueError, match="ledger identity"):
        watch._quiz_slot(new.model_dump(mode="json"), NOW)


def test_empty_history_is_not_missing_evidence(monkeypatch):
    release = watch.load_release(watch.ROOT / "content/telegram/lordchrist" / f"{watch.QUIZ}-runtime.json")
    ledger = watch.generic.initialize_ledger(release)
    _stub(monkeypatch, ledger, [])
    now = NOW.replace(day=1, hour=9)
    row = watch.observe("quiz", SHA, now)
    assert row["recovery"]["items"] == [] and row["status"] == "not_due"
    report = {"observed_at": now.isoformat(), "lanes": {"quiz": row}}
    assert 'vcm_slot_recovery_open{lane="quiz"} 0\n' in metrics.render(report)
    ledger.entries.popitem()
    with pytest.raises(ValueError, match="coverage"):
        watch.observe("quiz", SHA, now)
    report["lanes"]["quiz"] = {"status": "unknown"}
    assert "vcm_slot_recovery_open" not in metrics.render(report)


def test_unknown_effect_keeps_other_skips_visible(monkeypatch, quiz):
    _receipts(quiz)
    row = list(quiz.entries.values())[-1]
    row.state = "unknown"
    row.provider_effect = "may_exist"
    row.published_at_utc = row.message_id = row.message_url = None
    _stub(monkeypatch, quiz, [])
    result = watch.observe("quiz", SHA, NOW.replace(day=16))
    assert result["status"] == "blocked" and watch.incomplete(result)
    assert [item["next_action"] for item in result["recovery"]["items"]] == [
        "review_missed_slot",
        "review_missed_slot",
        "reconcile_first",
    ]


@pytest.mark.parametrize("lane,end_hour", [("quote", 18), ("quiz", 16)])
@pytest.mark.parametrize("risk", ["no_creation", "run_unconfirmed", "coverage_unknown"])
def test_last_hour_is_sample_bound_and_unknown_is_not_absence(monkeypatch, quiz, stock_queue, lane, end_hour, risk):
    monkeypatch.setattr(watch, "build_attribution_spacing_v6_queue", lambda root: stock_queue)
    ledger = quiz if lane == "quiz" else watch.quotes.initialize_ledger(stock_queue)
    name, wid = watch.WORKFLOWS[lane]
    rows = [_run(workflow_id=wid, path=f".github/workflows/{name}")] if risk == "run_unconfirmed" else []
    _stub(monkeypatch, ledger, rows, 1 if risk == "coverage_unknown" else None)
    end = NOW.replace(hour=end_hour)
    for remaining, active in [(3600.000001, False), (3600, True), (900, True), (0.000001, True), (0, False)]:
        now = end - timedelta(seconds=remaining)
        slot = watch.observe(lane, SHA, now)
        assert slot.get("last_hour_risk") == (risk if active else None)
        assert watch.needs_attention(slot)
        assert watch.incomplete(slot) == (risk == "coverage_unknown")
        assert slot.get("run_ids") == ({"no_creation": [], "run_unconfirmed": [42]}.get(risk))
        if lane == "quiz":
            assert len(slot["recovery"]["items"]) == (6 if remaining else 7)
        else:
            assert slot["stock"]["remaining"] == 30
        lines = metrics.render({"observed_at": now.isoformat(), "lanes": {lane: slot}}).splitlines()
        raised = [line for line in lines if line.startswith("vcm_slot_last_hour_") and line.endswith(" 1")]
        assert raised == ([f'vcm_slot_last_hour_{risk}{{lane="{lane}"}} 1'] if active else [])
        assert f'vcm_slot_expired_pending{{lane="{lane}"}} {int(not remaining)}' in lines


def test_a_delivered_slot_never_reports_a_last_hour_risk(monkeypatch, quiz) -> None:
    """The last-hour gauges describe a *bound pending* slot, not a finished one.

    `observe` returns early when the slot already carries a status; if that ever stopped
    being true, a delivered slot would be reported as `no_creation_observed` in its final
    hour. Pin it by making the run-history lookup explode: a slot with a receipt must not
    consult it at all.
    """

    def forbidden(*args, **kwargs):
        raise AssertionError("run history must not be consulted for a delivered slot")

    monkeypatch.setattr(watch, "_created_runs", forbidden)
    _receipts(quiz)
    _stub(monkeypatch, quiz, [])

    # The 2026-12-16 Quiz slot closes at 16:00 MSK (13:00 UTC); 12:30 UTC is inside
    # the last hour, where a pending slot would be reported as a risk.
    inside_last_hour = NOW + timedelta(days=3, minutes=90)
    assert inside_last_hour.hour == 12
    row = watch.observe("quiz", SHA, inside_last_hour)
    assert row["status"] == "complete"
    assert "last_hour_risk" not in row and "coverage" not in row
    lines = metrics.render({"observed_at": inside_last_hour.isoformat(), "lanes": {"quiz": row}}).splitlines()
    # The gauges always exist (absent = 0); none of them may be raised for a finished slot.
    raised = [line for line in lines if line.startswith("vcm_slot_last_hour_") and line.endswith(" 1")]
    assert raised == []


def test_active_series05_slot_watch_observes_live_window_and_receipt(monkeypatch) -> None:
    monkeypatch.setattr(watch, "_active_quiz_series_id", ACTIVE_QUIZ_SERIES_ID)
    assert watch._active_quiz_series_id() == "lordchrist-quiz-series-05"

    release = watch.load_release(
        watch.ROOT / "content/telegram/lordchrist/quiz/lordchrist-quiz-series-05-v2-runtime.json"
    )
    ledger = watch.generic.initialize_ledger(release)

    def get(path: str) -> str:
        if path.startswith("contents/"):
            assert path == f"contents/content/telegram/lordchrist/quiz/lordchrist-quiz-series-05-ledger.json?ref={SHA}"
            return ledger.model_dump_json()
        return json.dumps({"workflow_runs": [], "total_count": 0})

    monkeypatch.setattr(watch, "_get", get)

    before_slot1 = datetime(2026, 12, 22, 11, 0, tzinfo=UTC)
    row_early = watch.observe("quiz", SHA, before_slot1)
    assert row_early["publication_id"] == "lordchrist-quiz-s05-matthew1-missing-kings"
    assert row_early["status"] == "not_due"

    inside_last_hour = datetime(2026, 12, 22, 17, 15, tzinfo=UTC)
    row_risk = watch.observe("quiz", SHA, inside_last_hour)
    assert row_risk["publication_id"] == "lordchrist-quiz-s05-matthew1-missing-kings"
    assert row_risk["status"] == "pending_without_receipt"
    assert row_risk["last_hour_risk"] == "no_creation"

    # Once slot #1 is published, slot_watch reports published on 2026-12-22 and advances to slot #2 on 2026-12-23.
    first_entry = ledger.entries["lordchrist-quiz-s05-matthew1-missing-kings"]
    first_entry.state = "published"
    first_entry.provider_effect = "verified"
    first_entry.intent_id = "protected-git-v1-" + "0" * 32
    first_entry.dispatch_mode = "manual"
    first_entry.workflow_run_id = "9001"
    first_entry.workflow_run_attempt = "1"
    first_entry.github_sha = SHA
    first_entry.github_workflow_sha = SHA
    first_entry.attempted_at_utc = datetime(2026, 12, 22, 12, 17, tzinfo=UTC)
    first_entry.published_at_utc = datetime(2026, 12, 22, 12, 18, tzinfo=UTC)
    first_entry.message_id = 1700
    first_entry.message_url = "https://t.me/lordchrist/1700"
    first_entry.actual_chat_id = release.chat_id
    first_entry.actual_chat_username = "lordchrist"
    first_entry.bot_id = release.bot_id
    first_entry.bot_username = release.bot_username

    row_done = watch.observe("quiz", SHA, inside_last_hour)
    assert row_done["status"] == "published"
    assert row_done["publication_id"] == "lordchrist-quiz-s05-matthew1-missing-kings"

    next_day = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
    row_slot2 = watch.observe("quiz", SHA, next_day)
    assert row_slot2["publication_id"] == release.items[1].publication_id
    assert row_slot2["status"] == "grace"


def test_slot_watch_advances_to_bound_protected_quiz_only_after_terminal_main(monkeypatch):
    monkeypatch.setattr(watch, "_active_quiz_series_id", ACTIVE_QUIZ_SERIES_ID)
    directory = watch.ROOT / watch.DIRECTORY / "quiz"
    now = datetime(2027, 1, 1, 4, tzinfo=UTC)
    first, second = [
        watch.load_release(directory / f"lordchrist-quiz-series-{v}-runtime.json") for v in ("05-v2", "06")
    ]

    # Model the protected records as data. The observer never opens a ledger
    # through the publisher, including when S06 needs sequential admission.
    def snapshot(release):
        return watch.generic.GenericPublicationLedger(
            schema_name="video-channel-manager.telegram-generic-publication-ledger",
            schema_version=1,
            release_digest=release.digest,
            release_id=release.release_id,
            project_key=release.project_key,
            channel_username=release.channel_username,
            profile_sha256=release.profile_sha256,
            entries={
                item.publication_id: watch.generic.GenericLedgerEntry(
                    publication_id=item.publication_id,
                    provider_payload_sha256=item.payload.provider_payload_sha256,
                )
                for item in release.items
            },
        )

    old, active = snapshot(first), snapshot(second)
    monkeypatch.setattr(watch.generic, "initialize_ledger", lambda *_a, **_kw: pytest.fail("unexpected writer"))
    pointer = json.loads((directory / "active-series.json").read_text(encoding="utf-8"))
    pointer.update(series_id="lordchrist-quiz-series-06", release_digest=active.release_digest)

    def get(path):
        assert SHA in path
        if path.startswith("git/trees/"):
            return json.dumps(
                {
                    "truncated": False,
                    "tree": [
                        {
                            "path": str((watch.DIRECTORY / "quiz/active-series.json").as_posix()),
                            "mode": "100644",
                            "type": "blob",
                        }
                    ],
                }
            )
        if "active-series" in path:
            return json.dumps(pointer)
        return old.model_dump_json() if "05-ledger" in path else active.model_dump_json()

    monkeypatch.setattr(watch, "_get", get)
    monkeypatch.setattr(watch, "_created_runs", lambda *_a: [])
    before = watch.observe("quiz", SHA, now)
    assert before["publication_id"] == first.items[0].publication_id
    assert before["status"] == "expired_pending"
    watch.generic.skip_expired_pending(first, old, now=now)
    result = watch.observe("quiz", SHA, now)
    assert result["release_id"] == second.release_id
    assert result["publication_id"] == second.items[0].publication_id
    assert result["status"] == "not_due"
    pointer["release_digest"] = first.digest
    with pytest.raises(ValueError, match="activation digest"):
        watch.observe("quiz", SHA, now)
    old.release_digest = second.digest
    with pytest.raises(ValueError, match="main quiz"):
        watch.observe("quiz", SHA, now)


@pytest.mark.parametrize(
    "tree",
    [
        [],
        {"truncated": True, "tree": []},
        {"truncated": False, "tree": [{"path": "content/telegram/lordchrist/bad", "mode": "120000", "type": "blob"}]},
    ],
)
def test_slot_watch_rejects_incomplete_state_tree(tree, monkeypatch):
    monkeypatch.setattr(watch, "_get", lambda path: json.dumps(tree))
    with pytest.raises(ValueError):
        watch._state_files(SHA)
