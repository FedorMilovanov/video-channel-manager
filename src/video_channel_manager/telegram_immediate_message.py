"""Shared L1 request/receipt contract and admission-gated one-shot executor."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from .telegram_channel_profile import TelegramChannelProfile
from .telegram_multichannel_transport import (
    GenericMessagePayload,
    GenericSendReceipt,
    preflight_channel,
    render_message_payload,
    send_message_once,
)
from .telegram_target_binding import TelegramTargetBinding
from .telegram_state_ref import GitStateRef
from .telegram_transport import TelegramApiError
from .telegram_writer_claims import TelegramWriterClaims, WriterClaim
from .telegram_writer_runtime import (
    canonical_content_sha256,
    state_artifact_bytes,
    writer_attempt_path,
    writer_receipt_path,
)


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
    content_sha256 = canonical_content_sha256(payload)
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


class ImmediateReceiptPersistenceError(RuntimeError):
    """The provider returned an exact receipt, but durable completion is not proven."""

    def __init__(self, receipt: GenericSendReceipt) -> None:
        super().__init__("Verified Telegram response; durable completion not proven. Reconcile, do not resend.")
        self.receipt = receipt


def execute_immediate_message(
    profile: TelegramChannelProfile,
    binding: TelegramTargetBinding,
    prepared: PreparedImmediateMessage,
    *,
    approved_request_sha256: str,
    token: str,
    store: GitStateRef,
    runtime_sha: str,
    require_admission: Callable[[], None],
) -> GenericSendReceipt:
    """One exact send after durable shared admission; no scheduling or retry.

    Internal executor only. The trusted caller must authenticate the owner's
    approval, bind runtime_sha to the executing main, and supply an admission
    guard proving the deployment-wide writer cutover and existing channel policy.
    A preview digest alone grants no authority. Do not expose a live entrypoint
    until all active writers participate in the same protocol.
    """
    validate_prepared_message(profile, binding, prepared, approved_request_sha256=approved_request_sha256)
    if not profile.provider_writes_authorized:
        raise ValueError("Selected profile does not authorize provider writes")
    if store.ref != f"refs/heads/{profile.state_branch}":
        raise ValueError("Writer state ref differs from the canonical profile")
    if not token.strip():
        raise ValueError("Telegram credential unavailable")
    require_admission()
    target = preflight_channel(
        profile,
        token=token,
        expected_chat_id=binding.chat_id,
        expected_bot_id=binding.bot_id,
        expected_bot_username=binding.bot_username,
    )
    if (
        target.chat_id != prepared.chat_id
        or target.bot_id != prepared.bot_id
        or target.bot_username.casefold() != binding.bot_username.casefold()
        or target.chat_username.casefold() != binding.chat_username.casefold()
        or target.profile_sha256 != profile.digest
        or target.project_key != profile.project_key
        or target.channel_username.casefold() != profile.channel_username.casefold()
    ):
        raise ValueError("Live target differs from the approved binding")
    writer = TelegramWriterClaims(store, prepared.chat_id)
    attempt_id = uuid4().hex
    intent_path = writer_attempt_path(prepared.chat_id, attempt_id)
    receipt_path = writer_receipt_path(prepared.chat_id, attempt_id)
    intent = state_artifact_bytes(
        {
            "schema_version": 1,
            "request_sha256": prepared.request_sha256,
            "publication_id": prepared.payload.publication_id,
            "runtime_sha": runtime_sha,
            "attempt_id": attempt_id,
        }
    )
    claim = writer.begin(
        project_key=profile.project_key,
        bot_id=binding.bot_id,
        publication_id=prepared.payload.publication_id,
        content_sha256=prepared.content_sha256,
        payload_sha256=prepared.payload.provider_payload_sha256,
        runtime_sha=runtime_sha,
        dispatch_mode="manual",
        publication_date=datetime.now(UTC).astimezone(ZoneInfo(profile.timezone)).date(),
        attempt_id=attempt_id,
        expected_files={intent_path: None, receipt_path: None},
        extra_files={intent_path: intent},
    )

    def persist_failure(*, absent: bool, stage: str) -> None:
        # Never persist raw exceptions: provider URLs may contain credentials.
        writer.finish(
            claim,
            state="not_dispatched" if absent else "unknown",
            evidence_sha256=_digest({"attempt_id": claim.attempt_id, "stage": stage}),
            expected_files={intent_path: intent, receipt_path: None},
        )

    try:
        require_admission()
        writer.admission.require_held(f"publication:{claim.attempt_id}", claim.runtime_sha)
    except Exception:
        persist_failure(absent=True, stage="admission_closed_before_send")
        raise RuntimeError("Immediate publication admission closed before dispatch") from None
    try:
        receipt = send_message_once(profile, target, prepared.payload, token=token)
    except TelegramApiError as exc:
        persist_failure(
            absent=exc.provider_effect in {"not_dispatched", "confirmed_absent"},
            stage=f"provider_{exc.provider_effect}",
        )
        raise RuntimeError(f"Immediate Telegram effect: {exc.provider_effect}; no automatic replay") from None
    except Exception:
        persist_failure(absent=False, stage="unexpected_send_failure")
        raise RuntimeError("Immediate Telegram effect unknown; no replay") from None
    try:
        evidence = verified_receipt_digest(prepared, claim, receipt)
    except Exception:
        persist_failure(absent=False, stage="receipt_mismatch")
        raise RuntimeError("Immediate Telegram receipt mismatch; no replay") from None
    try:
        writer.finish(
            claim,
            state="verified",
            evidence_sha256=evidence,
            message_id=receipt.message_id,
            expected_files={intent_path: intent, receipt_path: None},
            extra_files={receipt_path: state_artifact_bytes(receipt.model_dump(mode="json"))},
        )
    except Exception:
        raise ImmediateReceiptPersistenceError(receipt) from None
    return receipt
