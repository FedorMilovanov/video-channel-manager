from __future__ import annotations

import json
from pathlib import Path

import pytest

from video_channel_manager.editorial._bible_trainer_links import BIBLE_TRAINER_QUIZ_URL
from video_channel_manager.lordchrist_quiz_trainer import (
    QUIZ_TRAINER_LABEL,
    quiz_trainer_receipt_matches,
    render_quiz_trainer_explanation,
    require_quiz_trainer_payload,
)

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "content/telegram/lordchrist/quiz/lordchrist-quiz-series-04.json"


def test_pending_series04_explanations_preserve_every_editorial_character() -> None:
    original = SPEC.read_bytes()
    items = json.loads(original)["items"][-3:]
    assert [item["publication_id"] for item in items] == [
        "lordchrist-quiz-s04-one-sacrifice",
        "lordchrist-quiz-s04-faith-and-works",
        "lordchrist-quiz-s04-adam-christ",
    ]
    for item, expected_length in zip(items, (189, 172, 196), strict=True):
        explanation = item["explanation"]
        text, entities = render_quiz_trainer_explanation(explanation)
        assert text == explanation.replace("\n\n", "\n") + " " + QUIZ_TRAINER_LABEL
        assert len(text) == expected_length
        assert text.count("\n") == 1
        assert len(entities) == 1
        entity = entities[0]
        assert entity.type == "text_link"
        assert entity.url == BIBLE_TRAINER_QUIZ_URL
        assert entity.offset == len(text.removesuffix(QUIZ_TRAINER_LABEL).encode("utf-16-le")) // 2
        assert entity.length == len(QUIZ_TRAINER_LABEL.encode("utf-16-le")) // 2
    assert SPEC.read_bytes() == original


def test_exact_url_and_utf16_offset_with_astral_and_markup_characters() -> None:
    source = "📖 Текст & <смысл>.\n\nЕвр. 10:11–14."
    text, (link,) = render_quiz_trainer_explanation(source)
    assert text == source.replace("\n\n", "\n") + " " + QUIZ_TRAINER_LABEL
    assert link.url == "https://t.me/milovanovaibot?startapp=v1_tg_quiz__home"
    assert link.offset == len(text) - len(QUIZ_TRAINER_LABEL) + 1
    assert (
        text.encode("utf-16-le")[2 * link.offset : 2 * (link.offset + link.length)].decode("utf-16-le")
        == QUIZ_TRAINER_LABEL
    )


def test_exact_200_limit_and_no_silent_truncation() -> None:
    scripture = "Рим. 5:17–19."
    size = 200 - len(scripture) - len(QUIZ_TRAINER_LABEL) - 2
    source = "а" * size + "\n\n" + scripture
    assert len(render_quiz_trainer_explanation(source)[0]) == 200
    with pytest.raises(ValueError, match="editorial revision required"):
        render_quiz_trainer_explanation("а" + source)


@pytest.mark.parametrize(
    "source",
    [
        "Нет разделителя.",
        "Текст.\nЕвр. 10:11–14.",
        "Текст.\n\n\nЕвр. 10:11–14.",
        "Текст.\r\n\r\nЕвр. 10:11–14.",
        "\n\nЕвр. 10:11–14.",
        "Текст.\n\n ",
        "Проверь себя ещё!\n\nЕвр. 10:11–14.",
    ],
)
def test_invalid_editorial_source_is_rejected(source: str) -> None:
    with pytest.raises(ValueError):
        render_quiz_trainer_explanation(source)


def test_exact_trainer_payload_and_provider_receipt() -> None:
    text, entities = render_quiz_trainer_explanation("📖 Текст.\n\nРим. 5:17–19.")
    require_quiz_trainer_payload(text, entities)
    raw = entities[0].model_dump(mode="json")
    assert quiz_trainer_receipt_matches(text, entities, {"explanation": text, "explanation_entities": [raw]})


@pytest.mark.parametrize(
    "change",
    [
        {"url": "https://t.me/anotherbot"},
        {"url": "https://t.me/milovanovaibot?startapp=v1_tg_pin__home"},
        {"offset": 1},
        {"length": 1},
        {"type": "bold"},
    ],
)
def test_trainer_payload_rejects_entity_tampering(change: dict[str, object]) -> None:
    text, entities = render_quiz_trainer_explanation("Текст.\n\nЕвр. 10:11–14.")
    wrong = entities[0].model_copy(update=change)
    with pytest.raises(ValueError, match="canonical CTA"):
        require_quiz_trainer_payload(text, (wrong,))


def test_trainer_receipt_rejects_missing_drifted_or_additional_entities() -> None:
    text, entities = render_quiz_trainer_explanation("📖 Текст.\n\nРим. 5:17–19.")
    raw = entities[0].model_dump(mode="json")
    invalid = [
        None,
        {},
        {"explanation": text},
        {"explanation": text + "!", "explanation_entities": [raw]},
        {"explanation": text, "explanation_entities": []},
        {"explanation": text, "explanation_entities": [raw, raw]},
        {"explanation": text, "explanation_entities": [{**raw, "offset": entities[0].offset - 1}]},
        {"explanation": text, "explanation_entities": [{**raw, "offset": str(entities[0].offset)}]},
        {"explanation": text, "explanation_entities": [{**raw, "length": True}]},
        {"explanation": text, "explanation_entities": [{**raw, "url": "https://example.test"}]},
        {"explanation": text, "explanation_entities": [{**raw, "type": "url"}]},
    ]
    for returned_poll in invalid:
        assert not quiz_trainer_receipt_matches(text, entities, returned_poll)


def test_trainer_payload_rejects_missing_or_repeated_cta() -> None:
    text, entities = render_quiz_trainer_explanation("Текст.\n\nЕвр. 10:11–14.")
    for invalid in (text.removesuffix(QUIZ_TRAINER_LABEL), text + "\n" + QUIZ_TRAINER_LABEL):
        with pytest.raises(ValueError, match="invalid native quiz trainer explanation"):
            require_quiz_trainer_payload(invalid, entities)
    with pytest.raises(ValueError, match="canonical CTA"):
        require_quiz_trainer_payload(text, ())


def test_receipt_rejects_noncanonical_expected_payload() -> None:
    text, entities = render_quiz_trainer_explanation("Текст.\n\nЕвр. 10:11–14.")
    raw = entities[0].model_dump(mode="json")
    assert not quiz_trainer_receipt_matches(text, (), {"explanation": text, "explanation_entities": [raw]})


def test_receipt_rejects_malformed_entity_object() -> None:
    text, entities = render_quiz_trainer_explanation("Текст.\n\nЕвр. 10:11–14.")
    assert not quiz_trainer_receipt_matches(text, entities, {"explanation": text, "explanation_entities": ["invalid"]})


def test_scripture_reference_rejects_trailing_whitespace_before_cta() -> None:
    with pytest.raises(ValueError, match="scripture reference"):
        render_quiz_trainer_explanation("Текст.\\n\\nЕвр. 10:11–14. ")
