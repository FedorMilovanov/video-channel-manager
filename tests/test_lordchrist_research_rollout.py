from __future__ import annotations

from pathlib import Path

from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_research import load_research_queue

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "content/telegram/channels/lordchrist.json"
QUEUE = ROOT / "content/telegram/lordchrist/research-queues/calvin-spurgeon-macarthur-v2.json"
WORKFLOW = ROOT / ".github/workflows/lordchrist-research-v2-publisher.yml"
LEGACY = ROOT / ".github/workflows/lordchrist-telegram-poster.yml"


def test_canonical_research_and_profile_remain_inert() -> None:
    profile = load_channel_profile(PROFILE)
    research = load_research_queue(QUEUE)
    assert profile.provider_writes_authorized is False
    assert profile.daily_verified_limit == 1
    assert research.schedule.state == "staged"
    assert research.schedule.activation_at_utc is None
    assert research.schedule.canary_publication_id is None
    assert research.schedule.canary_message_id is None
    assert research.live_eligible is False


def test_research_v2_provider_workflow_is_retired_without_restoring_a_writer() -> None:
    assert not WORKFLOW.exists()
    assert LEGACY.exists()
    legacy = LEGACY.read_text(encoding="utf-8")
    assert "group: lordchrist-telegram-publisher" in legacy
