"""Provider-inert rendering of the explicit native QUIZ trainer invitation.

No implicit dispatch injection: callers must bind the result to a reviewed
source and payload. Legacy release text and digests are not modified here.
"""

from __future__ import annotations

from html import escape

from video_channel_manager.editorial._bible_trainer_links import BIBLE_TRAINER_QUIZ_URL
from video_channel_manager.telegram_html_entities import GenericMessageEntity, parse_telegram_html

QUIZ_TRAINER_LABEL = "Проверь себя ещё!"


def render_quiz_trainer_explanation(
    explanation: str,
) -> tuple[str, tuple[GenericMessageEntity, ...]]:
    """Preserve the two original editorial lines, with one LF before the CTA.

    Fail closed instead of truncating Scripture or theology. The existing
    Telegram entity parser supplies UTF-16 offsets, including astral characters.
    """
    if "\r" in explanation or explanation.count("\n") != 2 or "\n\n" not in explanation:
        raise ValueError("trainer CTA requires the original two-line editorial explanation")
    body, scripture = explanation.split("\n\n")
    if not body.strip() or not scripture.strip() or QUIZ_TRAINER_LABEL in explanation:
        raise ValueError("trainer CTA requires nonempty original text without an existing invitation")
    prefix = f"{body}\n{scripture}\n"
    rendered, entities = parse_telegram_html(
        f'{escape(prefix)}<a href="{escape(BIBLE_TRAINER_QUIZ_URL, quote=True)}">'
        f"{escape(QUIZ_TRAINER_LABEL)}</a>"
    )
    if len(rendered) > 200:
        raise ValueError("trainer CTA exceeds Telegram explanation limit; editorial revision required")
    return rendered, entities

def require_quiz_trainer_payload(
    explanation: str,
    entities: tuple[GenericMessageEntity, ...],
) -> None:
    """Verify the exact CTA and reject alternate URLs, spans and additional entities."""
    lines = explanation.split("\n")
    if len(lines) != 3 or lines[-1] != QUIZ_TRAINER_LABEL:
        raise ValueError("invalid native quiz trainer explanation")
    canonical_text, canonical_entities = render_quiz_trainer_explanation(
        "\n\n".join(lines[:2])
    )
    if explanation != canonical_text or entities != canonical_entities:
        raise ValueError("native quiz trainer explanation or entities differ from the canonical CTA")


def quiz_trainer_receipt_matches(
    explanation: str,
    entities: tuple[GenericMessageEntity, ...],
    returned_poll: object,
) -> bool:
    """Exact Bot API response witness; false does not imply the send had no effect."""
    try:
        require_quiz_trainer_payload(explanation, entities)
    except ValueError:
        return False
    if not isinstance(returned_poll, dict) or returned_poll.get("explanation") != explanation:
        return False
    raw = returned_poll.get("explanation_entities")
    if not isinstance(raw, list) or len(raw) != 1 or not isinstance(raw[0], dict):
        return False
    entity = raw[0]
    if type(entity.get("offset")) is not int or type(entity.get("length")) is not int:
        return False
    return entity == entities[0].model_dump(mode="json")
