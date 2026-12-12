from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from video_channel_manager import lordchrist_quiz as quiz
from video_channel_manager import telegram_editorial_hold as hold
from video_channel_manager import telegram_multichannel_cli as cli
from video_channel_manager import telegram_multichannel_transport as transport
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_editorial_hold import EditorialExecutionHold
from video_channel_manager.telegram_multichannel_outcome import apply_provider_outcome
from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue
from video_channel_manager.telegram_multichannel_state import initialize_ledger, prepare_next
from video_channel_manager.telegram_release_review import authorize_release_candidate
from video_channel_manager.telegram_target_binding import load_target_binding

NOW = datetime(2026, 12, 10, 10, 0, tzinfo=UTC)


def _candidate():
    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)
    series = quiz.load_quiz_series(quiz.series_spec_path("lordchrist-quiz-series-04"))
    spec = series.items[-3]
    edited = quiz.LordchristQuizSpec.model_validate({**spec.model_dump(), "trainer_cta": True})
    candidate = quiz.build_quiz_candidate(profile, edited, binding)
    payload = candidate.items[0].payload
    assert isinstance(payload, transport.GenericTrainerQuizPayload)
    return profile, binding, spec, edited, candidate, payload


def test_new_schema_roundtrip_and_source_binding() -> None:
    profile, binding, spec, edited, candidate, payload = _candidate()
    assert payload.schema_version == 6
    assert payload.explanation and payload.explanation.endswith("Проверь себя ещё!")
    assert not candidate.release_authorized
    assert candidate.items[0].source_sha256 != quiz.spec_source_sha256(spec)
    assert candidate.items[0].source_sha256 == quiz.spec_source_sha256(edited)
    restored = GenericReleaseQueue.model_validate_json(candidate.model_dump_json())
    assert restored.digest == candidate.digest
    assert isinstance(restored.items[0].payload, transport.GenericTrainerQuizPayload)
    old = quiz.build_quiz_candidate(profile, spec, binding)
    assert old.items[0].payload.schema_version == 4
    assert "explanation_entities" not in old.items[0].payload.model_dump(mode="json")
    assert old.items[0].payload.provider_payload_sha256 != payload.provider_payload_sha256


def test_original_series04_frozen_runtime_still_valid() -> None:
    quiz.validate_series("lordchrist-quiz-series-04", require_release_authorized=True)
    release = quiz.load_quiz_release(quiz.series_runtime_path("lordchrist-quiz-series-04"))
    assert release.digest == "sha256:e60afbf28e470f22090ac3f065cd0e98b99a5d6d56339b52ccdc66081e1bc0df"
    assert all(item.payload.schema_version == 4 for item in release.items)


def _target(profile, binding):
    return transport.GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        bot_id=binding.bot_id,
        bot_username=binding.bot_username,
        chat_id=binding.chat_id,
        chat_username="lordchrist",
        chat_title=profile.channel_title,
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=NOW,
    )


def test_new_candidate_cannot_send_under_old_release_authority() -> None:
    profile, binding, _, _, _, payload = _candidate()

    def unexpected(request):
        pytest.fail("unapproved trainer payload reached provider")

    with httpx.Client(transport=httpx.MockTransport(unexpected)) as client:
        with pytest.raises(EditorialExecutionHold):
            transport.send_poll_once(
                profile, _target(profile, binding), payload, token="test-token", client=client, now=NOW
            )


@pytest.mark.parametrize("drift", [False, True])
def test_exact_provider_wire_and_receipt(monkeypatch, drift: bool) -> None:
    profile, binding, _, _, _, payload = _candidate()
    # Pure transport test; the real authority gate is independently tested above.
    monkeypatch.setattr(transport, "require_quiz_target_not_held", lambda **kwargs: None)
    sent = []
    entities = [entity.model_dump(mode="json") for entity in payload.explanation_entities]

    def response(request):
        sent.append(json.loads(request.content))
        poll = {
            "question": payload.question,
            "options": [{"text": option} for option in payload.options],
            "type": "quiz",
            "correct_option_ids": list(payload.correct_option_ids or ()),
            "is_anonymous": payload.is_anonymous,
            "allows_multiple_answers": payload.allows_multiple_answers,
            "allows_revoting": payload.allows_revoting,
            "members_only": payload.members_only,
            "explanation": payload.explanation,
            "explanation_entities": [] if drift else entities,
        }
        return httpx.Response(
            200,
            json={
                "ok": True,
                "result": {
                    "message_id": 77,
                    "chat": {"id": binding.chat_id, "username": "lordchrist", "type": "channel"},
                    "poll": poll,
                },
            },
        )

    with httpx.Client(transport=httpx.MockTransport(response)) as client:
        if drift:
            with pytest.raises(transport.TelegramApiError, match="exact trainer explanation entities") as exc:
                transport.send_poll_once(
                    profile, _target(profile, binding), payload, token="test-token", client=client, now=NOW
                )
            assert exc.value.provider_effect == "may_exist"
        else:
            receipt = transport.send_poll_once(
                profile, _target(profile, binding), payload, token="test-token", client=client, now=NOW
            )
            assert receipt.provider_effect == "verified"
    assert len(sent) == 1
    assert sent[0]["explanation_entities"] == entities
    assert sent[0]["explanation"] == payload.explanation
    assert "explanation_media" not in sent[0]


def test_model_rejects_tampered_digest() -> None:
    _, _, _, _, _, payload = _candidate()
    with pytest.raises(ValueError, match="digest differs"):
        transport.GenericTrainerQuizPayload.model_validate(
            {**payload.model_dump(mode="json"), "provider_payload_sha256": "sha256:" + "0" * 64}
        )


@pytest.mark.parametrize("drift", [False, True])
def test_trainer_cli_ledger_roundtrip_and_no_replay(monkeypatch, drift: bool) -> None:
    profile, binding, spec, _, candidate, payload = _candidate()
    now = spec.scheduled_at
    target = _target(profile, binding).model_copy(update={"checked_at_utc": now})
    # Synthetic test authority only. Neither disk release nor real HOLD is altered.
    fixture_candidate = candidate.model_copy(update={"release_id": "lordchrist-quiz-series-04-v1"})
    release = authorize_release_candidate(
        fixture_candidate,
        profile=profile,
        binding=binding,
        expected_candidate_sha256=fixture_candidate.candidate_digest(),
        reviewed_by="test-fixture",
        reviewed_at=NOW,
    )
    monkeypatch.setattr(hold, "_load_authorized_rollout_release", lambda series_id: release)
    monkeypatch.setenv(profile.bot_token_env, "test-token")
    monkeypatch.delenv("MAX_PUBLICATION_LAG_MINUTES", raising=False)
    ledger = initialize_ledger(release)

    def prepare():
        return prepare_next(
            profile,
            release,
            ledger,
            run_id="777",
            run_attempt="1",
            github_sha="1" * 40,
            github_workflow_sha="2" * 40,
            mode="manual",
            target=target,
            expected_publication_id=payload.publication_id,
            now=now,
        )

    envelope = prepare().envelope
    assert envelope is not None
    sent = []
    entities = [entity.model_dump(mode="json") for entity in payload.explanation_entities]

    def response(request):
        sent.append(json.loads(request.content))
        poll = {
            "question": payload.question,
            "options": [{"text": option} for option in payload.options],
            "type": "quiz",
            "correct_option_ids": list(payload.correct_option_ids or ()),
            "is_anonymous": payload.is_anonymous,
            "allows_multiple_answers": payload.allows_multiple_answers,
            "allows_revoting": payload.allows_revoting,
            "members_only": payload.members_only,
            "explanation": payload.explanation,
            "explanation_entities": [] if drift else entities,
        }
        return httpx.Response(
            200,
            json={
                "ok": True,
                "result": {
                    "message_id": 77,
                    "chat": {"id": binding.chat_id, "username": "lordchrist", "type": "channel"},
                    "poll": poll,
                },
            },
        )

    with httpx.Client(transport=httpx.MockTransport(response)) as client:
        monkeypatch.setattr(
            cli, "send_poll_once", lambda *args, **kwargs: transport.send_poll_once(*args, **kwargs, client=client)
        )
        outcome = cli._send_exact_payload(profile, release, ledger, envelope, now=now)
    assert len(sent) == 1
    assert sent[0]["explanation_entities"] == entities
    assert outcome.provider_effect == ("may_exist" if drift else "verified")
    assert not outcome.retryable
    entry = apply_provider_outcome(ledger, envelope, outcome)
    assert entry.state == ("unknown" if drift else "published")
    assert entry.intent_id == envelope.intent_id
    assert entry.message_id == (None if drift else 77)
    assert prepare().envelope is None


def test_every_new_lordchrist_quiz_gets_the_bible_bot_link_by_default() -> None:
    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)
    existing = quiz.load_quiz_series(quiz.series_spec_path("lordchrist-quiz-series-04"))

    one_off_spec = existing.items[-1].model_copy(
        update={
            "publication_id": "lordchrist-quiz-future-oneoff",
            "scheduled_at": existing.items[-1].scheduled_at + timedelta(days=16),
            "trainer_cta": False,
        }
    )
    one_off = quiz.build_quiz_candidate(profile, one_off_spec, binding).items[0].payload
    assert isinstance(one_off, transport.GenericTrainerQuizPayload)
    assert one_off.description is None
    assert one_off.explanation.endswith(" Проверь себя ещё!")

    # Default CTA must not erase the existing V1 pre-vote description.
    one_off_v1_spec = one_off_spec.model_copy(
        update={
            "publication_id": "lordchrist-quiz-future-oneoff-v1",
            "scheduled_at": one_off_spec.scheduled_at + timedelta(days=2),
            "layout": "v1",
            "hashtags": "#Библия #Викторина",
        }
    )
    one_off_v1 = quiz.build_quiz_candidate(profile, one_off_v1_spec, binding).items[0].payload
    assert isinstance(one_off_v1, transport.GenericTrainerQuizPayload)
    assert one_off_v1.description == quiz.build_poll_description(one_off_v1_spec)
    assert "Ответ и объяснение — сразу после голосования." in (one_off_v1.description or "")
    assert "#Библия #Викторина" in (one_off_v1.description or "")
    assert one_off_v1.explanation.endswith(" Проверь себя ещё!")

    future_items = [
        item.model_copy(
            update={
                "publication_id": f"lordchrist-quiz-s05-{index:02d}",
                "scheduled_at": item.scheduled_at + timedelta(days=16),
                "trainer_cta": False,
            }
        )
        for index, item in enumerate(existing.items, start=1)
    ]
    future_series = quiz.LordchristQuizSeriesSpec.model_validate(
        {
            **existing.model_dump(),
            "series_id": "lordchrist-quiz-series-05",
            "items": [item.model_dump() for item in future_items],
        }
    )
    release = quiz.build_series_candidate(profile, future_series, binding)
    assert len(release.items) == 8
    assert all(isinstance(item.payload, transport.GenericTrainerQuizPayload) for item in release.items)
    assert all(item.payload.explanation.endswith(" Проверь себя ещё!") for item in release.items)
