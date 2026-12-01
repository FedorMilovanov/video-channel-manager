from __future__ import annotations

from datetime import UTC, datetime
import json
import sys
from pathlib import Path

import pytest

from video_channel_manager import telegram_channel_cli
from video_channel_manager.svodka_queue import SvodkaPoll, load_svodka_draft
from video_channel_manager.svodka_release import build_svodka_release_candidate
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_multichannel_release import load_release, save_release
from video_channel_manager.telegram_multichannel_transport import GenericTargetProof
from video_channel_manager.telegram_target_binding import load_target_binding

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
PROFILE_PATH = REPOSITORY_ROOT / "content/telegram/channels/svodka.json"
BINDING_PATH = REPOSITORY_ROOT / "content/telegram/channels/svodka-target-binding.json"
QUEUE_PATH = REPOSITORY_ROOT / "content/telegram/svodka/draft-14-posts-2026-08.json"


def test_svodka_quiz_preview_uses_sendpoll_bot_api_10_2(monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram-channel-cli",
            "preview-svodka",
            "--profile",
            str(PROFILE_PATH),
            "--queue",
            str(QUEUE_PATH),
            "--sequence",
            "7",
        ],
    )
    assert telegram_channel_cli.main() == 0
    output = json.loads(capsys.readouterr().out)
    assert output["provider_method"] == "sendPoll"
    assert output["publication_id"] == "svodka-quiz-lightning-vs-sun"
    assert output["correct_option_ids"] == [0]
    assert output["description"].startswith("- Сводка -\n\n🧠 Что горячее: молния или поверхность Солнца?")
    assert "Ответ и объяснение — после голосования." in output["description"]
    assert "NOAA" in output["description"]
    assert "#Сводка #Тест #Молния #Физика #Наука" in output["description"]
    assert "Правильный ответ" not in output["description"]
    assert output["provider_payload_sha256"].startswith("sha256:")


def test_svodka_fact_preview_remains_sendmessage(monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram-channel-cli",
            "preview-svodka",
            "--profile",
            str(PROFILE_PATH),
            "--queue",
            str(QUEUE_PATH),
            "--sequence",
            "1",
        ],
    )
    assert telegram_channel_cli.main() == 0
    output = json.loads(capsys.readouterr().out)
    assert output["provider_method"] == "sendMessage"
    assert output["publication_id"] == "svodka-venus-day-longer-than-year"
    assert "НА ВЕНЕРЕ ДЕНЬ ДЛИННЕЕ ГОДА" in output["expected_plain_text"]
    assert output["provider_payload_sha256"].startswith("sha256:")


def _write_candidate(path: Path, *, tamper_binding_digest: bool = False) -> str:
    profile = load_channel_profile(PROFILE_PATH)
    binding = load_target_binding(BINDING_PATH, profile)
    draft = load_svodka_draft(QUEUE_PATH, profile)
    candidate = build_svodka_release_candidate(
        profile,
        draft,
        release_id="svodka-pilot-2026-08-cli-review",
        binding=binding,
    )
    if tamper_binding_digest:
        candidate = candidate.model_copy(update={"target_binding_sha256": "sha256:" + "0" * 64})
    save_release(path, candidate)
    return candidate.digest


def test_authorize_release_requires_current_binding_and_exact_reviewed_digest(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    candidate_path = tmp_path / "candidate.json"
    release_path = tmp_path / "approved.json"
    candidate_digest = _write_candidate(candidate_path)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram-channel-cli",
            "authorize-svodka-release",
            "--profile",
            str(PROFILE_PATH),
            "--binding",
            str(BINDING_PATH),
            "--candidate",
            str(candidate_path),
            "--expected-candidate-sha256",
            candidate_digest,
            "--reviewed-by",
            "test-reviewer",
            "--reviewed-at",
            "2026-08-08T03:00:00+00:00",
            "--output",
            str(release_path),
        ],
    )

    assert telegram_channel_cli.main() == 0
    output = json.loads(capsys.readouterr().out)
    release = load_release(release_path)
    assert output["reviewed_candidate_sha256"] == candidate_digest
    assert release.reviewed_candidate_sha256 == candidate_digest
    assert release.release_authorized is True


def test_authorize_release_rejects_reviewed_digest_mismatch(monkeypatch, tmp_path: Path) -> None:
    candidate_path = tmp_path / "candidate.json"
    release_path = tmp_path / "approved.json"
    _write_candidate(candidate_path)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram-channel-cli",
            "authorize-svodka-release",
            "--profile",
            str(PROFILE_PATH),
            "--binding",
            str(BINDING_PATH),
            "--candidate",
            str(candidate_path),
            "--expected-candidate-sha256",
            "sha256:" + "0" * 64,
            "--reviewed-by",
            "test-reviewer",
            "--reviewed-at",
            "2026-08-08T03:00:00+00:00",
            "--output",
            str(release_path),
        ],
    )

    with pytest.raises(ValueError, match="differs from the reviewed digest"):
        telegram_channel_cli.main()
    assert not release_path.exists()


def test_authorize_release_rejects_candidate_with_stale_binding(monkeypatch, tmp_path: Path) -> None:
    candidate_path = tmp_path / "candidate.json"
    release_path = tmp_path / "approved.json"
    candidate_digest = _write_candidate(candidate_path, tamper_binding_digest=True)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram-channel-cli",
            "authorize-svodka-release",
            "--profile",
            str(PROFILE_PATH),
            "--binding",
            str(BINDING_PATH),
            "--candidate",
            str(candidate_path),
            "--expected-candidate-sha256",
            candidate_digest,
            "--reviewed-by",
            "test-reviewer",
            "--reviewed-at",
            "2026-08-08T03:00:00+00:00",
            "--output",
            str(release_path),
        ],
    )

    with pytest.raises(ValueError, match="current pinned target binding"):
        telegram_channel_cli.main()
    assert not release_path.exists()


def test_validate_profile_svodka_build_candidate_poll_preview_and_proofs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    profile = load_channel_profile(PROFILE_PATH)
    binding = load_target_binding(BINDING_PATH, profile)
    draft = load_svodka_draft(QUEUE_PATH, profile)

    # 1. validate-profile
    monkeypatch.setattr(sys, "argv", ["telegram-channel-cli", "validate-profile", "--profile", str(PROFILE_PATH)])
    assert telegram_channel_cli.main() == 0
    val_prof = json.loads(capsys.readouterr().out)
    assert val_prof["valid"] is True
    assert val_prof["project_key"] == profile.project_key

    # 2. validate-svodka
    monkeypatch.setattr(
        sys,
        "argv",
        ["telegram-channel-cli", "validate-svodka", "--profile", str(PROFILE_PATH), "--queue", str(QUEUE_PATH)],
    )
    assert telegram_channel_cli.main() == 0
    val_svodka = json.loads(capsys.readouterr().out)
    assert val_svodka["valid"] is True
    assert val_svodka["count"] == len(draft.posts)

    # 3. preview-svodka on synthetic regular poll post + unknown sequence rejection
    poll_post = draft.posts[0].model_copy(
        update={
            "format": "poll",
            "poll": SvodkaPoll(question="Какой факт удивил больше?", options=("Венера", "Молния")),
        }
    )
    poll_draft = draft.model_copy(update={"posts": (poll_post, *draft.posts[1:])})
    monkeypatch.setattr(telegram_channel_cli, "load_svodka_draft", lambda _q, _p: poll_draft)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram-channel-cli",
            "preview-svodka",
            "--profile",
            str(PROFILE_PATH),
            "--queue",
            str(QUEUE_PATH),
            "--sequence",
            "1",
        ],
    )
    assert telegram_channel_cli.main() == 0
    poll_prev = json.loads(capsys.readouterr().out)
    assert poll_prev["provider_method"] == "sendPoll"
    assert poll_prev["question"] == "Какой факт удивил больше?"
    monkeypatch.setattr(telegram_channel_cli, "load_svodka_draft", load_svodka_draft)

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram-channel-cli",
            "preview-svodka",
            "--profile",
            str(PROFILE_PATH),
            "--queue",
            str(QUEUE_PATH),
            "--sequence",
            "9999",
        ],
    )
    with pytest.raises(ValueError, match="unknown Svodka sequence"):
        telegram_channel_cli.main()

    # 4. build-svodka-candidate
    built_path = tmp_path / "built-candidate.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram-channel-cli",
            "build-svodka-candidate",
            "--profile",
            str(PROFILE_PATH),
            "--queue",
            str(QUEUE_PATH),
            "--binding",
            str(BINDING_PATH),
            "--release-id",
            "svodka-cli-test-build",
            "--output",
            str(built_path),
        ],
    )
    assert telegram_channel_cli.main() == 0
    built_summary = json.loads(capsys.readouterr().out)
    assert built_summary["built"] is True
    assert built_path.is_file()

    # 5. _review_timestamp naive rejection + profile mismatch on authorize-svodka-release
    with pytest.raises(ValueError, match="explicit timezone"):
        telegram_channel_cli._review_timestamp("2026-08-08T03:00:00")

    bad_prof_candidate = load_release(built_path).model_copy(update={"profile_sha256": "sha256:" + "f" * 64})
    monkeypatch.setattr(telegram_channel_cli, "load_release", lambda _p: bad_prof_candidate)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram-channel-cli",
            "authorize-svodka-release",
            "--profile",
            str(PROFILE_PATH),
            "--binding",
            str(BINDING_PATH),
            "--candidate",
            str(built_path),
            "--expected-candidate-sha256",
            bad_prof_candidate.digest,
            "--reviewed-by",
            "rev",
            "--reviewed-at",
            "2026-08-08T03:00:00Z",
            "--output",
            str(tmp_path / "out.json"),
        ],
    )
    with pytest.raises(ValueError, match="differs from selected channel profile"):
        telegram_channel_cli.main()
    monkeypatch.setattr(telegram_channel_cli, "load_release", load_release)

    # 6. discover-target & preflight offline with monkeypatched provider helpers
    monkeypatch.delenv(profile.bot_token_env, raising=False)
    with pytest.raises(RuntimeError, match="missing Telegram bot token"):
        telegram_channel_cli._token(profile.bot_token_env)

    monkeypatch.setenv(profile.bot_token_env, "synthetic-svodka-token")
    fake_proof = GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        chat_id=binding.chat_id,
        chat_type="channel",
        chat_title="Сводка",
        chat_username=profile.channel_username.lstrip("@"),
        bot_id=binding.bot_id,
        bot_username=binding.bot_username,
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=datetime(2026, 8, 8, 3, 0, tzinfo=UTC),
    )
    monkeypatch.setattr(telegram_channel_cli, "discover_channel_target", lambda *a, **kw: fake_proof)
    monkeypatch.setattr(telegram_channel_cli, "preflight_channel", lambda *a, **kw: fake_proof)

    disc_out = tmp_path / "discovered.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram-channel-cli",
            "discover-target",
            "--profile",
            str(PROFILE_PATH),
            "--expected-bot-id",
            str(binding.bot_id),
            "--expected-bot-username",
            binding.bot_username,
            "--output",
            str(disc_out),
        ],
    )
    assert telegram_channel_cli.main() == 0
    assert json.loads(capsys.readouterr().out)["discovered"] is True
    assert disc_out.is_file()

    pref_out = tmp_path / "preflight.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram-channel-cli",
            "preflight",
            "--profile",
            str(PROFILE_PATH),
            "--expected-chat-id",
            str(binding.chat_id),
            "--expected-bot-id",
            str(binding.bot_id),
            "--expected-bot-username",
            binding.bot_username,
            "--output",
            str(pref_out),
        ],
    )
    assert telegram_channel_cli.main() == 0
    assert json.loads(capsys.readouterr().out)["preflight"] is True
    assert pref_out.is_file()
