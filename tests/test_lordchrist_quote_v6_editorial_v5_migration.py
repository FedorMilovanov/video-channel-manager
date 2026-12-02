from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from scripts import lordchrist_quote_v6_publisher as publisher
from scripts.lordchrist_quote_v6_native_readonly import (
    build_editorial_v4_quote_v6_native_queue,
    build_editorial_v5_quote_v6_native_queue,
    QUOTE_ONLY_V5_REPLACEMENTS,
)
from video_channel_manager.telegram_models import LedgerEntry, TelegramLedger
from video_channel_manager.telegram_state import initialize_ledger

ROOT = Path(__file__).resolve().parents[1]


def _live_snapshot_ledger():
    queue = build_editorial_v4_quote_v6_native_queue(ROOT)
    ledger = initialize_ledger(queue)
    base_time = datetime(2026, 11, 30, 7, 0, tzinfo=UTC)
    for index, (publication_id, message_id) in enumerate(publisher.PUBLISHED_MESSAGE_IDS.items()):
        attempted = base_time + timedelta(seconds=index * 3)
        ledger.entries[publication_id] = LedgerEntry(
            publication_id=publication_id,
            payload_sha256=queue.posts[[p.publication_id for p in queue.posts].index(publication_id)].payload_sha256,
            state="published",
            provider_effect="verified",
            intent_id=f"editorial-v5-migration-fixture-intent-{index:02d}",
            dispatch_mode="scheduled",
            scheduled_slot="morning",
            workflow_run_id=f"editorial-v5-migration-fixture-run-{index:02d}",
            workflow_run_attempt="1",
            github_sha="a" * 40,
            github_workflow_sha="b" * 40,
            attempted_at_utc=attempted,
            published_at_utc=attempted + timedelta(seconds=1),
            message_id=message_id,
            message_url=f"https://t.me/lordchrist/{message_id}",
            actual_chat_id=-1001295216957,
            actual_chat_username="lordchrist",
            bot_id=8716602202,
            bot_username="preaching_mp3_bot",
        )
    return TelegramLedger.model_validate(ledger.model_dump(mode="json"))


def _patch_state(monkeypatch: pytest.MonkeyPatch, ledger: TelegramLedger):
    saved: list[TelegramLedger] = []
    monkeypatch.setattr(publisher, "load_ledger", lambda _path, _queue: ledger)
    monkeypatch.setattr(publisher, "save_ledger", lambda _path, value: saved.append(value.model_copy(deep=True)))
    monkeypatch.setattr(publisher, "guard_cross_track", lambda _root: None)
    monkeypatch.setattr(publisher, "_api_call", lambda *_args, **_kwargs: pytest.fail("migration called Telegram API"))
    monkeypatch.setattr(
        publisher, "target_from_provider", lambda: pytest.fail("migration performed Telegram preflight")
    )
    return saved


def test_v5_migration_rebinds_exact_six_pending_and_preserves_fourteen_published(monkeypatch, capsys):
    previous = build_editorial_v4_quote_v6_native_queue(ROOT)
    new = build_editorial_v5_quote_v6_native_queue(ROOT)
    ledger = _live_snapshot_ledger()
    before = ledger.model_copy(deep=True)
    saved = _patch_state(monkeypatch, ledger)

    publisher.migrate_editorial_v5(ROOT)

    assert len(saved) == 1
    assert ledger.queue_digest == new.digest == publisher.EXPECTED_DIGEST
    assert previous.digest == publisher.PREVIOUS_V4_DIGEST
    assert sum(entry.state == "published" for entry in ledger.entries.values()) == 14
    assert sum(entry.state == "pending" for entry in ledger.entries.values()) == 16
    changed = {
        publication_id
        for publication_id in ledger.entries
        if ledger.entries[publication_id].payload_sha256 != before.entries[publication_id].payload_sha256
    }
    assert changed == QUOTE_ONLY_V5_REPLACEMENTS
    assert len(changed) == 6

    for publication_id, message_id in publisher.PUBLISHED_MESSAGE_IDS.items():
        current = ledger.entries[publication_id]
        old = before.entries[publication_id]
        assert current.model_dump(mode="json") == old.model_dump(mode="json")
        assert current.message_id == message_id
    for publication_id in publisher.EXPECTED_PENDING_IDS - QUOTE_ONLY_V5_REPLACEMENTS:
        assert ledger.entries[publication_id].payload_sha256 == before.entries[publication_id].payload_sha256
    assert saved[0].model_dump(mode="json") == ledger.model_dump(mode="json")

    result = json.loads(capsys.readouterr().out)
    assert result["migrated"] is True
    assert result["kind"] == "editorial-v5-pending-only"
    assert result["published_unchanged"] == 14
    assert result["pending_preserved"] == 16
    assert result["pending_payload_rebound"] == 6
    assert result["provider_send"] is False
    assert set(result["rebound_publication_ids"]) == QUOTE_ONLY_V5_REPLACEMENTS


def test_v5_migration_fails_closed_if_a_pending_card_has_any_intent_or_provider_identity(monkeypatch):
    ledger = _live_snapshot_ledger()
    pending_id = sorted(publisher.EXPECTED_PENDING_IDS)[0]
    ledger.entries[pending_id] = ledger.entries[pending_id].model_copy(
        update={"intent_id": "stale-intent-from-an-unresolved-send"}
    )
    saved = _patch_state(monkeypatch, ledger)
    with pytest.raises(ValueError, match="pending card is not safely rebindable"):
        publisher.migrate_editorial_v5(ROOT)
    assert saved == []


def test_v5_migration_fails_closed_if_published_message_1634_is_not_exact(monkeypatch):
    ledger = _live_snapshot_ledger()
    publication_id = "lordchrist-matthew-henry-heart-work"
    ledger.entries[publication_id] = ledger.entries[publication_id].model_copy(
        update={"message_id": 19999, "message_url": "https://t.me/lordchrist/19999"}
    )
    saved = _patch_state(monkeypatch, ledger)
    with pytest.raises(ValueError, match="published Telegram history must remain byte-for-byte immutable"):
        publisher.migrate_editorial_v5(ROOT)
    assert saved == []


def test_workflow_requires_explicit_no_send_v5_migration_confirmation() -> None:
    workflow = (ROOT / ".github/workflows/lordchrist-quote-v6-publisher.yml").read_text(encoding="utf-8")
    assert "- migrate-editorial-v5" in workflow
    assert '[[ "$V6_CONFIRM" == "MIGRATE:editorial-v5" ]]' in workflow
    assert "Guarded migration of exactly six pending quote-only v5 payloads (no send)" in workflow
    migration_step = workflow.split(
        "      - name: Guarded migration of exactly six pending quote-only v5 payloads (no send)", 1
    )[1].split("      - name: Persist checked queue rebind in shared state before any future send", 1)[0]
    assert (
        'python -m scripts.lordchrist_quote_v6_publisher "${{ steps.invocation.outputs.migration_command }}"'
        in migration_step
    )
    assert "target_from_provider" not in migration_step
    assert "LORDCHRIST_TELEGRAM_BOT_TOKEN" not in migration_step
