from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_multichannel_transport import (
    GenericTargetProof,
    TelegramApiError,
    preflight_channel,
    render_photo_payload,
    send_photo_once,
)

ROOT = Path(__file__).resolve().parents[1]
SVODKA_PROFILE = ROOT / "content/telegram/channels/svodka.json"
CHAT_ID = -1003527567039
BOT_ID = 8716602202
BOT_USERNAME = "preaching_mp3_bot"
NOW = datetime(2026, 8, 16, 16, 0, tzinfo=UTC)


def _profile():
    return load_channel_profile(SVODKA_PROFILE).model_copy(update={"provider_writes_authorized": True})


def _target(profile) -> GenericTargetProof:
    return GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        bot_id=BOT_ID,
        bot_username=BOT_USERNAME,
        chat_id=CHAT_ID,
        chat_username="deep_info_life",
        chat_title="СВОДКА",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=NOW,
    )


def _photo_payload(profile, media_path: Path, media: bytes):
    return render_photo_payload(
        profile,
        publication_id="svodka-photo-contract-test",
        caption="Точный caption для photo transport.",
        media_path=str(media_path),
        media_sha256="sha256:" + hashlib.sha256(media).hexdigest(),
        media_byte_size=len(media),
        media_filename="proof.jpg",
    )


def _photo_result(
    payload,
    *,
    caption: str | None = None,
    photo: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "ok": True,
        "result": {
            "message_id": 91,
            "chat": {"id": CHAT_ID, "username": "deep_info_life", "type": "channel"},
            "caption": payload.caption if caption is None else caption,
            "photo": ([{"file_id": "exact-provider-photo", "width": 100, "height": 100}] if photo is None else photo),
        },
    }


def _write_relative_media(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    media: bytes,
) -> Path:
    monkeypatch.chdir(tmp_path)
    media_path = Path("proof.jpg")
    media_path.write_bytes(media)
    return media_path


def test_render_photo_payload_binds_exact_media_identity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = _profile()
    media = b"exact-jpeg-bytes-for-contract"
    media_path = _write_relative_media(tmp_path, monkeypatch, media)
    payload = _photo_payload(profile, media_path, media)

    changed = render_photo_payload(
        profile,
        publication_id=payload.publication_id,
        caption=payload.caption + "x",
        media_path=str(media_path),
        media_sha256=payload.media_sha256,
        media_byte_size=payload.media_byte_size,
        media_filename=payload.media_filename,
    )
    assert payload.provider_payload_sha256 != changed.provider_payload_sha256
    assert payload.media_sha256.endswith(hashlib.sha256(media).hexdigest())


def test_send_photo_once_uses_single_multipart_mutation_with_exact_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = _profile()
    target = _target(profile)
    media = b"exact-jpeg-bytes-for-send"
    media_path = _write_relative_media(tmp_path, monkeypatch, media)
    payload = _photo_payload(profile, media_path, media)
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        body = request.content
        assert b'name="chat_id"' in body
        assert str(CHAT_ID).encode() in body
        assert b'name="caption"' in body
        assert payload.caption.encode("utf-8") in body
        assert b'filename="proof.jpg"' in body
        assert media in body
        return httpx.Response(200, json=_photo_result(payload), request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        receipt = send_photo_once(profile, target, payload, token="test-token", client=client, now=NOW)

    assert len(captured) == 1
    assert captured[0].url.path.endswith("/bottest-token/sendPhoto")
    assert receipt.message_id == 91
    assert receipt.provider_effect == "verified"


def test_send_photo_once_rejects_local_media_drift_before_http(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = _profile()
    target = _target(profile)
    reviewed = b"reviewed-media"
    media_path = _write_relative_media(tmp_path, monkeypatch, reviewed)
    payload = _photo_payload(profile, media_path, reviewed)
    media_path.write_bytes(b"mutated-media")
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500, json={"ok": False}, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match=r"byte-size|SHA-256"):
            send_photo_once(profile, target, payload, token="test-token", client=client, now=NOW)
    assert calls == 0


def test_send_photo_once_marks_returned_caption_drift_as_ambiguous(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = _profile()
    target = _target(profile)
    media = b"media"
    media_path = _write_relative_media(tmp_path, monkeypatch, media)
    payload = _photo_payload(profile, media_path, media)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_photo_result(payload, caption="wrong"), request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TelegramApiError, match="caption") as exc_info:
            send_photo_once(profile, target, payload, token="test-token", client=client, now=NOW)
    assert exc_info.value.provider_effect == "may_exist"


def test_send_photo_once_marks_missing_photo_echo_as_ambiguous(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = _profile()
    target = _target(profile)
    media = b"media"
    media_path = _write_relative_media(tmp_path, monkeypatch, media)
    payload = _photo_payload(profile, media_path, media)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_photo_result(payload, photo=[]), request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TelegramApiError, match="without photo data") as exc_info:
            send_photo_once(profile, target, payload, token="test-token", client=client, now=NOW)
    assert exc_info.value.provider_effect == "may_exist"


def test_send_photo_once_does_not_retry_telegram_5xx(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile = _profile()
    target = _target(profile)
    media = b"media"
    media_path = _write_relative_media(tmp_path, monkeypatch, media)
    payload = _photo_payload(profile, media_path, media)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            503,
            json={"ok": False, "error_code": 503, "description": "upstream"},
            request=request,
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TelegramApiError) as exc_info:
            send_photo_once(profile, target, payload, token="test-token", client=client, now=NOW)
    assert calls == 1
    assert exc_info.value.provider_effect == "may_exist"
    assert exc_info.value.retryable is False


def test_preflight_uses_exact_get_chat_member_for_configured_bot() -> None:
    profile = _profile()
    methods: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        methods.append(method)
        payload = json.loads(request.content.decode("utf-8"))
        if method == "getMe":
            body = {"ok": True, "result": {"id": BOT_ID, "is_bot": True, "username": BOT_USERNAME}}
        elif method == "getChat":
            assert payload["chat_id"] in {CHAT_ID, "@deep_info_life"}
            body = {
                "ok": True,
                "result": {
                    "id": CHAT_ID,
                    "username": "deep_info_life",
                    "title": "СВОДКА",
                    "type": "channel",
                },
            }
        elif method == "getChatMember":
            assert payload == {"chat_id": CHAT_ID, "user_id": BOT_ID}
            body = {
                "ok": True,
                "result": {
                    "status": "administrator",
                    "user": {"id": BOT_ID, "is_bot": True, "username": BOT_USERNAME},
                    "can_post_messages": True,
                },
            }
        else:
            raise AssertionError(f"unexpected Telegram method: {method}")
        return httpx.Response(200, json=body, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        proof = preflight_channel(
            profile,
            token="test-token",
            expected_chat_id=CHAT_ID,
            expected_bot_id=BOT_ID,
            expected_bot_username=BOT_USERNAME,
            client=client,
            now=NOW,
        )

    assert methods == ["getMe", "getChat", "getChat", "getChatMember"]
    assert proof.bot_id == BOT_ID
    assert proof.member_status == "administrator"
    assert proof.can_post_messages is True


def test_preflight_rejects_get_chat_member_identity_drift() -> None:
    profile = _profile()

    def handler(request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        if method == "getMe":
            body = {"ok": True, "result": {"id": BOT_ID, "is_bot": True, "username": BOT_USERNAME}}
        elif method == "getChat":
            body = {
                "ok": True,
                "result": {
                    "id": CHAT_ID,
                    "username": "deep_info_life",
                    "title": "СВОДКА",
                    "type": "channel",
                },
            }
        else:
            body = {
                "ok": True,
                "result": {
                    "status": "administrator",
                    "user": {"id": BOT_ID + 1, "is_bot": True, "username": BOT_USERNAME},
                    "can_post_messages": True,
                },
            }
        return httpx.Response(200, json=body, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TelegramApiError, match="different bot") as exc_info:
            preflight_channel(
                profile,
                token="test-token",
                expected_chat_id=CHAT_ID,
                expected_bot_id=BOT_ID,
                expected_bot_username=BOT_USERNAME,
                client=client,
                now=NOW,
            )
    assert exc_info.value.provider_effect == "not_dispatched"


def test_rich_photo_html_multipart_preserves_formatted_entities_and_source_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from video_channel_manager.telegram_multichannel_transport import (
        GenericRichPhotoPayload,
        render_rich_photo_payload,
    )

    profile = _profile()
    target = _target(profile)
    media = b"exact-rich-photo-contract-bytes"
    media_path = _write_relative_media(tmp_path, monkeypatch, media)
    html = (
        "🥐 <b>Круассан</b>\n\n<i>Венские корни</i>\n\n"
        '📖 <a href="https://french.milovicake.ru/articles/croissant-history/">Milovi School</a>'
    )
    payload = render_rich_photo_payload(
        profile,
        publication_id="svodka-photo-html-contract-test",
        html_caption=html,
        media_path=str(media_path),
        media_sha256="sha256:" + hashlib.sha256(media).hexdigest(),
        media_byte_size=len(media),
        media_filename="proof.jpg",
    )
    assert isinstance(payload, GenericRichPhotoPayload)
    assert payload.schema_version == 2
    assert len(payload.expected_caption_entities) == 3
    assert payload.expected_plain_caption.startswith("🥐 Круассан")
    old = render_photo_payload(
        profile,
        publication_id=payload.publication_id,
        caption=html,
        media_path=str(media_path),
        media_sha256=payload.media_sha256,
        media_byte_size=len(media),
        media_filename="proof.jpg",
    )
    assert old.provider_payload_sha256 != payload.provider_payload_sha256
    changes = render_rich_photo_payload(
        profile,
        publication_id=payload.publication_id,
        html_caption=html.replace("<b>", "<i>").replace("</b>", "</i>"),
        media_path=str(media_path),
        media_sha256=payload.media_sha256,
        media_byte_size=len(media),
        media_filename="proof.jpg",
    )
    assert changes.provider_payload_sha256 != payload.provider_payload_sha256
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert b'name="parse_mode"' in request.content
        assert b"HTML" in request.content
        assert html.encode("utf-8") in request.content
        assert media in request.content
        response = _photo_result(payload, caption=payload.expected_plain_caption)
        response["result"]["caption_entities"] = [
            e.model_dump(mode="json", exclude_none=True) for e in payload.expected_caption_entities
        ]
        response["result"]["caption_entities"].append({"type": "hashtag", "offset": 0, "length": 2})
        return httpx.Response(200, json=response, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        receipt = send_photo_once(profile, target, payload, token="test-token", client=client, now=NOW)
    assert len(calls) == 1
    assert receipt.message_id == 91
    assert receipt.provider_effect == "verified"


def test_rich_photo_mismatched_telegram_link_is_not_verified(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from video_channel_manager.telegram_multichannel_transport import render_rich_photo_payload

    profile = _profile()
    media = b"same-photo"
    media_path = _write_relative_media(tmp_path, monkeypatch, media)
    payload = render_rich_photo_payload(
        profile,
        publication_id="svodka-photo-html-link-drift",
        html_caption='<b>Факт</b> <a href="https://example.test/good">источник</a>',
        media_path=str(media_path),
        media_sha256="sha256:" + hashlib.sha256(media).hexdigest(),
        media_byte_size=len(media),
        media_filename="proof.jpg",
    )
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        response = _photo_result(payload, caption=payload.expected_plain_caption)
        entities = [e.model_dump(mode="json", exclude_none=True) for e in payload.expected_caption_entities]
        for e in entities:
            if e["type"] == "text_link":
                e["url"] = "https://example.test/wrong"
        response["result"]["caption_entities"] = entities
        return httpx.Response(200, json=response, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TelegramApiError, match="formatting/source link") as ex:
            send_photo_once(profile, _target(profile), payload, token="test-token", client=client, now=NOW)
    assert ex.value.provider_effect == "may_exist"
    assert calls == 1


def test_legacy_photo_class_rejects_fake_v2_without_typed_html_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pydantic import ValidationError
    from video_channel_manager.telegram_multichannel_transport import GenericPhotoPayload

    profile = _profile()
    media = b"schema-identity"
    path = _write_relative_media(tmp_path, monkeypatch, media)
    legacy = _photo_payload(profile, path, media)
    raw = legacy.model_dump(mode="json")
    raw["schema_version"] = 2
    with pytest.raises(ValidationError, match="masquerade"):
        GenericPhotoPayload.model_validate(raw)


def test_rich_photo_accepts_single_trailing_newline_omitted_by_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Telegram HTML caption echo may omit its final LF without changing content or links."""
    from video_channel_manager.telegram_multichannel_transport import render_rich_photo_payload

    profile = _profile()
    media = b"rich-photo-terminal-newline"
    media_path = _write_relative_media(tmp_path, monkeypatch, media)
    html = '<b>История кондитеров</b>\n<a href="https://milovicake.ru/">MILOVI CAKE</a>\n'
    payload = render_rich_photo_payload(
        profile,
        publication_id="svodka-rich-photo-terminal-newline",
        html_caption=html,
        media_path=str(media_path),
        media_sha256="sha256:" + hashlib.sha256(media).hexdigest(),
        media_byte_size=len(media),
        media_filename="proof.jpg",
    )
    assert payload.expected_plain_caption.endswith("\n")
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        response = _photo_result(payload, caption=payload.expected_plain_caption[:-1])
        response["result"]["caption_entities"] = [
            entity.model_dump(mode="json", exclude_none=True) for entity in payload.expected_caption_entities
        ]
        return httpx.Response(200, json=response, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        receipt = send_photo_once(profile, _target(profile), payload, token="test-token", client=client, now=NOW)
    assert receipt.message_id == 91
    assert receipt.provider_effect == "verified"
    assert len(requests) == 1


@pytest.mark.parametrize("drift", ["internal_text", "two_newlines"])
def test_rich_photo_never_ignores_body_or_multiple_newline_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, drift: str
) -> None:
    from video_channel_manager.telegram_multichannel_transport import render_rich_photo_payload

    profile = _profile()
    media = b"rich-photo-drift-guard"
    media_path = _write_relative_media(tmp_path, monkeypatch, media)
    html = '<b>История кондитеров</b>\n<a href="https://milovicake.ru/">MILOVI CAKE</a>\n'
    payload = render_rich_photo_payload(
        profile,
        publication_id="svodka-rich-photo-drift-guard",
        html_caption=html,
        media_path=str(media_path),
        media_sha256="sha256:" + hashlib.sha256(media).hexdigest(),
        media_byte_size=len(media),
        media_filename="proof.jpg",
    )
    returned = (
        payload.expected_plain_caption.replace("История", "Другая", 1)
        if drift == "internal_text"
        else payload.expected_plain_caption[:-2]
    )
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        response = _photo_result(payload, caption=returned)
        response["result"]["caption_entities"] = [
            entity.model_dump(mode="json", exclude_none=True) for entity in payload.expected_caption_entities
        ]
        return httpx.Response(200, json=response, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TelegramApiError, match="caption that differs") as info:
            send_photo_once(profile, _target(profile), payload, token="test-token", client=client, now=NOW)
    assert info.value.provider_effect == "may_exist"
    assert len(calls) == 1


def test_rich_photo_terminal_newline_never_weakens_source_link_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from video_channel_manager.telegram_multichannel_transport import render_rich_photo_payload

    profile = _profile()
    media = b"newline-link-identity"
    media_path = _write_relative_media(tmp_path, monkeypatch, media)
    payload = render_rich_photo_payload(
        profile,
        publication_id="svodka-rich-photo-link-identity",
        html_caption='<b>История</b>\n<a href="https://milovicake.ru/">Заказать</a>\n',
        media_path=str(media_path),
        media_sha256="sha256:" + hashlib.sha256(media).hexdigest(),
        media_byte_size=len(media),
        media_filename="proof.jpg",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        response = _photo_result(payload, caption=payload.expected_plain_caption[:-1])
        entities = [e.model_dump(mode="json", exclude_none=True) for e in payload.expected_caption_entities]
        for entity in entities:
            if entity["type"] == "text_link":
                entity["url"] = "https://example.com/wrong"
        response["result"]["caption_entities"] = entities
        return httpx.Response(200, json=response, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TelegramApiError, match="formatting/source link") as info:
            send_photo_once(profile, _target(profile), payload, token="test-token", client=client, now=NOW)
    assert info.value.provider_effect == "may_exist"


def test_original_milovi_history_caption_has_exactly_one_terminal_lf() -> None:
    """Bound this compatibility case to the original owner-published release, without sending it again."""
    runtime = ROOT / "content/telegram/milovi-cake/releases/milovi-feed-20261107-003-runtime.json"
    payload = json.loads(runtime.read_text(encoding="utf-8"))["items"][0]["payload"]
    assert payload["schema_version"] == 2
    assert payload["expected_plain_caption"].endswith("\n")
    assert not payload["expected_plain_caption"].endswith("\n\n")
    assert len(payload["expected_caption_entities"]) == 4
