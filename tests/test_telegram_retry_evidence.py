"""Offline regression for preservation of retry evidence, not retry authorization."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import ValidationError

from test_lordchrist_quote_v6_live_publisher import _prepared_v6_fault_fixture
from test_telegram_multichannel_cli import _prepared_runtime
from video_channel_manager import telegram_multichannel_cli as cli
from video_channel_manager.telegram_multichannel_outcome import GenericProviderOutcome, apply_provider_outcome
from video_channel_manager.telegram_multichannel_state import (
    initialize_ledger,
    load_ledger as load_generic_ledger,
    prepare_next,
    save_ledger,
)
from video_channel_manager.telegram_state import load_ledger
from video_channel_manager.telegram_transport import TelegramApiError, _api_call


@pytest.mark.parametrize("delay, expected", [(75, 75), (True, None), ("75", None), (-1, None), (1.5, None)])
def test_transport_does_not_coerce_retry_after(delay, expected):
    def reply(request):
        return httpx.Response(429, json={"ok": False, "error_code": 429, "parameters": {"retry_after": delay}})

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        with pytest.raises(TelegramApiError) as error:
            _api_call(
                client,
                api_base="https://api.telegram.org",
                token="fixture",
                method="sendMessage",
                payload={},
                mutation=True,
            )
    assert error.value.provider_effect == "confirmed_absent"
    assert error.value.retry_after_seconds == expected


@pytest.mark.parametrize("effect, retryable, delay", [("confirmed_absent", True, 75), ("may_exist", False, None)])
def test_generic_failure_keeps_retry_evidence_only_for_no_effect(monkeypatch, effect, retryable, delay):
    profile, release, ledger, envelope = _prepared_runtime()
    monkeypatch.setenv(profile.bot_token_env, "offline-test-token")
    monkeypatch.delenv("MAX_PUBLICATION_LAG_MINUTES", raising=False)

    def rejected(*args, **kwargs):
        raise TelegramApiError("offline rejection", provider_effect=effect, retryable=retryable, retry_after_seconds=75)

    monkeypatch.setattr(cli, "send_message_once", rejected)
    outcome = cli._send_exact_payload(profile, release, ledger, envelope, now=envelope.target.checked_at_utc)
    assert outcome.provider_effect == effect
    assert outcome.retryable is retryable
    assert outcome.retry_after_seconds == delay
    assert (outcome.retry_observed_at_utc is not None) is retryable
    assert GenericProviderOutcome.model_validate_json(outcome.model_dump_json()) == outcome


@pytest.mark.parametrize(
    "effect, retryable, delay",
    [("confirmed_absent", True, 75), ("not_dispatched", True, None), ("may_exist", False, None)],
)
def test_quote_v6_archives_retry_evidence_and_only_reopens_proven_no_effect(monkeypatch, tmp_path, effect, retryable, delay):
    publisher, queue, ledger_path, envelope = _prepared_v6_fault_fixture(monkeypatch, tmp_path)

    def rejected(*args, **kwargs):
        raise TelegramApiError("offline rejection", provider_effect=effect, retryable=retryable, retry_after_seconds=delay)

    monkeypatch.setattr(publisher, "_api_call", rejected)
    assert publisher.send(tmp_path) == 6
    archived = json.loads((tmp_path / ".runtime/lordchrist-v6-outcome.json").read_text(encoding="utf-8"))
    assert archived["intent_id"] == envelope.intent_id
    assert archived["payload_sha256"] == envelope.payload_sha256
    assert archived["provider_effect"] == effect
    assert archived["retryable"] is retryable
    assert archived["retry_after_seconds"] == delay
    assert (archived["retry_observed_at_utc"] is not None) is retryable
    assert load_ledger(ledger_path, queue).entries[envelope.publication_id].state == (
        "unknown" if effect == "may_exist" else "pending"
    )
    entry = load_ledger(ledger_path, queue).entries[envelope.publication_id]
    assert len(entry.retry_history) == int(retryable)
    if retryable:
        assert entry.retry_history[0].intent_id == envelope.intent_id


def test_legacy_generic_outcome_still_loads_but_no_effect_metadata_cannot_be_forged():
    legacy = {
        "schema_name": "video-channel-manager.telegram-generic-provider-outcome",
        "schema_version": 1,
        "publication_id": "fixture",
        "provider_payload_sha256": "sha256:" + "0" * 64,
        "provider_effect": "not_dispatched",
        "retryable": True,
        "error": "legacy",
    }
    assert GenericProviderOutcome.model_validate(legacy).retry_observed_at_utc is None
    with pytest.raises(ValidationError, match="observation timestamp"):
        GenericProviderOutcome.model_validate({**legacy, "retry_after_seconds": 75})
    with pytest.raises(ValidationError, match="retryable no-effect"):
        GenericProviderOutcome.model_validate(
            {
                **legacy,
                "retryable": False,
                "retry_observed_at_utc": datetime(2026, 12, 12, tzinfo=UTC),
            }
        )


def test_generic_retry_delay_and_budget_survive_ledger_reload(tmp_path):
    profile, release, ledger, envelope = _prepared_runtime()
    ledger_path = tmp_path / "ledger.json"
    pristine = initialize_ledger(release)
    assert "retry_history" not in pristine.entries[envelope.publication_id].model_dump()

    def prepare(current, now, run_id):
        return prepare_next(
            profile,
            release,
            current,
            run_id=run_id,
            run_attempt="1",
            github_sha=envelope.github_sha,
            github_workflow_sha=envelope.github_workflow_sha,
            mode="manual",
            target=envelope.target.model_copy(update={"checked_at_utc": now}),
            expected_publication_id=envelope.publication_id,
            now=now,
        )

    for attempt in range(3):
        observed = envelope.prepared_at_utc + timedelta(seconds=1)
        outcome = GenericProviderOutcome(
            schema_name="video-channel-manager.telegram-generic-provider-outcome",
            schema_version=1,
            publication_id=envelope.publication_id,
            provider_payload_sha256=envelope.provider_payload_sha256,
            intent_id=envelope.intent_id,
            provider_effect="confirmed_absent",
            retryable=True,
            retry_after_seconds=75,
            retry_observed_at_utc=observed,
            error="offline rate limit",
        )
        entry = apply_provider_outcome(ledger, envelope, outcome)
        assert entry.state == "pending"
        assert len(entry.retry_history) == attempt + 1
        save_ledger(ledger_path, ledger)
        ledger = load_generic_ledger(ledger_path, release)
        before = ledger.model_dump_json()
        too_early = prepare(ledger, observed + timedelta(seconds=74), str(800 + attempt))
        assert too_early.envelope is None
        assert ledger.model_dump_json() == before
        next_attempt = prepare(ledger, observed + timedelta(seconds=75), str(900 + attempt))
        if attempt == 2:
            assert next_attempt.envelope is None
            assert next_attempt.reason == "retry budget exhausted"
            assert ledger.model_dump_json() == before
        else:
            assert next_attempt.envelope is not None
            assert next_attempt.envelope.intent_id != envelope.intent_id
            envelope = next_attempt.envelope
            assert len(ledger.entries[envelope.publication_id].retry_history) == attempt + 1


def test_generic_legacy_pending_no_effect_without_retry_evidence_is_not_admitted():
    profile, release, ledger, envelope = _prepared_runtime()
    outcome = GenericProviderOutcome(
        schema_name="video-channel-manager.telegram-generic-provider-outcome",
        schema_version=1,
        publication_id=envelope.publication_id,
        provider_payload_sha256=envelope.provider_payload_sha256,
        intent_id=envelope.intent_id,
        provider_effect="not_dispatched",
        retryable=True,
        error="legacy outcome",
    )
    apply_provider_outcome(ledger, envelope, outcome)
    now = envelope.prepared_at_utc + timedelta(minutes=2)
    result = prepare_next(
        profile,
        release,
        ledger,
        run_id="999",
        run_attempt="1",
        github_sha=envelope.github_sha,
        github_workflow_sha=envelope.github_workflow_sha,
        mode="manual",
        target=envelope.target.model_copy(update={"checked_at_utc": now}),
        expected_publication_id=envelope.publication_id,
        now=now,
    )
    assert result.envelope is None
    assert "lacks an observation" in result.reason


def test_v6_retry_requires_durable_history_and_distinct_new_intent(monkeypatch, tmp_path):
    publisher, queue, ledger_path, envelope = _prepared_v6_fault_fixture(monkeypatch, tmp_path)
    state_root = tmp_path / publisher.STATE_PATH
    assert "retry_history" not in load_ledger(ledger_path, queue).entries[envelope.publication_id].model_dump()

    def rejected(*args, **kwargs):
        raise TelegramApiError(
            "offline rate limit", provider_effect="confirmed_absent", retryable=True, retry_after_seconds=75
        )

    monkeypatch.setattr(publisher, "_api_call", rejected)
    assert publisher.send(tmp_path) == 6
    archived = tmp_path / ".runtime/lordchrist-v6-outcome.json"
    durable_outcome = state_root / "content/telegram/lordchrist/dispatches/v6/777-1/outcome.json"
    durable_outcome.write_bytes(archived.read_bytes())
    git = publisher._state_git
    git(state_root, "add", "--", publisher.STATE_LEDGER.as_posix(), durable_outcome.relative_to(state_root).as_posix())
    git(state_root, "commit", "--no-gpg-sign", "-m", "Exact offline v6 outcome")
    git(state_root, "push", "origin", "state/lordchrist-telegram")
    fresh = tmp_path / "fresh"
    fresh_state = fresh / publisher.STATE_PATH
    fresh_state.parent.mkdir(parents=True)
    git(
        tmp_path, "clone", "--branch", "state/lordchrist-telegram",
        str(tmp_path / "offline-v6-state.git"), str(fresh_state)
    )
    durable = load_ledger(fresh_state / publisher.STATE_LEDGER, queue)
    history = durable.entries[envelope.publication_id].retry_history
    assert len(history) == 1
    observed = history[0].observed_at_utc
    assert observed is not None
    now = observed + timedelta(seconds=74)
    monkeypatch.setattr(publisher, "utc_now", lambda: now)
    monkeypatch.setenv("GITHUB_RUN_ID", "778")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    monkeypatch.setenv("GITHUB_SHA", envelope.github_sha)
    monkeypatch.setenv("GITHUB_WORKFLOW_SHA", envelope.github_workflow_sha)
    calls = []

    def preflight():
        calls.append(now)
        return envelope.target.model_copy(update={"checked_at_utc": now}), "offline"

    monkeypatch.setattr(publisher, "target_from_provider", preflight)
    assert publisher.prepare(fresh, mode="manual", expected_id=envelope.publication_id) == 3
    assert calls == []
    now = observed + timedelta(seconds=75)
    assert publisher.prepare(fresh, mode="manual", expected_id=envelope.publication_id) == 0
    assert len(calls) == 1
    from video_channel_manager.telegram_state import load_dispatch

    new = load_dispatch(fresh / ".runtime/lordchrist-v6-dispatch.json")
    assert new.intent_id != envelope.intent_id
    assert new.workflow_run_id == "778"
    assert load_ledger(fresh_state / publisher.STATE_LEDGER, queue).entries[new.publication_id].retry_history == history


def test_v6_send_cannot_cross_the_daily_window_after_claim(monkeypatch, tmp_path):
    publisher, _queue, _path, envelope = _prepared_v6_fault_fixture(monkeypatch, tmp_path)
    before = envelope.prepared_at_utc.replace(hour=17, minute=59, second=59)
    scheduled = envelope.model_copy(
        update={"prepared_at_utc": before, "dispatch_mode": "scheduled", "scheduled_slot": "morning"}
    )
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    # November 6 fixture is pre-launch; use an authorized scheduled date.
    before = before.replace(day=9)
    scheduled = scheduled.model_copy(update={"prepared_at_utc": before})
    publisher._require_v6_send_window(scheduled, before)
    with pytest.raises(ValueError, match="expired before provider"):
        publisher._require_v6_send_window(scheduled, before + timedelta(seconds=1))
