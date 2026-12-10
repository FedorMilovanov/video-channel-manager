from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from video_channel_manager.telegram_channel_profile import TelegramChannelProfile, load_channel_profile
from video_channel_manager.telegram_immediate_message import (
    PreparedImmediateMessage,
    prepare_immediate_message,
    validate_prepared_message,
    verified_receipt_digest,
)
from video_channel_manager.telegram_multichannel_transport import GenericSendReceipt
from video_channel_manager.telegram_target_binding import TelegramTargetBinding, load_target_binding
from video_channel_manager.telegram_writer_claims import WriterClaim

ROOT = Path(__file__).resolve().parents[1]
CHANNELS = ROOT / "content/telegram/channels"


@pytest.fixture
def target() -> tuple[TelegramChannelProfile, TelegramTargetBinding]:
    profile = load_channel_profile(CHANNELS / "lordchrist-rich.json")
    return profile, load_target_binding(CHANNELS / "lordchrist-rich-target-binding.json", profile)


def prepare(
    target: tuple[TelegramChannelProfile, TelegramTargetBinding],
    suffix: str = "first",
    text: str = "<b>Тест</b>\n\nМир &amp; любовь.",
) -> PreparedImmediateMessage:
    profile, binding = target
    return prepare_immediate_message(
        profile, binding, publication_id=profile.publication_id_prefix + suffix, html_text=text
    )


def test_local_and_hosted_preview_have_same_request(
    target: tuple[TelegramChannelProfile, TelegramTargetBinding],
) -> None:
    first = prepare(target)
    restored = PreparedImmediateMessage.model_validate_json(first.model_dump_json())
    validate_prepared_message(*target, restored, approved_request_sha256=first.request_sha256)
    assert first == restored
    assert first.payload.expected_plain_text == "Тест\n\nМир & любовь."


def test_content_identity_independent_of_publication_id_and_html_alias(
    target: tuple[TelegramChannelProfile, TelegramTargetBinding],
) -> None:
    first = prepare(target)
    second = prepare(target, "second", "<strong>Тест</strong>\n\nМир &amp; любовь.")
    assert first.content_sha256 == second.content_sha256
    assert first.request_sha256 != second.request_sha256


def test_new_text_requires_new_approval(target: tuple[TelegramChannelProfile, TelegramTargetBinding]) -> None:
    first = prepare(target)
    second = prepare(target, text="Новая версия")
    assert first.content_sha256 != second.content_sha256
    with pytest.raises(ValueError):
        validate_prepared_message(*target, second, approved_request_sha256=first.request_sha256)


def test_tampered_preview_refused(target: tuple[TelegramChannelProfile, TelegramTargetBinding]) -> None:
    first = prepare(target)
    altered = first.model_copy(update={"chat_id": first.chat_id - 1})
    with pytest.raises(ValueError):
        validate_prepared_message(*target, altered, approved_request_sha256=first.request_sha256)


@pytest.mark.parametrize("text", [" ", "x" * 4097, "<script>bad</script>", "<b>unfinished"])
def test_invalid_text_fails_in_prepare(target: tuple[TelegramChannelProfile, TelegramTargetBinding], text: str) -> None:
    with pytest.raises(ValueError):
        prepare(target, text=text)


@pytest.fixture
def operation(
    target: tuple[TelegramChannelProfile, TelegramTargetBinding],
) -> tuple[PreparedImmediateMessage, WriterClaim, GenericSendReceipt]:
    prepared = prepare(target)
    payload = prepared.payload
    now = datetime.now(UTC)
    claim = WriterClaim(
        project_key=payload.project_key,
        chat_id=prepared.chat_id,
        bot_id=prepared.bot_id,
        publication_id=payload.publication_id,
        content_sha256=prepared.content_sha256,
        payload_sha256=payload.provider_payload_sha256,
        runtime_sha="a" * 40,
        dispatch_mode="manual",
        publication_date=date(2026, 12, 10),
        attempt_id="b" * 32,
        claimed_at=now,
    )
    username = payload.channel_username.removeprefix("@")
    receipt = GenericSendReceipt(
        schema_name="video-channel-manager.telegram-generic-send-receipt",
        schema_version=1,
        project_key=claim.project_key,
        publication_id=claim.publication_id,
        provider_payload_sha256=claim.payload_sha256,
        chat_id=claim.chat_id,
        chat_username=username,
        message_id=42,
        message_url=f"https://t.me/{username}/42",
        verified_at_utc=now + timedelta(seconds=1),
    )
    return prepared, claim, receipt


def test_verified_receipt_bound_to_attempt(
    operation: tuple[PreparedImmediateMessage, WriterClaim, GenericSendReceipt],
) -> None:
    prepared, claim, receipt = operation
    first = verified_receipt_digest(prepared, claim, receipt)
    assert first.startswith("sha256:")
    assert first != verified_receipt_digest(prepared, claim.model_copy(update={"attempt_id": "c" * 32}), receipt)


@pytest.mark.parametrize(
    "update",
    [
        {"chat_id": -123},
        {"publication_id": "wrong"},
        {"message_url": "https://example.invalid/42"},
        {"provider_payload_sha256": "sha256:" + "f" * 64},
        {"verified_at_utc": datetime(2000, 1, 1, tzinfo=UTC)},
        {"message_id": 0},
    ],
)
def test_wrong_receipt_cannot_be_accepted(
    operation: tuple[PreparedImmediateMessage, WriterClaim, GenericSendReceipt], update: dict[str, Any]
) -> None:
    prepared, claim, receipt = operation
    with pytest.raises(ValueError):
        verified_receipt_digest(prepared, claim, receipt.model_copy(update=update))


def test_native_quote_and_utf16_entities(target: tuple[TelegramChannelProfile, TelegramTargetBinding]) -> None:
    from video_channel_manager.telegram_html_entities import message_entities_match

    message = prepare(target, text="<b>?? ????</b>\n\n<blockquote>??????</blockquote>\n<i>?????. 15:1</i>")
    entities = message.payload.expected_entities
    quote = next(entity for entity in entities if entity.type == "blockquote")
    assert quote.offset == 9
    assert quote.length == 6
    returned = [e.model_dump(mode="json") for e in entities]
    assert message_entities_match(entities, returned)
    assert not message_entities_match(entities, [e for e in returned if e["type"] != "blockquote"])
    assert not message_entities_match(
        entities, [{**e, "type": "expandable_blockquote"} if e["type"] == "blockquote" else e for e in returned]
    )


@pytest.mark.parametrize(
    "text",
    [
        "<blockquote expandable>??????</blockquote>",
        "<blockquote><blockquote>??????</blockquote></blockquote>",
        "<b><blockquote>??????</blockquote></b>",
    ],
)
def test_unsupported_quote_variants_refused(
    target: tuple[TelegramChannelProfile, TelegramTargetBinding], text: str
) -> None:
    with pytest.raises(ValueError):
        prepare(target, text=text)


def test_cli_preview_is_provider_inert_and_preserves_exact_bytes(
    target: tuple[TelegramChannelProfile, TelegramTargetBinding],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import sys
    from video_channel_manager.telegram_channel_cli import main

    profile, binding = target
    html = tmp_path / "post.html"
    raw = "<b>?? ????</b>\n\n<blockquote>??????</blockquote>\n<i>?????. 15:1</i>"
    html.write_bytes(raw.encode("utf-8"))
    monkeypatch.delenv(profile.bot_token_env, raising=False)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram-channel",
            "preview-immediate-message",
            "--profile",
            str(CHANNELS / "lordchrist-rich.json"),
            "--binding",
            str(CHANNELS / "lordchrist-rich-target-binding.json"),
            "--publication-id",
            profile.publication_id_prefix + "cli-preview",
            "--html",
            str(html),
        ],
    )
    assert main() == 0
    prepared = PreparedImmediateMessage.model_validate_json(capsys.readouterr().out)
    assert prepared.payload.html_text == raw
    validate_prepared_message(profile, binding, prepared, approved_request_sha256=prepared.request_sha256)


def test_immediate_and_scheduled_same_content_digest(
    target: tuple[TelegramChannelProfile, TelegramTargetBinding],
) -> None:
    from video_channel_manager.telegram_multichannel_transport import render_message_payload
    from video_channel_manager.telegram_writer_runtime import canonical_content_sha256

    profile, _binding = target
    html = "<b>Same</b>\n\n<blockquote>Quote</blockquote>"
    direct = prepare(target, "immediate-proof", html)
    scheduled = render_message_payload(
        profile, publication_id=profile.publication_id_prefix + "scheduled-proof", html_text=html
    )
    assert direct.content_sha256 == canonical_content_sha256(scheduled)
    assert direct.payload.provider_payload_sha256 != scheduled.provider_payload_sha256
