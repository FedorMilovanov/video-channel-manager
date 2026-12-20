from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
    field_validator,
    model_serializer,
    SerializerFunctionWrapHandler,
)

from video_channel_manager.telegram_multichannel_state import (
    GenericDispatchEnvelope,
    GenericLedgerEntry,
    GenericPublicationLedger,
    mark_published,
    mark_unknown,
)
from video_channel_manager.telegram_multichannel_transport import GenericSendReceipt

from video_channel_manager.telegram_retry_policy import RetryAttempt

GenericSendProviderEffect = Literal["not_dispatched", "confirmed_absent", "may_exist", "verified"]


class GenericProviderOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.telegram-generic-provider-outcome"]
    schema_version: int = Field(strict=True, ge=1, le=1)
    publication_id: str = Field(min_length=5, max_length=96)
    provider_payload_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    # Older archived outcomes lack this field; newly emitted outcomes bind the attempt.
    intent_id: str | None = Field(default=None, min_length=16, max_length=128)
    provider_effect: GenericSendProviderEffect
    retryable: bool = Field(default=False, strict=True)
    error: str | None = Field(default=None, max_length=1000)
    receipt: GenericSendReceipt | None = None

    retry_after_seconds: int | None = Field(default=None, ge=0, strict=True)
    retry_observed_at_utc: datetime | None = None

    @field_validator("retry_observed_at_utc", mode="before")
    @classmethod
    def require_timestamp(cls, value: Any) -> Any:
        if value is not None and not isinstance(value, datetime) and not (isinstance(value, str) and "T" in value):
            raise ValueError("retry observation requires a timestamp")
        return value

    @model_serializer(mode="wrap")
    def serialize_outcome(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if self.retry_observed_at_utc is None:
            data.pop("retry_after_seconds", None)
            data.pop("retry_observed_at_utc", None)
        return data

    @model_validator(mode="after")
    def validate_outcome(self) -> "GenericProviderOutcome":
        if self.provider_effect == "verified":
            if self.receipt is None or self.error is not None or self.retryable:
                raise ValueError("verified provider outcome requires only an exact receipt")
        else:
            if self.receipt is not None or not self.error:
                raise ValueError("non-verified provider outcome requires an error and no receipt")
        if self.provider_effect == "may_exist" and self.retryable:
            raise ValueError("ambiguous provider outcome must never be marked retryable")
        if self.retry_observed_at_utc is not None:
            if self.retry_observed_at_utc.utcoffset() is None or not self.retryable or not self.intent_id:
                raise ValueError("retry observation requires timezone and bound retryable no-effect outcome")
        elif self.retry_after_seconds is not None:
            raise ValueError("Retry-After requires an observation timestamp")
        return self


def _clear_dispatch_evidence(entry: GenericLedgerEntry) -> None:
    entry.intent_id = None
    entry.dispatch_mode = None
    entry.workflow_run_id = None
    entry.workflow_run_attempt = None
    entry.github_sha = None
    entry.github_workflow_sha = None
    entry.attempted_at_utc = None
    entry.published_at_utc = None
    entry.message_id = None
    entry.message_url = None
    entry.actual_chat_id = None
    entry.actual_chat_username = None
    entry.bot_id = None
    entry.bot_username = None


def _mark_proven_no_effect(
    ledger: GenericPublicationLedger,
    envelope: GenericDispatchEnvelope,
    outcome: GenericProviderOutcome,
) -> GenericLedgerEntry:
    entry = ledger.entries.get(envelope.publication_id)
    if entry is None or entry.intent_id != envelope.intent_id:
        raise ValueError("ledger does not contain the dispatch intent being resolved")
    if entry.state != "dispatching" or entry.provider_effect != "may_exist":
        raise ValueError("only a live dispatching intent can be resolved as no-effect")
    if outcome.provider_effect not in {"not_dispatched", "confirmed_absent"}:
        raise ValueError("no-effect transition requires provider absence evidence")

    # Legacy outcomes have no observation. Preserve the historical projection
    # for exact audio recovery, but block both forms at strict-next and expiry.
    if outcome.retry_observed_at_utc is not None:
        if (
            entry.retry_evidence is not None
            or ledger.release_digest != envelope.release_digest
            or entry.provider_payload_sha256 != envelope.provider_payload_sha256
            or entry.attempted_at_utc != envelope.prepared_at_utc
            or entry.workflow_run_id != envelope.workflow_run_id
            or entry.workflow_run_attempt != envelope.workflow_run_attempt
            or entry.dispatch_mode != envelope.dispatch_mode
        ):
            raise ValueError("retry observation differs from persisted intent")
        entry.retry_evidence = RetryAttempt(
            intent_id=envelope.intent_id,
            workflow_run_id=envelope.workflow_run_id,
            workflow_run_attempt=envelope.workflow_run_attempt,
            release_digest=envelope.release_digest,
            payload_digest=envelope.provider_payload_sha256,
            dispatch_mode=envelope.dispatch_mode,
            provider_effect=outcome.provider_effect,
            retryable=outcome.retryable,
            attempted_at_utc=envelope.prepared_at_utc,
            observed_at_utc=outcome.retry_observed_at_utc,
            retry_after_seconds=outcome.retry_after_seconds,
        )
    _clear_dispatch_evidence(entry)
    entry.state = "pending" if outcome.retryable else "failed"
    entry.provider_effect = outcome.provider_effect
    entry.last_error = " ".join((outcome.error or "provider send failed").split())[:1000]
    return entry


def apply_provider_outcome(
    ledger: GenericPublicationLedger,
    envelope: GenericDispatchEnvelope,
    outcome: GenericProviderOutcome,
) -> GenericLedgerEntry:
    if outcome.intent_id is None:
        raise ValueError("legacy provider outcome has no intent binding; reconcile before applying")
    if outcome.intent_id != envelope.intent_id:
        raise ValueError("provider outcome intent differs from dispatch")
    if outcome.publication_id != envelope.publication_id:
        raise ValueError("provider outcome publication differs from dispatch")
    if outcome.provider_payload_sha256 != envelope.provider_payload_sha256:
        raise ValueError("provider outcome payload digest differs from dispatch")

    if outcome.provider_effect == "verified":
        if outcome.receipt is None:
            raise ValueError("verified outcome is missing receipt")
        return mark_published(ledger, envelope, outcome.receipt)
    if outcome.provider_effect == "may_exist":
        return mark_unknown(ledger, envelope, error=outcome.error or "ambiguous provider outcome")
    return _mark_proven_no_effect(ledger, envelope, outcome)


__all__ = ["GenericProviderOutcome", "GenericSendProviderEffect", "apply_provider_outcome"]
