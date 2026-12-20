from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from video_channel_manager.telegram_retry_policy import RetryAttempt, plan_recorded_retry

START = datetime(2026, 12, 12, 7, tzinfo=UTC)
END = START + timedelta(hours=2)
RELEASE = "sha256:" + "a" * 64
PAYLOAD = "sha256:" + "b" * 64


def attempt(index=0, **updates):
    values = {
        "retryable": True,
        "intent_id": f"intent-{index:016d}",
        "workflow_run_id": str(777 + index),
        "workflow_run_attempt": "1",
        "release_digest": RELEASE,
        "payload_digest": PAYLOAD,
        "dispatch_mode": "scheduled",
        "provider_effect": "confirmed_absent",
        "attempted_at_utc": START + timedelta(minutes=3 * index),
        "observed_at_utc": START + timedelta(minutes=3 * index, seconds=1),
        "retry_after_seconds": 75,
    }
    values.update(updates)
    return RetryAttempt.model_validate(values)


def plan(history, **overrides):
    values = {
        "release_digest": RELEASE,
        "payload_digest": PAYLOAD,
        "dispatch_mode": "scheduled",
        "provider_effect": "confirmed_absent",
        "now": START + timedelta(minutes=10),
        "window_start": START,
        "window_end": END,
        "next_run_id": "900",
        "next_run_attempt": "1",
    }
    values.update(overrides)
    return plan_recorded_retry(history, **values)


@pytest.mark.parametrize("count, eligible", [(0, False), (1, True), (2, True), (3, False)])
def test_history_controls_budget_after_json_reload(count, eligible):
    history = tuple(RetryAttempt.model_validate_json(attempt(i).model_dump_json()) for i in range(count))
    assert plan(history).eligible is eligible


@pytest.mark.parametrize(
    "change",
    [
        {"release_digest": "sha256:" + "c" * 64},
        {"payload_digest": "sha256:" + "c" * 64},
        {"dispatch_mode": "manual"},
        {"provider_effect": "not_dispatched"},
        {"single_attempt_only": True},
        {"now": START + timedelta(seconds=75)},
        {"window_end": START + timedelta(seconds=76)},
    ],
)
def test_history_never_expands_authority_or_window(change):
    assert not plan((attempt(),), **change).eligible


def test_duplicate_intent_and_impossible_prior_delay_block():
    first = attempt()
    assert not plan((first, first)).eligible
    premature = attempt(1, attempted_at_utc=START + timedelta(seconds=10))
    assert not plan((first, premature)).eligible


def test_legacy_observation_absent_fails_closed_even_after_another_record():
    legacy = attempt(observed_at_utc=None, retry_after_seconds=None)
    assert not plan((legacy,)).eligible
    assert not plan((legacy, attempt(1))).eligible


def test_workflow_evidence_directory_is_never_reused():
    first = attempt()
    assert not plan((first,), next_run_id=first.workflow_run_id).eligible
    assert not plan((first, attempt(1, workflow_run_id=first.workflow_run_id))).eligible


def test_old_attempt_cannot_be_rebound_to_new_window():
    assert not plan((attempt(),), window_start=START + timedelta(seconds=1)).eligible


@pytest.mark.parametrize("observation", [START - timedelta(seconds=1), START.replace(tzinfo=None)])
def test_invalid_observation_rejected(observation):
    with pytest.raises(ValidationError, match="retry observation"):
        attempt(observed_at_utc=observation)


@pytest.mark.parametrize(
    "seconds,expected",
    [
        (75, "WAIT"),
        (76, "REVIEW_DUE"),
        (7199.999, "REVIEW_DUE"),
        (7200, "RECONCILE_REQUIRED"),
        (86400, "RECONCILE_REQUIRED"),
        (172800, "RECONCILE_REQUIRED"),
    ],
)
def test_delay_applies_only_to_last_attempt(seconds, expected):
    assert plan((attempt(),), now=START + timedelta(seconds=seconds)).disposition == expected


@pytest.mark.parametrize("run,number", [("777", "2"), ("999", "2"), ("", "1"), ("0777", "1"), ("１２", "1")])
def test_rejects_reruns_and_noncanonical_provenance(run, number):
    assert plan((attempt(),), next_run_id=run, next_run_attempt=number).disposition == "RECONCILE_REQUIRED"


def test_bad_history_never_becomes_wait_or_review_due():
    for first in [attempt(retryable=False), attempt(workflow_run_attempt="2")]:
        assert plan((first, attempt(1))).disposition == "RECONCILE_REQUIRED"
    early = attempt(1, attempted_at_utc=START + timedelta(seconds=20))
    assert plan((attempt(), early)).disposition == "RECONCILE_REQUIRED"
    with pytest.raises(ValidationError):
        attempt(retryable=1)


def test_attempt_must_have_timezone_and_delay_requires_observation():
    with pytest.raises(ValidationError, match="timezone-aware"):
        attempt(attempted_at_utc=START.replace(tzinfo=None))
    with pytest.raises(ValidationError, match="retry observation"):
        attempt(observed_at_utc=None)
