"""Pure retry admission; never performs a provider request or changes a ledger."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

MAX_ADDITIONAL_ATTEMPTS = 2
MIN_RETRY_DELAY_SECONDS = 60
NO_EFFECT = frozenset({"not_dispatched", "confirmed_absent"})


@dataclass(frozen=True)
class RetryDecision:
    eligible: bool
    reason: str
    not_before: datetime | None = None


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
        return RetryDecision(False, "no proven retryable no-effect outcome")
    if attempts_completed > MAX_ADDITIONAL_ATTEMPTS:
        return RetryDecision(False, "retry budget exhausted")
    if not window_start <= observed_at < window_end or now < observed_at:
        return RetryDecision(False, "retry evidence is outside the current authorized window")
    if now >= window_end:
        return RetryDecision(False, "publication window expired")
    delay = valid_retry_after(retry_after_seconds)
    if retry_after_seconds is not None and delay is None:
        return RetryDecision(False, "invalid Retry-After evidence")
    if provider_effect == "confirmed_absent" and delay is None:
        return RetryDecision(False, "provider rejection has no valid Retry-After evidence")
    try:
        not_before = observed_at + timedelta(seconds=max(MIN_RETRY_DELAY_SECONDS, delay or 0))
    except OverflowError:
        return RetryDecision(False, "Retry-After exceeds representable window")
    if not_before >= window_end:
        return RetryDecision(False, "Retry-After reaches or exceeds publication expiry", not_before)
    if now < not_before:
        return RetryDecision(False, "retry delay has not elapsed", not_before)
    return RetryDecision(True, "retry may be considered under current authority", not_before)
