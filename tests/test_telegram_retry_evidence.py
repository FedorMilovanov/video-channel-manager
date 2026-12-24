"""Exercise real Git snapshots, V6 send and read-only admission with offline HTTP."""

import json
import runpy
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import yaml

from test_lordchrist_quote_v6_live_publisher import FIRST_ID, WORKFLOW, _prepared_v6_fault_fixture
from video_channel_manager.telegram_transport import TelegramApiError, _api_call


@pytest.mark.parametrize("delay,expected", [(75, 75), (True, None), ("75", None), (-1, None), (1.5, None)])
def test_transport_does_not_coerce_retry_after(delay, expected):
    def reply(request):
        return httpx.Response(429, json={"ok": False, "error_code": 429, "parameters": {"retry_after": delay}})

    with httpx.Client(transport=httpx.MockTransport(reply)) as client, pytest.raises(TelegramApiError) as error:
        _api_call(
            client, api_base="https://example.invalid", token="fixture", method="sendMessage", payload={}, mutation=True
        )
    assert error.value.provider_effect == "confirmed_absent"
    assert error.value.retry_after_seconds == expected
    assert error.value.rejection_code == (429 if expected is not None else None)


START = datetime(2026, 12, 12, 8, tzinfo=UTC)


def scheduled_failure(monkeypatch, tmp_path, *, connection=False, header=False):
    p, q, path, original = _prepared_v6_fault_fixture(monkeypatch, tmp_path)
    state = tmp_path / p.STATE_PATH
    directory = state / "content/telegram/lordchrist/dispatches/v6/777-1"
    ledger = p.load_ledger(path, q)
    entry = ledger.entries[FIRST_ID]
    entry.dispatch_mode = "scheduled"
    entry.scheduled_slot = "morning"
    entry.attempted_at_utc = START
    p.save_ledger(path, ledger)
    envelope = original.model_copy(
        update={
            "dispatch_mode": "scheduled",
            "scheduled_slot": "morning",
            "prepared_at_utc": START,
            "target": original.target.model_copy(update={"checked_at_utc": START}),
        }
    )
    (directory / "dispatch.json").write_text(envelope.model_dump_json(), encoding="utf-8")
    p._state_git(state, "commit", "-am", "Scheduled offline fixture")
    p._state_git(state, "push", "origin", "state/lordchrist-telegram")
    monkeypatch.setattr(p, "load_dispatch", lambda _: envelope)
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    monkeypatch.setenv("GITHUB_RUN_ID", "777")
    monkeypatch.setattr(p, "utc_now", lambda: START + timedelta(seconds=1))
    calls = []

    def reject(*args, **kwargs):
        calls.append(1)
        if connection:
            raise httpx.ConnectError("offline")
        return httpx.Response(
            429,
            headers={"Retry-After": "150"} if header else {},
            json={"ok": False, "error_code": 429, "parameters": {"retry_after": 75}},
        )

    monkeypatch.setattr(httpx.Client, "post", reject)
    assert p.send(tmp_path) == 6
    assert calls == [1]
    outcome = (tmp_path / ".runtime/lordchrist-v6-outcome.json").read_bytes()
    rejection = json.loads(outcome)["rejection"]
    if not header:
        assert rejection["observed_at_utc"] == (START + timedelta(seconds=1)).isoformat()
        assert rejection["payload_sha256"] == envelope.payload_sha256
    else:
        # Contradictory delay evidence must not produce retry evidence at all.
        assert rejection == {"code": None, "retryable": False, "retry_after_seconds": None}
    (directory / "outcome.json").write_bytes(outcome)
    p._state_git(state, "add", ".")
    p._state_git(state, "commit", "-m", "Durable simulated rejection")
    monkeypatch.setenv("GITHUB_RUN_ID", "888")
    monkeypatch.setattr(httpx.Client, "post", lambda *_a, **_kw: pytest.fail("second provider call"))
    ledger = p.load_ledger(path, q)
    assert ledger.entries[FIRST_ID].state == "failed"
    return p, q, path, directory, ledger


@pytest.mark.parametrize("connection,delay", [(False, 75), (True, 60)])
def test_admission_diagnostic_never_unlocks_writer(monkeypatch, tmp_path, connection, delay):
    p, q, path, _, ledger = scheduled_failure(monkeypatch, tmp_path, connection=connection)
    raw = path.read_bytes()
    step = next(
        s
        for s in yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["scheduled-admission"]["steps"]
        if s.get("id") == "admission"
    )
    script = tmp_path / "admission.py"
    script.write_text(step["run"].split("python - <<'PY'\n", 1)[1].split("\nPY", 1)[0], encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(p, "save_ledger", lambda *_: pytest.fail("unexpected ledger write"))
    for seconds, expected in [
        (delay, "WAIT"),
        (delay + 1, "REVIEW_DUE"),
        (36000, "RECONCILE_REQUIRED"),
        (86400, "RECONCILE_REQUIRED"),
    ]:
        now = START + timedelta(seconds=seconds)
        monkeypatch.setattr(p, "utc_now", lambda now=now: now)
        out, summary = tmp_path / f"output-{seconds}", tmp_path / f"summary-{seconds}"
        monkeypatch.setenv("GITHUB_OUTPUT", str(out))
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
        with pytest.raises(ValueError, match="reconcile without replay"):
            runpy.run_path(str(script))
        assert expected in summary.read_text(encoding="utf-8")
        assert out.read_text() == "requires_writer=false\n"
        assert path.read_bytes() == raw
        assert p.strict_next_post(q, ledger)[0] is None


def test_conflicting_http_header_requires_reconciliation(monkeypatch, tmp_path):
    p, q, _, _, ledger = scheduled_failure(monkeypatch, tmp_path, header=True)
    assert p.review_failed_retry(tmp_path, q, ledger, START + timedelta(minutes=5)).disposition == "RECONCILE_REQUIRED"


def test_reviewer_uses_committed_claim_and_strict_outcome(monkeypatch, tmp_path):
    p, q, path, directory, ledger = scheduled_failure(monkeypatch, tmp_path)
    state = tmp_path / p.STATE_PATH
    before = path.read_bytes()
    now = START + timedelta(minutes=5)
    outcome = directory / "outcome.json"
    raw = outcome.read_bytes()
    claim = directory / "claim.json"
    original = claim.read_bytes()
    for file, changed in [
        (outcome, raw.replace(b"{", b'{"state":"unknown",', 1)),
        (outcome, raw.replace(b'"retryable": true', b'"retryable": 1')),
        (outcome, raw.replace(b'"code": 429', b'"code": 400')),
        (claim, original.replace(b'"workflow_run_id":"777"', b'"workflow_run_id":"123"')),
    ]:
        file.write_bytes(changed)
        p._state_git(state, "commit", "-am", "Bad evidence")
        outcome.write_bytes(raw)
        claim.write_bytes(original)
        assert p.review_failed_retry(tmp_path, q, ledger, now).disposition == "RECONCILE_REQUIRED"
        assert path.read_bytes() == before
    p._state_git(state, "commit", "-am", "Restore evidence")
    assert p.review_failed_retry(tmp_path, q, ledger, now).disposition == "REVIEW_DUE"


def test_previous_committed_attempts_count_even_after_the_ledger_moves(monkeypatch, tmp_path):
    p, q, path, directory, ledger = scheduled_failure(monkeypatch, tmp_path)
    state = tmp_path / p.STATE_PATH
    before = path.read_bytes()
    now = START + timedelta(minutes=5)
    for prior in (1, 2):
        run = str(777 - prior)
        earlier = directory.parent / f"{run}-1"
        earlier.mkdir()
        intent = "protected-git-v1-" + str(prior) * 32
        for name in ("dispatch.json", "claim.json", "outcome.json"):
            data = json.loads((directory / name).read_bytes())
            data["intent_id"] = intent
            prepared = START - timedelta(minutes=prior * 2)
            if name == "outcome.json":
                data["run_id"] = run
                data["rejection"]["observed_at_utc"] = (prepared + timedelta(seconds=1)).isoformat()
            else:
                data["workflow_run_id"] = run
                data["prepared_at_utc"] = prepared.isoformat()
                data["target"]["checked_at_utc"] = prepared.isoformat()
            (earlier / name).write_text(json.dumps(data), encoding="utf-8")
        p._state_git(state, "add", ".")
        p._state_git(state, "commit", "-m", "Include earlier attempt")
        review = p.review_failed_retry(tmp_path, q, ledger, now)
        assert review.disposition == ("REVIEW_DUE" if prior == 1 else "RECONCILE_REQUIRED")
        if prior == 2:
            assert "budget exhausted" in review.reason
        assert path.read_bytes() == before
