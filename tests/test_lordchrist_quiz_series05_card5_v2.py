from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import yaml

from video_channel_manager import lordchrist_quiz as quiz
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue
from video_channel_manager.telegram_multichannel_state import (
    GenericLedgerEntry,
    GenericPublicationLedger,
    initialize_ledger,
    verify_ledger_against_release,
)
from video_channel_manager.telegram_multichannel_transport import GenericTrainerQuizPayload
from video_channel_manager.telegram_publication_freshness import next_publication_freshness
from video_channel_manager.telegram_release_review import authorize_release_candidate
from video_channel_manager.telegram_target_binding import load_target_binding

ROOT = Path(__file__).resolve().parents[1]
QUIZ_DIR = ROOT / "content/telegram/lordchrist/quiz"
PROPOSAL_PATH = QUIZ_DIR / "SERIES_05_CARD5_V2_PROPOSAL_20261221.json"
MSK = ZoneInfo("Europe/Moscow")


def _julian_jdn(year: int, month: int, day: int) -> int:
    a = (14 - month) // 12
    y = year + 4800 - a
    m = month + 12 * a - 3
    return day + (153 * m + 2) // 5 + 365 * y + y // 4 - 32083


def _gregorian_for_julian(year: int, month: int, day: int) -> date:
    return date(2000, 1, 1) + timedelta(days=_julian_jdn(year, month, day) - 2451545)


def test_series05_card5_v2_proposal_is_valid_inert_and_calendar_accurate() -> None:
    assert _gregorian_for_julian(2099, 12, 25) == date(2100, 1, 7)
    assert _gregorian_for_julian(2100, 2, 15) == date(2100, 2, 28)
    # 2100-02-16 Julian = 2100-03-01 Gregorian (shift grows from 13 to 14 days at the Feb/Mar 2100 boundary).
    assert _gregorian_for_julian(2100, 2, 16) == date(2100, 3, 1)
    assert _gregorian_for_julian(2100, 12, 25) == date(2101, 1, 8)

    proposal = json.loads(PROPOSAL_PATH.read_text(encoding="utf-8"))
    assert proposal["release_authorized"] is False
    assert proposal["execution_status"] == "PROPOSED_V2_REPLACEMENT_HOLD"

    # Active sealed Series 05 v1 remains completely untouched.
    v1_spec = quiz.load_quiz_series(quiz.series_spec_path("lordchrist-quiz-series-05"))
    v1_runtime = quiz.load_quiz_release(quiz.series_runtime_path("lordchrist-quiz-series-05"))
    assert v1_runtime.digest == proposal["current_active_release_digest"]
    activation = json.loads((QUIZ_DIR / "active-series.json").read_text(encoding="utf-8"))
    assert activation["release_digest"] == v1_runtime.digest

    new_item = quiz.LordchristQuizSpec.model_validate(proposal["proposed_spec"])
    assert new_item.publication_id == "lordchrist-quiz-s05-julian-2100-to-2101"
    assert new_item.scheduled_at == v1_spec.items[4].scheduled_at
    assert new_item.correct_option_index == 2
    assert new_item.options[new_item.correct_option_index] == "8 января 2101 года"
    assert "григорианскую дату" in new_item.question
    assert "25 декабря 2100 года по юлианскому" in new_item.question
    assert "с марта 2100 г." in new_item.explanation
    assert len(new_item.question) <= 300
    assert all(len(opt) < 100 for opt in new_item.options)
    assert len(new_item.explanation) <= 180

    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)
    new_items = list(v1_spec.items)
    new_items[4] = new_item
    v2_spec = quiz.LordchristQuizSeriesSpec.model_validate({**v1_spec.model_dump(), "items": new_items})
    v2_cand_raw = quiz.build_series_candidate(profile, v2_spec, binding)
    v2_cand = GenericReleaseQueue.model_validate(
        {**v2_cand_raw.model_dump(mode="json"), "release_id": "lordchrist-quiz-series-05-v2"}
    )

    assert quiz.spec_source_sha256(v1_spec.items[4]) == proposal["v1_bindings"]["source_sha256"]
    assert quiz.spec_source_sha256(new_item) == proposal["v2_bindings"]["source_sha256"]
    assert v1_runtime.items[4].payload.provider_payload_sha256 == proposal["v1_bindings"]["provider_payload_sha256"]
    assert v2_cand.items[4].payload.provider_payload_sha256 == proposal["v2_bindings"]["provider_payload_sha256"]
    assert v2_cand.candidate_digest() == proposal["v2_bindings"]["v2_candidate_digest"]

    payload5 = v2_cand.items[4].payload
    assert isinstance(payload5, GenericTrainerQuizPayload)
    assert payload5.explanation is not None
    assert payload5.explanation.endswith(" Проверь себя ещё!")
    assert len(payload5.explanation) <= 200

    for idx in range(10):
        if idx != 4:
            assert v2_cand.items[idx] == v1_runtime.items[idx]


def test_series05_card5_v2_cutover_preserves_first_four_published_slots() -> None:
    proposal = json.loads(PROPOSAL_PATH.read_text(encoding="utf-8"))
    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)
    v1_spec = quiz.load_quiz_series(quiz.series_spec_path("lordchrist-quiz-series-05"))
    v1_runtime = quiz.load_quiz_release(quiz.series_runtime_path("lordchrist-quiz-series-05"))

    v1_ledger = initialize_ledger(v1_runtime)
    entries = {k: v.model_copy(deep=True) for k, v in v1_ledger.entries.items()}
    for idx in range(4):
        pid = v1_runtime.items[idx].publication_id
        entries[pid] = entries[pid].model_copy(
            update={
                "state": "published",
                "provider_effect": "verified",
                "intent_id": f"intent-slot-{idx + 1}-00000000",
                "dispatch_mode": "scheduled",
                "workflow_run_id": str(60000000 + idx),
                "workflow_run_attempt": "1",
                "github_sha": "a" * 40,
                "github_workflow_sha": "b" * 40,
                "attempted_at_utc": datetime(2026, 12, 22 + idx * 2, 12, 5, tzinfo=UTC),
                "published_at_utc": datetime(2026, 12, 22 + idx * 2, 12, 6, tzinfo=UTC),
                "message_id": 2000 + idx,
                "message_url": f"https://t.me/lordchrist/{2000 + idx}",
                "actual_chat_id": binding.chat_id,
                "actual_chat_username": binding.chat_username,
                "bot_id": binding.bot_id,
                "bot_username": binding.bot_username,
            }
        )

    new_item = quiz.LordchristQuizSpec.model_validate(proposal["proposed_spec"])
    v2_items = list(v1_spec.items)
    v2_items[4] = new_item
    v2_spec = quiz.LordchristQuizSeriesSpec.model_validate({**v1_spec.model_dump(), "items": v2_items})
    v2_raw = quiz.build_series_candidate(profile, v2_spec, binding)
    v2_candidate = GenericReleaseQueue.model_validate(
        {**v2_raw.model_dump(mode="json"), "release_id": "lordchrist-quiz-series-05-v2"}
    )
    v2_release = authorize_release_candidate(
        v2_candidate,
        profile=profile,
        binding=binding,
        expected_candidate_sha256=proposal["v2_bindings"]["v2_candidate_digest"],
        reviewed_by="FedorMilovanov",
        reviewed_at=datetime(2026, 12, 28, 16, 0, tzinfo=UTC),
    )

    card5_pid = "lordchrist-quiz-s05-julian-2100-to-2101"
    entries[card5_pid] = GenericLedgerEntry(
        publication_id=card5_pid,
        provider_payload_sha256=v2_release.items[4].payload.provider_payload_sha256,
    )
    v2_ledger = GenericPublicationLedger.model_validate(
        {
            **v1_ledger.model_dump(mode="json"),
            "release_id": v2_release.release_id,
            "release_digest": v2_release.digest,
            "entries": entries,
        }
    )
    verify_ledger_against_release(v2_ledger, v2_release)

    for idx in range(4):
        pid = v2_release.items[idx].publication_id
        assert v2_ledger.entries[pid].state == "published"
        assert v2_ledger.entries[pid].message_id == 2000 + idx

    due = next_publication_freshness(
        v2_release,
        v2_ledger,
        now=datetime(2026, 12, 30, 15, 5, tzinfo=MSK),
        max_lag_minutes=360,
    )
    assert due.eligible is True
    assert due.publication_id == card5_pid


def test_series05_preview_future_v2_cutover_and_select_runtime(tmp_path: Path) -> None:
    proposal = json.loads(PROPOSAL_PATH.read_text(encoding="utf-8"))
    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)
    v1_spec = quiz.load_quiz_series(QUIZ_DIR / "lordchrist-quiz-series-05.json")
    v1_release = quiz.load_quiz_release(QUIZ_DIR / "lordchrist-quiz-series-05-runtime.json")
    v1_ledger = initialize_ledger(v1_release)

    # Select runtime via durable v1 ledger -> points to the existing v1 runtime.
    ledger_path = tmp_path / quiz.series_ledger_relative_path("lordchrist-quiz-series-05")
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    ledger_path.write_text(v1_ledger.model_dump_json(indent=2) + "\n", encoding="utf-8")
    assert quiz.select_future_series_runtime("lordchrist-quiz-series-05", tmp_path) == quiz.series_runtime_path(
        "lordchrist-quiz-series-05"
    )

    # Simulate slots 1..4 published, slots 5..10 pristine pending.
    entries = dict(v1_ledger.entries)
    for idx in range(4):
        pid = v1_release.items[idx].publication_id
        entries[pid] = GenericLedgerEntry.model_validate(
            {
                "publication_id": pid,
                "provider_payload_sha256": v1_release.items[idx].payload.provider_payload_sha256,
                "state": "published",
                "provider_effect": "verified",
                "intent_id": f"protected-git-v1-{idx:032d}",
                "dispatch_mode": "manual",
                "workflow_run_id": f"{5000 + idx}",
                "workflow_run_attempt": "1",
                "github_sha": "a" * 40,
                "github_workflow_sha": "b" * 40,
                "attempted_at_utc": datetime(2026, 12, 22 + idx * 2, 12, 5, tzinfo=UTC),
                "published_at_utc": datetime(2026, 12, 22 + idx * 2, 12, 6, tzinfo=UTC),
                "message_id": 2100 + idx,
                "message_url": f"https://t.me/lordchrist/{2100 + idx}",
                "actual_chat_id": binding.chat_id,
                "actual_chat_username": binding.chat_username,
                "bot_id": binding.bot_id,
                "bot_username": binding.bot_username,
            }
        )
    published_prefix_ledger = GenericPublicationLedger.model_validate(
        {**v1_ledger.model_dump(mode="json"), "entries": entries}
    )
    snapshot = (published_prefix_ledger.model_dump_json(indent=2) + "\n").encode("utf-8")
    snapshot_sha = "sha256:" + hashlib.sha256(snapshot).hexdigest()

    new_item = quiz.LordchristQuizSpec.model_validate(proposal["proposed_spec"])
    v2_items = list(v1_spec.items)
    v2_items[4] = new_item
    v2_spec = quiz.LordchristQuizSeriesSpec.model_validate({**v1_spec.model_dump(), "items": v2_items})

    candidate, projected = quiz.preview_future_series_v2_cutover(
        "lordchrist-quiz-series-05",
        snapshot,
        expected_ledger_sha256=snapshot_sha,
        v2_series=v2_spec,
        as_of=datetime(2026, 12, 28, 16, 0, tzinfo=UTC),
    )
    assert candidate.release_id == "lordchrist-quiz-series-05-v2"
    assert candidate.candidate_digest() == proposal["v2_bindings"]["v2_candidate_digest"]
    assert projected.release_id == "lordchrist-quiz-series-05-v2"
    for idx in range(4):
        pid = v1_release.items[idx].publication_id
        assert projected.entries[pid].state == "published"
        assert projected.entries[pid].message_id == 2100 + idx
    assert (
        projected.entries["lordchrist-quiz-s05-julian-2100-to-2101"].provider_payload_sha256
        == proposal["v2_bindings"]["provider_payload_sha256"]
    )

    # Attempting to alter an already-published prefix slot must fail closed.
    tampered_item0 = v1_spec.items[0].model_copy(update={"question": "Изменённый вопрос слота 1?"})
    tampered_spec = quiz.LordchristQuizSeriesSpec.model_validate(
        {**v1_spec.model_dump(), "items": [tampered_item0, *v2_items[1:]]}
    )
    with pytest.raises(ValueError, match="altered terminal slot payload"):
        quiz.preview_future_series_v2_cutover(
            "lordchrist-quiz-series-05",
            snapshot,
            expected_ledger_sha256=snapshot_sha,
            v2_series=tampered_spec,
            as_of=datetime(2026, 12, 28, 16, 0, tzinfo=UTC),
        )


def test_workflow_future_v2_cutover_is_provider_free_and_ledger_bound() -> None:
    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/lordchrist-quiz-series-04-poster.yml").read_text(encoding="utf-8")
    )
    admission = workflow["jobs"]["scheduled-admission"]
    writer = workflow["jobs"]["exact-control-plane"]
    assert "select-future-runtime" in json.dumps(admission)
    gate = next(step for step in writer["steps"] if step.get("id") == "gate")
    assert "select-future-runtime" in gate["run"]
    assert "activate-future-v2" in gate["run"]
    cutover = next(
        step
        for step in writer["steps"]
        if step.get("name") == "Activate separately authorized future v2 successor without provider access"
    )
    assert cutover["if"] == "steps.gate.outputs.operation == 'activate-future-v2'"
    assert "secrets." not in json.dumps(cutover)
    assert "activate-future-v2-cutover" in cutover["run"]
    assert cutover["run"].count("ls-remote") == 3
    assert cutover["run"].count("commits/main") == 2
    assert "--force" not in cutover["run"]
