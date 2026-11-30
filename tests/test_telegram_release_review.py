from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from video_channel_manager.telegram_channel_profile import TelegramChannelProfile, load_channel_profile
from video_channel_manager.telegram_multichannel_release import GenericReleaseItem, GenericReleaseQueue
from video_channel_manager.telegram_multichannel_transport import render_message_payload
from video_channel_manager.telegram_release_review import authorize_release_candidate
from video_channel_manager.telegram_target_binding import TelegramTargetBinding, load_target_binding

ROOT = Path(__file__).parents[1]
PROFILE_PATH = ROOT / "content/telegram/channels/lordchrist.json"
BINDING_PATH = ROOT / "content/telegram/channels/lordchrist-target-binding.json"
REVIEWED_AT = datetime(2026, 8, 8, 9, 30, tzinfo=UTC)


def bound_candidate() -> tuple[TelegramChannelProfile, TelegramTargetBinding, GenericReleaseQueue]:
    profile = load_channel_profile(PROFILE_PATH)
    binding = load_target_binding(BINDING_PATH, profile)
    payload = render_message_payload(
        profile,
        publication_id="lordchrist-release-review-item-01",
        html_text="<b>Заголовок</b>\n\nПроверенный текст публикации.",
    )
    candidate = GenericReleaseQueue(
        schema_name="video-channel-manager.telegram-release-queue",
        schema_version=1,
        release_id="lordchrist-release-review-test-v1",
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        timezone=profile.timezone,
        daily_verified_limit=profile.daily_verified_limit,
        target_binding_sha256=binding.digest,
        chat_id=binding.chat_id,
        bot_id=binding.bot_id,
        bot_username=binding.bot_username,
        items=(
            GenericReleaseItem(
                sequence=1,
                publication_id="lordchrist-release-review-item-01",
                scheduled_at=datetime(2026, 8, 10, 19, 17, tzinfo=ZoneInfo("Europe/Moscow")),
                source_sha256="sha256:" + "1" * 64,
                payload=payload,
            ),
        ),
    )
    return profile, binding, candidate


def authorize(
    profile: TelegramChannelProfile,
    binding: TelegramTargetBinding,
    candidate: GenericReleaseQueue,
    *,
    expected: str | None = None,
    reviewer: str = "FedorMilovanov",
    reviewed_at: datetime = REVIEWED_AT,
) -> GenericReleaseQueue:
    return authorize_release_candidate(
        candidate,
        profile=profile,
        binding=binding,
        expected_candidate_sha256=expected or candidate.candidate_digest(),
        reviewed_by=reviewer,
        reviewed_at=reviewed_at,
    )


def test_exact_research_candidate_can_be_authorized_without_provider_effect(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(ROOT)
    profile, binding, candidate = bound_candidate()
    expected = candidate.candidate_digest()
    approved = authorize(profile, binding, candidate)
    assert profile.provider_writes_authorized is False
    assert approved.release_authorized is True
    assert approved.reviewed_candidate_sha256 == expected
    assert approved.profile_sha256 == profile.digest
    assert approved.target_binding_sha256 == binding.digest
    assert approved.items == candidate.items
    assert approved.digest != candidate.digest


def test_review_rejects_digest_profile_binding_and_unbound_drift(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(ROOT)
    profile, binding, candidate = bound_candidate()
    with pytest.raises(ValueError, match="reviewed digest"):
        authorize(profile, binding, candidate, expected="sha256:" + "0" * 64)

    changed_profile = profile.model_copy(update={"channel_title": profile.channel_title + " changed"})
    with pytest.raises(ValueError, match="selected Telegram channel profile"):
        authorize(changed_profile, binding, candidate)

    changed_binding = binding.model_copy(update={"chat_id": binding.chat_id - 1})
    with pytest.raises(ValueError, match="exact reviewed Telegram target binding"):
        authorize(profile, changed_binding, candidate)

    unbound = candidate.model_copy(
        update={"target_binding_sha256": None, "chat_id": None, "bot_id": None, "bot_username": None}
    )
    with pytest.raises(ValueError, match="exact reviewed Telegram target binding"):
        authorize(profile, binding, unbound, expected=unbound.candidate_digest())


def test_review_rejects_bad_review_metadata_and_double_authorization(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(ROOT)
    profile, binding, candidate = bound_candidate()
    with pytest.raises(ValueError, match="non-empty reviewer"):
        authorize(profile, binding, candidate, reviewer="   ")
    with pytest.raises(ValueError, match="timezone-aware"):
        authorize(profile, binding, candidate, reviewed_at=datetime(2026, 8, 8, 9, 30))

    approved = authorize(profile, binding, candidate)
    with pytest.raises(ValueError, match="already authorized"):
        authorize(profile, binding, approved)
