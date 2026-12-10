"""Provider-inert request/receipt contract shared by local and hosted L1 publishing."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .telegram_channel_profile import TelegramChannelProfile
from .telegram_multichannel_transport import (
    GenericMessagePayload,
    GenericSendReceipt,
    render_message_payload,
)
from .telegram_target_binding import TelegramTargetBinding
from .telegram_writer_claims import WriterClaim


def _digest(value: dict[str, Any]) -> str:
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(data).hexdigest()


class PreparedImmediateMessage(BaseModel):
    """Preview is never execution authority, even when its digest is supplied."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    payload: GenericMessagePayload
    content_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    chat_id: int = Field(lt=0)
    bot_id: int = Field(gt=0)
    binding_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    request_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


def prepare_immediate_message(
    profile: TelegramChannelProfile,
    binding: TelegramTargetBinding,
    *,
    publication_id: str,
    html_text: str,
) -> PreparedImmediateMessage:
    if (
        binding.project_key != profile.project_key
        or binding.channel_username.casefold() != profile.channel_username.casefold()
        or binding.profile_sha256 != profile.digest
        or binding.chat_username.casefold() != profile.bare_username.casefold()
    ):
        raise ValueError("Target binding does not match the canonical profile")
    payload = render_message_payload(profile, publication_id=publication_id, html_text=html_text)
    if not payload.expected_plain_text.strip():
        raise ValueError("Publication must contain visible text")
    content_sha256 = _digest(
        {
            "kind": "message",
            "text": payload.expected_plain_text,
            "entities": [e.model_dump(mode="json") for e in payload.expected_entities],
            "link_preview_disabled": payload.link_preview_disabled,
        }
    )
    request_sha256 = _digest(
        {
            "schema_version": 1,
            "payload_sha256": payload.provider_payload_sha256,
            "content_sha256": content_sha256,
            "binding_sha256": binding.digest,
            "chat_id": binding.chat_id,
            "bot_id": binding.bot_id,
        }
    )
    return PreparedImmediateMessage(
        payload=payload,
        content_sha256=content_sha256,
        chat_id=binding.chat_id,
        bot_id=binding.bot_id,
        binding_sha256=binding.digest,
        request_sha256=request_sha256,
    )


def validate_prepared_message(
    profile: TelegramChannelProfile,
    binding: TelegramTargetBinding,
    prepared: PreparedImmediateMessage,
    *,
    approved_request_sha256: str,
) -> None:
    """Re-render exact bytes and require exact binding to the approved preview.

    The caller must separately authenticate owner authorization. A digest
    supplied by an untrusted client is not proof of authorization.
    """
    expected = prepare_immediate_message(
        profile,
        binding,
        publication_id=prepared.payload.publication_id,
        html_text=prepared.payload.html_text,
    )
    if expected != prepared or expected.request_sha256 != approved_request_sha256:
        raise ValueError("Approved preview differs from exact current request")


def verified_receipt_digest(
    prepared: PreparedImmediateMessage,
    claim: WriterClaim,
    receipt: GenericSendReceipt,
) -> str:
    """Bind the existing transport's verified receipt to this exact operation."""
    payload = prepared.payload
    if (
        claim.project_key != payload.project_key
        or claim.chat_id != prepared.chat_id
        or claim.bot_id != prepared.bot_id
        or claim.publication_id != payload.publication_id
        or claim.payload_sha256 != payload.provider_payload_sha256
        or claim.content_sha256 != prepared.content_sha256
    ):
        raise ValueError("Writer claim does not bind the exact prepared message")
    username = payload.channel_username.removeprefix("@")
    if (
        receipt.project_key != claim.project_key
        or receipt.publication_id != claim.publication_id
        or receipt.provider_payload_sha256 != claim.payload_sha256
        or receipt.chat_id != claim.chat_id
        or receipt.chat_username.casefold() != username.casefold()
        or receipt.message_url != f"https://t.me/{receipt.chat_username}/{receipt.message_id}"
        or receipt.message_id <= 0
        or receipt.provider_effect != "verified"
        or receipt.verified_at_utc.tzinfo is None
        or receipt.verified_at_utc < claim.claimed_at
    ):
        raise ValueError("Provider receipt does not bind the exact claim and target")
    return _digest({"attempt_id": claim.attempt_id, "receipt": receipt.model_dump(mode="json")})
