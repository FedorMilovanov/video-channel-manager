"""Exact first illustrated quiz; no provider access in quality tests."""

import hashlib
from pathlib import Path

from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_multichannel_release import load_release
from video_channel_manager.telegram_multichannel_transport import GenericIllustratedQuizPayload
from video_channel_manager.telegram_target_binding import load_target_binding

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "content/telegram/legendary-poet/quiz/borodino-mamluks"


def test_exact_reviewed_release_binds_media_and_channel() -> None:
    profile = load_channel_profile(ROOT / "content/telegram/channels/legendary-poet.json")
    binding = load_target_binding(ROOT / "content/telegram/channels/legendary-poet-target-binding.json", profile)
    candidate = load_release(PACKAGE / "candidate.json")
    release = load_release(PACKAGE / "release.json")
    assert profile.provider_writes_authorized and release.release_authorized
    assert not candidate.release_authorized
    assert release.reviewed_candidate_sha256 == candidate.candidate_digest()
    assert release.items == candidate.items
    assert release.target_binding_sha256 == binding.digest
    assert release.chat_id == binding.chat_id == -1003345085810
    assert release.bot_id == binding.bot_id == 8716602202
    assert len(release.items) == 1
    item = release.items[0]
    assert (
        item.source_sha256
        == "sha256:" + hashlib.sha256((PACKAGE / "source.json").read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    )
    payload = item.payload
    assert isinstance(payload, GenericIllustratedQuizPayload)
    assert payload.correct_option_ids == (2,) and len(payload.options) == 4
    media = (ROOT / payload.media_path).read_bytes()
    assert media.startswith(b"\xff\xd8") and media.endswith(b"\xff\xd9")
    assert len(media) == payload.media_byte_size
    assert "sha256:" + hashlib.sha256(media).hexdigest() == payload.media_sha256


def test_manual_workflow_scopes_state_and_dispatch_to_exact_quiz() -> None:
    release = load_release(PACKAGE / "release.json")
    raw = (ROOT / ".github/workflows/legendary-poet-illustrated-quiz.yml").read_text(encoding="utf-8")
    trigger = raw.split("on:\n", 1)[1].split("\npermissions:", 1)[0]
    assert trigger.startswith("  workflow_dispatch:\n")
    assert "\n  push:" not in trigger and "\n  schedule:" not in trigger
    assert "group: legendary-poet-telegram-publisher" in raw
    assert "github.ref == 'refs/heads/main' && github.run_attempt == 1" in raw
    assert f"RELEASE_DIGEST: {release.digest}" in raw
    assert f"PUBLICATION_ID: {release.items[0].publication_id}" in raw
    assert "STATE_BRANCH: state/legendary-poet-telegram" in raw
    init = raw.split("- name: Initialize exact ledger without provider access", 1)[1].split("- name:", 1)[0]
    send = raw.split("- name: Send exactly one native illustrated quiz", 1)[1].split("- name:", 1)[0]
    assert "inputs.operation == 'initialize'" in init and "secrets." not in init
    assert "inputs.operation == 'publish'" in send and "send-once" in send
    assert raw.index("verify-intent") < raw.index("send-once")
    assert "push --no-force" in raw and "push --force" not in raw
    outcome = raw.split("- name: Apply exact outcome and verify protected state", 1)[1].split("- name:", 1)[0]
    assert "claim.meta.json" in outcome
    assert "verify_committed_dispatch_claim(" in outcome
    assert outcome.index("verify_committed_dispatch_claim(") < outcome.index("apply-outcome")
