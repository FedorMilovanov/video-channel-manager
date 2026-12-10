"""Read-only, exact-state successor planning; no real provider or state writes."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from video_channel_manager import lordchrist_quiz as quiz
from video_channel_manager.telegram_editorial_hold import EditorialExecutionHold, require_execution_not_held
from video_channel_manager.telegram_release_review import authorize_release_candidate
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_target_binding import load_target_binding
from video_channel_manager.telegram_multichannel_state import (
    GenericLedgerEntry,
    initialize_ledger,
    verify_ledger_against_release,
)
from video_channel_manager.telegram_multichannel_transport import GenericTrainerQuizPayload

NOW = datetime(2026, 12, 10, 10, tzinfo=UTC)
SERIES = "lordchrist-quiz-series-04"


def _snapshot():
    release = quiz.load_quiz_release(quiz.series_runtime_path(SERIES))
    ledger = initialize_ledger(release)
    first = ledger.entries[release.items[0].publication_id]
    first.state = "skipped"
    first.last_error = "synthetic expired slot"
    for index, item in enumerate(release.items[1:5], start=1):
        entry = ledger.entries[item.publication_id]
        message_id = 1000 + index
        ledger.entries[item.publication_id] = GenericLedgerEntry.model_validate(
            {
                **entry.model_dump(),
                "state": "published",
                "provider_effect": "verified",
                "intent_id": f"synthetic-intent-{index}",
                "dispatch_mode": "scheduled",
                "workflow_run_id": str(index),
                "workflow_run_attempt": "1",
                "github_sha": "1" * 40,
                "github_workflow_sha": "2" * 40,
                "attempted_at_utc": item.scheduled_at,
                "published_at_utc": item.scheduled_at,
                "message_id": message_id,
                "message_url": f"https://t.me/lordchrist/{message_id}",
                "actual_chat_id": release.chat_id,
                "actual_chat_username": "lordchrist",
                "bot_id": release.bot_id,
                "bot_username": release.bot_username,
            }
        )
    return release, ledger


def _digest(raw):
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def _preview(ledger, *, as_of=NOW):
    raw = ledger.model_dump_json().encode()
    return quiz.preview_series04_trainer_successor(raw, expected_ledger_sha256=_digest(raw), as_of=as_of)


def test_preview_preserves_history_and_never_grants_authority():
    old, ledger = _snapshot()
    before = ledger.model_dump_json()
    candidate, projected = _preview(ledger)
    assert ledger.model_dump_json() == before
    assert candidate.release_id == f"{SERIES}-v2" and not candidate.release_authorized
    assert candidate.candidate_digest() == "sha256:6850fd53a5f8135f6cb69e2e51d227c10bc7bca96b063dff1ee39b87c5728063"
    assert candidate.items[:5] == old.items[:5]
    for previous, current in zip(old.items, candidate.items, strict=True):
        entry = ledger.entries[previous.publication_id]
        result = projected.entries[previous.publication_id]
        assert (current.publication_id, current.scheduled_at, current.sequence) == (
            previous.publication_id,
            previous.scheduled_at,
            previous.sequence,
        )
        if entry.state != "pending":
            assert result == entry
            assert result is not entry
        else:
            assert isinstance(current.payload, GenericTrainerQuizPayload)
            assert current.payload.question == previous.payload.question
            assert current.payload.options == previous.payload.options
            assert current.payload.correct_option_ids == previous.payload.correct_option_ids
            assert result.state == "pending" and result.provider_effect == "impossible"
            assert result.provider_payload_sha256 != entry.provider_payload_sha256
            assert result.provider_payload_sha256 == current.payload.provider_payload_sha256
    verify_ledger_against_release(projected, candidate)
    with pytest.raises(EditorialExecutionHold):
        require_execution_not_held(candidate)
    with pytest.raises(EditorialExecutionHold):
        initialize_ledger(candidate)
    verify_ledger_against_release(ledger, old)


def test_preview_requires_exact_snapshot_and_aware_time():
    _, ledger = _snapshot()
    raw = ledger.model_dump_json().encode()
    with pytest.raises(ValueError, match="snapshot changed"):
        quiz.preview_series04_trainer_successor(raw + b"\n", expected_ledger_sha256=_digest(raw), as_of=NOW)
    with pytest.raises(ValueError, match="timezone-aware"):
        _preview(ledger, as_of=NOW.replace(tzinfo=None))


def test_preview_rejects_due_slot():
    old, ledger = _snapshot()
    with pytest.raises(ValueError, match="already due"):
        _preview(ledger, as_of=old.items[-3].scheduled_at)


@pytest.mark.parametrize("effect", ["not_dispatched", "confirmed_absent"])
def test_preview_rejects_nonpristine_pending(effect):
    old, ledger = _snapshot()
    ledger.entries[old.items[-3].publication_id].provider_effect = effect
    with pytest.raises(ValueError, match="not pristine"):
        _preview(ledger)


def test_preview_rejects_ambiguous_intent():
    old, ledger = _snapshot()
    published = ledger.entries[old.items[1].publication_id]
    pending = old.items[-3]
    ledger.entries[pending.publication_id] = GenericLedgerEntry.model_validate(
        {
            **published.model_dump(),
            "publication_id": pending.publication_id,
            "provider_payload_sha256": pending.payload.provider_payload_sha256,
            "intent_id": "synthetic-unknown-intent",
            "state": "unknown",
            "provider_effect": "may_exist",
            "message_id": None,
            "message_url": None,
            "published_at_utc": None,
        }
    )
    with pytest.raises(ValueError, match="terminal prefix"):
        _preview(ledger)


def test_preview_rejects_terminal_after_pending():
    old, ledger = _snapshot()
    ledger.entries[old.items[-1].publication_id].state = "skipped"
    with pytest.raises(ValueError, match="terminal prefix"):
        _preview(ledger)


def test_preview_rejects_wrong_channel_receipt():
    old, ledger = _snapshot()
    ledger.entries[old.items[1].publication_id].actual_chat_id = -123
    with pytest.raises(ValueError, match="receipt identity differs"):
        _preview(ledger)


def test_preview_rejects_skipped_with_dispatch_evidence():
    old, ledger = _snapshot()
    ledger.entries[old.items[0].publication_id].workflow_run_id = "123"
    with pytest.raises(ValueError, match="unexpected dispatch evidence"):
        _preview(ledger)


def test_preview_rejects_no_pending_slots():
    old, ledger = _snapshot()
    for item in old.items[-3:]:
        ledger.entries[item.publication_id].state = "skipped"
    with pytest.raises(ValueError, match="no untouched future slots"):
        _preview(ledger, as_of=old.items[-1].scheduled_at + timedelta(days=1))


def test_preview_cli_does_not_write_state(tmp_path, capsys):
    _, ledger = _snapshot()
    raw = ledger.model_dump_json().encode()
    path = tmp_path / "snapshot.json"
    path.write_bytes(raw)
    assert (
        quiz.main(
            [
                "preview-series04-trainer-successor",
                "--ledger",
                str(path),
                "--expected-ledger-sha256",
                _digest(raw),
                "--as-of",
                NOW.isoformat(),
            ]
        )
        == 0
    )
    preview = json.loads(capsys.readouterr().out)
    assert preview["preview_only"] is True
    assert preview["execution_authorized"] is False
    assert preview["source_ledger_sha256"] == _digest(raw)
    assert preview["candidate"]["release_authorized"] is False
    assert path.read_bytes() == raw
    assert list(tmp_path.iterdir()) == [path]


def test_cutover_requires_exact_separate_authority_and_keeps_v1_until_success(tmp_path, monkeypatch):
    old, ledger = _snapshot()
    raw = ledger.model_dump_json().encode()
    ledger_path = tmp_path / quiz.series_ledger_relative_path(SERIES)
    ledger_path.parent.mkdir(parents=True)
    ledger_path.write_bytes(raw)
    candidate, _ = _preview(ledger)
    confirm = f"ACTIVATE-TRAINER:@lordchrist:{candidate.candidate_digest()}:{_digest(raw)}"
    successor_path = tmp_path / "successor.json"
    monkeypatch.setattr(quiz, "series04_trainer_successor_path", lambda: successor_path)

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    monkeypatch.setattr(quiz, "datetime", FrozenDateTime)
    assert quiz.select_series04_runtime(tmp_path) == quiz.series_runtime_path(SERIES)
    with pytest.raises(ValueError, match="confirmation required"):
        quiz.activate_series04_trainer_successor(tmp_path, confirm="ACTIVATE")
    with pytest.raises(ValueError, match="snapshot changed"):
        quiz.activate_series04_trainer_successor(tmp_path, confirm=confirm[:-1] + ("1" if confirm[-1] == "0" else "0"))
    with pytest.raises(ValueError, match="invalid lordchrist quiz release"):
        quiz.activate_series04_trainer_successor(tmp_path, confirm=confirm)
    successor_path.write_text(candidate.model_dump_json(), encoding="utf-8")
    with pytest.raises(ValueError, match="not separately authorized"):
        quiz.activate_series04_trainer_successor(tmp_path, confirm=confirm)
    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)
    approved = authorize_release_candidate(
        candidate,
        profile=profile,
        binding=binding,
        expected_candidate_sha256=candidate.candidate_digest(),
        reviewed_by="synthetic test only",
        reviewed_at=NOW,
    )
    successor_path.write_text(approved.model_dump_json(), encoding="utf-8")
    with pytest.raises(EditorialExecutionHold):
        quiz.activate_series04_trainer_successor(tmp_path, confirm=confirm)
    assert ledger_path.read_bytes() == raw
    assert quiz.select_series04_runtime(tmp_path) == quiz.series_runtime_path(SERIES)

    # Simulate the separately granted exact release authority, not a production bypass.
    def fixture_gate(release):
        if release != approved:
            require_execution_not_held(release)

    monkeypatch.setattr(quiz, "require_execution_not_held", fixture_gate)
    migrated = quiz.activate_series04_trainer_successor(tmp_path, confirm=confirm)
    assert migrated.release_id == approved.release_id
    assert migrated.release_digest == approved.digest
    assert migrated.entries[old.items[1].publication_id] == ledger.entries[old.items[1].publication_id]
    assert quiz.select_series04_runtime(tmp_path) == successor_path
    assert quiz.series_state_check(SERIES, tmp_path) == {"skipped": 1, "published": 4, "pending": 3}
    after = ledger_path.read_bytes()
    with pytest.raises(ValueError, match="snapshot changed"):
        quiz.activate_series04_trainer_successor(tmp_path, confirm=confirm)
    assert ledger_path.read_bytes() == after


def test_cutover_is_same_writer_no_provider_and_selection_is_ledger_bound():
    root = Path(__file__).resolve().parents[1]
    workflow = yaml.safe_load(
        (root / ".github/workflows/lordchrist-quiz-series-04-poster.yml").read_text(encoding="utf-8")
    )
    assert set(workflow["jobs"]) == {"scheduled-admission", "exact-control-plane"}
    admission = workflow["jobs"]["scheduled-admission"]
    writer = workflow["jobs"]["exact-control-plane"]
    assert writer["concurrency"]["group"] == "lordchrist-telegram-publisher"
    assert "select-series04-runtime" in json.dumps(admission)
    gate = next(step for step in writer["steps"] if step.get("id") == "gate")
    assert "select-series04-runtime" in gate["run"]
    cutover = next(
        step for step in writer["steps"] if step.get("name", "").startswith("Activate separately authorized")
    )
    assert cutover["if"] == "steps.gate.outputs.operation == 'activate-trainer-successor'"
    assert "secrets." not in json.dumps(cutover)
    assert "send-once" not in cutover["run"]
    assert cutover["run"].count("ls-remote") == 3
    assert cutover["run"].count("commits/main") == 2
    assert 'git -C "$STATE_DIR" push origin' in cutover["run"]
    assert "--force" not in cutover["run"]
    assert "activate-trainer-successor" in next(
        step["if"] for step in writer["steps"] if step.get("name", "").startswith("Require exact current-main CI")
    )
