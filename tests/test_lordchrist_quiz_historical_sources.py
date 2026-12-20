from __future__ import annotations

import json
from pathlib import Path

import pytest

from video_channel_manager import lordchrist_quiz as q
from video_channel_manager.lordchrist_quiz_trainer import quiz_trainer_receipt_matches
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_multichannel_transport import GenericTrainerQuizPayload


def _historical_data() -> dict[str, object]:
    original = q.load_quiz_series(q.series_spec_path("lordchrist-quiz-series-04")).items[0]
    data = original.model_dump(mode="json")
    data.update(
        publication_id="lordchrist-quiz-s05-history-test",
        question="Какой источник упоминает этот исторический факт?",
        scripture_references=[],
        historical_references=["Хронограф 354 г."],
        explanation="Этот факт приводится в раннем календаре.\n\nХронограф 354 г.",
        layout="v2",
        trainer_cta=True,
    )
    return data


def test_historical_source_renders_exact_post_vote_cta_without_scripture() -> None:
    spec = q.LordchristQuizSpec.model_validate(_historical_data())
    assert not spec.scripture_references
    assert q.build_poll_description(spec) is None
    profile = load_channel_profile(q.PROFILE_PATH)
    payload = q._render_spec_poll(profile, spec, include_trainer_cta=True)
    assert isinstance(payload, GenericTrainerQuizPayload)
    assert payload.question == spec.question
    assert payload.description is None
    assert payload.explanation is not None and "Хронограф 354 г." in payload.explanation
    assert len(payload.explanation) <= 200
    assert len(payload.explanation_entities) == 1
    entity = payload.explanation_entities[0]
    assert entity.url == "https://t.me/milovanovaibot?startapp=v1_tg_quiz__home"
    response = {"explanation": payload.explanation, "explanation_entities": [entity.model_dump(mode="json")]}
    assert quiz_trainer_receipt_matches(payload.explanation, payload.explanation_entities, response)


@pytest.mark.parametrize(
    "updates",
    [
        {"historical_references": []},
        {"historical_references": [""]},
        {"explanation": "Факт указан в источнике.\n\nДругой источник."},
        {"trainer_cta": False},
        {"layout": "v1", "hashtags": "#история"},
        {"scripture_references": ["Лк. 2:1"], "explanation": "Без библейской ссылки.\n\nХронограф 354 г."},
    ],
)
def test_historical_questions_fail_closed_on_missing_source_or_cta(updates: dict[str, object]) -> None:
    data = _historical_data()
    data.update(updates)
    with pytest.raises(ValueError):
        q.LordchristQuizSpec.model_validate(data)


def test_existing_series04_exact_review_hashes_are_unchanged() -> None:
    original = q.load_quiz_series(q.series_spec_path("lordchrist-quiz-series-04"))
    assert (
        tuple((item.publication_id, q.spec_source_sha256(item)) for item in original.items)
        == q.OWNER_SERIES04_APPROVED_ITEMS
    )


def test_historical_item_requires_review_of_real_source_not_fake_scripture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = q.load_quiz_series(q.series_spec_path("lordchrist-quiz-series-04"))
    historical = q.LordchristQuizSpec.model_validate(_historical_data())
    series = original.model_copy(
        update={"series_id": "lordchrist-quiz-series-05", "items": (historical, *original.items[1:])}
    )
    path = tmp_path / f"{series.series_id}.json"
    path.write_text(series.model_dump_json(indent=2) + "\n", encoding="utf-8")
    common = {
        "russian_reader_checked": True,
        "single_correct_answer_checked": True,
        "three_distractors_checked": True,
        "post_vote_explanation_checked": True,
    }
    reviews = [
        {
            "publication_id": item.publication_id,
            "source_sha256": q.spec_source_sha256(item),
            "status": "approved",
            "reviewer_type": "human",
            "prepared_by": "author",
            "reviewed_by": "reviewer",
            "review_url": "https://github.com/FedorMilovanov/video-channel-manager/pull/1#pullrequestreview-2",
            **common,
            **({"source_context_checked": True} if item.historical_references else {"scripture_context_checked": True}),
        }
        for item in series.items
    ]
    signoff = tmp_path / f"{series.series_id}-editorial-signoff.json"

    def write() -> None:
        signoff.write_text(
            json.dumps(
                {"series_id": series.series_id, "approval_state": "independent_human_approved", "items": reviews}
            ),
            encoding="utf-8",
        )

    write()
    monkeypatch.setattr(q, "QUIZ_DIR", tmp_path)
    monkeypatch.setenv("GITHUB_TOKEN", "test")
    seen: list[object] = []
    monkeypatch.setattr(q, "verify_quiz_review_provenance", lambda **kwargs: seen.append(kwargs))
    q.require_future_series_editorial_signoff(series)
    assert len(seen) == 1
    reviews[0]["source_context_checked"] = False
    write()
    with pytest.raises(ValueError, match="independent evidence"):
        q.require_future_series_editorial_signoff(series)

    mixed = q.LordchristQuizSpec.model_validate(
        {
            **historical.model_dump(mode="json"),
            "scripture_references": ["Лк. 2:1"],
            "explanation": "Сопоставление двух источников.\n\nЛк. 2:1; Хронограф 354 г.",
        }
    )
    series = series.model_copy(update={"items": (mixed, *series.items[1:])})
    path.write_text(series.model_dump_json(indent=2) + "\n", encoding="utf-8")
    reviews[0]["source_sha256"] = q.spec_source_sha256(mixed)
    reviews[0]["source_context_checked"] = True
    write()
    with pytest.raises(ValueError, match="independent evidence"):
        q.require_future_series_editorial_signoff(series)
    reviews[0]["scripture_context_checked"] = True
    write()
    q.require_future_series_editorial_signoff(series)


def test_mixed_scripture_and_history_require_both_real_references() -> None:
    data = _historical_data()
    data.update(
        scripture_references=["Лк. 2:1"], explanation="Сопоставление двух источников.\n\nЛк. 2:1; Хронограф 354 г."
    )
    spec = q.LordchristQuizSpec.model_validate(data)
    assert spec.scripture_references == ("Лк. 2:1",)
    assert spec.historical_references == ("Хронограф 354 г.",)
    data["explanation"] = "Лк. 2:1 относится к источникам.\n\nДругой документ."
    with pytest.raises(ValueError, match="historical source"):
        q.LordchristQuizSpec.model_validate(data)


def test_historical_source_cta_limit_and_utf16_offsets() -> None:
    label = "Хронограф 354 г."
    invitation = "Проверь себя ещё!"
    # The renderer replaces the source separator with one newline and adds one space.
    body = "😀" + "а" * (200 - 1 - len(label) - 1 - len(invitation) - 1)
    data = _historical_data()
    data["explanation"] = f"{body}\n\n{label}"
    spec = q.LordchristQuizSpec.model_validate(data)
    payload = q._render_spec_poll(load_channel_profile(q.PROFILE_PATH), spec, include_trainer_cta=True)
    assert isinstance(payload, GenericTrainerQuizPayload)
    assert payload.explanation is not None and len(payload.explanation) == 200
    expected_offset = len(payload.explanation[: payload.explanation.index(invitation)].encode("utf-16-le")) // 2
    assert payload.explanation_entities[0].offset == expected_offset
    data["explanation"] = f"{body}а\n\n{label}"
    with pytest.raises(ValueError, match="exceeds Telegram explanation limit"):
        q.LordchristQuizSpec.model_validate(data)


def test_mixed_source_scripture_must_be_in_source_line() -> None:
    data = _historical_data()
    data.update(scripture_references=["Лк. 2:1"], explanation="Лк. 2:1 содержит контекст.\n\nХронограф 354 г.")
    with pytest.raises(ValueError, match="scripture in the post-vote source line"):
        q.LordchristQuizSpec.model_validate(data)
