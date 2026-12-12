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
def test_quote_v6_archives_retry_evidence_without_reopening_queue(monkeypatch, tmp_path, effect, retryable, delay):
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
        "unknown" if effect == "may_exist" else "failed"
    )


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
