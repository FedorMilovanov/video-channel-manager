from datetime import UTC, datetime, timedelta

import pytest

from video_channel_manager.telegram_retry_policy import plan_retry, valid_retry_after

START = datetime(2026, 12, 12, 7, tzinfo=UTC)
END = START + timedelta(hours=11)
OBSERVED = START + timedelta(minutes=5)


def decision(**overrides):
    args = {
        "provider_effect": "confirmed_absent",
        "retryable": True,
        "retry_after_seconds": 120,
        "attempts_completed": 1,
        "observed_at": OBSERVED,
        "now": OBSERVED + timedelta(seconds=120),
        "window_start": START,
        "window_end": END,
    }
    args.update(overrides)
    return plan_retry(**args)


@pytest.mark.parametrize("value", [True, False, -1, "120", 1.5, None])
def test_invalid_delay_is_not_coerced(value):
    assert valid_retry_after(value) is None


@pytest.mark.parametrize("value", [0, 1, 120, 10**30])
def test_integer_delay_is_preserved(value):
    assert valid_retry_after(value) == value


@pytest.mark.parametrize("effect", ["may_exist", "verified", "impossible", "unknown"])
def test_unknown_or_verified_effect_never_retries(effect):
    assert not decision(provider_effect=effect).eligible


def test_terminal_rejection_never_retries():
    assert not decision(retryable=False).eligible


@pytest.mark.parametrize("count, eligible", [(1, True), (2, True), (3, False), (10, False)])
def test_two_additional_attempts_maximum(count, eligible):
    assert decision(attempts_completed=count).eligible is eligible


@pytest.mark.parametrize("count", [0, -1, True, 1.5])
def test_count_must_be_durable_positive_integer(count):
    with pytest.raises(ValueError, match="positive durable attempt count"):
        decision(attempts_completed=count)


def test_delay_uses_exact_observation_and_half_open_boundary():
    assert not decision(now=OBSERVED + timedelta(seconds=119)).eligible
    assert decision(now=OBSERVED + timedelta(seconds=120)).eligible
    assert decision(now=END - timedelta(microseconds=1)).eligible
    assert not decision(now=END).eligible


def test_connection_failure_gets_minimum_delay_without_sleep():
    args = {"provider_effect": "not_dispatched", "retry_after_seconds": None}
    assert not decision(**args, now=OBSERVED + timedelta(seconds=59)).eligible
    result = decision(**args, now=OBSERVED + timedelta(seconds=60))
    assert result.eligible
    assert result.not_before == OBSERVED + timedelta(seconds=60)


def test_rate_limit_without_delay_evidence_does_not_authorize_retry():
    assert not decision(retry_after_seconds=None).eligible


@pytest.mark.parametrize("delay", [True, -10, "120", 1.5, 10**30])
def test_malformed_or_unrepresentable_retry_delay_fails_closed(delay):
    assert not decision(retry_after_seconds=delay).eligible


def test_retry_after_at_expiry_never_extends_permission():
    observed = END - timedelta(seconds=120)
    result = decision(observed_at=observed, now=observed, retry_after_seconds=120)
    assert not result.eligible
    assert result.not_before == END


def test_prior_window_cannot_be_reopened_with_a_new_date():
    assert not decision(window_start=START + timedelta(days=1), window_end=END + timedelta(days=1)).eligible


def test_future_or_naive_evidence_fails_closed():
    assert not decision(now=OBSERVED - timedelta(seconds=1)).eligible
    with pytest.raises(ValueError, match="timezone-aware"):
        decision(observed_at=OBSERVED.replace(tzinfo=None))


def test_invalid_window_is_not_a_retry_budget():
    with pytest.raises(ValueError, match="half-open"):
        decision(window_end=START)
