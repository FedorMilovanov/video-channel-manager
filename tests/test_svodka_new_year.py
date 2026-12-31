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
    # Inside the 120-minute window: eligible.
    item = select(release, ledger, FIRST_ID, now=FIRST_SCHEDULED + timedelta(minutes=5))
    assert item is not None and item["publication_id"] == FIRST_ID
    # After the window: expired.
    with pytest.raises(ValueError, match="window expired"):
        select(release, ledger, FIRST_ID, now=FIRST_SCHEDULED + timedelta(minutes=121))


def test_select_enforces_daily_limit(release: dict) -> None:
    ledger = new_ledger(release)
    # Simulate both Dec-31 slots already published that morning; selecting the
    # grapes article inside its own window must then refuse on the daily cap
    # scenario is instead exercised on Dec 30: two published today, then the
    # evening quiz is strict-next but the cap is already used.
    entries = ledger["entries"]
    entries[FIRST_ID]["state"] = "published"
    entries[FIRST_ID]["published_at_utc"] = (FIRST_SCHEDULED + timedelta(minutes=6)).astimezone(UTC).isoformat()
    quiz_id = "svodka-rich-ny-quiz-akitu"
    # Pretend the quiz also already published today (state only, for the cap).
    entries[quiz_id]["state"] = "published"
    entries[quiz_id]["published_at_utc"] = (FIRST_SCHEDULED + timedelta(hours=10)).astimezone(UTC).isoformat()
    grapes_id = "svodka-rich-ny-grapes"
    grapes_scheduled = datetime.fromisoformat("2027-01-01T10:00:00+03:00")
    # On Dec 31 the cap resets (new Moscow day), so this must succeed:
    item = select(release, ledger, grapes_id, now=grapes_scheduled + timedelta(minutes=5))
    assert item is not None
    # But with two published *today* (Dec 31), a third same-day select refuses.
    ledger2 = new_ledger(release)
    e2 = ledger2["entries"]
    e2[FIRST_ID]["state"] = "published"
    e2[FIRST_ID]["published_at_utc"] = "2027-01-01T07:06:00+00:00"
    e2[quiz_id]["state"] = "published"
    e2[quiz_id]["published_at_utc"] = "2027-01-01T08:06:00+00:00"
    # strict-next is grapes, but pretend grapes was already attempted today by
    # using the quiz slot instead: make grapes the second published and quiz
    # the strict next via sequence surgery is artificial; instead directly
    # verify the cap branch with a same-day strict-next item:
    e2[quiz_id]["state"] = "published"
    with pytest.raises(ValueError, match="daily verified limit"):
        select(release, ledger2, grapes_id, now=grapes_scheduled + timedelta(minutes=5))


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
