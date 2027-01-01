"""Recovery must prove the old identity and channel-wide history before the first send."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import video_channel_manager.milovi_telegram_feed as feed
from video_channel_manager.telegram_multichannel_release import load_release
from video_channel_manager.telegram_multichannel_state import GenericLedgerEntry, GenericPublicationLedger

FIRST = "milovi-feed-20270104-001"
SECOND = "milovi-feed-20270105-001"
ORIGINAL = "milovi-feed-20261111-001"
REVIEWS = json.loads(feed.VIDEO_REVIEWS_PATH.read_text(encoding="utf-8"))


def _add(
    root: Path,
    pid: str,
    *,
    message: int | None = None,
    time: datetime = datetime(2026, 11, 24, 16, tzinfo=UTC),
    ambiguous: bool = False,
) -> None:
    paths = feed.exact_paths(pid)
    release = load_release(paths["release"])
    ledger_path = root / paths["ledger"]
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    entry = GenericLedgerEntry(
        publication_id=pid, provider_payload_sha256=release.items[0].payload.provider_payload_sha256
    )
    if message or ambiguous:
        entry.state = "unknown" if ambiguous else "published"
        entry.provider_effect = "may_exist" if ambiguous else "verified"
        entry.intent_id = "test-intent-" + pid
        entry.dispatch_mode = "manual"
        entry.workflow_run_id = "999"
        entry.workflow_run_attempt = "1"
        entry.github_sha = entry.github_workflow_sha = "c" * 40
        entry.attempted_at_utc = time - timedelta(seconds=3)
        entry.actual_chat_id, entry.actual_chat_username = feed.EXPECTED_CHAT_ID, "MiloviCake"
        entry.bot_id, entry.bot_username = feed.EXPECTED_BOT_ID, feed.EXPECTED_BOT_USERNAME
        if message:
            entry.message_id, entry.message_url = message, f"https://t.me/MiloviCake/{message}"
            entry.published_at_utc = time
    ledger = GenericPublicationLedger(
        schema_name="video-channel-manager.telegram-generic-publication-ledger",
        schema_version=1,
        release_id=pid,
        release_digest=release.digest,
        project_key=release.project_key,
        channel_username=release.channel_username,
        profile_sha256=release.profile_sha256,
        entries={pid: entry},
    )
    ledger_path.write_text(ledger.model_dump_json(), encoding="utf-8")
    index_path = root / paths["index"]
    if index_path.exists():
        index = feed._load_index(index_path)
    else:
        index = feed.MiloviFeedIndex(
            schema_name="video-channel-manager.milovi-telegram-feed-index",
            schema_version=1,
            project_key="milovi-cake",
            channel_username="@MiloviCake",
            entries={},
        )
    indexed = feed._index_entry(release, paths["ledger"])
    for key in ("state", "provider_effect", "intent_id", "message_id", "message_url"):
        setattr(indexed, key, getattr(entry, key))
    index.entries[pid] = indexed
    feed._save_index(index_path, index)


@pytest.fixture
def baseline(tmp_path: Path) -> Path:
    for pid in REVIEWS["baseline_publication_ids"]:
        _add(tmp_path, pid, message=REVIEWS["baseline_receipts"].get(pid))
    return tmp_path


def test_recovery_slots_are_fresh_unique_and_channel_bound(baseline: Path) -> None:
    rows = REVIEWS["releases"]
    assert len(rows) == len({row["media_sha256"] for row in rows.values()}) == 12
    assert {row["media_id"] for row in rows.values()}.isdisjoint({"v01-muted", "v06-muted", "v10-muted", "v15-muted"})
    before = {p: p.read_bytes() for p in (baseline / feed.STATE_ROOT).glob("milovi-feed-*.json")}
    assert len(before) == 23
    for day, pid in enumerate(rows, start=4):
        assert pid == f"milovi-feed-202701{day:02d}-001"
        assert rows[pid]["scheduled_at"] == f"2027-01-{day:02d}T19:00:00+03:00"
        assert feed.validate_bundle(pid, require_execution_authorized=True)["blockers"] == []
        feed.state_init(pid, state_checkout=baseline)
        snapshot = (baseline / feed.INDEX_RELATIVE_PATH).read_bytes()
        feed.state_init(pid, state_checkout=baseline)
        assert (
            feed.state_check(pid, state_checkout=baseline, require_publishable=True)["provider_access_performed"]
            is False
        )
        assert (baseline / feed.INDEX_RELATIVE_PATH).read_bytes() == snapshot
    assert all(p.read_bytes() == data for p, data in before.items())


def test_cannot_bootstrap_from_empty_or_overwrite_previous_attempt(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="complete protected baseline"):
        feed.state_init(FIRST, state_checkout=tmp_path)
    assert not list(tmp_path.iterdir())


def test_source_changed_after_initialization(baseline: Path) -> None:
    feed.state_init(FIRST, state_checkout=baseline)
    _add(baseline, ORIGINAL, message=123)
    with pytest.raises(ValueError, match="unresolved provider intent"):
        feed.state_check(FIRST, state_checkout=baseline, require_publishable=True)


def test_lost_receipt_and_unknown_dispatch_block_without_writes(baseline: Path) -> None:
    _add(baseline, SECOND, ambiguous=True)
    with pytest.raises(ValueError, match="unresolved attempt"):
        feed.state_init(FIRST, state_checkout=baseline)
    _add(baseline, "milovi-feed-20261124-001")
    with pytest.raises(ValueError, match="historical receipt changed"):
        feed.state_init(FIRST, state_checkout=baseline)
    assert not (baseline / feed.exact_paths(FIRST)["ledger"]).exists()


def test_moscow_midnight_and_media_identity_are_independent(baseline: Path) -> None:
    _add(baseline, SECOND, message=111, time=datetime(2027, 1, 3, 21, tzinfo=UTC))
    with pytest.raises(ValueError, match="Moscow day"):
        feed.state_init(FIRST, state_checkout=baseline)
    _add(baseline, SECOND, message=111, time=datetime(2027, 1, 3, 20, 59, tzinfo=UTC))
    feed.state_init(FIRST, state_checkout=baseline)
    _add(baseline, FIRST, message=112)
    with pytest.raises(ValueError, match="already published under another identity"):
        feed._check_video_history(
            load_release(feed.exact_paths(ORIGINAL)["release"]),
            feed._load_index(baseline / feed.INDEX_RELATIVE_PATH),
            baseline,
        )


@pytest.mark.parametrize(
    "field", ["media_sha256", "release_digest", "candidate_sha256", "duplicate_clearance_verified"]
)
def test_review_drift_cannot_authorize_another_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    content = json.loads(feed.VIDEO_REVIEWS_PATH.read_text(encoding="utf-8"))
    content["releases"][FIRST][field] = False
    path = tmp_path / "reviews.json"
    path.write_text(json.dumps(content), encoding="utf-8")
    monkeypatch.setattr(feed, "VIDEO_REVIEWS_PATH", path)
    with pytest.raises(ValueError, match="does not match the exact candidate"):
        feed.validate_bundle(FIRST, require_execution_authorized=True)
