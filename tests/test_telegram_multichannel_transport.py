from __future__ import annotations

import hashlib

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_multichannel_transport import (
    MUTATION_TRANSPORT_RETRIES,
    READ_ONLY_TRANSPORT_RETRIES,
    GenericIllustratedQuizPayload,
    GenericRichMediaMessagePayload,
    GenericRichMessagePayload,
    GenericTargetProof,
    TelegramApiError,
    render_illustrated_quiz_payload,
    render_message_payload,
    render_poll_payload,
    render_rich_media_message_payload,
    render_rich_message_payload,
    rich_media_ref_from_path,
    send_message_once,
    send_rich_media_message_once,
    send_rich_message_once,
    send_poll_once,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
PROFILE_PATH = REPOSITORY_ROOT / "content/telegram/channels/svodka.json"
CHAT_ID = -1003527567039
BOT_ID = 8716602202
BOT_USERNAME = "preaching_mp3_bot"
NOW = datetime(2026, 8, 8, 1, 0, tzinfo=UTC)


def _profile():
    return load_channel_profile(PROFILE_PATH).model_copy(update={"provider_writes_authorized": True})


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


def _payload(profile):
    return render_poll_payload(
        profile,
        publication_id="svodka-transport-contract-test",
        question="Какой вариант верный?",
        options=("Первый", "Второй"),
        poll_type="quiz",
        correct_option_ids=(0,),
        explanation="Верный ответ — первый вариант.",
        description="- Сводка -\n\n📎 https://example.test/source\n\n#Сводка #Тест",
        is_anonymous=True,
    )


def _message_payload(profile):
    return render_message_payload(
        profile,
        publication_id="svodka-message-format-contract-test",
        html_text=(
            "- Сводка -\n\n"
            "⚡ <b>ТОЧНЫЙ ФАКТ</b>\n\n"
            "<i>Короткое пояснение.</i>\n\n"
            '📎 <a href="https://example.test/source">Первоисточник</a>\n\n'
            "#Сводка #Наука"
        ),
    )


def _url_free_message_payload(profile):
    return render_message_payload(
        profile,
        publication_id="svodka-message-no-url-contract-test",
        html_text=(
            "- Сводка -\n\n"
            "🧭 <b>ТОЧНЫЙ ТЕКСТ</b>\n\n"
            "<i>В сообщении нет ссылки, способной породить web preview.</i>\n\n"
            "#Сводка #Тест"
        ),
    )


def _telegram_result(
    payload,
    *,
    is_anonymous: bool = True,
    explanation: str | None = None,
    allows_revoting: bool | None = None,
    members_only: bool | None = None,
) -> dict[str, Any]:
    return {
        "ok": True,
        "result": {
            "message_id": 77,
            "chat": {
                "id": CHAT_ID,
                "username": "deep_info_life",
                "type": "channel",
            },
            "poll": {
                "id": "poll-contract-test",
                "question": payload.question,
                "options": [{"text": option, "voter_count": 0} for option in payload.options],
                "type": payload.poll_type,
                "is_anonymous": is_anonymous,
                "allows_multiple_answers": payload.allows_multiple_answers,
                "allows_revoting": payload.allows_revoting if allows_revoting is None else allows_revoting,
                "members_only": payload.members_only if members_only is None else members_only,
                "correct_option_ids": list(payload.correct_option_ids or ()),
                "explanation": payload.explanation if explanation is None else explanation,
                "description": payload.description,
            },
        },
    }


def _message_result(
    payload,
    *,
    source_url: str | None = None,
    link_preview_disabled: bool = True,
    include_link_preview_options: bool = True,
) -> dict[str, Any]:
    entities = [entity.model_dump(mode="json", exclude_none=True) for entity in payload.expected_entities]
    if source_url is not None:
        for entity in entities:
            if entity["type"] == "text_link":
                entity["url"] = source_url
    entities.append({"type": "hashtag", "offset": 66, "length": 7})
    result: dict[str, Any] = {
        "message_id": 78,
        "chat": {
            "id": CHAT_ID,
            "username": "deep_info_life",
            "type": "channel",
        },
        "text": payload.expected_plain_text,
        "entities": entities,
    }
    if include_link_preview_options:
        result["link_preview_options"] = {"is_disabled": link_preview_disabled}
    return {"ok": True, "result": result}


def _client(body: dict[str, Any], captured: dict[str, Any] | None = None) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if captured is not None:
            captured["url"] = str(request.url)
            captured["json"] = __import__("json").loads(request.content.decode("utf-8"))
        return httpx.Response(200, json=body, request=request)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_mutating_transport_never_retries_while_read_only_preflight_may_retry() -> None:
    assert MUTATION_TRANSPORT_RETRIES == 0
    assert READ_ONLY_TRANSPORT_RETRIES > 0


def test_send_message_once_rejects_payload_from_another_profile_before_dispatch() -> None:
    """The profile binding is checked before any provider request, not after a send."""

    profile = _profile()
    other = profile.model_copy(update={"channel_username": "OtherChannel"})
    payload = _message_payload(profile)
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        return httpx.Response(200, json=_message_result(payload), request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match="not bound to the selected channel profile"):
            send_message_once(other, _target(other), payload, token="test-token", client=client, now=NOW)

    assert requests == 0


def test_send_message_once_read_timeout_is_one_ambiguous_attempt() -> None:
    """A lost dispatch response is ambiguous, single attempt, and never retried."""

    profile = _profile()
    payload = _message_payload(profile)
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        raise httpx.ReadTimeout("lost response", request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TelegramApiError) as exc_info:
            send_message_once(profile, _target(profile), payload, token="test-token", client=client, now=NOW)

    assert requests == 1
    assert exc_info.value.provider_effect == "may_exist"
    assert exc_info.value.retryable is False


def test_send_poll_once_rejects_payload_from_another_profile_before_dispatch() -> None:
    profile = _profile()
    other = profile.model_copy(update={"channel_username": "OtherChannel"})
    payload = _payload(profile)
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        return httpx.Response(500, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match="not bound to the selected channel profile"):
            send_poll_once(other, _target(other), payload, token="test-token", client=client, now=NOW)

    assert requests == 0


def test_send_poll_once_read_timeout_is_one_ambiguous_attempt() -> None:
    profile = _profile()
    payload = _payload(profile)
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        raise httpx.ReadTimeout("lost response", request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TelegramApiError) as exc_info:
            send_poll_once(profile, _target(profile), payload, token="test-token", client=client, now=NOW)

    assert requests == 1
    assert exc_info.value.provider_effect == "may_exist"
    assert exc_info.value.retryable is False


@pytest.mark.parametrize(
    ("error_type", "effect", "retryable"),
    [
        (httpx.ConnectTimeout, "not_dispatched", True),
        (httpx.PoolTimeout, "not_dispatched", True),
        (httpx.WriteTimeout, "may_exist", False),
        (httpx.RemoteProtocolError, "may_exist", False),
    ],
)
def test_mutation_transport_timeout_classification_is_single_attempt(error_type, effect, retryable) -> None:
    profile = _profile()
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        raise error_type("synthetic transport failure", request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TelegramApiError) as error:
            send_poll_once(profile, _target(profile), _payload(profile), token="offline-test", client=client, now=NOW)

    assert requests == 1
    assert error.value.provider_effect == effect
    assert error.value.retryable is retryable
    if effect == "may_exist":
        assert error.value.retry_after_seconds is None


def test_send_message_once_verifies_exact_formatting_and_source_link_entities() -> None:
    profile = _profile()
    target = _target(profile)
    payload = _message_payload(profile)
    captured: dict[str, Any] = {}

    with _client(_message_result(payload), captured) as client:
        receipt = send_message_once(profile, target, payload, token="test-token", client=client, now=NOW)

    assert receipt.message_id == 78
    assert payload.schema_version == 2
    assert {entity.type for entity in payload.expected_entities} == {"bold", "italic", "text_link"}
    assert captured["json"]["text"] == payload.html_text
    assert captured["json"]["parse_mode"] == "HTML"
    assert captured["json"]["link_preview_options"] == {"is_disabled": True}


def test_send_message_once_accepts_omitted_link_preview_echo_for_url_free_message() -> None:
    profile = _profile()
    target = _target(profile)
    payload = _url_free_message_payload(profile)
    captured: dict[str, Any] = {}

    with _client(_message_result(payload, include_link_preview_options=False), captured) as client:
        receipt = send_message_once(profile, target, payload, token="test-token", client=client, now=NOW)

    assert receipt.message_id == 78
    assert receipt.provider_effect == "verified"
    assert captured["json"]["link_preview_options"] == {"is_disabled": True}


def test_send_message_once_rejects_omitted_link_preview_echo_for_url_bearing_message() -> None:
    profile = _profile()
    target = _target(profile)
    payload = _message_payload(profile)

    with _client(_message_result(payload, include_link_preview_options=False)) as client:
        with pytest.raises(TelegramApiError, match="omitted link-preview semantics") as exc_info:
            send_message_once(profile, target, payload, token="test-token", client=client, now=NOW)

    assert exc_info.value.provider_effect == "may_exist"


def test_send_message_once_rejects_returned_source_link_drift() -> None:
    profile = _profile()
    target = _target(profile)
    payload = _message_payload(profile)

    with _client(_message_result(payload, source_url="https://example.test/wrong")) as client:
        with pytest.raises(TelegramApiError, match="formatting or source-link") as exc_info:
            send_message_once(profile, target, payload, token="test-token", client=client, now=NOW)

    assert exc_info.value.provider_effect == "may_exist"


def test_send_message_once_rejects_returned_link_preview_drift() -> None:
    profile = _profile()
    target = _target(profile)
    payload = _message_payload(profile)

    with _client(_message_result(payload, link_preview_disabled=False)) as client:
        with pytest.raises(TelegramApiError, match="link-preview semantics") as exc_info:
            send_message_once(profile, target, payload, token="test-token", client=client, now=NOW)

    assert exc_info.value.provider_effect == "may_exist"


def test_send_poll_once_accepts_exact_quiz_and_uses_current_bot_api_fields() -> None:
    profile = _profile()
    target = _target(profile)
    payload = _payload(profile)
    captured: dict[str, Any] = {}

    with _client(_telegram_result(payload), captured) as client:
        receipt = send_poll_once(profile, target, payload, token="test-token", client=client, now=NOW)

    assert receipt.message_id == 77
    assert receipt.chat_id == CHAT_ID
    assert payload.schema_version == 4
    assert captured["json"]["correct_option_ids"] == [0]
    assert captured["json"]["is_anonymous"] is True
    assert captured["json"]["allows_multiple_answers"] is False
    assert captured["json"]["allows_revoting"] is False
    assert captured["json"]["members_only"] is False
    assert captured["json"]["explanation"] == payload.explanation
    assert captured["json"]["description"] == payload.description


def test_regular_poll_freezes_current_revoting_default_explicitly() -> None:
    profile = _profile()
    payload = render_poll_payload(
        profile,
        publication_id="svodka-regular-poll-contract-test",
        question="Какой вариант выбрать?",
        options=("Первый", "Второй"),
        poll_type="regular",
    )

    assert payload.allows_revoting is True
    assert payload.members_only is False


def test_multiple_correct_quiz_requires_multiple_answer_semantics() -> None:
    profile = _profile()

    with pytest.raises(ValueError, match="must allow multiple answers"):
        render_poll_payload(
            profile,
            publication_id="svodka-multi-answer-contract-test",
            question="Выберите правильные варианты",
            options=("Первый", "Второй", "Третий"),
            poll_type="quiz",
            correct_option_ids=(0, 1),
        )

    payload = render_poll_payload(
        profile,
        publication_id="svodka-multi-answer-contract-test",
        question="Выберите правильные варианты",
        options=("Первый", "Второй", "Третий"),
        poll_type="quiz",
        correct_option_ids=(0, 1),
        allows_multiple_answers=True,
    )
    assert payload.allows_multiple_answers is True


def test_send_poll_once_rejects_returned_anonymity_drift() -> None:
    profile = _profile()
    target = _target(profile)
    payload = _payload(profile)

    with _client(_telegram_result(payload, is_anonymous=False)) as client:
        with pytest.raises(TelegramApiError, match="anonymity") as exc_info:
            send_poll_once(profile, target, payload, token="test-token", client=client, now=NOW)

    assert exc_info.value.provider_effect == "may_exist"


def test_send_poll_once_rejects_returned_revoting_drift() -> None:
    profile = _profile()
    target = _target(profile)
    payload = _payload(profile)

    with _client(_telegram_result(payload, allows_revoting=True)) as client:
        with pytest.raises(TelegramApiError, match="revoting") as exc_info:
            send_poll_once(profile, target, payload, token="test-token", client=client, now=NOW)

    assert exc_info.value.provider_effect == "may_exist"


def test_send_poll_once_rejects_returned_membership_drift() -> None:
    profile = _profile()
    target = _target(profile)
    payload = _payload(profile)

    with _client(_telegram_result(payload, members_only=True)) as client:
        with pytest.raises(TelegramApiError, match="membership") as exc_info:
            send_poll_once(profile, target, payload, token="test-token", client=client, now=NOW)

    assert exc_info.value.provider_effect == "may_exist"


def test_send_poll_once_rejects_returned_quiz_explanation_drift() -> None:
    profile = _profile()
    target = _target(profile)
    payload = _payload(profile)

    with _client(_telegram_result(payload, explanation="Подменённое объяснение")) as client:
        with pytest.raises(TelegramApiError, match="explanation") as exc_info:
            send_poll_once(profile, target, payload, token="test-token", client=client, now=NOW)

    assert exc_info.value.provider_effect == "may_exist"


def _illustrated_payload(profile, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    media = b"reviewed-image-bytes"
    Path("answer.jpg").write_bytes(media)
    return render_illustrated_quiz_payload(
        profile,
        publication_id="svodka-illustrated-quiz-test",
        question="Which answer?",
        options=("One", "Two"),
        correct_option_ids=(1,),
        explanation="Answer with historical illustration.",
        media_path="answer.jpg",
        media_sha256="sha256:" + hashlib.sha256(media).hexdigest(),
        media_byte_size=len(media),
        media_filename="answer.jpg",
    )


def test_illustrated_quiz_roundtrip_and_multipart(tmp_path, monkeypatch) -> None:
    from pydantic import TypeAdapter

    from video_channel_manager.telegram_multichannel_payloads import GenericProviderPayload

    profile = _profile()
    target = _target(profile)
    payload = _illustrated_payload(profile, tmp_path, monkeypatch)
    restored = TypeAdapter(GenericProviderPayload).validate_json(payload.model_dump_json())
    assert isinstance(restored, GenericIllustratedQuizPayload)
    assert restored == payload
    calls = []

    def handler(request):
        calls.append(request)
        assert request.url.path.endswith("/sendPoll")
        assert "multipart/form-data" in request.headers["Content-Type"]
        body = request.content
        assert b'name="explanation_media"' in body
        assert b"attach://explanation_photo" in body
        assert b'name="explanation_photo"; filename="answer.jpg"' in body
        assert b"reviewed-image-bytes" in body
        assert b'name="correct_option_ids"' in body
        result = _telegram_result(payload)
        # Real Bot API PollMedia has no "type" discriminator.
        result["result"]["poll"]["explanation_media"] = {
            "photo": [{"file_id": "photo-id", "file_unique_id": "unique-id", "width": 100, "height": 100}],
        }
        return httpx.Response(200, json=result)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        receipt = send_poll_once(profile, target, restored, token="test-token", client=client, now=NOW)
    assert len(calls) == 1
    assert receipt.provider_effect == "verified"


def test_illustrated_quiz_missing_photo_echo_is_ambiguous(tmp_path, monkeypatch) -> None:
    profile = _profile()
    payload = _illustrated_payload(profile, tmp_path, monkeypatch)
    with httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=_telegram_result(payload)))
    ) as client:
        with pytest.raises(TelegramApiError, match="without verified explanation photo") as error:
            send_poll_once(profile, _target(profile), payload, token="test-token", client=client, now=NOW)
    assert error.value.provider_effect == "may_exist"
    assert not error.value.retryable


def test_illustrated_quiz_changed_media_never_dispatches(tmp_path, monkeypatch) -> None:
    profile = _profile()
    payload = _illustrated_payload(profile, tmp_path, monkeypatch)
    Path("answer.jpg").write_bytes(b"wrong-image")
    calls = []
    with httpx.Client(transport=httpx.MockTransport(calls.append)) as client:
        with pytest.raises(ValueError, match="byte-size differs"):
            send_poll_once(profile, _target(profile), payload, token="test-token", client=client, now=NOW)
    assert not calls


def test_illustrated_quiz_digest_covers_attachment(tmp_path, monkeypatch) -> None:
    profile = _profile()
    payload = _illustrated_payload(profile, tmp_path, monkeypatch)
    tampered = payload.model_copy(update={"media_filename": "changed.jpg"})
    calls = []
    with httpx.Client(transport=httpx.MockTransport(calls.append)) as client:
        with pytest.raises(ValueError, match="digest differs"):
            send_poll_once(profile, _target(profile), tampered, token="test-token", client=client, now=NOW)
    assert not calls


def test_illustrated_quiz_cannot_be_read_as_plain_v4(tmp_path, monkeypatch) -> None:
    from video_channel_manager.telegram_multichannel_transport import GenericPollPayload

    payload = _illustrated_payload(_profile(), tmp_path, monkeypatch)
    stripped = payload.model_dump(
        exclude={"media_path", "media_sha256", "media_byte_size", "media_filename", "media_mime_type"}
    )
    with pytest.raises(ValueError, match="cannot masquerade"):
        GenericPollPayload.model_validate(stripped)


@pytest.mark.parametrize(
    ("status", "body", "effect", "retryable"),
    [
        (200, {"error_code": 429, "result": {"message_id": 42}}, "may_exist", False),
        (200, {"unexpected": True}, "may_exist", False),
        (200, {"ok": False, "error_code": 429}, "may_exist", False),
        (429, {"ok": False, "error_code": 429, "result": {"message_id": 42}}, "may_exist", False),
        (403, {"ok": False, "error_code": 429}, "may_exist", False),
        (429, {"ok": False, "error_code": "429"}, "may_exist", False),
        (429, {"ok": True, "result": {"message_id": 42}}, "may_exist", False),
        (200, {"ok": True, "error_code": 429, "result": {"message_id": 42}}, "may_exist", False),
        (429, {"ok": False, "error_code": 429, "parameters": {"retry_after": 75}}, "confirmed_absent", True),
        (403, {"ok": False, "error_code": 403}, "confirmed_absent", False),
        (503, {"ok": False, "error_code": 503}, "may_exist", False),
    ],
)
def test_mutation_response_requires_consistent_absence_evidence(status, body, effect, retryable) -> None:
    profile = _profile()
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(status, json=body, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TelegramApiError) as error:
            send_poll_once(profile, _target(profile), _payload(profile), token="offline-test", client=client, now=NOW)
    assert error.value.provider_effect == effect
    assert error.value.retryable is retryable
    assert len(requests) == 1
    if retryable:
        assert error.value.retry_after_seconds == 75


@pytest.mark.parametrize(
    ("body", "headers"),
    [
        (
            {"ok": False, "error_code": 429},
            {},
        ),
        (
            {"ok": False, "error_code": 429, "parameters": {"retry_after": 75, "migrate_to_chat_id": -100}},
            {},
        ),
        (
            {"ok": False, "error_code": 429, "parameters": {"retry_after": 75}},
            {"Retry-After": "120"},
        ),
    ],
)
def test_mutation_429_with_ambiguous_retry_delay_is_not_retryable(body, headers) -> None:
    profile = _profile()
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        return httpx.Response(429, json=body, headers=headers, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TelegramApiError) as error:
            send_poll_once(profile, _target(profile), _payload(profile), token="offline-test", client=client, now=NOW)

    assert requests == 1
    assert error.value.provider_effect == "confirmed_absent"
    assert error.value.retryable is False
    assert error.value.retry_after_seconds is None


@pytest.mark.parametrize("value", [True, False, 42.9, "42", 0, -1, None])
def test_message_identity_never_coerces_provider_values(value):
    from video_channel_manager.telegram_multichannel_transport import _message_id

    with pytest.raises(TelegramApiError, match="invalid message_id") as err:
        _message_id({"message_id": value})
    assert err.value.provider_effect == "may_exist"
    assert not err.value.retryable


def test_message_identity_accepts_positive_integer():
    from video_channel_manager.telegram_multichannel_transport import _message_id

    assert _message_id({"message_id": 42}) == 42


def _rich_payload(profile):
    return render_rich_message_payload(
        profile,
        publication_id="svodka-rich-message-contract-test",
        html_text="<b>Длинный гимн</b>\n\n" + ("<i>Строфа гимна со словами.</i> " * 300),
    )


def _rich_result(payload, *, text: str | None = None) -> dict[str, Any]:
    return {
        "ok": True,
        "result": {
            "message_id": 79,
            "chat": {"id": CHAT_ID, "username": "deep_info_life", "type": "channel"},
            "rich_message": {
                "blocks": [
                    {
                        "type": "paragraph",
                        "text": [{"type": "text", "text": payload.expected_plain_text if text is None else text}],
                    }
                ]
            },
        },
    }


def test_render_rich_message_payload_bounds() -> None:
    profile = _profile()
    with pytest.raises(ValueError, match="over 4096"):
        render_rich_message_payload(
            profile,
            publication_id="svodka-rich-message-contract-test",
            html_text="<b>Коротко</b>",
        )
    payload = _rich_payload(profile)
    assert payload.schema_version == 3
    assert payload.rich_input_kind == "html"
    assert len(payload.expected_plain_text) > 4096
    assert GenericRichMessagePayload.model_validate(payload.model_dump(mode="json")) == payload
    with pytest.raises(ValueError, match="32768"):
        render_rich_message_payload(
            profile,
            publication_id="svodka-rich-message-contract-test",
            html_text="а" * 33000,
        )


def test_send_rich_message_once_uses_send_rich_message_and_verifies_text() -> None:
    profile = _profile()
    payload = _rich_payload(profile)
    captured: dict[str, Any] = {}
    with _client(_rich_result(payload), captured) as client:
        receipt = send_rich_message_once(profile, _target(profile), payload, token="test-token", client=client, now=NOW)
    assert receipt.message_id == 79
    assert receipt.provider_payload_sha256 == payload.provider_payload_sha256
    assert captured["url"].endswith("/sendRichMessage")
    assert captured["json"]["rich_message"] == {"html": payload.html_text}
    assert captured["json"]["chat_id"] == CHAT_ID


def test_send_rich_message_once_text_mismatch_is_may_exist() -> None:
    profile = _profile()
    payload = _rich_payload(profile)
    with _client(_rich_result(payload, text="Совсем другой текст")) as client:
        with pytest.raises(TelegramApiError) as exc_info:
            send_rich_message_once(profile, _target(profile), payload, token="test-token", client=client, now=NOW)
    assert exc_info.value.provider_effect == "may_exist"


def test_send_rich_message_once_rejects_payload_from_another_profile_before_dispatch() -> None:
    """The profile binding is checked before any provider request, not after a send."""

    profile = _profile()
    other = profile.model_copy(update={"channel_username": "OtherChannel"})
    payload = _rich_payload(profile)
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        return httpx.Response(200, json=_rich_result(payload), request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match="not bound to the selected channel profile"):
            send_rich_message_once(other, _target(other), payload, token="test-token", client=client, now=NOW)

    assert requests == 0


def test_send_rich_message_once_read_timeout_is_one_ambiguous_attempt() -> None:
    """A lost dispatch response is ambiguous, single attempt, and never retried."""

    profile = _profile()
    payload = _rich_payload(profile)
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        raise httpx.ReadTimeout("lost response", request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TelegramApiError) as exc_info:
            send_rich_message_once(profile, _target(profile), payload, token="test-token", client=client, now=NOW)

    assert requests == 1
    assert exc_info.value.provider_effect == "may_exist"
    assert exc_info.value.retryable is False


def _rich_media_payload(profile, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    media_path = tmp_path / "hymn-photo.jpg"
    media_path.write_bytes(b"\xff\xd8\xff\xe0jpeg-bytes-for-rich-media-test" * 4)
    monkeypatch.chdir(tmp_path)
    ref = rich_media_ref_from_path("hymn-photo-01", "hymn-photo.jpg")
    html_text = (
        "<b>Длинный гимн с фотографией</b>\n\n"
        + ("<i>Строфа гимна со словами.</i> " * 300)
        + '\n\n<img src="tg://photo?id=hymn-photo-01">\n\n<i>Подпись к фотографии.</i>'
    )
    payload = render_rich_media_message_payload(
        profile,
        publication_id="svodka-rich-media-contract-test",
        html_text=html_text,
        media=(ref,),
    )
    return payload, media_path


def test_render_rich_media_message_payload_references_must_match(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = _profile()
    payload, _ = _rich_media_payload(profile, tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="exactly match"):
        render_rich_media_message_payload(
            profile,
            publication_id="svodka-rich-media-contract-test",
            html_text="<b>Текст без фотографии</b>",
            media=payload.media,
        )
    assert payload.schema_version == 4
    assert payload.rich_input_kind == "html"
    assert GenericRichMediaMessagePayload.model_validate(payload.model_dump(mode="json")) == payload


def test_send_rich_media_message_once_uses_attach_media_and_verifies_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = _profile()
    payload, _ = _rich_media_payload(profile, tmp_path, monkeypatch)
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = request.content
        return httpx.Response(200, json=_rich_result(payload), request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        receipt = send_rich_media_message_once(
            profile, _target(profile), payload, token="test-token", client=client, now=NOW
        )
    assert receipt.message_id == 79
    assert receipt.provider_payload_sha256 == payload.provider_payload_sha256
    assert captured["url"].endswith("/sendRichMessage")
    assert b"tg://photo?id=hymn-photo-01" in captured["body"]
    assert b"attach://hymn-photo-01" in captured["body"]
    assert b"jpeg-bytes-for-rich-media-test" in captured["body"]


def test_send_rich_media_message_once_rejects_payload_from_another_profile_before_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The profile binding is checked before any provider request, not after a send."""

    profile = _profile()
    other = profile.model_copy(update={"channel_username": "OtherChannel"})
    payload, _ = _rich_media_payload(profile, tmp_path, monkeypatch)
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        return httpx.Response(200, json=_rich_result(payload), request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match="not bound to the selected channel profile"):
            send_rich_media_message_once(other, _target(other), payload, token="test-token", client=client, now=NOW)

    assert requests == 0


def test_send_rich_media_message_once_read_timeout_is_one_ambiguous_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lost dispatch response is ambiguous, single attempt, and never retried."""

    profile = _profile()
    payload, _ = _rich_media_payload(profile, tmp_path, monkeypatch)
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        raise httpx.ReadTimeout("lost response", request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TelegramApiError) as exc_info:
            send_rich_media_message_once(profile, _target(profile), payload, token="test-token", client=client, now=NOW)

    assert requests == 1
    assert exc_info.value.provider_effect == "may_exist"
    assert exc_info.value.retryable is False


def test_send_rich_media_message_once_text_mismatch_is_may_exist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = _profile()
    payload, _ = _rich_media_payload(profile, tmp_path, monkeypatch)
    with _client(_rich_result(payload, text="Совсем другой текст")) as client:
        with pytest.raises(TelegramApiError) as exc_info:
            send_rich_media_message_once(profile, _target(profile), payload, token="test-token", client=client, now=NOW)
    assert exc_info.value.provider_effect == "may_exist"
    assert exc_info.value.retryable is False


def test_send_rich_media_message_once_media_bytes_mismatch_before_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = _profile()
    payload, media_path = _rich_media_payload(profile, tmp_path, monkeypatch)
    media_path.write_bytes(b"tampered-bytes")
    requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        return httpx.Response(200, json=_rich_result(payload), request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match="media byte-size differs"):
            send_rich_media_message_once(profile, _target(profile), payload, token="test-token", client=client, now=NOW)

    assert requests == 0


def test_render_rich_message_payload_paragraphizes_bare_newlines() -> None:
    profile = _profile()
    long_line = "Строфа гимна со словами. " * 200
    payload = render_rich_message_payload(
        profile,
        publication_id="svodka-rich-paragraphize-test",
        html_text=f"<b>Заголовок</b>\n{long_line}\n\n<i>Второй абзац</i>\n{long_line}",
    )

    assert payload.html_text.startswith("<p><b>Заголовок</b><br>")
    assert "<p><i>Второй абзац</i><br>" in payload.html_text
    assert payload.expected_plain_text.startswith("Заголовок\n")


def test_send_rich_message_once_tolerates_telegram_symbol_normalization() -> None:
    profile = _profile()
    payload = render_rich_message_payload(
        profile,
        publication_id="svodka-rich-symbol-normalization-test",
        html_text="<b>🎵 Гимн</b>\n\n"
        + ("<i>Строфа гимна со словами.</i> " * 300)
        + "\n\n━━━━━━━━━━━━━━━\n\n<b>Конец</b>",
    )
    returned = payload.expected_plain_text.replace("🎵", "", 1).replace("━" * 15, "", 1)
    returned = returned.replace("\n\n", "", 1)
    with _client(_rich_result(payload, text=returned), {}) as client:
        receipt = send_rich_message_once(profile, _target(profile), payload, token="test-token", client=client, now=NOW)

    assert receipt.message_id == 79
    assert receipt.provider_effect == "verified"


def test_send_rich_message_once_word_substitution_is_still_may_exist() -> None:
    profile = _profile()
    payload = render_rich_message_payload(
        profile,
        publication_id="svodka-rich-word-substitution-test",
        html_text="<b>🎵 Гимн</b>\n\n" + ("<i>Строфа гимна со словами.</i> " * 300),
    )
    returned = payload.expected_plain_text.replace("Строфа", "Другая", 1)
    with _client(_rich_result(payload, text=returned), {}) as client:
        with pytest.raises(TelegramApiError, match="rich text that differs") as err:
            send_rich_message_once(profile, _target(profile), payload, token="test-token", client=client, now=NOW)

    assert err.value.provider_effect == "may_exist"


def test_rich_media_preserves_plain_siblings_and_nested_inline_text(tmp_path, monkeypatch):
    profile = _profile()
    payload, _ = _rich_media_payload(profile, tmp_path, monkeypatch)
    plain = payload.expected_plain_text
    response = _rich_result(payload)
    response["result"]["rich_message"]["blocks"] = [
        {
            "type": "paragraph",
            "text": [
                plain[:4],
                {
                    "type": "bold",
                    "text": [plain[4:8], {"type": "url", "url": "https://example.org", "text": plain[8:11]}],
                },
                plain[11:],
            ],
        },
        {"type": "photo", "photo": [{"file_id": "opaque"}]},
    ]
    with _client(response) as client:
        receipt = send_rich_media_message_once(
            profile, _target(profile), payload, token="test-token", client=client, now=NOW
        )
    assert receipt.message_id == 79
    assert receipt.provider_effect == "verified"


@pytest.mark.parametrize("extra", ["unreviewed-text", {"type": "unknown"}, None, 123])
def test_rich_mismatch_preserves_only_unverified_identity_not_text(extra):
    profile = _profile()
    payload = _rich_payload(profile)
    response = _rich_result(payload)
    response["result"]["rich_message"]["blocks"][0]["text"].append(extra)
    with _client(response) as client, pytest.raises(TelegramApiError, match="unverified_message_id=79") as err:
        send_rich_message_once(profile, _target(profile), payload, token="test-token", client=client, now=NOW)
    assert err.value.provider_effect == "may_exist"
    assert not err.value.retryable
    assert "unreviewed-text" not in str(err.value)
    if isinstance(extra, str):
        assert "returned_sha256=" in str(err.value)


def test_wrong_chat_never_yields_rich_reconciliation_id():
    profile = _profile()
    response = _rich_result(_rich_payload(profile))
    response["result"]["chat"]["id"] = CHAT_ID - 1
    with _client(response) as client, pytest.raises(TelegramApiError) as err:
        send_rich_message_once(
            profile, _target(profile), _rich_payload(profile), token="test-token", client=client, now=NOW
        )
    assert "unverified_message_id" not in str(err.value)
    assert err.value.provider_effect == "may_exist"
