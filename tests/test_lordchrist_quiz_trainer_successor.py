"""Read-only, exact-state successor planning; no real provider or state writes."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from video_channel_manager import lordchrist_quiz as quiz
from video_channel_manager.github_main_lineage import classify_main_lineage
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
    assert candidate.candidate_digest() == "sha256:e07cc896bfa19070a22dced16818158558f86a3622a3f4bda3befa94fa93e64f"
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
    with pytest.raises(ValueError, match="ledger effect differs from the exact channel"):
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


def test_cutover_requires_exact_separate_authority_and_keeps_v1_until_success(tmp_path, monkeypatch, capsys):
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
    assert (
        quiz.main(["activate-series04-trainer-successor", "--state-checkout", str(tmp_path), "--confirm", confirm]) == 0
    )
    assert json.loads(capsys.readouterr().out) == {"release_id": approved.release_id, "release_digest": approved.digest}
    migrated = quiz.load_ledger(ledger_path, approved)
    assert migrated.release_id == approved.release_id
    assert migrated.release_digest == approved.digest
    assert migrated.entries[old.items[1].publication_id] == ledger.entries[old.items[1].publication_id]
    assert quiz.select_series04_runtime(tmp_path) == successor_path
    assert quiz.main(["select-series04-runtime", "--state-checkout", str(tmp_path)]) == 0
    assert capsys.readouterr().out.strip() == str(successor_path)
    assert quiz.series_state_init(SERIES, tmp_path) == ledger_path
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
    assert "github_main_lineage" not in cutover["run"]
    assert cutover["run"].count("commits/main") == 2
    assert 'git -C "$STATE_DIR" push origin' in cutover["run"]
    assert "--force" not in cutover["run"]
    assert "activate-trainer-successor" in next(
        step["if"] for step in writer["steps"] if step.get("name", "").startswith("Require exact current-main CI")
    )


def test_select_runtime_rejects_unknown_ledger_identity(tmp_path):
    _, ledger = _snapshot()
    path = tmp_path / quiz.series_ledger_relative_path(SERIES)
    path.parent.mkdir(parents=True)
    raw = ledger.model_copy(update={"release_id": "unexpected-release"}).model_dump_json()
    path.write_text(raw, encoding="utf-8")
    with pytest.raises(ValueError, match="unexpected Series 04 ledger release identity"):
        quiz.select_series04_runtime(tmp_path)
    assert path.read_text(encoding="utf-8") == raw


def test_cutover_missing_ledger_and_wrong_candidate_fail_closed(tmp_path, monkeypatch):
    _, ledger = _snapshot()
    raw = ledger.model_dump_json().encode()
    candidate, _ = _preview(ledger)
    confirm = f"ACTIVATE-TRAINER:@lordchrist:{candidate.candidate_digest()}:{_digest(raw)}"
    with pytest.raises(ValueError, match="existing protected quiz ledger required"):
        quiz.activate_series04_trainer_successor(tmp_path, confirm=confirm)
    path = tmp_path / quiz.series_ledger_relative_path(SERIES)
    path.parent.mkdir(parents=True)
    path.write_bytes(raw)

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW

    monkeypatch.setattr(quiz, "datetime", FrozenDateTime)
    wrong = f"ACTIVATE-TRAINER:@lordchrist:sha256:{'0' * 64}:{_digest(raw)}"
    with pytest.raises(ValueError, match="candidate differs"):
        quiz.activate_series04_trainer_successor(tmp_path, confirm=wrong)
    assert path.read_bytes() == raw


def test_preview_rejects_duplicate_verified_receipt():
    old, ledger = _snapshot()
    first = ledger.entries[old.items[1].publication_id]
    second = ledger.entries[old.items[2].publication_id]
    second.message_id = first.message_id
    second.message_url = first.message_url
    with pytest.raises(ValueError, match="receipt identity differs"):
        _preview(ledger)


def test_preview_rejects_unexpected_original_digest(monkeypatch):
    old, ledger = _snapshot()
    series = quiz.load_quiz_series(quiz.series_spec_path(SERIES))
    original = quiz._load_series_bundle
    calls = 0

    def bundle(series_id):
        nonlocal calls
        calls += 1
        # The real original authorization validates first. The second load
        # simulates a conflicting immutable runtime appearing during preview.
        if calls < 3:
            return original(series_id)
        return series, old.model_copy(update={"reviewed_by": "conflicting runtime"})

    monkeypatch.setattr(quiz, "_load_series_bundle", bundle)
    with pytest.raises(ValueError, match="exact original Series 04 v1"):
        _preview(ledger)


@pytest.mark.parametrize("change", ["schedule", "terminal_payload"])
def test_preview_rejects_renderer_drift(monkeypatch, change):
    _old, ledger = _snapshot()
    original = quiz.build_series_candidate

    def build(profile, series, binding):
        rendered = original(profile, series, binding)
        if not any(spec.trainer_cta for spec in series.items):
            return rendered
        first = rendered.items[0]
        if change == "schedule":
            first = first.model_copy(update={"scheduled_at": first.scheduled_at - timedelta(minutes=1)})
        else:
            first = first.model_copy(update={"source_sha256": "sha256:" + "0" * 64})
        return rendered.model_copy(update={"items": (first, *rendered.items[1:])})

    monkeypatch.setattr(quiz, "build_series_candidate", build)
    with pytest.raises(ValueError, match=r"changed a publication identity or date|changed a terminal payload"):
        _preview(ledger)


def test_committed_candidate_and_exact_successor_admission(tmp_path, monkeypatch):
    from video_channel_manager import telegram_editorial_hold as hold

    old, ledger = _snapshot()
    expired = old.items[-3]
    ledger.entries[expired.publication_id] = ledger.entries[expired.publication_id].model_copy(
        update={"state": "skipped", "last_error": "synthetic expired slot"}
    )
    candidate, projected = _preview(ledger)
    assert candidate.candidate_digest() == "sha256:294352fae2d7e263ed36a2c15d533780fad6c2ae421fecb9083e4f7f261714e5"
    assert not candidate.items[-3].payload.model_dump(mode="json").get("explanation_entities")
    assert all(item.payload.model_dump(mode="json").get("explanation_entities") for item in candidate.items[-2:])
    assert {
        state: sum(entry.state == state for entry in projected.entries.values())
        for state in ("published", "skipped", "pending")
    } == {"published": 4, "skipped": 2, "pending": 2}
    path = quiz.series04_trainer_successor_path()
    committed = quiz.load_quiz_release(path)
    assert committed == candidate
    assert not committed.release_authorized
    assert hold._load_authorized_series04_successor() is None
    with pytest.raises(EditorialExecutionHold):
        hold.require_execution_not_held(committed)

    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)
    approved = authorize_release_candidate(
        candidate,
        profile=profile,
        binding=binding,
        expected_candidate_sha256=candidate.candidate_digest(),
        reviewed_by="synthetic exact authority test only",
        reviewed_at=NOW,
    )
    fixture_path = tmp_path / "successor.json"
    monkeypatch.setattr(quiz, "series04_trainer_successor_path", lambda: fixture_path)
    fixture_path.write_text(approved.model_dump_json(), encoding="utf-8")
    # Signing a local file does not establish authority.
    with pytest.raises(EditorialExecutionHold):
        hold.require_execution_not_held(approved)
    monkeypatch.setattr(hold, "SERIES04_SUCCESSOR_AUTHORIZED_DIGEST", approved.digest)
    assert hold._load_authorized_series04_successor() == approved
    hold.require_execution_not_held(approved)
    payload = approved.items[-1].payload
    hold.require_quiz_target_not_held(
        channel_username="@lordchrist", chat_id=approved.chat_id, poll_type="quiz", payload=payload
    )
    with pytest.raises(ValueError, match="serialized cutover"):
        initialize_ledger(approved)

    for changed in (
        approved.model_copy(update={"release_id": "renamed-successor"}),
        approved.model_copy(update={"reviewed_by": "not the exact review"}),
        candidate,
    ):
        with pytest.raises(EditorialExecutionHold):
            hold.require_execution_not_held(changed)
    for channel, chat in (("@wrongchannel", approved.chat_id), ("@lordchrist", -123)):
        with pytest.raises(EditorialExecutionHold):
            hold.require_quiz_target_not_held(channel_username=channel, chat_id=chat, poll_type="quiz", payload=payload)
    changed_payload = payload.model_copy(update={"question": payload.question + "!"})
    with pytest.raises(EditorialExecutionHold):
        hold.require_quiz_target_not_held(
            channel_username="@lordchrist", chat_id=approved.chat_id, poll_type="quiz", payload=changed_payload
        )

    fixture_path.write_text(candidate.model_dump_json(), encoding="utf-8")
    assert hold._load_authorized_series04_successor() is None
    fixture_path.write_text(approved.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(hold, "SERIES04_SUCCESSOR_AUTHORIZED_DIGEST", "sha256:" + "0" * 64)
    assert hold._load_authorized_series04_successor() is None
    fixture_path.unlink()
    assert hold._load_authorized_series04_successor() is None
    monkeypatch.setattr(hold, "_load_authorized_rollout_release", lambda series_id: None)
    assert hold._load_authorized_series04_successor() is None


def test_v1_payload_copy_is_not_whole_release_authority():
    original, _ = _snapshot()
    for changed in (
        original.model_copy(update={"release_id": "renamed-series04"}),
        original.model_copy(update={"reviewed_by": "changed"}),
    ):
        with pytest.raises(EditorialExecutionHold):
            require_execution_not_held(changed)


def test_scheduled_quiz_writer_keeps_exact_main_without_ancestry_substitute() -> None:
    """HOLD: the scheduled quiz writer keeps live equality with the main tip.

    Ancestry classification is a diagnostic only. A live gate must not
    substitute an ancestor tip for the exact main commit.
    """
    root = Path(__file__).resolve().parents[1]
    text = (root / ".github/workflows/lordchrist-quiz-series-04-poster.yml").read_text(encoding="utf-8")
    assert "github_main_lineage" not in text
    assert text.count("commits/main") == 6
    assert '--event "$GITHUB_EVENT_NAME"' not in text
    assert "github.event_name == 'schedule'" in text

    ancestor = {"status": "ahead", "ahead_by": 44, "behind_by": 0}
    assert classify_main_lineage(ancestor) == "ancestor"
    diverged = {"status": "diverged", "ahead_by": 2, "behind_by": 3}
    assert classify_main_lineage(diverged) == "diverged"


@pytest.mark.parametrize("change", ["duplicate", "version"])
def test_exact_snapshot_hash_does_not_authorize_ambiguous_evidence(tmp_path, change):
    _, ledger = _snapshot()
    raw = ledger.model_dump_json().encode()
    if change == "duplicate":
        raw = raw.replace(b'"state":"pending"', b'"state":"unknown","state":"pending"', 1)
    else:
        raw = raw.replace(b'"schema_version":1', b'"schema_version":true', 1)
    path = tmp_path / quiz.series_ledger_relative_path(SERIES)
    path.parent.mkdir(parents=True)
    path.write_bytes(raw)
    expected = "duplicate JSON key|integer schema version"
    with pytest.raises(ValueError, match=expected):
        quiz.select_series04_runtime(tmp_path)
    with pytest.raises(ValueError, match=expected):
        quiz.preview_series04_trainer_successor(raw, expected_ledger_sha256=_digest(raw), as_of=NOW)
    with pytest.raises(ValueError, match=expected):
        quiz.activate_series04_trainer_successor(
            tmp_path, confirm=f"ACTIVATE-TRAINER:@lordchrist:sha256:{'0' * 64}:{_digest(raw)}"
        )
    assert path.read_bytes() == raw
