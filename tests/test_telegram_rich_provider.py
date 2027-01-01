from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from video_channel_manager.telegram_channel_profile import TelegramChannelProfile
from video_channel_manager.telegram_multichannel_transport import GenericMessagePayload, GenericTargetProof
from video_channel_manager.telegram_rich_provider import (
    RICH_MUTATION_TRANSPORT_RETRIES,
    ArchivedTelegramRichOutcome,
    HttpxTelegramRichMutationProvider,
    TelegramRichMessageDocument,
    TelegramRichOutcomeArchiveReceipt,
    TelegramRichProviderResponse,
    TelegramRichProviderTimeout,
    TelegramRichRequestTimeout,
    TelegramRichTargetBinding,
    publish_rich_once,
)
from video_channel_manager.telegram_target_binding import TelegramTargetBinding

NOW = datetime(2026, 8, 10, 20, 0, tzinfo=UTC)
CHAT_ID = -1003527567039
BOT_ID = 8716602202
PROFILE = TelegramChannelProfile(
    schema_name="video-channel-manager.telegram-channel-profile",
    schema_version=1,
    project_key="svodka",
    channel_username="@deep_info_life",
    channel_title="СВОДКА",
    publication_id_prefix="svodka-",
    timezone="Europe/Moscow",
    daily_verified_limit=2,
    state_branch="state/svodka-telegram",
    concurrency_group="svodka-telegram-publisher",
    bot_token_env="SVODKA_TELEGRAM_BOT_TOKEN",
    target_chat_id_env="SVODKA_TELEGRAM_CHAT_ID",
    target_bot_id_env="SVODKA_TELEGRAM_BOT_ID",
    target_bot_username_env="SVODKA_TELEGRAM_BOT_USERNAME",
    provider_writes_authorized=True,
)
PROFILE_SHA256 = PROFILE.digest
_FALLBACK_DIGEST_INPUT = {
    "kind": "message",
    "project_key": "svodka",
    "channel_username": "@deep_info_life",
    "publication_id": "svodka-rich-provider-contract",
    "profile_sha256": PROFILE_SHA256,
    "html_text": "Сводка",
    "expected_plain_text": "Сводка",
    "expected_entities": [],
    "parse_mode": "HTML",
    "link_preview_disabled": True,
}
PAYLOAD_SHA256 = (
    "sha256:"
    + hashlib.sha256(
        json.dumps(_FALLBACK_DIGEST_INPUT, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
)


class FakeProvider:
    def __init__(
        self,
        result: TelegramRichProviderResponse | Exception,
        *,
        identity_result: TelegramRichProviderResponse | Exception | None = None,
    ) -> None:
        self.result = result
        self.identity_result = identity_result
        self.identity_calls: list[TelegramRichRequestTimeout] = []
        self.calls: list[dict[str, Any]] = []

    def get_me(self, *, timeout: TelegramRichRequestTimeout) -> TelegramRichProviderResponse:
        self.identity_calls.append(timeout)
        if isinstance(self.identity_result, Exception):
            raise self.identity_result
        if self.identity_result is not None:
            return self.identity_result
        return TelegramRichProviderResponse(
            status_code=200,
            body={
                "ok": True,
                "result": {"id": BOT_ID, "is_bot": True, "username": "preaching_mp3_bot"},
            },
        )

    def send_rich_message(
        self,
        *,
        chat_id: int,
        rich_message: dict[str, Any],
        timeout: TelegramRichRequestTimeout,
    ) -> TelegramRichProviderResponse:
        self.calls.append({"chat_id": chat_id, "rich_message": rich_message, "timeout": timeout})
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class FakeArchiver:
    def __init__(self, events: list[str] | None = None, *, wrong_digest: bool = False) -> None:
        self.events = events
        self.wrong_digest = wrong_digest
        self.archived: list[bytes] = []

    def archive(
        self,
        outcome_bytes: bytes,
        *,
        outcome_sha256: str,
    ) -> TelegramRichOutcomeArchiveReceipt:
        if self.events is not None:
            self.events.append("archive")
        self.archived.append(outcome_bytes)
        return TelegramRichOutcomeArchiveReceipt(
            schema_name="video-channel-manager.telegram-rich-outcome-archive-receipt",
            schema_version=1,
            outcome_sha256=("sha256:" + "f" * 64) if self.wrong_digest else outcome_sha256,
            archive_reference="fake://durable/provider-outcome.json",
            durable_before_state_mutation=True,
        )


def _source_binding() -> TelegramTargetBinding:
    return TelegramTargetBinding(
        schema_name="video-channel-manager.telegram-target-binding",
        schema_version=1,
        project_key="svodka",
        channel_username="@deep_info_life",
        profile_sha256=PROFILE_SHA256,
        chat_id=CHAT_ID,
        chat_username="deep_info_life",
        bot_id=BOT_ID,
        bot_username="preaching_mp3_bot",
        can_post_messages=True,
        discovered_at_utc=NOW,
        discovery_method="getMe + getChat(@username) + getChat(numeric id) + getChatAdministrators",
        provider_write_performed=False,
    )


def _binding() -> TelegramRichTargetBinding:
    source_binding = _source_binding()
    return TelegramRichTargetBinding(
        schema_name="video-channel-manager.telegram-rich-target-binding",
        schema_version=1,
        project_key="svodka",
        channel_username="@deep_info_life",
        profile_sha256=PROFILE_SHA256,
        target_binding_sha256=source_binding.digest,
        source_binding=source_binding,
        chat_id=CHAT_ID,
        chat_username="deep_info_life",
        bot_id=BOT_ID,
        bot_username="preaching_mp3_bot",
    )


def _target(*, chat_id: int = CHAT_ID, bot_id: int = BOT_ID) -> GenericTargetProof:
    return GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key="svodka",
        channel_username="@deep_info_life",
        profile_sha256=PROFILE_SHA256,
        bot_id=bot_id,
        bot_username="preaching_mp3_bot",
        chat_id=chat_id,
        chat_username="deep_info_life",
        chat_title="СВОДКА",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=NOW,
    )


def _fallback() -> GenericMessagePayload:
    return GenericMessagePayload(
        schema_name="video-channel-manager.telegram-generic-message-payload",
        schema_version=2,
        project_key="svodka",
        channel_username="@deep_info_life",
        publication_id="svodka-rich-provider-contract",
        profile_sha256=PROFILE_SHA256,
        provider_payload_sha256=PAYLOAD_SHA256,
        html_text="Сводка",
        expected_plain_text="Сводка",
        expected_entities=(),
        parse_mode="HTML",
        link_preview_disabled=True,
    )


def _input_rich_message() -> dict[str, Any]:
    return {
        "blocks": [
            {"type": "heading", "text": "Сводка", "size": 2},
            {
                "type": "photo",
                "photo": {"type": "photo", "media": "telegram-file-id"},
                "caption": {"text": "Проверенное изображение"},
            },
            {"type": "paragraph", "text": [{"type": "bold", "text": "Точный факт"}, "."]},
        ],
        "skip_entity_detection": True,
    }


def _returned_rich_message(*, media_unique_id: str = "stable-photo-unique-id") -> dict[str, Any]:
    return {
        "blocks": [
            {"type": "heading", "text": "Сводка", "size": 2},
            {
                "type": "photo",
                "photo": [
                    {
                        "file_id": "returned-photo-file-id",
                        "file_unique_id": media_unique_id,
                        "width": 1280,
                        "height": 720,
                        "file_size": 123456,
                    }
                ],
                "caption": {"text": "Проверенное изображение"},
            },
            {"type": "paragraph", "text": [{"type": "bold", "text": "Точный факт"}, "."]},
        ]
    }


def _document() -> TelegramRichMessageDocument:
    return TelegramRichMessageDocument(
        schema_name="video-channel-manager.telegram-rich-message-document",
        schema_version=1,
        publication_id="svodka-rich-provider-contract",
        target=_binding(),
        input_rich_message=_input_rich_message(),
        expected_returned_rich_message=_returned_rich_message(),
        legacy_fallback=_fallback(),
    )


def _telegram_response(
    *,
    rich_message: Any = None,
    chat_id: int = CHAT_ID,
    chat_username: str = "deep_info_life",
    message_id: Any = 901,
) -> TelegramRichProviderResponse:
    result: dict[str, Any] = {
        "message_id": message_id,
        "chat": {"id": chat_id, "username": chat_username, "type": "channel"},
        "rich_message": _returned_rich_message() if rich_message is None else rich_message,
    }
    return TelegramRichProviderResponse(status_code=200, body={"ok": True, "result": result})


def _publish(provider: FakeProvider, *, archiver: FakeArchiver | None = None) -> ArchivedTelegramRichOutcome:
    return publish_rich_once(
        _document(),
        _target(),
        provider,
        archiver or FakeArchiver(),
        profile=PROFILE,
        now=NOW,
    )


def test_success_requires_exact_chat_message_id_structure_and_media_and_archives_before_state() -> None:
    events: list[str] = []
    provider = FakeProvider(_telegram_response())
    archiver = FakeArchiver(events)

    def mutate_state(archived: ArchivedTelegramRichOutcome) -> None:
        assert archived.outcome.provider_effect == "verified"
        events.append("state")

    archived = publish_rich_once(
        _document(),
        _target(),
        provider,
        archiver,
        profile=PROFILE,
        state_mutation=mutate_state,
        now=NOW,
    )

    outcome = archived.outcome
    assert outcome.provider_effect == "verified"
    assert outcome.message_id == 901
    assert outcome.message_url == "https://t.me/deep_info_life/901"
    assert outcome.returned_chat_verified is True
    assert outcome.structure_verification == "exact"
    assert outcome.media_verification == "exact"
    assert outcome.returned_rich_structure_sha256 == outcome.expected_rich_structure_sha256
    assert outcome.returned_media_sha256 == outcome.expected_media_sha256
    assert outcome.target_binding_sha256 == _source_binding().digest
    assert outcome.expected_chat_id == CHAT_ID
    assert outcome.expected_bot_id == BOT_ID
    assert outcome.proof_chat_id == CHAT_ID
    assert outcome.proof_bot_id == BOT_ID
    assert outcome.credential_bot_id == BOT_ID
    assert outcome.credential_bot_username == "preaching_mp3_bot"
    assert outcome.bot_identity_verification == "exact_same_credential"
    assert outcome.target_proof_checked_at_utc == NOW
    assert outcome.target_proof_sha256.startswith("sha256:")
    assert outcome.automatic_retry_allowed is False
    assert events == ["archive", "state"]
    assert len(provider.identity_calls) == 1
    assert len(provider.calls) == 1
    assert provider.calls[0]["chat_id"] == CHAT_ID
    assert provider.calls[0]["rich_message"] == _input_rich_message()
    assert isinstance(provider.calls[0]["timeout"], TelegramRichRequestTimeout)
    assert archiver.archived == [outcome.archive_bytes]


def test_verified_outcome_model_rejects_noncanonical_message_url() -> None:
    outcome = _publish(FakeProvider(_telegram_response())).outcome
    tampered = outcome.model_dump(mode="json")
    tampered["message_url"] = "https://t.me/deep_info_life/999999"

    with pytest.raises(ValueError, match="verified outcome requires"):
        type(outcome).model_validate(tampered)


def test_valid_pullquote_uses_text_instead_of_nested_blocks() -> None:
    document = TelegramRichMessageDocument(
        schema_name="video-channel-manager.telegram-rich-message-document",
        schema_version=1,
        publication_id="svodka-rich-pullquote-contract",
        target=_binding(),
        input_rich_message={"blocks": [{"type": "pullquote", "text": "Точная цитата", "credit": "Автор"}]},
        expected_returned_rich_message={"blocks": [{"type": "pullquote", "text": "Точная цитата", "credit": "Автор"}]},
    )

    assert document.expected_rich_structure_sha256.startswith("sha256:")


def test_valid_table_caption_is_rich_text_not_block_caption() -> None:
    table = {
        "type": "table",
        "cells": [[{"text": "Значение", "align": "left", "valign": "top"}]],
        "caption": "Таблица",
    }
    document = TelegramRichMessageDocument(
        schema_name="video-channel-manager.telegram-rich-message-document",
        schema_version=1,
        publication_id="svodka-rich-table-contract",
        target=_binding(),
        input_rich_message={"blocks": [table]},
        expected_returned_rich_message={"blocks": [table]},
    )

    assert document.expected_rich_structure_sha256.startswith("sha256:")


def test_rich_target_rejects_forged_source_binding_digest() -> None:
    source = _source_binding()

    with pytest.raises(ValueError, match="digest differs"):
        TelegramRichTargetBinding(
            schema_name="video-channel-manager.telegram-rich-target-binding",
            schema_version=1,
            project_key="svodka",
            channel_username="@deep_info_life",
            profile_sha256=PROFILE_SHA256,
            target_binding_sha256="sha256:" + "f" * 64,
            source_binding=source,
            chat_id=CHAT_ID,
            chat_username="deep_info_life",
            bot_id=BOT_ID,
            bot_username="preaching_mp3_bot",
        )


def test_timeout_before_request_is_not_dispatched_and_never_retried() -> None:
    provider = FakeProvider(TelegramRichProviderTimeout(request_may_have_been_dispatched=False))

    outcome = _publish(provider).outcome

    assert outcome.provider_effect == "not_dispatched"
    assert outcome.dispatch_phase == "before_request"
    assert outcome.provider_call_count == 1
    assert outcome.mutation_request_count == 0
    assert outcome.automatic_retry_allowed is False
    assert len(provider.calls) == 1


def test_timeout_after_possible_mutation_is_may_exist_and_never_retried_or_fallen_back() -> None:
    document = _document()
    assert document.legacy_fallback is not None
    assert document.legacy_fallback.provider_payload_sha256 == PAYLOAD_SHA256
    provider = FakeProvider(TelegramRichProviderTimeout(request_may_have_been_dispatched=True))

    outcome = _publish(provider).outcome

    assert outcome.provider_effect == "may_exist"
    assert outcome.dispatch_phase == "request_may_have_been_dispatched"
    assert outcome.mutation_request_count == 1
    assert outcome.message_id is None
    assert outcome.automatic_retry_allowed is False
    assert len(provider.calls) == 1


@pytest.mark.parametrize(
    ("body", "expected_error"),
    [
        ({"ok": True, "result": "not-a-message"}, "result is missing or malformed"),
        (["not", "an", "object"], "malformed non-object response"),
        ({"ok": True}, "result is missing or malformed"),
    ],
)
def test_malformed_result_is_may_exist(body: Any, expected_error: str) -> None:
    provider = FakeProvider(TelegramRichProviderResponse(status_code=200, body=body))

    outcome = _publish(provider).outcome

    assert outcome.provider_effect == "may_exist"
    assert expected_error in (outcome.error or "")
    assert outcome.message_id is None
    assert len(provider.calls) == 1


def test_wrong_chat_is_may_exist_even_when_structure_and_message_id_are_observed() -> None:
    provider = FakeProvider(_telegram_response(chat_id=-1009999999999, chat_username="wrong_channel"))

    outcome = _publish(provider).outcome

    assert outcome.provider_effect == "may_exist"
    assert outcome.returned_chat_verified is False
    assert outcome.observed_message_id == 901
    assert outcome.message_id is None
    assert outcome.structure_verification == "exact"
    assert outcome.media_verification == "exact"


@pytest.mark.parametrize("message_id", [None, 0, -1, True, "901", "not-an-id"])
def test_missing_or_invalid_message_id_is_may_exist(message_id: Any) -> None:
    provider = FakeProvider(_telegram_response(message_id=message_id))

    outcome = _publish(provider).outcome

    assert outcome.provider_effect == "may_exist"
    assert outcome.observed_message_id is None
    assert outcome.message_id is None
    assert "message_id" in (outcome.error or "")


def test_rich_structure_mismatch_is_may_exist_and_preserves_returned_digest() -> None:
    returned = _returned_rich_message()
    returned["blocks"][0]["text"] = "Подменённая сводка"
    provider = FakeProvider(_telegram_response(rich_message=returned))

    outcome = _publish(provider).outcome

    assert outcome.provider_effect == "may_exist"
    assert outcome.structure_verification == "mismatch"
    assert outcome.media_verification == "exact"
    assert outcome.returned_rich_structure_sha256 is not None
    assert outcome.returned_rich_structure_sha256 != outcome.expected_rich_structure_sha256
    assert outcome.message_id is None


def test_media_mismatch_is_may_exist_and_never_claims_semantic_verification() -> None:
    provider = FakeProvider(
        _telegram_response(rich_message=_returned_rich_message(media_unique_id="different-media-identity"))
    )

    outcome = _publish(provider).outcome

    assert outcome.provider_effect == "may_exist"
    assert outcome.structure_verification == "mismatch"
    assert outcome.media_verification == "mismatch"
    assert outcome.returned_media_sha256 is not None
    assert outcome.returned_media_sha256 != outcome.expected_media_sha256
    assert "media" in (outcome.error or "")
    assert outcome.message_id is None


def test_missing_or_partial_rich_structure_is_never_verified() -> None:
    missing = FakeProvider(_telegram_response(rich_message={"not_blocks": []}))

    outcome = _publish(missing).outcome

    assert outcome.provider_effect == "may_exist"
    assert outcome.structure_verification == "malformed"
    assert outcome.message_id is None
    assert "complete exact rich structure" in (outcome.error or "")


def test_returned_list_without_required_provider_label_is_malformed_not_verified() -> None:
    input_rich = {
        "blocks": [
            {
                "type": "list",
                "items": [{"blocks": [{"type": "paragraph", "text": "Пункт"}]}],
            }
        ]
    }
    expected_rich = {
        "blocks": [
            {
                "type": "list",
                "items": [{"label": "•", "blocks": [{"type": "paragraph", "text": "Пункт"}]}],
            }
        ]
    }
    document = TelegramRichMessageDocument(
        schema_name="video-channel-manager.telegram-rich-message-document",
        schema_version=1,
        publication_id="svodka-rich-list-contract",
        target=_binding(),
        input_rich_message=input_rich,
        expected_returned_rich_message=expected_rich,
    )
    returned_without_label = input_rich
    provider = FakeProvider(_telegram_response(rich_message=returned_without_label))

    outcome = publish_rich_once(
        document,
        _target(),
        provider,
        FakeArchiver(),
        profile=PROFILE,
        now=NOW,
    ).outcome

    assert outcome.provider_effect == "may_exist"
    assert outcome.structure_verification == "malformed"
    assert outcome.message_id is None


@pytest.mark.parametrize(
    ("status_code", "body", "effect"),
    [
        (400, {"ok": False, "error_code": 400, "description": "Bad Request"}, "confirmed_absent"),
        (429, {"ok": False, "error_code": 429, "description": "Too Many Requests"}, "confirmed_absent"),
        (500, {"ok": False, "error_code": 500, "description": "Internal Server Error"}, "may_exist"),
        (502, None, "may_exist"),
    ],
)
def test_http_errors_are_classified_without_retry(status_code: int, body: Any, effect: str) -> None:
    provider = FakeProvider(TelegramRichProviderResponse(status_code=status_code, body=body))

    outcome = _publish(provider).outcome

    assert outcome.provider_effect == effect
    assert outcome.http_status_code == status_code
    assert outcome.automatic_retry_allowed is False
    assert len(provider.calls) == 1


def test_exact_bot_and_target_binding_failure_is_impossible_without_provider_call() -> None:
    provider = FakeProvider(_telegram_response())

    archived = publish_rich_once(
        _document(),
        _target(bot_id=BOT_ID + 1),
        provider,
        FakeArchiver(),
        profile=PROFILE,
        now=NOW,
    )

    assert archived.outcome.provider_effect == "impossible"
    assert archived.outcome.bot_identity_verification == "mismatch"
    assert archived.outcome.provider_call_count == 0
    assert archived.outcome.mutation_request_count == 0
    assert provider.calls == []


def test_same_credential_get_me_must_match_exact_bot_before_mutation() -> None:
    wrong_identity = TelegramRichProviderResponse(
        status_code=200,
        body={"ok": True, "result": {"id": BOT_ID + 1, "is_bot": True, "username": "wrong_bot"}},
    )
    provider = FakeProvider(_telegram_response(), identity_result=wrong_identity)

    archived = publish_rich_once(
        _document(),
        _target(),
        provider,
        FakeArchiver(),
        profile=PROFILE,
        now=NOW,
    )

    assert archived.outcome.provider_effect == "impossible"
    assert archived.outcome.bot_identity_verification == "mismatch"
    assert archived.outcome.credential_bot_id == BOT_ID + 1
    assert len(provider.identity_calls) == 1
    assert provider.calls == []


def test_get_me_timeout_is_not_dispatched_and_never_reaches_mutation() -> None:
    provider = FakeProvider(
        _telegram_response(),
        identity_result=TelegramRichProviderTimeout(request_may_have_been_dispatched=False),
    )

    outcome = _publish(provider).outcome

    assert outcome.provider_effect == "not_dispatched"
    assert outcome.mutation_request_count == 0
    assert outcome.credential_bot_id is None
    assert len(provider.identity_calls) == 1
    assert provider.calls == []


def test_get_me_server_error_is_not_dispatched_and_never_reaches_mutation() -> None:
    identity_error = TelegramRichProviderResponse(
        status_code=503,
        body={"ok": False, "error_code": 503, "description": "Service Unavailable"},
    )
    provider = FakeProvider(_telegram_response(), identity_result=identity_error)

    outcome = _publish(provider).outcome

    assert outcome.provider_effect == "not_dispatched"
    assert outcome.mutation_request_count == 0
    assert len(provider.identity_calls) == 1
    assert provider.calls == []


def test_disabled_runtime_profile_write_gate_is_impossible_without_provider_call() -> None:
    provider = FakeProvider(_telegram_response())
    disabled_profile = PROFILE.model_copy(update={"provider_writes_authorized": False})

    archived = publish_rich_once(
        _document(),
        _target(),
        provider,
        FakeArchiver(),
        profile=disabled_profile,
        now=NOW,
    )

    assert archived.outcome.provider_effect == "impossible"
    assert archived.outcome.provider_write_gate_verified is False
    assert archived.outcome.provider_call_count == 0
    assert provider.calls == []


def test_archive_digest_failure_blocks_state_mutation() -> None:
    events: list[str] = []
    provider = FakeProvider(_telegram_response())
    archiver = FakeArchiver(events, wrong_digest=True)

    with pytest.raises(ValueError, match="archive receipt digest"):
        publish_rich_once(
            _document(),
            _target(),
            provider,
            archiver,
            profile=PROFILE,
            state_mutation=lambda _: events.append("state"),
            now=NOW,
        )

    assert events == ["archive"]
    assert len(provider.calls) == 1


def test_httpx_provider_get_me_binds_the_same_credential_once() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={"ok": True, "result": {"id": BOT_ID, "is_bot": True, "username": "preaching_mp3_bot"}},
            request=request,
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with HttpxTelegramRichMutationProvider(
            token="not-a-live-token",
            api_base="https://api.telegram.test",
            http_client=client,
        ) as provider:
            response = provider.get_me(timeout=TelegramRichRequestTimeout())

    assert response.status_code == 200
    assert len(requests) == 1
    assert requests[0].url.path == "/botnot-a-live-token/getMe"
    assert json.loads(requests[0].content) == {}


def test_httpx_provider_uses_exact_official_method_and_one_post() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"ok": True, "result": {}}, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with HttpxTelegramRichMutationProvider(
            token="not-a-live-token",
            api_base="https://api.telegram.test",
            http_client=client,
        ) as provider:
            response = provider.send_rich_message(
                chat_id=CHAT_ID,
                rich_message=_input_rich_message(),
                timeout=TelegramRichRequestTimeout(),
            )

    assert response.status_code == 200
    assert len(requests) == 1
    assert requests[0].url.path == "/botnot-a-live-token/sendRichMessage"
    assert json.loads(requests[0].content) == {
        "chat_id": CHAT_ID,
        "rich_message": _input_rich_message(),
    }


def test_mutating_rich_transport_has_zero_retries_and_explicit_request_timeouts() -> None:
    assert RICH_MUTATION_TRANSPORT_RETRIES == 0
    timeout = TelegramRichRequestTimeout()
    assert timeout.connect_seconds == 15
    assert timeout.read_seconds == 45
    assert timeout.write_seconds == 30
    assert timeout.pool_seconds == 15


def test_rich_provider_block_tree_table_map_media_and_multipart_guards() -> None:
    import video_channel_manager.telegram_rich_provider as rp

    # Limits, int range, true-only, caption, location
    with pytest.raises(ValueError, match="exceeds the official 32768-character limit"):
        rp._validate_rich_limits({"html": "x" * 32769})
    with pytest.raises(ValueError, match="exceeds the official 50-media limit"):
        rp._validate_rich_limits({"html": "x", "media": [{}] * 51})
    with pytest.raises(ValueError, match="must be an integer between"):
        rp._require_int_range(99, field_name="f", minimum=1, maximum=6)
    with pytest.raises(ValueError, match="must be omitted or exactly true"):
        rp._validate_true_only_fields({"is_open": False}, ("is_open",))
    with pytest.raises(ValueError, match="must contain text and optional credit only"):
        rp._validate_caption({"bad": 1})
    with pytest.raises(ValueError, match="must be a Location object"):
        rp._validate_location("not-dict")
    with pytest.raises(ValueError, match="latitude is invalid"):
        rp._validate_location({"latitude": 95, "longitude": 0})
    with pytest.raises(ValueError, match="longitude is invalid"):
        rp._validate_location({"latitude": 0, "longitude": 195})

    # Table cells validation
    for bad_cells, match in [
        ([], "must contain rows"),
        ([[]], "row must contain cells"),
        ([["bad"]], "cell must be an object"),
        ([[{"extra": 1}]], "unsupported fields"),
        ([[{"colspan": 1, "align": "left", "valign": "top"}]], "colspan must be an integer greater than 1"),
        ([[{"align": "bad", "valign": "top"}]], "align is invalid"),
        ([[{"align": "left", "valign": "bad"}]], "valign is invalid"),
    ]:
        with pytest.raises(ValueError, match=match):
            rp._validate_table_cells(bad_cells)
    assert (
        rp._validate_table_cells([[{"text": "A", "is_header": True, "colspan": 2, "align": "left", "valign": "top"}]])
        == 1
    )

    # Block tree validation: depth, thinking, unsupported, heading/math/anchor/details/list/table/map/media
    with pytest.raises(ValueError, match="non-empty list"):
        rp._validate_block_tree([], outgoing=True)
    with pytest.raises(ValueError, match="16-level limit"):
        rp._validate_block_tree([{"type": "paragraph", "text": "x"}], outgoing=True, depth=17)
    with pytest.raises(ValueError, match="must be an object"):
        rp._validate_block_tree(["bad"], outgoing=True)
    with pytest.raises(ValueError, match="thinking blocks are draft-only"):
        rp._validate_block_tree([{"type": "thinking"}], outgoing=True)
    with pytest.raises(ValueError, match="unsupported by the reviewed Bot API"):
        rp._validate_block_tree([{"type": "unknown_block"}], outgoing=True)
    with pytest.raises(ValueError, match="unsupported fields"):
        rp._validate_block_tree([{"type": "paragraph", "text": "x", "extra": 1}], outgoing=True)
    with pytest.raises(ValueError, match="has no text"):
        rp._validate_block_tree([{"type": "paragraph"}], outgoing=True)
    with pytest.raises(ValueError, match="has no expression"):
        rp._validate_block_tree([{"type": "mathematical_expression"}], outgoing=True)
    with pytest.raises(ValueError, match="has no name"):
        rp._validate_block_tree([{"type": "anchor", "name": ""}], outgoing=True)
    with pytest.raises(ValueError, match="has no summary"):
        rp._validate_block_tree(
            [{"type": "details", "blocks": [{"type": "paragraph", "text": "x"}]}],
            outgoing=True,
        )

    # List block branches
    for bad_item, out_flag, match in [
        ("bad", True, "item must be an object"),
        ({"extra": 1, "blocks": [{"type": "paragraph", "text": "x"}]}, True, "unsupported fields"),
        ({"blocks": [{"type": "paragraph", "text": "x"}]}, False, "has no label"),
        ({"blocks": [{"type": "paragraph", "text": "x"}], "value": "bad"}, True, "value must be an integer"),
        ({"blocks": [{"type": "paragraph", "text": "x"}], "type": "Z"}, True, "label type is invalid"),
    ]:
        with pytest.raises(ValueError, match=match):
            rp._validate_block_tree([{"type": "list", "items": [bad_item]}], outgoing=out_flag)

    # Valid rich block tree exercising heading, table, map, list, details, outgoing/incoming media
    valid_outgoing_blocks = [
        {"type": "heading", "text": "H1", "size": 2},
        {"type": "mathematical_expression", "expression": "x+1"},
        {"type": "anchor", "name": "sec1"},
        {
            "type": "table",
            "cells": [[{"text": "c", "align": "center", "valign": "middle"}]],
            "is_bordered": True,
        },
        {
            "type": "map",
            "location": {"latitude": 55.75, "longitude": 37.61},
            "zoom": 14,
            "width": 600,
            "height": 400,
            "caption": {"text": "Map"},
        },
        {
            "type": "list",
            "items": [{"blocks": [{"type": "paragraph", "text": "i"}], "type": "1", "value": 1}],
        },
        {
            "type": "photo",
            "photo": {"type": "photo", "media": "attach://img1"},
            "caption": {"text": "Pic"},
        },
    ]
    assert rp._validate_block_tree(valid_outgoing_blocks, outgoing=True) >= 7

    with pytest.raises(ValueError, match="map dimensions violate"):
        rp._validate_block_tree(
            [
                {
                    "type": "map",
                    "location": {"latitude": 0, "longitude": 0},
                    "zoom": 10,
                    "width": 0,
                    "height": 400,
                }
            ],
            outgoing=True,
        )

    # Incoming photo & audio validation + _validate_returned_file errors
    for bad_file, match in [
        ("bad", "not a Bot API file object"),
        ({}, "has no file_id"),
        ({"file_id": "f1"}, "has no file_unique_id"),
        ({"file_id": "f1", "file_unique_id": "u1", "width": 0}, "invalid width"),
    ]:
        with pytest.raises(ValueError, match=match):
            rp._validate_returned_file(bad_file, required_numeric=("width",))

    incoming_blocks = [
        {
            "type": "photo",
            "photo": [{"file_id": "f1", "file_unique_id": "u1", "width": 100, "height": 100}],
            "has_spoiler": True,
        },
        {
            "type": "audio",
            "audio": {"file_id": "f2", "file_unique_id": "u2", "duration": 10},
        },
    ]
    assert rp._validate_block_tree(incoming_blocks, outgoing=False) == 2

    # InputRichMessage validation & TelegramRichMultipartProvider
    for bad_in, match in [
        ({"html": "x", "extra": 1}, "unsupported fields"),
        ({"html": "x", "markdown": "y"}, "exactly one of"),
        ({"html": ""}, "non-empty string"),
        ({"blocks": []}, "non-empty list"),
        ({"html": "x", "is_rtl": "yes"}, "must be a boolean"),
        ({"html": "x", "media": []}, "non-empty list when present"),
        ({"html": "x", "media": [{"id": "bad id!", "media": {}}]}, "id is invalid"),
        (
            {"html": "x", "media": [{"id": "m1", "media": {"type": "photo", "media": "attach://m1"}}]},
            "must exactly match tg:// media references",
        ),
    ]:
        with pytest.raises(ValueError, match=match):
            rp._validate_input_rich_message(bad_in)

    with pytest.raises(ValueError, match="requires at least one attachment"):
        rp.TelegramRichMultipartProvider(token="tok", attachments={})

    def mp_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}}, request=request)

    with httpx.Client(transport=httpx.MockTransport(mp_handler)) as client:
        mp_prov = rp.TelegramRichMultipartProvider(
            token="tok",
            attachments={"img1": ("img1.jpg", b"\xff\xd8\xff", "image/jpeg")},
            http_client=client,
        )
        with pytest.raises(ValueError, match="attachment references differ"):
            mp_prov.send_rich_message(
                chat_id=CHAT_ID,
                rich_message={"blocks": [{"type": "paragraph", "text": "no attach"}]},
                timeout=TelegramRichRequestTimeout(),
            )
        resp = mp_prov.send_rich_message(
            chat_id=CHAT_ID,
            rich_message={"blocks": [{"type": "photo", "photo": {"type": "photo", "media": "attach://img1"}}]},
            timeout=TelegramRichRequestTimeout(),
        )
        assert resp.status_code == 200

    # Provider-assigned file normalization, expected rich message, and remaining media/block guards
    assert rp._provider_assigned_file_evidence("photo", []) == {"invalid_provider_media": True}
    assert rp._provider_assigned_file_evidence("unknown", {}) == {"invalid_provider_media": True}
    assert rp._provider_assigned_file_evidence("audio", "bad") == {"invalid_provider_media": True}
    assert rp._provider_assigned_file_evidence("audio", {"duration": 12})["duration"] == 12

    with pytest.raises(ValueError, match="has no items"):
        rp._validate_block_tree([{"type": "list", "items": []}], outgoing=True)
    with pytest.raises(ValueError, match="invalid InputMedia"):
        rp._validate_block_tree([{"type": "photo", "photo": "bad"}], outgoing=True)
    with pytest.raises(ValueError, match="no media identity"):
        rp._validate_block_tree([{"type": "photo", "photo": {"type": "photo", "media": ""}}], outgoing=True)
    with pytest.raises(ValueError, match="no PhotoSize objects"):
        rp._validate_block_tree([{"type": "photo", "photo": []}], outgoing=False)
    with pytest.raises(ValueError, match="500-block limit"):
        rp._validate_block_tree([{"type": "paragraph", "text": "x"}] * 501, outgoing=True)

    for bad_media_in, match in (
        ({"html": "x", "media": ["bad"]}, "contain exactly id and media"),
        ({"html": "x", "media": [{"id": "m1", "media": "bad"}]}, "must be an InputMedia object"),
        ({"html": "x", "media": [{"id": "m1", "media": {"type": "doc"}}]}, "unsupported media type"),
        ({"html": "x", "media": [{"id": "m1", "media": {"type": "photo", "media": ""}}]}, "no reusable file id"),
        (
            {
                "html": "x",
                "media": [
                    {"id": "m1", "media": {"type": "photo", "media": "attach://m1"}},
                    {"id": "m1", "media": {"type": "photo", "media": "attach://m1"}},
                ],
            },
            "ids must be unique",
        ),
        (
            {
                "blocks": [{"type": "paragraph", "text": "x"}],
                "media": [{"id": "m1", "media": {"type": "photo", "media": "attach://m1"}}],
            },
            "embed media in blocks",
        ),
    ):
        with pytest.raises(ValueError, match=match):
            rp._validate_input_rich_message(bad_media_in)

    for bad_exp, match in (
        ({"blocks": [{"type": "paragraph", "text": "x"}], "extra": 1}, "unsupported fields"),
        ({"blocks": []}, "non-empty blocks list"),
        ({"blocks": [{"type": "paragraph", "text": "x"}], "is_rtl": "no"}, "is_rtl must be a boolean"),
    ):
        with pytest.raises(ValueError, match=match):
            rp._validate_expected_rich_message(bad_exp)


@pytest.mark.parametrize(
    ("offsets", "identity_calls", "writes"), [([-1], 0, 0), ([61], 0, 0), ([0, 61], 1, 0), ([0, 60], 1, 1)]
)
def test_window_rechecked_after_identity_and_outcome_archived(monkeypatch, offsets, identity_calls, writes):
    from datetime import timedelta
    from video_channel_manager import telegram_rich_provider as rich

    clock = iter(offsets)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (NOW + timedelta(seconds=next(clock))).astimezone(tz)

    document, target = _document(), _target()
    provider = FakeProvider(_telegram_response())
    archiver = FakeArchiver()
    monkeypatch.setattr(rich, "datetime", Clock)
    archived = publish_rich_once(
        document,
        target,
        provider,
        archiver,
        profile=PROFILE,
        now=NOW,
        dispatch_window=(NOW, NOW + timedelta(minutes=1)),
    )
    assert len(provider.identity_calls) == identity_calls
    assert len(provider.calls) == archived.outcome.mutation_request_count == writes
    assert archived.outcome.provider_effect == ("verified" if writes else "not_dispatched")
    assert archiver.archived == [archived.outcome.archive_bytes]
