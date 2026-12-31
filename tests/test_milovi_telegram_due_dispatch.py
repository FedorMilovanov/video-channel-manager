from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

import video_channel_manager.milovi_telegram_due_dispatch as due

WORKFLOW = Path(".github/workflows/milovi-telegram-exact-due-20261107.yml")


def _state() -> tuple[dict, dict]:
    index = {
        "project_key": "milovi-cake",
        "channel_username": "@MiloviCake",
        "entries": {
            due.PUBLICATION_ID: {
                "release_candidate_sha256": due.EXPECTED_CANDIDATE_DIGEST,
                "provider_payload_sha256": due.EXPECTED_PAYLOAD_SHA256,
                "state": "pending",
                "provider_effect": "impossible",
                "intent_id": None,
                "message_id": None,
            }
        },
    }
    ledger = {
        "release_id": due.PUBLICATION_ID,
        "release_digest": due.EXPECTED_RELEASE_DIGEST,
        "entries": {
            due.PUBLICATION_ID: {
                "provider_payload_sha256": due.EXPECTED_PAYLOAD_SHA256,
                "state": "pending",
                "provider_effect": "impossible",
                "intent_id": None,
                "message_id": None,
            }
        },
    }
    return ledger, index


def test_exact_authorized_release_is_pinned_without_provider_access() -> None:
    due.require_exact_release()
    assert due.EXPECTED_RELEASE_DIGEST.startswith("sha256:")
    assert due.EXPECTED_MEDIA_SHA256 == ("sha256:3b680fe94b5007daea9860eeaf16159abf17712887fa3b1714511b48b84143d7")


def test_manual_test_event_is_permanently_provider_inert() -> None:
    ledger, index = _state()
    assert due.dispatch_decision(ledger, index, event="workflow_dispatch", now=due.SLOT_UTC) is False


def test_schedule_only_dispatches_inside_exact_window() -> None:
    ledger, index = _state()
    assert due.dispatch_decision(ledger, index, event="schedule", now=due.SLOT_UTC + timedelta(minutes=7)) is True
    for now in (due.SLOT_UTC - timedelta(seconds=1), due.EXPIRY_UTC):
        with pytest.raises(ValueError, match="window is not open"):
            due.dispatch_decision(ledger, index, event="schedule", now=now)


@pytest.mark.parametrize("bad", ["unknown", "dispatching", "failed", "skipped"])
def test_no_unverified_or_started_state_can_dispatch(bad: str) -> None:
    ledger, index = _state()
    ledger["entries"][due.PUBLICATION_ID]["state"] = bad
    with pytest.raises(ValueError, match="unknown effect"):
        due.dispatch_decision(ledger, index, event="schedule", now=due.SLOT_UTC + timedelta(minutes=7))


def test_existing_verified_provider_receipt_is_idempotent() -> None:
    ledger, index = _state()
    for entry in (
        ledger["entries"][due.PUBLICATION_ID],
        index["entries"][due.PUBLICATION_ID],
    ):
        entry["state"] = "published"
        entry["provider_effect"] = "verified"
        entry["message_id"] = 27
    assert due.dispatch_decision(ledger, index, event="schedule", now=due.SLOT_UTC + timedelta(minutes=10)) is False


def test_inconsistent_receipt_refuses_dispatch() -> None:
    ledger, index = _state()
    entry = ledger["entries"][due.PUBLICATION_ID]
    entry["state"] = "published"
    entry["provider_effect"] = "verified"
    entry["message_id"] = 27
    with pytest.raises(ValueError, match="no exact confirmed Telegram receipt"):
        due.dispatch_decision(ledger, index, event="schedule", now=due.SLOT_UTC + timedelta(minutes=7))


def test_state_hash_change_refuses_dispatch() -> None:
    ledger, index = _state()
    index["entries"][due.PUBLICATION_ID]["provider_payload_sha256"] = "sha256:" + "0" * 64
    with pytest.raises(ValueError, match="binding drifted"):
        due.dispatch_decision(ledger, index, event="schedule", now=due.SLOT_UTC + timedelta(minutes=7))


def test_consumed_nov7_one_shot_workflow_is_retired_not_replayable() -> None:
    """An expired owner window must not leave an executable annual cron behind."""
    assert not WORKFLOW.exists()


def test_due_dispatch_input_guards_state_object_and_cli_main(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger, index = _state()
    with pytest.raises(ValueError, match="accepts only schedule or manual"):
        due.dispatch_decision(ledger, index, event="push", now=due.SLOT_UTC)
    with pytest.raises(ValueError, match="timezone-aware"):
        due.dispatch_decision(ledger, index, event="workflow_dispatch", now=due.SLOT_UTC.replace(tzinfo=None))

    bad_ledger = {**ledger, "release_id": "other"}
    with pytest.raises(ValueError, match="not for exact authorized release"):
        due.dispatch_decision(bad_ledger, index, event="workflow_dispatch", now=due.SLOT_UTC)

    bad_index = {**index, "channel_username": "@WrongChannel"}
    with pytest.raises(ValueError, match="wrong Telegram channel"):
        due.dispatch_decision(ledger, bad_index, event="workflow_dispatch", now=due.SLOT_UTC)

    missing_index = {**index, "entries": {}}
    with pytest.raises(ValueError, match="missing from durable state"):
        due.dispatch_decision(ledger, missing_index, event="workflow_dispatch", now=due.SLOT_UTC)

    # _state_object rejects non-dict JSON and parses dict JSON.
    monkeypatch.setattr(
        due.subprocess,
        "run",
        lambda *a, **kw: type("Completed", (), {"stdout": "[]"})(),
    )
    with pytest.raises(ValueError, match="not an object"):
        due._state_object(due.LEDGER_PATH)

    def fake_git_show(cmd: list[str], **kw: object) -> object:
        spec = cmd[-1]
        payload = ledger if spec.endswith(due.LEDGER_PATH) else index
        return type("Completed", (), {"stdout": __import__("json").dumps(payload)})()

    monkeypatch.setattr(due.subprocess, "run", fake_git_show)
    out_file = tmp_path / "github-output.txt"
    monkeypatch.setattr(
        "sys.argv",
        ["milovi_telegram_due_dispatch", "--event", "workflow_dispatch", "--output", str(out_file)],
    )
    assert due.main() == 0
    assert out_file.read_text(encoding="utf-8") == "dispatch=false\n"
    printed = __import__("json").loads(capsys.readouterr().out)
    assert printed["should_dispatch"] is False
    assert printed["provider_write_performed"] is False


def test_due_dispatch_state_object_enforces_timeout_and_unique_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    def _timeout(*_a: object, **kw: object) -> object:
        assert kw.get("timeout") == 30
        raise subprocess.TimeoutExpired(["git", "show"], 30)

    monkeypatch.setattr(due.subprocess, "run", _timeout)
    with pytest.raises(ValueError, match="timed out"):
        due._state_object(due.LEDGER_PATH)

    monkeypatch.setattr(
        due.subprocess,
        "run",
        lambda *_a, **_kw: type("Completed", (), {"stdout": '{"a": 1, "a": 2}'})(),
    )
    with pytest.raises(ValueError, match="duplicate"):
        due._state_object(due.LEDGER_PATH)
