"""Pure retry admission; never performs a provider request or changes a ledger."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_ADDITIONAL_ATTEMPTS = 2
MIN_RETRY_DELAY_SECONDS = 60
NO_EFFECT = frozenset({"not_dispatched", "confirmed_absent"})


@dataclass(frozen=True)
class RetryDecision:
    disposition: Literal["WAIT", "RECONCILE_REQUIRED", "REVIEW_DUE"]
    reason: str
    not_before: datetime | None = None

    @property
    def eligible(self) -> bool:
        return self.disposition == "REVIEW_DUE"


def valid_retry_after(value: object) -> int | None:
    """Never coerce bool, fractional, negative or textual delay evidence."""
    return value if type(value) is int and value >= 0 else None


def plan_retry(
    *,
    provider_effect: str,
    retryable: bool,
    retry_after_seconds: int | None,
    attempts_completed: int,
    observed_at: datetime,
    now: datetime,
    window_start: datetime,
    window_end: datetime,
) -> RetryDecision:
    """Evaluate a new intent only after the previous no-effect outcome is durable.

    Callers must bind evidence to the exact release, payload and consumed intent,
    and recheck all current authority and daily limits independently. A decision
    is not permission to replay the previous intent or extend an approved window.
    """
    if any(value.utcoffset() is None for value in (observed_at, now, window_start, window_end)):
        raise ValueError("retry requires timezone-aware timestamps")
    if window_start >= window_end:
        raise ValueError("retry requires a valid half-open publication window")
    if type(attempts_completed) is not int or attempts_completed < 1:
        raise ValueError("retry requires a positive durable attempt count")
    if provider_effect not in NO_EFFECT or retryable is not True:
        return RetryDecision("RECONCILE_REQUIRED", "no proven retryable no-effect outcome")
    if attempts_completed > MAX_ADDITIONAL_ATTEMPTS:
        return RetryDecision("RECONCILE_REQUIRED", "retry budget exhausted")
    if not window_start <= observed_at < window_end or now < observed_at:
        return RetryDecision("RECONCILE_REQUIRED", "retry evidence is outside the current authorized window")
    if now >= window_end:
        return RetryDecision("RECONCILE_REQUIRED", "publication window expired")
    delay = valid_retry_after(retry_after_seconds)
    if retry_after_seconds is not None and delay is None:
        return RetryDecision("RECONCILE_REQUIRED", "invalid Retry-After evidence")
    if provider_effect == "confirmed_absent" and delay is None:
        return RetryDecision("RECONCILE_REQUIRED", "provider rejection has no valid Retry-After evidence")
    try:
        not_before = observed_at + timedelta(seconds=max(MIN_RETRY_DELAY_SECONDS, delay or 0))
    except OverflowError:
        return RetryDecision("RECONCILE_REQUIRED", "Retry-After exceeds representable window")
    if not_before >= window_end:
        return RetryDecision("RECONCILE_REQUIRED", "Retry-After reaches or exceeds publication expiry", not_before)
    if now < not_before:
        return RetryDecision("WAIT", "retry delay has not elapsed", not_before)
    return RetryDecision("REVIEW_DUE", "retry may be considered under current authority", not_before)


class RetryAttempt(BaseModel):
    """Evidence of one completed no-effect attempt; never execution authority."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    intent_id: str = Field(min_length=16, max_length=128)
    workflow_run_id: str = Field(pattern=r"^[1-9][0-9]{0,127}$")
    workflow_run_attempt: str = Field(pattern=r"^[1-9][0-9]*$")
    release_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    payload_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    dispatch_mode: Literal["manual", "scheduled"]
    provider_effect: Literal["not_dispatched", "confirmed_absent"]
    retryable: bool = Field(strict=True)
    attempted_at_utc: datetime
    observed_at_utc: datetime | None = None
    retry_after_seconds: int | None = Field(default=None, ge=0, strict=True)

    @model_validator(mode="after")
    def validate_timestamps(self) -> "RetryAttempt":
        if self.attempted_at_utc.utcoffset() is None:
            raise ValueError("retry attempt timestamp must be timezone-aware")
        if self.observed_at_utc is not None:
            if self.observed_at_utc.utcoffset() is None or self.observed_at_utc < self.attempted_at_utc:
                raise ValueError("retry observation cannot precede the attempt or lack a timezone")
        elif self.retry_after_seconds is not None:
            raise ValueError("Retry-After requires a retry observation")
        return self


def plan_recorded_retry(
    history: tuple[RetryAttempt, ...],
    *,
    release_digest: str,
    payload_digest: str,
    dispatch_mode: str,
    provider_effect: str,
    now: datetime,
    window_start: datetime,
    window_end: datetime,
    single_attempt_only: bool = False,
    next_run_id: str,
    next_run_attempt: str,
) -> RetryDecision:
    """Review a complete no-effect chain; even REVIEW_DUE never authorizes a send."""
    if single_attempt_only is not False:
        return RetryDecision("RECONCILE_REQUIRED", "owner approval permits only one attempt")
    if not history:
        return RetryDecision("RECONCILE_REQUIRED", "no durable retry history; reconciliation required")
    if len({attempt.intent_id for attempt in history}) != len(history):
        return RetryDecision("RECONCILE_REQUIRED", "repeated intent in retry history")
    runs = {attempt.workflow_run_id for attempt in history}
    if (
        len(runs) != len(history)
        or next_run_id in runs
        or next_run_attempt != "1"
        or not re.fullmatch(r"[1-9][0-9]{0,127}", next_run_id)
        or any(a.workflow_run_attempt != "1" for a in history)
    ):
        return RetryDecision("RECONCILE_REQUIRED", "retry requires distinct workflow run provenance")
    if provider_effect != history[-1].provider_effect:
        return RetryDecision("RECONCILE_REQUIRED", "last retry effect differs from ledger")
    decision: RetryDecision
    for index, attempt in enumerate(history):
        if (
            attempt.release_digest != release_digest
            or attempt.payload_digest != payload_digest
            or attempt.dispatch_mode != dispatch_mode
        ):
            return RetryDecision("RECONCILE_REQUIRED", "retry history differs from current release, payload or mode")
        if attempt.observed_at_utc is None:
            return RetryDecision("RECONCILE_REQUIRED", "retry history lacks an observation; reconciliation required")
        if not window_start <= attempt.attempted_at_utc < window_end:
            return RetryDecision("RECONCILE_REQUIRED", "retry attempt is outside the authorized window")
        check_at = history[index + 1].attempted_at_utc if index + 1 < len(history) else now
        decision = plan_retry(
            provider_effect=attempt.provider_effect,
            retryable=attempt.retryable,
            retry_after_seconds=attempt.retry_after_seconds,
            attempts_completed=index + 1,
            observed_at=attempt.observed_at_utc,
            now=check_at,
            window_start=window_start,
            window_end=window_end,
        )
        if decision.disposition == "WAIT" and index + 1 < len(history):
            return RetryDecision("RECONCILE_REQUIRED", "recorded attempt predates the prior retry deadline")
        if not decision.eligible:
            return decision
    return decision
