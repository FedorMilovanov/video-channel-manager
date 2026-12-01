from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from video_channel_manager.telegram_models import TelegramLedger
from video_channel_manager.telegram_publisher import initialize_ledger, load_queue
from video_channel_manager.telegram_quote_status import main, publication_status

ROOT = Path(__file__).resolve().parents[1]
QUEUE_PATH = ROOT / "content/telegram/lordchrist/verified-30-posts.json"
NOW = datetime(2026, 8, 8, 17, 0, tzinfo=UTC)


def _fresh_ledger() -> TelegramLedger:
    queue = load_queue(QUEUE_PATH)
    return initialize_ledger(queue)


def test_publication_status_covers_published_blocked_paused_no_send_and_exhausted() -> None:
    ledger = _fresh_ledger()
    first_id = next(iter(ledger.entries))

    # 1. NO_SEND and PAUSED when all pending
    no_send = publication_status(
        ledger,
        job_status="success",
        execution_reason="slot not due",
        run_id="500",
        run_attempt="1",
        durable_result="skipped",
    )
    assert no_send["status"] == "NO_SEND"
    assert no_send["replenishment_required"] is False

    paused = publication_status(
        ledger,
        job_status="success",
        execution_reason="production schedule disabled by variable",
        run_id="500",
        run_attempt="1",
        durable_result="skipped",
    )
    assert paused["status"] == "PAUSED"

    # 2. PUBLISHED in current run vs BLOCKED if durable_result != success
    entry = ledger.entries[first_id]
    entry.state = "published"
    entry.provider_effect = "verified"
    entry.workflow_run_id = "501"
    entry.workflow_run_attempt = "1"
    entry.message_id = 1234
    entry.message_url = "https://t.me/lordchrist/1234"
    entry.published_at_utc = NOW

    pub = publication_status(
        ledger,
        job_status="success",
        execution_reason="scheduled",
        run_id="501",
        run_attempt="1",
        durable_result="success",
    )
    assert pub["status"] == "PUBLISHED"
    assert pub["message_url"] == "https://t.me/lordchrist/1234"

    unconfirmed = publication_status(
        ledger,
        job_status="success",
        execution_reason="scheduled",
        run_id="501",
        run_attempt="1",
        durable_result="failure",
    )
    assert unconfirmed["status"] == "BLOCKED"

    # 3. EXHAUSTED when zero pending remain
    for item in ledger.entries.values():
        item.state = "published"
        item.provider_effect = "verified"
    exhausted = publication_status(
        ledger,
        job_status="success",
        execution_reason="scheduled",
        run_id="999",
        run_attempt="1",
        durable_result="skipped",
    )
    assert exhausted["status"] == "EXHAUSTED"
    assert exhausted["replenishment_required"] is True


def test_quote_status_main_writes_step_summary_warnings_and_runtime_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    summary_file = tmp_path / "step-summary.md"

    # Case 1: missing ledger -> BLOCKED warning
    monkeypatch.setenv("LEDGER_PATH", str(tmp_path / "missing.json"))
    monkeypatch.setenv("JOB_STATUS", "failure")
    monkeypatch.setenv("EXECUTION_REASON", "failed")
    monkeypatch.setenv("GITHUB_RUN_ID", "700")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    monkeypatch.setenv("DURABLE_RESULT", "skipped")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))
    assert main() == 0
    out_missing = capsys.readouterr().out
    assert "::warning::LordChrist BLOCKED:" in out_missing
    assert (tmp_path / ".runtime/lordchrist-publication-status.json").is_file()

    # Case 2: published current run with <= 7 pending -> replenishment warning + Verified publication link
    ledger = _fresh_ledger()
    items = list(ledger.entries.values())
    for idx, item in enumerate(items[:-5]):
        item.state = "published"
        item.provider_effect = "verified"
        item.intent_id = f"{idx:032x}"
        item.dispatch_mode = "scheduled"
        item.scheduled_slot = "morning"
        item.workflow_run_id = "701" if idx == 0 else "600"
        item.workflow_run_attempt = "1"
        item.github_sha = "1" * 40
        item.github_workflow_sha = "2" * 40
        item.attempted_at_utc = NOW
        item.published_at_utc = NOW
        item.message_id = 100 + idx
        item.message_url = f"https://t.me/lordchrist/{100 + idx}"
        item.actual_chat_id = -1001295216957
        item.actual_chat_username = "lordchrist"
        item.bot_id = 8716602202
        item.bot_username = "preaching_mp3_bot"
    TelegramLedger.model_validate_json(ledger.model_dump_json())
    ledger_path = tmp_path / "ledger.json"
    ledger_path.write_text(ledger.model_dump_json(indent=2), encoding="utf-8")

    monkeypatch.setenv("LEDGER_PATH", str(ledger_path))
    monkeypatch.setenv("JOB_STATUS", "success")
    monkeypatch.setenv("EXECUTION_REASON", "scheduled")
    monkeypatch.setenv("GITHUB_RUN_ID", "701")
    monkeypatch.setenv("DURABLE_RESULT", "success")
    assert main() == 0
    out_pub = capsys.readouterr().out
    assert "prepare a successor release" in out_pub
    assert "Verified publication: https://t.me/lordchrist/100" in summary_file.read_text(encoding="utf-8")
    persisted = json.loads((tmp_path / ".runtime/lordchrist-publication-status.json").read_text(encoding="utf-8"))
    assert persisted["status"] == "PUBLISHED"
