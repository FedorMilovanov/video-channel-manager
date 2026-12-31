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

    # Sealed Series 05 v1 files remain completely untouched; the activation
    # now points at the separately pinned regime v2 successor.
    v1_spec = quiz.load_quiz_series(quiz.series_spec_path("lordchrist-quiz-series-05"))
    v1_runtime = quiz.load_quiz_release(quiz.series_runtime_path("lordchrist-quiz-series-05"))
    assert v1_runtime.digest == proposal["current_active_release_digest"]
    activation = json.loads((QUIZ_DIR / "active-series.json").read_text(encoding="utf-8"))
    v2_runtime = quiz.load_quiz_release(quiz.series_v2_runtime_path("lordchrist-quiz-series-05"))
    assert activation["series_id"] == "lordchrist-quiz-series-05"
    assert activation["release_digest"] == v2_runtime.digest
    assert activation["release_digest"] != v1_runtime.digest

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


def test_activate_future_v2_cutover_and_cli_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import shutil

    from video_channel_manager import telegram_editorial_hold as hold_mod
    from video_channel_manager import telegram_multichannel_state as state_mod

    quiz_copy = tmp_path / "quiz"
    quiz_copy.mkdir()
    for fname in (
        "lordchrist-quiz-series-05.json",
        "lordchrist-quiz-series-05-runtime.json",
        "lordchrist-quiz-series-05-editorial-signoff.json",
    ):
        shutil.copy2(QUIZ_DIR / fname, quiz_copy / fname)

    proposal = json.loads(PROPOSAL_PATH.read_text(encoding="utf-8"))
    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)
    v1_spec = quiz.load_quiz_series(quiz_copy / "lordchrist-quiz-series-05.json")
    v1_release = quiz.load_quiz_release(quiz_copy / "lordchrist-quiz-series-05-runtime.json")
    v1_ledger = initialize_ledger(v1_release)

    state_root = tmp_path / "state"
    ledger_path = state_root / quiz.series_ledger_relative_path("lordchrist-quiz-series-05")
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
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
                "message_id": 2200 + idx,
                "message_url": f"https://t.me/lordchrist/{2200 + idx}",
                "actual_chat_id": binding.chat_id,
                "actual_chat_username": binding.chat_username,
                "bot_id": binding.bot_id,
                "bot_username": binding.bot_username,
            }
        )
    prefix_ledger = GenericPublicationLedger.model_validate({**v1_ledger.model_dump(mode="json"), "entries": entries})
    raw_ledger = (prefix_ledger.model_dump_json(indent=2) + "\n").encode("utf-8")
    ledger_path.write_bytes(raw_ledger)
    snapshot_sha = "sha256:" + hashlib.sha256(raw_ledger).hexdigest()

    monkeypatch.setattr(quiz, "QUIZ_DIR", quiz_copy)

    with pytest.raises(ValueError, match="Series 03–99"):
        quiz.select_future_series_runtime("lordchrist-quiz-series-02", state_root)
    with pytest.raises(ValueError, match="ledger required"):
        quiz.select_future_series_runtime("lordchrist-quiz-series-06", state_root)
    with pytest.raises(ValueError, match="confirmation required"):
        quiz.activate_future_series_v2_cutover("lordchrist-quiz-series-04", state_root, confirm="x")
    with pytest.raises(ValueError, match="confirmation required"):
        quiz.activate_future_series_v2_cutover("lordchrist-quiz-series-05", state_root, confirm="bad")

    new_item = quiz.LordchristQuizSpec.model_validate(proposal["proposed_spec"])
    v2_spec = quiz.LordchristQuizSeriesSpec.model_validate(
        {**v1_spec.model_dump(), "items": [*v1_spec.items[:4], new_item, *v1_spec.items[5:]]}
    )
    v2_cand = quiz.build_series_candidate(profile, v2_spec, binding, release_version=2)
    confirm = f"ACTIVATE-QUIZ-V2:@lordchrist:lordchrist-quiz-series-05:{v2_cand.candidate_digest()}:{snapshot_sha}"

    with pytest.raises(ValueError, match="v2 spec is required"):
        quiz.activate_future_series_v2_cutover("lordchrist-quiz-series-05", state_root, confirm=confirm)

    (quiz_copy / "lordchrist-quiz-series-05-v2.json").write_text(
        v2_spec.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="v2 runtime is required"):
        quiz.activate_future_series_v2_cutover("lordchrist-quiz-series-05", state_root, confirm=confirm)

    v2_rel = authorize_release_candidate(
        v2_cand,
        profile=profile,
        binding=binding,
        expected_candidate_sha256=v2_cand.candidate_digest(),
        reviewed_by="FedorMilovanov",
        reviewed_at=datetime(2026, 12, 28, 16, 0, tzinfo=UTC),
    )
    (quiz_copy / "lordchrist-quiz-series-05-v2-runtime.json").write_text(
        v2_rel.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="editorial signoff"):
        quiz.activate_future_series_v2_cutover(
            "lordchrist-quiz-series-05",
            state_root,
            confirm=confirm,
            as_of=datetime(2026, 12, 28, 16, 0, tzinfo=UTC),
        )

    v2_signoff = {
        "schema_name": "video-channel-manager.lordchrist-quiz-series-editorial-signoff",
        "schema_version": 1,
        "series_id": "lordchrist-quiz-series-05",
        "approval_state": "independent_human_approved",
        "items": [
            {
                "publication_id": item.publication_id,
                "source_sha256": quiz.spec_source_sha256(item),
                "status": "approved",
                "reviewer_type": "human",
                "reviewed_by": "Reviewer",
                "prepared_by": "Author",
                "review_url": "https://github.com/FedorMilovanov/video-channel-manager/pull/999#pullrequestreview-1",
                "scripture_context_checked": True,
                "russian_reader_checked": True,
                "single_correct_answer_checked": True,
                "three_distractors_checked": True,
                "post_vote_explanation_checked": True,
                "source_context_checked": True,
            }
            for item in v2_spec.items
        ],
    }
    (quiz_copy / "lordchrist-quiz-series-05-v2-editorial-signoff.json").write_text(
        json.dumps(v2_signoff), encoding="utf-8"
    )
    monkeypatch.setattr(quiz, "verify_quiz_review_provenance", lambda **_kw: None)
    monkeypatch.setattr(quiz, "require_execution_not_held", lambda _rel: None)
    monkeypatch.setattr(hold_mod, "require_execution_not_held", lambda _rel: None)
    monkeypatch.setattr(state_mod, "require_execution_not_held", lambda _rel: None)

    assert (
        quiz.main(
            [
                "activate-future-v2-cutover",
                "--series-id",
                "lordchrist-quiz-series-05",
                "--state-checkout",
                str(state_root),
                "--confirm",
                confirm,
                "--as-of",
                "2026-12-28T16:00:00+00:00",
            ]
        )
        == 0
    )
    assert "lordchrist-quiz-series-05-v2" in capsys.readouterr().out
    assert (
        quiz.main(
            [
                "select-future-runtime",
                "--series-id",
                "lordchrist-quiz-series-05",
                "--state-checkout",
                str(state_root),
            ]
        )
        == 0
    )
    assert "lordchrist-quiz-series-05-v2-runtime.json" in capsys.readouterr().out
    assert (
        quiz.main(
            [
                "validate-series",
                "--series-id",
                "lordchrist-quiz-series-05",
                "--release-version",
                "2",
                "--require-execution-authorized",
            ]
        )
        == 0
    )
    assert "lordchrist-quiz-series-05-v2" in capsys.readouterr().out

    # Additional preview error guards.
    with pytest.raises(ValueError, match="snapshot changed"):
        quiz.preview_future_series_v2_cutover(
            "lordchrist-quiz-series-05",
            raw_ledger,
            expected_ledger_sha256="sha256:" + "0" * 64,
            v2_series=v2_spec,
            as_of=datetime(2026, 12, 28, 16, 0, tzinfo=UTC),
        )
    with pytest.raises(ValueError, match="already due"):
        quiz.preview_future_series_v2_cutover(
            "lordchrist-quiz-series-05",
            raw_ledger,
            expected_ledger_sha256=snapshot_sha,
            v2_series=v2_spec,
            as_of=datetime(2027, 1, 10, 0, 0, tzinfo=UTC),
        )
    slot5_id = v1_release.items[4].publication_id
    non_pristine = GenericPublicationLedger.model_validate(
        {
            **prefix_ledger.model_dump(mode="json"),
            "entries": {
                **entries,
                slot5_id: entries[slot5_id].model_copy(update={"last_error": "touched"}),
            },
        }
    )
    non_pristine_bytes = (non_pristine.model_dump_json(indent=2) + "\n").encode("utf-8")
    with pytest.raises(ValueError, match="not pristine"):
        quiz.preview_future_series_v2_cutover(
            "lordchrist-quiz-series-05",
            non_pristine_bytes,
            expected_ledger_sha256="sha256:" + hashlib.sha256(non_pristine_bytes).hexdigest(),
            v2_series=v2_spec,
            as_of=datetime(2026, 12, 28, 16, 0, tzinfo=UTC),
        )
    v2_bytes = ledger_path.read_bytes()
    with pytest.raises(ValueError):
        quiz.preview_future_series_v2_cutover(
            "lordchrist-quiz-series-05",
            v2_bytes,
            expected_ledger_sha256="sha256:" + hashlib.sha256(v2_bytes).hexdigest(),
            v2_series=v2_spec,
            as_of=datetime(2026, 12, 28, 16, 0, tzinfo=UTC),
        )
    with pytest.raises(ValueError, match="matching Series 03–99"):
        quiz.preview_future_series_v2_cutover(
            "lordchrist-quiz-series-04",
            raw_ledger,
            expected_ledger_sha256=snapshot_sha,
            v2_series=v2_spec,
            as_of=datetime(2026, 12, 28, 16, 0, tzinfo=UTC),
        )
    with pytest.raises(ValueError, match="timezone-aware"):
        quiz.preview_future_series_v2_cutover(
            "lordchrist-quiz-series-05",
            raw_ledger,
            expected_ledger_sha256=snapshot_sha,
            v2_series=v2_spec,
            as_of=datetime(2026, 12, 28, 16, 0),
        )
    # Terminal slots keep their exact date: shifting a published slot fails closed.
    shifted_terminal = v2_spec.items[0].model_copy(
        update={"scheduled_at": v2_spec.items[0].scheduled_at + timedelta(hours=1)}
    )
    shifted_terminal_spec = quiz.LordchristQuizSeriesSpec.model_construct(
        schema_name=v2_spec.schema_name,
        schema_version=v2_spec.schema_version,
        series_id=v2_spec.series_id,
        title=v2_spec.title,
        items=(shifted_terminal, *v2_spec.items[1:]),
    )
    with pytest.raises(ValueError, match="altered terminal slot payload"):
        quiz.preview_future_series_v2_cutover(
            "lordchrist-quiz-series-05",
            raw_ledger,
            expected_ledger_sha256=snapshot_sha,
            v2_series=shifted_terminal_spec,
            as_of=datetime(2026, 12, 28, 16, 0, tzinfo=UTC),
        )

    # Pristine pending slots may be re-dated (owner scheduling regime) as long
    # as the new date is strictly future at activation time.
    shifted_pending = v2_spec.items[4].model_copy(
        update={"scheduled_at": v2_spec.items[4].scheduled_at + timedelta(hours=1)}
    )
    shifted_pending_spec = quiz.LordchristQuizSeriesSpec.model_construct(
        schema_name=v2_spec.schema_name,
        schema_version=v2_spec.schema_version,
        series_id=v2_spec.series_id,
        title=v2_spec.title,
        items=(*v2_spec.items[:4], shifted_pending, *v2_spec.items[5:]),
    )
    redated_candidate, redated_ledger = quiz.preview_future_series_v2_cutover(
        "lordchrist-quiz-series-05",
        raw_ledger,
        expected_ledger_sha256=snapshot_sha,
        v2_series=shifted_pending_spec,
        as_of=datetime(2026, 12, 28, 16, 0, tzinfo=UTC),
    )
    redated_item4 = next(
        item for item in redated_candidate.items if item.publication_id == v2_spec.items[4].publication_id
    )
    assert redated_item4.scheduled_at == v2_spec.items[4].scheduled_at + timedelta(hours=1)
    assert redated_ledger.entries[v2_spec.items[4].publication_id].state == "pending"
    # A pending slot whose new date is already due at activation fails closed.
    with pytest.raises(ValueError, match="already due"):
        quiz.preview_future_series_v2_cutover(
            "lordchrist-quiz-series-05",
            raw_ledger,
            expected_ledger_sha256=snapshot_sha,
            v2_series=shifted_pending_spec,
            as_of=shifted_pending.scheduled_at,
        )
    all_pub_entries = {
        item.publication_id: GenericLedgerEntry.model_validate(
            {
                "publication_id": item.publication_id,
                "provider_payload_sha256": item.payload.provider_payload_sha256,
                "state": "published",
                "provider_effect": "verified",
                "intent_id": f"protected-git-v1-{idx:032d}",
                "dispatch_mode": "manual",
                "workflow_run_id": f"{5100 + idx}",
                "workflow_run_attempt": "1",
                "github_sha": "a" * 40,
                "github_workflow_sha": "b" * 40,
                "attempted_at_utc": datetime(2026, 12, 22, 12, 5, tzinfo=UTC),
                "published_at_utc": datetime(2026, 12, 22, 12, 6, tzinfo=UTC),
                "message_id": 2300 + idx,
                "message_url": f"https://t.me/lordchrist/{2300 + idx}",
                "actual_chat_id": binding.chat_id,
                "actual_chat_username": binding.chat_username,
                "bot_id": binding.bot_id,
                "bot_username": binding.bot_username,
            }
        )
        for idx, item in enumerate(v1_release.items)
    }
    all_pub_bytes = (
        GenericPublicationLedger.model_validate(
            {**v1_ledger.model_dump(mode="json"), "entries": all_pub_entries}
        ).model_dump_json(indent=2)
        + "\n"
    ).encode("utf-8")
    with pytest.raises(ValueError, match="no untouched future pending slots"):
        quiz.preview_future_series_v2_cutover(
            "lordchrist-quiz-series-05",
            all_pub_bytes,
            expected_ledger_sha256="sha256:" + hashlib.sha256(all_pub_bytes).hexdigest(),
            v2_series=v1_spec,
            as_of=datetime(2026, 12, 28, 16, 0, tzinfo=UTC),
        )
    # Candidate mismatch and missing ledger error guards in activate_future_series_v2_cutover.
    ledger_path.write_bytes(raw_ledger)
    bad_cand_confirm = f"ACTIVATE-QUIZ-V2:@lordchrist:lordchrist-quiz-series-05:sha256:{'0' * 64}:{snapshot_sha}"
    with pytest.raises(ValueError, match="differs from the exact confirmation"):
        quiz.activate_future_series_v2_cutover(
            "lordchrist-quiz-series-05",
            state_root,
            confirm=bad_cand_confirm,
            as_of=datetime(2026, 12, 28, 16, 0, tzinfo=UTC),
        )
    (quiz_copy / "lordchrist-quiz-series-05-v2-runtime.json").write_text(
        v2_cand.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="not authorized"):
        quiz.activate_future_series_v2_cutover(
            "lordchrist-quiz-series-05",
            state_root,
            confirm=confirm,
            as_of=datetime(2026, 12, 28, 16, 0, tzinfo=UTC),
        )
    with pytest.raises(ValueError, match="ledger required"):
        quiz.activate_future_series_v2_cutover(
            "lordchrist-quiz-series-06",
            state_root,
            confirm=f"ACTIVATE-QUIZ-V2:@lordchrist:lordchrist-quiz-series-06:{v2_cand.candidate_digest()}:{snapshot_sha}",
        )
