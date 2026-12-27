from __future__ import annotations

import json
import unicodedata
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from video_channel_manager import lordchrist_quiz as quiz
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue
from video_channel_manager.telegram_multichannel_transport import GenericTrainerQuizPayload
from video_channel_manager.telegram_target_binding import load_target_binding

ROOT = Path(__file__).resolve().parents[1]
QUIZ_DIR = ROOT / "content/telegram/lordchrist/quiz"
SERIES_05_PATH = QUIZ_DIR / "lordchrist-quiz-series-05.json"
SERIES_06_PATH = QUIZ_DIR / "lordchrist-quiz-series-06.json"
SERIES_07_PATH = QUIZ_DIR / "lordchrist-quiz-series-07.json"
THEOLOGY_RESERVE_PATH = QUIZ_DIR / "SERIES_05_THEOLOGY_RESERVE_20261220.json"
RECOVERY_HANDOFF_PATH = QUIZ_DIR / "SERIES_04_SKIPPED_RECOVERY_HANDOFF_20261220.json"
MSK = ZoneInfo("Europe/Moscow")

PUBLISHED_SERIES_04_IDS = {
    "lordchrist-quiz-s04-ark-right-order",
    "lordchrist-quiz-s04-bronze-serpent",
    "lordchrist-quiz-s04-isaac-return",
    "lordchrist-quiz-s04-david-bread",
    "lordchrist-quiz-s04-faith-and-works",
}


def _norm_question(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _historical_specs() -> list[dict[str, object]]:
    specs: list[dict[str, object]] = []
    for path in sorted(
        list((QUIZ_DIR / "archived-old-queues").glob("*.json"))
        + [QUIZ_DIR / "lordchrist-quiz-series-03.json", QUIZ_DIR / "lordchrist-quiz-series-04.json"]
    ):
        if path.name.endswith("-runtime.json"):
            continue
        raw = json.loads(path.read_text(encoding="utf-8"))
        items = raw.get("items") if isinstance(raw.get("items"), list) else [raw]
        specs.extend(items)
    return specs


def _assert_series_quality_and_balance(
    series: quiz.LordchristQuizSeriesSpec,
    *,
    expected_series_id: str,
    expected_prefix: str,
    expected_start: datetime,
    expected_steps: tuple[timedelta, ...],
    expected_historical_only: int,
    expected_mixed_source: int,
) -> GenericReleaseQueue:
    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)

    assert series.series_id == expected_series_id
    assert len(series.items) == 10
    answer_indices = [item.correct_option_index for item in series.items]
    assert Counter(answer_indices) == {0: 2, 1: 3, 2: 3, 3: 2}
    # Guard against adjacent repeats and predictable periodic cycles (period 2..4).
    assert all(a != b for a, b in zip(answer_indices[:-1], answer_indices[1:], strict=True))
    for period in (2, 3, 4):
        assert any(answer_indices[i] != answer_indices[i % period] for i in range(len(answer_indices)))

    assert series.items[0].scheduled_at == expected_start
    actual_steps = tuple(
        curr.scheduled_at - prev.scheduled_at for prev, curr in zip(series.items[:-1], series.items[1:], strict=True)
    )
    assert actual_steps == expected_steps
    # Owner regime bounds: never same-day, never longer than three days.
    assert all(timedelta(days=1) <= step <= timedelta(days=3) for step in actual_steps)

    historical_only = [item for item in series.items if item.historical_references and not item.scripture_references]
    mixed_source = [item for item in series.items if item.historical_references and item.scripture_references]
    assert len(historical_only) == expected_historical_only
    assert len(mixed_source) == expected_mixed_source

    candidate = quiz.build_series_candidate(profile, series, binding)
    assert candidate.release_id == f"{expected_series_id}-v1"
    assert candidate.release_authorized is False
    for item in candidate.items:
        payload = item.payload
        assert isinstance(payload, GenericTrainerQuizPayload)
        assert payload.description is None
        assert payload.explanation is not None
        assert payload.explanation.endswith(" Проверь себя ещё!")
        assert len(payload.explanation) <= 200
        assert len(payload.explanation_entities) == 1
        assert payload.explanation_entities[0].url == "https://t.me/milovanovaibot?startapp=v1_tg_quiz__home"

    for spec_item in series.items:
        assert spec_item.publication_id.startswith(expected_prefix)
        assert "*" not in spec_item.question
        assert all("*" not in opt and len(opt) < 100 for opt in spec_item.options)
        assert len(spec_item.explanation) <= 180
        assert any(
            ref in spec_item.explanation for ref in (spec_item.scripture_references + spec_item.historical_references)
        )

    if expected_series_id == "lordchrist-quiz-series-05":
        # Both sealed v1 and the active regime v2 release files exist; the
        # activation binds the v2 digest executed under the 2026-12-22 regime.
        assert quiz.series_runtime_path(expected_series_id).is_file()
        assert quiz.series_v2_runtime_path(expected_series_id).is_file()
        assert (QUIZ_DIR / f"{expected_series_id}-editorial-signoff.json").is_file()
        assert (QUIZ_DIR / f"{expected_series_id}-v2-editorial-signoff.json").is_file()
        validated = quiz.validate_series(
            expected_series_id, require_release_authorized=True, require_execution_authorized=True
        )
        assert validated["release_authorized"] is True
        validated_v2 = quiz.validate_series(
            expected_series_id,
            require_release_authorized=True,
            require_execution_authorized=True,
            release_version=2,
        )
        assert validated_v2["release_authorized"] is True
        activation = json.loads((QUIZ_DIR / "active-series.json").read_text(encoding="utf-8"))
        runtime = quiz.load_quiz_release(quiz.series_v2_runtime_path(expected_series_id))
        assert activation == {
            "schema_name": "video-channel-manager.lordchrist-quiz-activation",
            "schema_version": 1,
            "series_id": expected_series_id,
            "release_digest": runtime.digest,
            "automatic_execution": True,
        }
    else:
        # Series 06/07: owner publish-first runtimes + signoffs pinned to
        # decision PR #1419 (owner selection 2026-12-26).
        assert quiz.series_runtime_path(expected_series_id).is_file()
        assert (QUIZ_DIR / f"{expected_series_id}-editorial-signoff.json").is_file()
        validated = quiz.validate_series(expected_series_id, require_release_authorized=True)
        assert validated["release_authorized"] is True
    return candidate


def test_series05_to_series07_christmas_payloads_build_cleanly_and_never_repeat_history() -> None:
    # The active Series 05 calendar is the digest-pinned v2 successor; v1 is
    # the sealed historical record with identical ids/questions.
    series05 = quiz.load_quiz_series(quiz.series_v2_spec_path("lordchrist-quiz-series-05"))
    series06 = quiz.load_quiz_series(SERIES_06_PATH)
    series07 = quiz.load_quiz_series(SERIES_07_PATH)

    _assert_series_quality_and_balance(
        series05,
        expected_series_id="lordchrist-quiz-series-05",
        expected_prefix="lordchrist-quiz-s05-",
        expected_start=datetime(2026, 12, 22, 15, 0, tzinfo=MSK),
        expected_steps=(timedelta(days=1),) * 9,
        expected_historical_only=3,
        expected_mixed_source=1,
    )
    _assert_series_quality_and_balance(
        series06,
        expected_series_id="lordchrist-quiz-series-06",
        expected_prefix="lordchrist-quiz-s06-",
        expected_start=datetime(2027, 1, 1, 15, 0, tzinfo=MSK),
        # Christmas intensive daily through 2027-01-07, then the 2-3 day regime.
        expected_steps=(timedelta(days=1),) * 6 + (timedelta(days=2),) * 3,
        expected_historical_only=4,
        expected_mixed_source=1,
    )
    _assert_series_quality_and_balance(
        series07,
        expected_series_id="lordchrist-quiz-series-07",
        expected_prefix="lordchrist-quiz-s07-",
        expected_start=datetime(2027, 1, 15, 15, 0, tzinfo=MSK),
        expected_steps=(timedelta(days=2),) * 9,
        expected_historical_only=2,
        expected_mixed_source=0,
    )
    # Owner regime: daily through 2027-01-07, then 2-3 day gaps to the S07 finale.
    assert series06.items[0].scheduled_at - series05.items[-1].scheduled_at == timedelta(days=1)
    assert series07.items[0].scheduled_at - series06.items[-1].scheduled_at == timedelta(days=2)
    assert series07.items[-1].scheduled_at == datetime(2027, 2, 2, 15, 0, tzinfo=MSK)

    # Charnock V4 recovery slots run 12:05-13:59 Europe/Moscow; keep all quiz dispatch windows disjoint.
    charnock_path = (
        ROOT / "content/telegram/lordchrist/telegraph-v1/charnock/charnock-recovery-calendar-v4-20261219.json"
    )
    charnock_calendar = json.loads(charnock_path.read_text(encoding="utf-8"))
    charnock_windows = [
        (
            datetime.fromisoformat(f"{slot['scheduled_on_moscow']}T12:05:00+03:00"),
            datetime.fromisoformat(f"{slot['scheduled_on_moscow']}T14:00:00+03:00"),
        )
        for slot in charnock_calendar["slots"]
    ]
    for item in [*series05.items, *series06.items, *series07.items]:
        quiz_start = item.scheduled_at
        quiz_end = quiz_start + timedelta(minutes=360)
        for c_start, c_end in charnock_windows:
            assert quiz_end <= c_start or quiz_start >= c_end, (
                f"{item.publication_id} window overlaps Charnock V4 {c_start.isoformat()}..{c_end.isoformat()}"
            )

    historical = _historical_specs()
    assert len(historical) == 40
    historical_ids = {str(item["publication_id"]) for item in historical}
    historical_questions = {_norm_question(str(item["question"])) for item in historical}

    reserve = json.loads(THEOLOGY_RESERVE_PATH.read_text(encoding="utf-8"))
    assert len(reserve["items"]) == 8
    reserve_ids = {str(item["publication_id"]) for item in reserve["items"]}
    reserve_questions = {_norm_question(str(item["question"])) for item in reserve["items"]}
    for raw_reserve in reserve["items"]:
        quiz.LordchristQuizSpec.model_validate(raw_reserve)

    all_items = [*series05.items, *series06.items, *series07.items]
    all_ids = [item.publication_id for item in all_items]
    all_questions = [_norm_question(item.question) for item in all_items]
    assert len(set(all_ids)) == 30
    assert len(set(all_questions)) == 30

    for item in all_items:
        assert item.publication_id not in historical_ids
        assert item.publication_id not in reserve_ids
        assert _norm_question(item.question) not in historical_questions
        assert _norm_question(item.question) not in reserve_questions


def test_historical_references_contract_preserves_legacy_sha_and_rejects_missing_refs() -> None:
    s04 = quiz.load_quiz_series(quiz.series_spec_path("lordchrist-quiz-series-04"))
    # Adding default historical_references must not alter frozen Series 04 digests.
    assert quiz.spec_source_sha256(s04.items[1]) == (
        "sha256:70878f3236f095686f18feae3a0dc1e0c091f20eb098202659c1cb84e1110dcc"
    )

    base = s04.items[0].model_dump()
    with pytest.raises(ValueError, match="scripture or historical source reference"):
        quiz.LordchristQuizSpec.model_validate({**base, "scripture_references": [], "historical_references": []})

    with pytest.raises(ValueError, match="historical source questions require clean layout v2"):
        quiz.LordchristQuizSpec.model_validate(
            {
                **base,
                "layout": "v1",
                "hashtags": "#история",
                "trainer_cta": False,
                "scripture_references": [],
                "historical_references": ["Chronogr. 354"],
                "explanation": "Источник.\n\nChronogr. 354",
            }
        )

    with pytest.raises(ValueError, match="non-empty"):
        quiz.LordchristQuizSpec.model_validate(
            {
                **base,
                "trainer_cta": True,
                "scripture_references": [],
                "historical_references": ["Chronogr. 354", "   "],
                "explanation": "Источник.\n\nChronogr. 354",
            }
        )

    with pytest.raises(ValueError, match="post-vote source line"):
        quiz.LordchristQuizSpec.model_validate(
            {
                **base,
                "trainer_cta": True,
                "scripture_references": [],
                "historical_references": ["Chronogr. 354"],
                "explanation": "Текст объяснения без ссылки в последней строке.\n\nЕвр. 7:4–10.",
            }
        )

    with pytest.raises(ValueError, match="clean layout v2 and trainer CTA"):
        quiz.LordchristQuizSpec.model_validate(
            {
                **base,
                "trainer_cta": False,
                "scripture_references": [],
                "historical_references": ["Chronogr. 354"],
                "explanation": "Источник.\n\nChronogr. 354",
            }
        )

    with pytest.raises(ValueError, match="mixed-source quiz must cite scripture"):
        quiz.LordchristQuizSpec.model_validate(
            {
                **base,
                "trainer_cta": True,
                "scripture_references": ["Лк. 2:1–5"],
                "historical_references": ["Jos. Ant. 18.1"],
                "explanation": "Упоминание Лк. 2:1–5 в теле.\n\nJos. Ant. 18.1",
            }
        )


def test_series04_three_skipped_items_are_separated_into_distinct_recovery_specs() -> None:
    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)
    series05 = quiz.load_quiz_series(SERIES_05_PATH)
    series06 = quiz.load_quiz_series(SERIES_06_PATH)
    series07 = quiz.load_quiz_series(SERIES_07_PATH)
    christmas_ids = {item.publication_id for item in [*series05.items, *series06.items, *series07.items]}
    series07_last = series07.items[-1].scheduled_at

    handoff = json.loads(RECOVERY_HANDOFF_PATH.read_text(encoding="utf-8"))
    assert handoff["separated_from_series_05"] is True
    assert handoff["release_authorized"] is False
    assert {entry["publication_id"] for entry in handoff["do_not_replay_published_series_04_items"]} == (
        PUBLISHED_SERIES_04_IDS
    )

    candidates = handoff["skipped_items_recovery_candidates"]
    assert len(candidates) == 3
    assert {c["original_publication_id"] for c in candidates} == {
        "lordchrist-quiz-s04-melchizedek-greater",
        "lordchrist-quiz-s04-one-sacrifice",
        "lordchrist-quiz-s04-adam-christ",
    }
    assert not ({c["original_publication_id"] for c in candidates} & PUBLISHED_SERIES_04_IDS)

    series04 = quiz.load_quiz_series(quiz.series_spec_path("lordchrist-quiz-series-04"))
    s04_by_id = {item.publication_id: item for item in series04.items}

    for entry in candidates:
        spec_path = ROOT / entry["recovery_spec_path"]
        assert spec_path.is_file()
        spec = quiz.load_quiz_spec(spec_path)
        assert spec.publication_id == entry["recovery_publication_id"]
        assert spec.publication_id not in christmas_ids
        assert not spec.publication_id.startswith("lordchrist-quiz-s04-")
        assert spec.scheduled_at > series07_last
        assert spec.scheduled_at == datetime.fromisoformat(entry["proposed_scheduled_at"])

        orig = s04_by_id[entry["original_publication_id"]]
        assert spec.question == orig.question
        assert spec.options == orig.options
        assert spec.correct_option_index == orig.correct_option_index
        assert spec.explanation == orig.explanation
        assert spec.scripture_references == orig.scripture_references

        candidate = quiz.build_quiz_candidate(profile, spec, binding)
        assert candidate.release_authorized is False
        assert entry["candidate_digest"] == candidate.candidate_digest()
        payload = candidate.items[0].payload
        assert isinstance(payload, GenericTrainerQuizPayload)
        assert payload.description is None
        assert payload.explanation is not None
        assert payload.explanation.endswith(" Проверь себя ещё!")
        assert len(payload.explanation) <= 200

    missing_conditions = handoff["release_intake_checklist"]["missing_conditions"]
    assert len(missing_conditions) >= 3
    for cond in missing_conditions:
        assert isinstance(cond["condition"], str) and cond["condition"].strip()
        assert isinstance(cond["owner"], str) and cond["owner"].strip()


def test_series07_isaiah9_distinguishes_brenton_main_text_from_alexandrinus_note() -> None:
    series07 = quiz.load_quiz_series(SERIES_07_PATH)
    isaiah = next(
        item for item in series07.items if item.publication_id == "lordchrist-quiz-s07-isaiah9-father-eternity"
    )
    assert "LXX — «Отец будущего века»" not in isaiah.question
    assert "LXX: «Отец будущего века»" not in isaiah.explanation
    assert "Посланником великого совета" in isaiah.question
    assert "Александрийского кодекса" in isaiah.question
    assert "Посланник великого совета" in isaiah.explanation
    assert "Александрийскому кодексу" in isaiah.explanation
    assert isaiah.options[isaiah.correct_option_index] == "Отец будущего века"


def test_future_series_cadence_allows_owner_regime_steps_and_rejects_out_of_range() -> None:
    """Owner regime (2026-12-22): future series step freely by 1-3 days.

    Daily Christmas-intensiv slots and 2-3 day post-holiday slots may mix
    inside one series; zero-day (same-day) and 4-day+ gaps stay forbidden, so
    the lane never bursts past one quiz per day and never stretches beyond the
    approved interval. Frozen Series 01-04 keep the exact 48h rhythm.
    """
    raw = json.loads(SERIES_06_PATH.read_text(encoding="utf-8"))
    base = datetime.fromisoformat(raw["items"][0]["scheduled_at"])

    def with_steps(steps: list[int]) -> dict:
        clone = json.loads(json.dumps(raw))
        current = base
        for item, step in zip(clone["items"], [0, *steps], strict=True):
            current = current + timedelta(days=step)
            item["scheduled_at"] = current.isoformat()
        return clone

    # Any mix of 1/2/3-day steps validates for a future series.
    quiz.LordchristQuizSeriesSpec.model_validate(with_steps([3, 1, 2, 3, 1, 2, 3, 1, 2]))
    quiz.LordchristQuizSeriesSpec.model_validate(with_steps([1] * 9))

    same_day = with_steps([1, 1, 0, 1, 1, 1, 1, 1, 1])
    with pytest.raises(ValueError, match="one to three days apart"):
        quiz.LordchristQuizSeriesSpec.model_validate(same_day)

    too_sparse = with_steps([1, 1, 4, 1, 1, 1, 1, 1, 1])
    with pytest.raises(ValueError, match="one to three days apart"):
        quiz.LordchristQuizSeriesSpec.model_validate(too_sparse)

    # Frozen historical cadence: mixed steps stay forbidden for Series 01-04.
    s04 = json.loads(quiz.series_spec_path("lordchrist-quiz-series-04").read_text(encoding="utf-8"))
    s04["items"][1]["scheduled_at"] = (
        datetime.fromisoformat(s04["items"][0]["scheduled_at"]) + timedelta(days=1)
    ).isoformat()
    with pytest.raises(ValueError, match="exactly two days apart"):
        quiz.LordchristQuizSeriesSpec.model_validate(s04)
