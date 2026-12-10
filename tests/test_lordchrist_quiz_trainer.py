from __future__ import annotations

import json
from pathlib import Path

import pytest

from video_channel_manager.editorial._bible_trainer_links import BIBLE_TRAINER_QUIZ_URL
from video_channel_manager.lordchrist_quiz_trainer import QUIZ_TRAINER_LABEL, render_quiz_trainer_explanation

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
        assert text == explanation.replace("\n\n", "\n") + "\n" + QUIZ_TRAINER_LABEL
        assert len(text) == expected_length
        assert text.count("\n") == 2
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
    assert text == source.replace("\n\n", "\n") + "\n" + QUIZ_TRAINER_LABEL
    assert link.url == "https://t.me/milovanovaibot?startapp=v1_tg_quiz__home"
    assert link.offset == len(text) - len(QUIZ_TRAINER_LABEL) + 1
    assert text.encode("utf-16-le")[2 * link.offset : 2 * (link.offset + link.length)].decode(
        "utf-16-le"
    ) == QUIZ_TRAINER_LABEL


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
