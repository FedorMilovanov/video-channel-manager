"""Provider-free contract tests for the Svodka New Year 2027 lane.

Everything here is offline: release binding, strict-next selection, window
and daily-limit guards, and full renderability of every article/quiz through
the editorial loader. No Telegram calls are made.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from video_channel_manager.svodka_new_year import (
    PREDECESSOR_MESSAGE_ID,
    load_ledger,
    load_release,
    new_ledger,
    release_digest,
    select,
)
from video_channel_manager.svodka_rich_loader import load_svodka_rich_article
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_rich_provider import TelegramRichTargetBinding
from video_channel_manager.telegram_rich_renderer import render_rich_document
from video_channel_manager.telegram_target_binding import load_target_binding

ROOT = Path(__file__).resolve().parents[1]
RELEASE_PATH = ROOT / "content/telegram/svodka/new-year-2027/release-svodka-new-year-2027.json"
FIRST_ID = "svodka-rich-ny-akitu"
FIRST_SCHEDULED = datetime.fromisoformat("2026-12-31T10:00:00+03:00")


@pytest.fixture(scope="module")
def release() -> dict:
    return load_release(RELEASE_PATH, ROOT)


def test_release_binds_exactly_twelve_items_with_predecessor(release: dict) -> None:
    assert release["release_id"] == "svodka-new-year-2027"
    assert len(release["items"]) == 12
    assert release["verified_predecessor_canary"]["message_id"] == PREDECESSOR_MESSAGE_ID
    assert release_digest(release).startswith("sha256:")
    quizzes = [i for i in release["items"] if "quiz" in i["publication_id"]]
    assert len(quizzes) == 6


def test_every_article_loads_and_renders(release: dict) -> None:
    profile = load_channel_profile(ROOT / "content/telegram/channels/svodka.json")
    binding = load_target_binding(ROOT / "content/telegram/channels/svodka-target-binding.json", profile)
    target = TelegramRichTargetBinding(
        schema_name="video-channel-manager.telegram-rich-target-binding",
        schema_version=1,
        project_key="svodka",
        channel_username="@deep_info_life",
        profile_sha256=profile.digest,
        target_binding_sha256=binding.digest,
        source_binding=binding,
        chat_id=-1003527567039,
        chat_username="deep_info_life",
        bot_id=8716602202,
        bot_username="preaching_mp3_bot",
    )
    for item in release["items"]:
        article = load_svodka_rich_article(ROOT / item["article"]["path"])
        assert article.sources, item["publication_id"]
        document, render = render_rich_document(article, target, publication_id=item["publication_id"])
        assert document.document_sha256.startswith("sha256:")
        assert render.render_sha256.startswith("sha256:")


def test_ledger_initializes_all_pending_in_sequence(release: dict) -> None:
    ledger = new_ledger(release)
    assert list(ledger["entries"]) == [i["publication_id"] for i in release["items"]]
    assert all(e["state"] == "pending" for e in ledger["entries"].values())


def test_select_enforces_window_strict_next_and_wrong_id(release: dict) -> None:
    ledger = new_ledger(release)
    # Too early: window opens at scheduled_at.
    with pytest.raises(ValueError, match="window does not open"):
        select(release, ledger, FIRST_ID, now=FIRST_SCHEDULED - timedelta(minutes=1))
    # Wrong publication id: strict-next wins.
    with pytest.raises(ValueError, match="strict next is"):
        select(release, ledger, "svodka-rich-ny-grapes", now=FIRST_SCHEDULED + timedelta(minutes=5))
    # Inside the 360-minute window: eligible.
    item = select(release, ledger, FIRST_ID, now=FIRST_SCHEDULED + timedelta(minutes=5))
    assert item is not None and item["publication_id"] == FIRST_ID
    # After the window: expired.
    with pytest.raises(ValueError, match="window expired"):
        select(release, ledger, FIRST_ID, now=FIRST_SCHEDULED + timedelta(minutes=361))


def _verified(ledger, pid, when, mid):
    ledger["entries"][pid].update(
        state="published",
        provider_effect="verified",
        dispatch_mode="manual",
        workflow_run_id=str(9000 + mid),
        workflow_run_attempt="1",
        document_sha256="sha256:" + "a" * 64,
        message_id=mid,
        message_url=f"https://t.me/deep_info_life/{mid}",
        published_at_utc=when.astimezone(UTC).isoformat(),
    )


def test_select_enforces_daily_limit(release: dict) -> None:
    ledger = new_ledger(release)
    quiz_id = "svodka-rich-ny-quiz-akitu"
    grapes_id = "svodka-rich-ny-grapes"
    grapes = datetime.fromisoformat(release["items"][2]["scheduled_at"])
    now = grapes + timedelta(minutes=5)
    _verified(ledger, FIRST_ID, FIRST_SCHEDULED + timedelta(minutes=5), 31)
    _verified(ledger, quiz_id, FIRST_SCHEDULED + timedelta(hours=10), 32)
    assert select(release, ledger, grapes_id, now=now) is not None
    # Fabricate two already recorded sends on the same Moscow day.
    _verified(ledger, FIRST_ID, grapes - timedelta(hours=2), 31)
    _verified(ledger, quiz_id, grapes - timedelta(hours=1), 32)
    with pytest.raises(ValueError, match="daily verified limit"):
        select(release, ledger, grapes_id, now=now)


def test_select_allows_only_a_named_expired_pristine_prefix_without_writing(release):
    ledger = new_ledger(release)
    _verified(ledger, FIRST_ID, FIRST_SCHEDULED + timedelta(hours=2), 31)
    quiz, grapes = [i["publication_id"] for i in release["items"][1:3]]
    when = datetime.fromisoformat(release["items"][2]["scheduled_at"])
    before = json.dumps(ledger)
    assert select(release, ledger, grapes, now=when, skip_expired=(quiz,)) == release["items"][2]
    for wrong in [(), (FIRST_ID,), (quiz, quiz), (grapes,), (quiz, grapes)]:
        with pytest.raises(ValueError):
            select(release, ledger, grapes, now=when, skip_expired=wrong)
    for wrong_time in [
        when - timedelta(hours=9),
        when - timedelta(seconds=1),
        when + timedelta(hours=6),
        when.replace(tzinfo=None),
    ]:
        with pytest.raises(ValueError):
            select(release, ledger, grapes, now=wrong_time, skip_expired=(quiz,))
    assert before == json.dumps(ledger)


@pytest.mark.parametrize(
    "damage",
    [
        {"workflow_run_id": "7"},
        {"state": "may_exist", "provider_effect": "may_exist"},
        {"provider_effect": "verified"},
        {"message_id": 19},
        {"publication_id": "foreign"},
        {"scheduled_at": "bogus"},
        {"state": "skipped"},
        {"state": "intent"},
        {"error": "past attempt"},
        {"state": "failed_no_effect"},
    ],
)
def test_previously_touched_or_unbound_predecessor_cannot_be_skipped(release, damage):
    ledger = new_ledger(release)
    ledger["entries"][FIRST_ID].update(damage)
    with pytest.raises(ValueError):
        select(
            release,
            ledger,
            release["items"][1]["publication_id"],
            now=FIRST_SCHEDULED + timedelta(hours=10),
            skip_expired=(FIRST_ID,),
        )


@pytest.mark.parametrize(
    "damage",
    [
        {"message_id": True},
        {"message_url": "https://t.me/elsewhere/31"},
        {"provider_effect": "may_exist"},
        {"workflow_run_attempt": "2"},
        {"published_at_utc": "2028-01-02T00:00:00Z"},
    ],
)
def test_invalid_publication_never_advances_the_queue(release, damage):
    ledger = new_ledger(release)
    _verified(ledger, FIRST_ID, FIRST_SCHEDULED, 31)
    ledger["entries"][FIRST_ID].update(damage)
    with pytest.raises(ValueError, match="receipt"):
        select(release, ledger, release["items"][1]["publication_id"], now=FIRST_SCHEDULED + timedelta(hours=10))


def test_channel_and_json_drift_refused(release, tmp_path):
    p = tmp_path / "ledger.json"
    ledger = new_ledger(release)
    ledger["channel_username"] = "@lordchrist"
    p.write_text(json.dumps(ledger), encoding="utf-8")
    with pytest.raises(ValueError, match="wrong channel"):
        load_ledger(p, release)
    p.write_text('{"schema_version":1,' + json.dumps(ledger)[1:], encoding="utf-8")
    with pytest.raises(ValueError):
        load_ledger(p, release)


def test_tampered_article_blob_is_rejected(release: dict, tmp_path: Path) -> None:
    tampered = json.loads((ROOT / release["items"][0]["article"]["path"]).read_text(encoding="utf-8"))
    tampered["title"] = "tampered"
    target = tmp_path / "svodka-rich-ny-akitu.json"
    target.write_text(json.dumps(tampered), encoding="utf-8")
    from video_channel_manager.svodka_new_year import _verify

    with pytest.raises(ValueError, match="Git blob differs"):
        _verify(
            tmp_path,
            {"path": "svodka-rich-ny-akitu.json", "git_blob_sha": release["items"][0]["article"]["git_blob_sha"]},
        )


def test_ledger_file_roundtrip(tmp_path: Path, release: dict) -> None:
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps(new_ledger(release)), encoding="utf-8")
    loaded = load_ledger(path, release)
    assert loaded["release_id"] == "svodka-new-year-2027"
