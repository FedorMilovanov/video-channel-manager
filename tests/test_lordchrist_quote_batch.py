"""Regression tests for @lordchrist variable-size quote successor primitives."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts import lordchrist_quote_successor as successor_cli
from scripts.lordchrist_quote_v6_publisher import active_release_and_queue
from video_channel_manager.lordchrist_quote_batch import (
    LEGACY_PUBLISH_FIRST_COMMENT_ID,
    LEGACY_PUBLISH_FIRST_PR_NUMBER,
    LEGACY_QUOTE_V6_RELEASE_ID,
    QuoteBatchAdmissionError,
    QuoteBatchLedger,
    QuoteBatchPost,
    QuoteBatchQueue,
    quote_daily_slot_closed_reason,
    quote_slot_window,
    require_quote_send_window,
    require_successor_item_admission,
    resolve_quote_slot,
    sha256_prefixed,
    validate_format_a_html,
    validate_w27_intake_manifest,
    verify_predecessor_terminal,
)
from video_channel_manager.telegram_models import LedgerEntry, TelegramLedger
from video_channel_manager.telegram_state import daily_slot_closed_reason, initialize_ledger

ROOT = Path(__file__).resolve().parents[1]
MSK = ZoneInfo("Europe/Moscow")

SAMPLE_SPAN = "Christ took our flesh upon him, that he might take our sins upon him."
SAMPLE_RU = "Христос принял на Себя нашу плоть, чтобы принять на Себя наши грехи."
SAMPLE_HTML = (
    "Христос принял на Себя нашу плоть, <b>чтобы принять на Себя наши грехи.</b>\n\n"
    "<i>— Томас Уотсон, «Основы богословия».</i>\n\n"
    "#ТомасУотсон #Воплощение #Искупление"
)
SAMPLE_MULTIPARA_HTML = (
    "<blockquote>Первый абзац цитаты.\n\n"
    "Второй абзац с <b>акцентом</b> и <i>оттенком</i>.</blockquote>\n\n"
    "<i>— Джон Баньян, «Благодать, преизобилующая».</i>\n\n"
    "#ДжонБаньян #Оправдание"
)


def _published_entry(
    pub_id: str,
    *,
    when_utc: datetime,
    mode: str = "scheduled",
    slot: str | None = "morning",
    message_id: int = 1661,
) -> LedgerEntry:
    return LedgerEntry(
        publication_id=pub_id,
        payload_sha256=sha256_prefixed(pub_id),
        state="published",
        provider_effect="verified",
        intent_id=f"protected-git-v1-{message_id:032x}",
        dispatch_mode=mode,
        scheduled_slot=None if mode == "manual" else slot,
        workflow_run_id="50271404079",
        workflow_run_attempt="1",
        github_sha="c" * 40,
        github_workflow_sha="c" * 40,
        attempted_at_utc=when_utc - timedelta(seconds=15),
        published_at_utc=when_utc,
        message_id=message_id,
        message_url=f"https://t.me/lordchrist/{message_id}",
        actual_chat_id=-1001295216957,
        actual_chat_username="lordchrist",
        bot_id=8716602202,
        bot_username="preaching_mp3_bot",
    )


def _make_batch_post(seq: int = 1, pub_id: str = "lordchrist-watson-a01", research_id: str = "A01") -> QuoteBatchPost:
    span = f"{SAMPLE_SPAN} [{seq}]"
    html_text = (
        f"Христос принял на Себя нашу плоть, <b>чтобы принять грехи ({seq}).</b>\n\n"
        "<i>— Томас Уотсон, «Основы богословия».</i>\n\n"
        "#ТомасУотсон #Воплощение"
    )
    return QuoteBatchPost(
        publication_id=pub_id,
        research_id=research_id,
        sequence=seq,
        author="Томас Уотсон",
        work="Основы богословия",
        source_url="https://www.fivesolas.com/Watson/humilia.htm",
        source_span_sha256=sha256_prefixed(span),
        translation_sha256=sha256_prefixed(SAMPLE_RU + str(seq)),
        html_text=html_text,
        preview_html_sha256=sha256_prefixed(html_text),
    )


def _make_batch_queue(count: int = 3) -> QuoteBatchQueue:
    posts = tuple(_make_batch_post(i + 1, f"lordchrist-quote-item-{i + 1:02d}", f"A{i + 1:02d}") for i in range(count))
    return QuoteBatchQueue(
        schema_name="video-channel-manager.lordchrist-quote-batch-queue",
        schema_version=1,
        release_id="lordchrist-quote-v7-christmas-pilot",
        predecessor_queue_digest=sha256_prefixed("pred-queue"),
        predecessor_ledger_sha256=sha256_prefixed("pred-ledger"),
        posts=posts,
    )


def _make_batch_ledger(queue: QuoteBatchQueue) -> QuoteBatchLedger:
    return QuoteBatchLedger(
        schema_name="video-channel-manager.telegram-quote-batch-ledger",
        schema_version=1,
        release_id=queue.release_id,
        predecessor_queue_digest=queue.predecessor_queue_digest,
        predecessor_ledger_sha256=queue.predecessor_ledger_sha256,
        queue_digest=queue.digest,
        entries={
            post.publication_id: LedgerEntry(
                publication_id=post.publication_id,
                payload_sha256=post.payload_sha256,
            )
            for post in queue.posts
        },
    )


def _make_intake_item(
    rid: str = "A01",
    *,
    span: str = SAMPLE_SPAN,
    ru: str = SAMPLE_RU,
    html_text: str = SAMPLE_HTML,
    fmt: str = "А",
    admitted: bool = False,
    rights: bool = False,
    verdict: str = "REVIEW_REQUIRED",
    authorized: bool = False,
    review: dict | None = None,
) -> dict:
    return {
        "research_id": rid,
        "author": "Томас Уотсон",
        "work": "Основы богословия",
        "source_url": "https://www.fivesolas.com/Watson/humilia.htm",
        "source_span": span,
        "source_span_sha256": sha256_prefixed(span),
        "russian_translation": ru,
        "translation_sha256": sha256_prefixed(ru),
        "format": fmt,
        "html_preview": html_text,
        "html_preview_sha256": sha256_prefixed(html_text),
        "editorial_verdict": verdict,
        "formal_rights_clearance": rights,
        "admitted": admitted,
        "provider_writes_authorized": authorized,
        "independent_review": review,
    }


def _make_admitted_item(release_id: str = "lordchrist-quote-v7-christmas-pilot") -> dict:
    item = _make_intake_item(
        admitted=True,
        rights=True,
        verdict="PASS_MEANING",
        authorized=True,
    )
    item["independent_review"] = {
        "state": "APPROVED",
        "release_id": release_id,
        "pr_number": 1399,
        "approved_pr_head_sha": "1" * 40,
        "reviewer_login": "independent-reviewer",
        "author_login": "FedorMilovanov",
        "github_approval_review_id": 999123,
        "source_span_sha256": item["source_span_sha256"],
        "translation_sha256": item["translation_sha256"],
        "html_preview_sha256": item["html_preview_sha256"],
    }
    return item


def _make_terminal_v6_ledger() -> tuple[object, TelegramLedger]:
    queue = active_release_and_queue(ROOT)
    ledger = initialize_ledger(queue)
    for idx, post in enumerate(queue.posts, start=1):
        when = datetime(2026, 12, 18, 9, 59, 48, tzinfo=UTC) if idx == 30 else datetime(2026, 11, 10, 7, 0, tzinfo=UTC)
        ledger.entries[post.publication_id] = _published_entry(
            post.publication_id,
            when_utc=when,
            message_id=1600 + idx,
        )
        ledger.entries[post.publication_id].payload_sha256 = post.payload_sha256
    return queue, ledger


def test_resolve_quote_slot_non_overlapping_moscow_boundaries() -> None:
    assert resolve_quote_slot(datetime(2026, 12, 18, 9, 59, 59, tzinfo=MSK)) is None
    assert resolve_quote_slot(datetime(2026, 12, 18, 10, 0, 0, tzinfo=MSK)) == "morning"
    assert resolve_quote_slot(datetime(2026, 12, 18, 14, 59, 59, tzinfo=MSK)) == "morning"
    assert resolve_quote_slot(datetime(2026, 12, 18, 15, 0, 0, tzinfo=MSK)) == "midday"
    assert resolve_quote_slot(datetime(2026, 12, 18, 19, 59, 59, tzinfo=MSK)) == "midday"
    assert resolve_quote_slot(datetime(2026, 12, 18, 20, 0, 0, tzinfo=MSK)) == "evening"
    assert resolve_quote_slot(datetime(2026, 12, 18, 23, 58, 59, tzinfo=MSK)) == "evening"
    assert resolve_quote_slot(datetime(2026, 12, 18, 23, 59, 0, tzinfo=MSK)) is None
    m_start, m_end = quote_slot_window(datetime(2026, 12, 18, tzinfo=MSK).date(), "morning")
    d_start, d_end = quote_slot_window(datetime(2026, 12, 18, tzinfo=MSK).date(), "midday")
    e_start, _e_end = quote_slot_window(datetime(2026, 12, 18, tzinfo=MSK).date(), "evening")
    assert m_start < m_end == d_start < d_end == e_start
    with pytest.raises(ValueError, match="timezone-aware"):
        resolve_quote_slot(datetime(2026, 12, 18, 12, 0))
    with pytest.raises(ValueError, match="unknown publication timezone"):
        resolve_quote_slot(datetime(2026, 12, 18, 12, 0, tzinfo=UTC), publication_timezone="Invalid/Zone")


def test_combined_daily_budget_transition_day_and_fourth_blocked() -> None:
    _legacy_q, legacy_ledger = _make_terminal_v6_ledger()
    succ_q = _make_batch_queue(4)
    succ_ledger = _make_batch_ledger(succ_q)
    day = datetime(2026, 12, 18, 15, 10, tzinfo=MSK)

    # Transition day: Ryle #1661 in legacy already occupies morning.
    assert quote_daily_slot_closed_reason(
        [legacy_ledger, succ_ledger], mode="scheduled", scheduled_slot="morning", now=day
    )
    # Empty successor alone would hide Ryle — guard rejects bypassing combined view in real callers.
    assert quote_daily_slot_closed_reason([succ_ledger], mode="scheduled", scheduled_slot="morning", now=day) is None
    # Midday is allowed as quote #2.
    assert (
        quote_daily_slot_closed_reason([legacy_ledger, succ_ledger], mode="scheduled", scheduled_slot="midday", now=day)
        is None
    )

    p1, p2, p3 = (post.publication_id for post in succ_q.posts[:3])
    succ_ledger.entries[p1] = _published_entry(
        p1, when_utc=datetime(2026, 12, 18, 12, 10, tzinfo=UTC), slot="midday", message_id=1662
    )
    # Duplicate midday blocked; evening allowed as quote #3.
    assert "midday" in (
        quote_daily_slot_closed_reason([legacy_ledger, succ_ledger], mode="scheduled", scheduled_slot="midday", now=day)
        or ""
    )
    assert (
        quote_daily_slot_closed_reason(
            [legacy_ledger, succ_ledger],
            mode="scheduled",
            scheduled_slot="evening",
            now=datetime(2026, 12, 18, 20, 5, tzinfo=MSK),
        )
        is None
    )

    succ_ledger.entries[p2] = _published_entry(
        p2, when_utc=datetime(2026, 12, 18, 17, 5, tzinfo=UTC), slot="evening", message_id=1663
    )
    # 4th quote on the same day is blocked even on a different slot label.
    blocked = quote_daily_slot_closed_reason(
        [legacy_ledger, succ_ledger],
        mode="scheduled",
        scheduled_slot="morning",
        now=datetime(2026, 12, 18, 21, 0, tzinfo=MSK),
    )
    assert blocked is not None
    # Even with a manual override attempt, manual is blocked once quotes ran today.
    assert (
        quote_daily_slot_closed_reason(
            [legacy_ledger, succ_ledger], mode="manual", now=datetime(2026, 12, 18, 21, 0, tzinfo=MSK)
        )
        is not None
    )
    # Moscow midnight cleanly opens the next day.
    assert (
        quote_daily_slot_closed_reason(
            [legacy_ledger, succ_ledger],
            mode="scheduled",
            scheduled_slot="morning",
            now=datetime(2026, 12, 18, 21, 0, tzinfo=UTC),
        )
        is None
    )
    # Verify rich-article generic guard remains capped at 2/day untouched.
    assert daily_slot_closed_reason(succ_ledger, mode="scheduled", scheduled_slot="morning", now=day) is not None
    assert p3 in succ_ledger.entries


def test_combined_budget_manual_legacy_unresolved_and_validation() -> None:
    succ_q = _make_batch_queue(2)
    succ_ledger = _make_batch_ledger(succ_q)
    p1 = succ_q.posts[0].publication_id
    now = datetime(2026, 12, 19, 12, 0, tzinfo=MSK)

    # Manual blocks scheduled.
    succ_ledger.entries[p1] = _published_entry(
        p1, when_utc=datetime(2026, 12, 19, 7, 10, tzinfo=UTC), mode="manual", slot=None, message_id=1700
    )
    assert "manual" in (
        quote_daily_slot_closed_reason([succ_ledger], mode="scheduled", scheduled_slot="midday", now=now) or ""
    )

    # Legacy slotless scheduled blocks transition day.
    succ_ledger.entries[p1] = _published_entry(
        p1, when_utc=datetime(2026, 12, 19, 7, 10, tzinfo=UTC), mode="scheduled", slot=None, message_id=1701
    )
    assert "legacy" in (
        quote_daily_slot_closed_reason([succ_ledger], mode="scheduled", scheduled_slot="midday", now=now) or ""
    )

    # Unresolved may_exist effect blocks all slots.
    succ_ledger.entries[p1] = LedgerEntry(
        publication_id=p1,
        payload_sha256=succ_q.posts[0].payload_sha256,
        state="unknown",
        provider_effect="may_exist",
        intent_id="protected-git-v1-" + "b" * 32,
        dispatch_mode="scheduled",
        scheduled_slot="morning",
        workflow_run_id="99",
        workflow_run_attempt="1",
        github_sha="d" * 40,
        github_workflow_sha="d" * 40,
        attempted_at_utc=datetime(2026, 12, 19, 7, 0, tzinfo=UTC),
        actual_chat_id=-1001295216957,
        actual_chat_username="lordchrist",
        bot_id=8716602202,
        bot_username="preaching_mp3_bot",
    )
    assert "unresolved" in (
        quote_daily_slot_closed_reason([succ_ledger], mode="scheduled", scheduled_slot="evening", now=now) or ""
    )

    # Cap of 3 verified on same day blocks 4th.
    q4 = _make_batch_queue(4)
    l4 = _make_batch_ledger(q4)
    for idx, (slot, hour) in enumerate((("morning", 10), ("midday", 15), ("evening", 20)), start=1):
        pid = q4.posts[idx - 1].publication_id
        l4.entries[pid] = _published_entry(
            pid, when_utc=datetime(2026, 12, 19, hour, 5, tzinfo=MSK).astimezone(UTC), slot=slot, message_id=1800 + idx
        )
    assert "3 quote publications" in (
        quote_daily_slot_closed_reason(
            [l4], mode="scheduled", scheduled_slot="morning", now=datetime(2026, 12, 19, 21, 0, tzinfo=MSK)
        )
        or ""
    )

    with pytest.raises(ValueError, match="at least one"):
        quote_daily_slot_closed_reason([], mode="scheduled", scheduled_slot="morning", now=now)
    with pytest.raises(ValueError, match="max_daily_quotes"):
        quote_daily_slot_closed_reason([l4], mode="scheduled", scheduled_slot="morning", now=now, max_daily_quotes=4)
    with pytest.raises(ValueError, match="manual"):
        quote_daily_slot_closed_reason([l4], mode="manual", scheduled_slot="morning", now=now)
    with pytest.raises(ValueError, match="explicit slot"):
        quote_daily_slot_closed_reason([l4], mode="scheduled", scheduled_slot=None, now=now)


def test_prepare_to_send_lease_and_slot_boundary() -> None:
    prepared = datetime(2026, 12, 19, 10, 5, tzinfo=MSK)
    require_quote_send_window(
        prepared_at_utc=prepared,
        dispatch_mode="scheduled",
        scheduled_slot="morning",
        now=prepared + timedelta(minutes=14),
        run_attempt="1",
    )
    with pytest.raises(ValueError, match="expired"):
        require_quote_send_window(
            prepared_at_utc=prepared,
            dispatch_mode="scheduled",
            scheduled_slot="morning",
            now=prepared + timedelta(minutes=16),
            run_attempt="1",
        )
    with pytest.raises(ValueError, match="re-run"):
        require_quote_send_window(
            prepared_at_utc=prepared,
            dispatch_mode="scheduled",
            scheduled_slot="morning",
            now=prepared + timedelta(minutes=2),
            run_attempt="2",
        )
    # Prepare inside morning (14:58), send after midday opens (15:02) -> blocked.
    with pytest.raises(ValueError, match="changed between prepare and send"):
        require_quote_send_window(
            prepared_at_utc=datetime(2026, 12, 19, 14, 58, tzinfo=MSK),
            dispatch_mode="scheduled",
            scheduled_slot="morning",
            now=datetime(2026, 12, 19, 15, 2, tzinfo=MSK),
            run_attempt="1",
        )
    # Cross Moscow midnight -> blocked.
    with pytest.raises(ValueError, match="midnight"):
        require_quote_send_window(
            prepared_at_utc=datetime(2026, 12, 19, 23, 55, tzinfo=MSK),
            dispatch_mode="scheduled",
            scheduled_slot="evening",
            now=datetime(2026, 12, 20, 0, 2, tzinfo=MSK),
            run_attempt="1",
        )
    # Manual with explicit slot rejected.
    with pytest.raises(ValueError, match="manual"):
        require_quote_send_window(
            prepared_at_utc=prepared,
            dispatch_mode="manual",
            scheduled_slot="morning",
            now=prepared,
            run_attempt="1",
        )
    require_quote_send_window(
        prepared_at_utc=prepared,
        dispatch_mode="manual",
        scheduled_slot=None,
        now=prepared,
        run_attempt="2",
    )


def test_verify_predecessor_terminal_accepts_30_of_30_and_rejects_pending() -> None:
    queue, ledger = _make_terminal_v6_ledger()
    proof = verify_predecessor_terminal(queue, ledger)
    assert proof.published_count == 30
    assert proof.skipped_count == 0
    assert proof.predecessor_queue_digest == queue.digest
    assert proof.predecessor_ledger_sha256.startswith("sha256:")

    # Reset one entry to pending -> must fail closed.
    last_id = queue.posts[-1].publication_id
    ledger.entries[last_id] = LedgerEntry(
        publication_id=last_id,
        payload_sha256=queue.posts[-1].payload_sha256,
    )
    with pytest.raises(ValueError, match="not terminal"):
        verify_predecessor_terminal(queue, ledger)

    # Skipped/impossible counts as terminal.
    ledger.entries[last_id].state = "skipped"
    ledger.entries[last_id].provider_effect = "impossible"
    proof_skip = verify_predecessor_terminal(queue, ledger)
    assert proof_skip.published_count == 29
    assert proof_skip.skipped_count == 1

    # Wrong digest -> rejected.
    ledger.queue_digest = sha256_prefixed("wrong")
    with pytest.raises(ValueError, match="queue_digest differs"):
        verify_predecessor_terminal(queue, ledger)


def test_format_a_html_and_variable_size_batch_queue_validation() -> None:
    single = validate_format_a_html(SAMPLE_HTML)
    assert single.uses_blockquote is False
    assert single.attribution_line.startswith("— ")
    assert single.utf16_length <= 4096

    multi = validate_format_a_html(SAMPLE_MULTIPARA_HTML)
    assert multi.uses_blockquote is True
    assert "Первый абзац" in multi.plain_text

    # Bad single-paragraph blockquote, missing separator, afterword, unescaped tag, invisible spacer.
    for bad in (
        "<blockquote>Одна строка</blockquote>\n\n<i>— Автор, «Труд».</i>\n\n#Тег",
        "Пара 1\n\nПара 2\n\n<i>— Автор, «Труд».</i>\n\n#Тег",
        "Текст\n<i>— Автор, «Труд».</i>\n\n#Тег",
        "Текст\n\n<i>— Автор, «Труд».</i>\n\n#Тег послесловие",
        "Текст <u>bad</u>\n\n<i>— Автор, «Труд».</i>\n\n#Тег",
        "Текст\u2060\n\n<i>— Автор, «Труд».</i>\n\n#Тег",
        "Текст <b>unclosed\n\n<i>— Автор, «Труд».</i>\n\n#Тег",
        "Текст\n\n<i>Автор без тире</i>\n\n#Тег",
    ):
        with pytest.raises(ValueError):
            validate_format_a_html(bad)

    # Variable batch sizes (1, 3, 9) work; legacy release_id and duplicates rejected.
    q1 = _make_batch_queue(1)
    q9 = _make_batch_queue(9)
    assert len(q1.posts) == 1 and q1.provider_writes_authorized is False
    assert len(q9.posts) == 9 and q9.digest.startswith("sha256:")
    with pytest.raises(ValueError, match="string_pattern_mismatch"):
        QuoteBatchQueue(
            schema_name="video-channel-manager.lordchrist-quote-batch-queue",
            schema_version=1,
            release_id=LEGACY_QUOTE_V6_RELEASE_ID,
            predecessor_queue_digest=sha256_prefixed("p"),
            predecessor_ledger_sha256=sha256_prefixed("l"),
            posts=(_make_batch_post(1),),
        )


def test_w27_intake_manifest_and_fail_closed_admission() -> None:
    manifest = {
        "schema": "lordchrist-golden-quotes.successor-intake-inert",
        "version": 1,
        "wave": "W27",
        "target": "@lordchrist",
        "timezone": "Europe/Moscow",
        "items": [
            _make_intake_item("A01"),
            _make_intake_item("A02", span="Love covered with flesh.", html_text=SAMPLE_MULTIPARA_HTML),
        ],
    }
    report = validate_w27_intake_manifest(manifest)
    assert report.total_items == 2
    assert report.hash_verified_count == 2
    assert report.admitted_count == 0
    assert report.formal_rights_cleared_count == 0
    assert "formal_rights_clearance_open" in report.items[0].blockers

    # Tampered hash or unsupported format Б rejected.
    bad_hash = json.loads(json.dumps(manifest))
    bad_hash["items"][0]["russian_translation"] += "!"
    with pytest.raises(ValueError, match="translation_sha256 mismatch"):
        validate_w27_intake_manifest(bad_hash)

    bad_fmt = json.loads(json.dumps(manifest))
    bad_fmt["items"][0]["format"] = "Б"
    with pytest.raises(ValueError, match="Format-A"):
        validate_w27_intake_manifest(bad_fmt)

    # Unadmitted W27 item always blocked.
    with pytest.raises(QuoteBatchAdmissionError, match="not admitted"):
        require_successor_item_admission(
            manifest["items"][0], expected_release_id="lordchrist-quote-v7-christmas-pilot"
        )

    # Legacy PR #1148 / quote-v6 grant strictly rejected.
    legacy_reuse = _make_admitted_item()
    legacy_reuse["independent_review"]["pr_number"] = LEGACY_PUBLISH_FIRST_PR_NUMBER
    legacy_reuse["independent_review"]["owner_policy_comment_id"] = LEGACY_PUBLISH_FIRST_COMMENT_ID
    with pytest.raises(QuoteBatchAdmissionError, match="legacy PR #1148"):
        require_successor_item_admission(legacy_reuse, expected_release_id="lordchrist-quote-v7-christmas-pilot")

    # Self-review strictly rejected.
    self_rev = _make_admitted_item()
    self_rev["independent_review"]["reviewer_login"] = self_rev["independent_review"]["author_login"]
    with pytest.raises(QuoteBatchAdmissionError, match="PR author"):
        require_successor_item_admission(self_rev, expected_release_id="lordchrist-quote-v7-christmas-pilot")

    # Exact merged non-self APPROVED review passes live GitHub readback.
    valid = _make_admitted_item()

    def fake_get(url: str, _token: str) -> object:
        if url.endswith("/pulls/1399"):
            return {
                "merged_at": "2026-12-19T12:00:00Z",
                "base": {"ref": "main"},
                "head": {"sha": "1" * 40},
                "user": {"login": "FedorMilovanov"},
            }
        return [
            {
                "id": 999123,
                "user": {"login": "independent-reviewer"},
                "state": "APPROVED",
                "commit_id": "1" * 40,
                "submitted_at": "2026-12-19T11:55:00Z",
            }
        ]

    require_successor_item_admission(
        valid,
        expected_release_id="lordchrist-quote-v7-christmas-pilot",
        github_get=fake_get,
        github_token="ro-token",
    )


def test_successor_cli_commands_read_only(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    manifest_path = tmp_path / "intake.json"
    manifest_path.write_text(
        json.dumps(
            {
                "schema": "lordchrist-golden-quotes.successor-intake-inert",
                "version": 1,
                "wave": "W27",
                "target": "@lordchrist",
                "timezone": "Europe/Moscow",
                "items": [_make_intake_item("A01")],
            }
        ),
        encoding="utf-8",
    )
    assert successor_cli.main(["validate-intake", "--manifest", str(manifest_path)]) == 0
    assert json.loads(capsys.readouterr().out)["hash_verified_count"] == 1

    _q, pred_ledger = _make_terminal_v6_ledger()
    pred_path = tmp_path / "v6-ledger.json"
    pred_path.write_text(pred_ledger.model_dump_json(indent=2), encoding="utf-8")
    assert successor_cli.main(["check-predecessor", "--root", str(ROOT), "--ledger", str(pred_path)]) == 0
    assert json.loads(capsys.readouterr().out)["published_count"] == 30

    assert successor_cli.main(["check-slot", "--now", "2026-12-18T15:10:00+03:00", "--ledger", str(pred_path)]) == 0
    slot_out = json.loads(capsys.readouterr().out)
    assert slot_out["slot"] == "midday"
    assert slot_out["eligible"] is True

    assert successor_cli.main(["check-slot", "--now", "2026-12-18T09:50:00+03:00", "--ledger", str(pred_path)]) == 0
    closed_out = json.loads(capsys.readouterr().out)
    assert closed_out["slot"] is None
    assert closed_out["eligible"] is False


def test_charnock_workflow_has_no_silent_exit_3_guards() -> None:
    workflow = (ROOT / ".github/workflows/lordchrist-charnock-scheduled-reissue.yml").read_text(encoding="utf-8")
    step = workflow.split("- name: Select exact calendar slot", 1)[1].split("python - <<'PY'", 1)[0]
    assert "|| exit 3" not in step
    assert "::error::LORDCHRIST_CHARNOCK_RECOVERY_MANIFEST_SHA256" in step
    assert "::error::Charnock scheduled recovery disabled" in step
    assert "::error::Charnock scheduled reissue aborted because main HEAD moved" in step
    # Sanity check: bash syntax remains valid.
    bash_check = subprocess.run(["bash", "-n", "scripts/lordchrist_charnock_reschedule.sh"], cwd=ROOT, check=False)
    assert bash_check.returncode == 0
