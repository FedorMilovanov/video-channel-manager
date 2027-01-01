"""Regression tests for @lordchrist variable-size quote successor primitives."""

from __future__ import annotations

import base64
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts import lordchrist_quote_successor as successor_cli
from scripts.lordchrist_quote_v6_publisher import active_release_and_queue, make_rendered_batch
from video_channel_manager.lordchrist_quote_batch import (
    LEGACY_PUBLISH_FIRST_COMMENT_ID,
    LEGACY_PUBLISH_FIRST_PR_NUMBER,
    LEGACY_QUOTE_V6_RELEASE_ID,
    QuoteBatchAdmissionError,
    QuoteBatchCalendar,
    QuoteBatchCalendarSlot,
    QuoteBatchLedger,
    QuoteBatchPost,
    QuoteBatchQueue,
    quote_calendar_boundary_block_reason,
    quote_daily_slot_closed_reason as strict_quote_daily_slot_closed_reason,
    quote_slot_window,
    preview_batch_next,
    preview_quote_batch_append,
    preview_planned_batch_next,
    require_quote_send_window,
    require_successor_item_admission,
    resolve_quote_slot,
    sha256_prefixed,
    validate_format_a_html,
    validate_w27_intake_manifest,
    verify_predecessor_terminal,
)
from video_channel_manager.telegram_models import DispatchEnvelope, LedgerEntry, TelegramLedger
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
        translation_sha256=sha256_prefixed(validate_format_a_html(html_text).body_text),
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
    item.update(
        {
            "runtime_publication_id": "lordchrist-watson-a01",
            "original_collation": "independently_verified",
            "russian_translation_review": "independently_verified",
            "contiguous_source_span_verified": True,
            "edition_and_rights_note": "Fixture edition and translation rights evidence for offline testing only.",
        }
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


def _post_from_item(item: dict) -> QuoteBatchPost:
    return QuoteBatchPost(
        publication_id=item["runtime_publication_id"],
        research_id=item["research_id"],
        sequence=1,
        author=item["author"],
        work=item["work"],
        source_url=item["source_url"],
        source_span_sha256=item["source_span_sha256"],
        translation_sha256=item["translation_sha256"],
        html_text=item["html_preview"],
        preview_html_sha256=item["html_preview_sha256"],
    )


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


def quote_daily_slot_closed_reason(ledgers, **kwargs):
    # Fixture supplies the required exact predecessor for budget-unit tests.
    if not ledgers:
        return strict_quote_daily_slot_closed_reason(ledgers, **kwargs)
    queue, fallback = _make_terminal_v6_ledger()
    old = next((ledger for ledger in ledgers if isinstance(ledger, TelegramLedger)), fallback)
    raw = old.model_dump_json(indent=2).encode()
    proof = verify_predecessor_terminal(queue, old, raw_ledger_bytes=raw)
    bound = [
        ledger.model_copy(
            update={
                "predecessor_queue_digest": proof.predecessor_queue_digest,
                "predecessor_ledger_sha256": proof.predecessor_ledger_sha256,
            }
        )
        if isinstance(ledger, QuoteBatchLedger)
        else ledger
        for ledger in ledgers
    ]
    if old is fallback:
        bound.insert(0, old)
    return strict_quote_daily_slot_closed_reason(bound, predecessor_queue=queue, predecessor_ledger_bytes=raw, **kwargs)


def test_resolve_quote_slot_non_overlapping_moscow_boundaries() -> None:
    assert resolve_quote_slot(datetime(2026, 12, 18, 9, 59, 59, tzinfo=MSK)) is None
    assert resolve_quote_slot(datetime(2026, 12, 18, 10, 0, 0, tzinfo=MSK)) == "morning"
    assert resolve_quote_slot(datetime(2026, 12, 18, 10, 59, 59, tzinfo=MSK)) == "morning"
    assert resolve_quote_slot(datetime(2026, 12, 18, 11, 0, 0, tzinfo=MSK)) is None
    assert resolve_quote_slot(datetime(2026, 12, 18, 14, 59, 59, tzinfo=MSK)) is None
    assert resolve_quote_slot(datetime(2026, 12, 18, 15, 0, 0, tzinfo=MSK)) == "midday"
    assert resolve_quote_slot(datetime(2026, 12, 18, 15, 59, 59, tzinfo=MSK)) == "midday"
    assert resolve_quote_slot(datetime(2026, 12, 18, 16, 0, 0, tzinfo=MSK)) is None
    assert resolve_quote_slot(datetime(2026, 12, 18, 19, 59, 59, tzinfo=MSK)) is None
    assert resolve_quote_slot(datetime(2026, 12, 18, 20, 0, 0, tzinfo=MSK)) == "evening"
    assert resolve_quote_slot(datetime(2026, 12, 18, 20, 59, 59, tzinfo=MSK)) == "evening"
    assert resolve_quote_slot(datetime(2026, 12, 18, 21, 0, 0, tzinfo=MSK)) is None
    assert resolve_quote_slot(datetime(2026, 12, 18, 23, 58, 59, tzinfo=MSK)) is None
    m_start, m_end = quote_slot_window(datetime(2026, 12, 18, tzinfo=MSK).date(), "morning")
    d_start, d_end = quote_slot_window(datetime(2026, 12, 18, tzinfo=MSK).date(), "midday")
    e_start, _e_end = quote_slot_window(datetime(2026, 12, 18, tzinfo=MSK).date(), "evening")
    assert m_start < m_end < d_start < d_end < e_start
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
    # Missing predecessor is rejected; the helper includes it in other cases.
    with pytest.raises(ValueError, match="predecessor"):
        strict_quote_daily_slot_closed_reason([succ_ledger], mode="scheduled", scheduled_slot="morning", now=day)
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
    # Prepare just before the morning window closes, send afterwards -> blocked.
    with pytest.raises(ValueError, match="changed between prepare and send"):
        require_quote_send_window(
            prepared_at_utc=datetime(2026, 12, 19, 10, 58, tzinfo=MSK),
            dispatch_mode="scheduled",
            scheduled_slot="morning",
            now=datetime(2026, 12, 19, 11, 2, tzinfo=MSK),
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


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("release_id", "lordchrist-quote-v8-different-release"),
        ("predecessor_queue_digest", sha256_prefixed("different-upstream-queue")),
        ("predecessor_ledger_sha256", sha256_prefixed("different-upstream-ledger")),
    ],
)
def test_terminal_batch_predecessor_requires_exact_identity_and_upstream_binding(field: str, replacement: str) -> None:
    queue = _make_batch_queue(1)
    ledger = _make_batch_ledger(queue)
    entry = ledger.entries[queue.posts[0].publication_id]
    entry.state = "skipped"
    entry.provider_effect = "impossible"
    raw = ledger.model_dump_json().encode()
    assert verify_predecessor_terminal(queue, ledger, raw_ledger_bytes=raw).skipped_count == 1

    setattr(ledger, field, replacement)
    raw = ledger.model_dump_json().encode()
    with pytest.raises(ValueError, match="identity or upstream binding"):
        verify_predecessor_terminal(queue, ledger, raw_ledger_bytes=raw)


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
            _make_intake_item("A02", span="Love covered with flesh."),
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

    review_path = "content/telegram/lordchrist/successor-review.json"
    row = {key: value for key, value in valid.items() if key != "independent_review"}
    review_bytes = json.dumps({"release_id": "lordchrist-quote-v7-christmas-pilot", "items": [row]}).encode()

    def fake_get(url: str, _token: str) -> object:
        if "/files?" in url:
            return [{"filename": review_path, "status": "modified"}]
        if "/contents/" in url:
            return {"encoding": "base64", "content": base64.b64encode(review_bytes).decode()}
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
        review_path=review_path,
        review_bytes=review_bytes,
        expected_post=_post_from_item(valid),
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
    assert slot_out["eligible"] is False
    assert slot_out["slot_budget_open"] is True
    assert slot_out["advisory_only"] is True

    assert successor_cli.main(["check-slot", "--now", "2026-12-18T09:50:00+03:00", "--ledger", str(pred_path)]) == 0
    closed_out = json.loads(capsys.readouterr().out)
    assert closed_out["slot"] is None
    assert closed_out["eligible"] is False


def test_terminal_proof_binds_raw_bytes_and_every_payload() -> None:
    queue, ledger = _make_terminal_v6_ledger()
    raw = ledger.model_dump_json().encode()
    assert verify_predecessor_terminal(queue, ledger, raw_ledger_bytes=raw).published_count == 30
    with pytest.raises(ValueError, match="invalid predecessor ledger bytes"):
        verify_predecessor_terminal(queue, ledger, raw_ledger_bytes=b"not json")
    altered = ledger.model_copy(deep=True)
    altered.entries[queue.posts[0].publication_id].payload_sha256 = sha256_prefixed("different")
    with pytest.raises(ValueError, match="bytes do not match"):
        verify_predecessor_terminal(queue, altered, raw_ledger_bytes=raw)
    with pytest.raises(ValueError, match="payload differs"):
        verify_predecessor_terminal(queue, altered, raw_ledger_bytes=altered.model_dump_json().encode())


def test_real_guard_requires_exact_predecessor_and_successor_binding() -> None:
    queue, ledger = _make_terminal_v6_ledger()
    successor = _make_batch_ledger(_make_batch_queue())
    now = datetime(2026, 12, 18, 14, 0, tzinfo=MSK)
    raw = ledger.model_dump_json().encode()
    with pytest.raises(ValueError, match="exactly one predecessor"):
        strict_quote_daily_slot_closed_reason(
            [successor],
            mode="scheduled",
            scheduled_slot="morning",
            now=now,
            predecessor_queue=queue,
            predecessor_ledger_bytes=raw,
        )
    with pytest.raises(ValueError, match="not bound"):
        strict_quote_daily_slot_closed_reason(
            [ledger, successor],
            mode="scheduled",
            scheduled_slot="morning",
            now=now,
            predecessor_queue=queue,
            predecessor_ledger_bytes=raw,
        )
    successor.predecessor_queue_digest = queue.digest
    successor.predecessor_ledger_sha256 = sha256_prefixed(raw)
    assert "morning" in (
        strict_quote_daily_slot_closed_reason(
            [ledger, successor],
            mode="scheduled",
            scheduled_slot="morning",
            now=now,
            predecessor_queue=queue,
            predecessor_ledger_bytes=raw,
        )
        or ""
    )
    with pytest.raises(ValueError, match="exactly one predecessor"):
        strict_quote_daily_slot_closed_reason(
            [ledger, ledger],
            mode="scheduled",
            scheduled_slot="morning",
            now=now,
            predecessor_queue=queue,
            predecessor_ledger_bytes=raw,
        )


def test_admission_rejects_forged_or_unrelated_review() -> None:
    item = _make_admitted_item()
    release = "lordchrist-quote-v7-christmas-pilot"
    path = "content/telegram/lordchrist/successor-review.json"
    row = {key: value for key, value in item.items() if key != "independent_review"}
    raw = json.dumps({"release_id": release, "items": [row]}).encode()

    def mock_get(*, changed=True, evidence=raw):
        def get(url, _token):
            if url.endswith("/pulls/1399"):
                return {
                    "merged_at": "2026-12-19",
                    "base": {"ref": "main"},
                    "head": {"sha": "1" * 40},
                    "user": {"login": "FedorMilovanov"},
                }
            if "/files?" in url:
                return [{"filename": path if changed else "README.md", "status": "modified"}]
            if "/contents/" in url:
                return {"encoding": "base64", "content": base64.b64encode(evidence).decode()}
            return [
                {
                    "id": 999123,
                    "user": {"login": "independent-reviewer"},
                    "state": "APPROVED",
                    "commit_id": "1" * 40,
                    "submitted_at": "2026-12-19",
                }
            ]

        return get

    kwargs = dict(
        expected_release_id=release,
        github_token="fake",
        review_path=path,
        review_bytes=raw,
        expected_post=_post_from_item(item),
    )
    with pytest.raises(QuoteBatchAdmissionError, match="readback required"):
        require_successor_item_admission(item, **kwargs)
    with pytest.raises(QuoteBatchAdmissionError, match="did not change"):
        require_successor_item_admission(item, github_get=mock_get(changed=False), **kwargs)
    with pytest.raises(QuoteBatchAdmissionError, match="bytes differ"):
        require_successor_item_admission(item, github_get=mock_get(evidence=b"other"), **kwargs)
    tampered = dict(item, source_span="a different source")
    with pytest.raises(QuoteBatchAdmissionError, match="review record differs"):
        require_successor_item_admission(tampered, github_get=mock_get(), **kwargs)
    require_successor_item_admission(item, github_get=mock_get(), **kwargs)
    # Runtime assertions must not upgrade a withheld, absent, or non-boolean
    # permission in the exact independently reviewed register.
    for field in ("admitted", "formal_rights_clearance", "provider_writes_authorized"):
        for value in (False, 1, None):
            unapproved = dict(row, **{field: value})
            if value is None:
                unapproved.pop(field)
            unapproved_raw = json.dumps({"release_id": release, "items": [unapproved]}).encode()
            with pytest.raises(QuoteBatchAdmissionError, match="review record differs"):
                require_successor_item_admission(
                    item,
                    github_get=mock_get(evidence=unapproved_raw),
                    **dict(kwargs, review_bytes=unapproved_raw),
                )
    # An unverified JSON assertion is never counted as independent approval.
    manifest = {
        "schema": "lordchrist-golden-quotes.successor-intake-inert",
        "version": 1,
        "target": "@lordchrist",
        "timezone": "Europe/Moscow",
        "items": [item],
    }
    assert validate_w27_intake_manifest(manifest).independent_approval_count == 0


def test_batch_payload_digest_binds_attribution_and_source() -> None:
    post = _make_batch_post()
    for changed in (
        post.model_copy(update={"author": "Другой автор"}),
        post.model_copy(update={"work": "Другое произведение"}),
        post.model_copy(update={"source_url": "https://example.org/different"}),
    ):
        assert post.payload_sha256 != changed.payload_sha256


def test_admission_checks_each_input_and_github_evidence() -> None:
    item = _make_admitted_item()
    release = "lordchrist-quote-v7-christmas-pilot"
    path = "content/telegram/lordchrist/successor-review.json"
    raw = json.dumps({"release_id": release, "items": [item]}).encode()
    base = dict(
        expected_release_id=release,
        github_get=lambda *_: {},
        github_token="token",
        review_path=path,
        review_bytes=raw,
        expected_post=_post_from_item(item),
    )
    for field, value, reason in (
        ("formal_rights_clearance", False, "rights"),
        ("editorial_verdict", "REVIEW_REQUIRED", "verdict"),
        ("provider_writes_authorized", False, "authorized"),
        ("independent_review", None, "missing"),
    ):
        with pytest.raises(QuoteBatchAdmissionError, match=reason):
            require_successor_item_admission(dict(item, **{field: value}), **base)
    for field, value, reason in (
        ("github_token", "", "token"),
        ("review_path", "../bad.json", "path"),
        ("review_bytes", None, "bytes"),
        ("review_bytes", b"not json", "invalid review"),
        ("review_bytes", b"{}", "release mismatch"),
        ("review_bytes", json.dumps({"release_id": release, "items": []}).encode(), "missing or duplicate"),
    ):
        with pytest.raises(QuoteBatchAdmissionError, match=reason):
            require_successor_item_admission(item, **dict(base, **{field: value}))
    with pytest.raises(QuoteBatchAdmissionError, match="release_id"):
        require_successor_item_admission(item, **dict(base, expected_release_id="not-a-release"))
    bad_review = dict(item["independent_review"], translation_sha256=sha256_prefixed("bad"))
    with pytest.raises(QuoteBatchAdmissionError, match="translation_sha256"):
        require_successor_item_admission(dict(item, independent_review=bad_review), **base)
    bad_item = dict(item, source_span="changed")
    matching_raw = json.dumps({"release_id": release, "items": [bad_item]}).encode()
    with pytest.raises(QuoteBatchAdmissionError, match="does not bind"):
        require_successor_item_admission(bad_item, **dict(base, review_bytes=matching_raw))
    with pytest.raises(QuoteBatchAdmissionError, match="not merged"):
        require_successor_item_admission(item, **base)


def test_duplicate_quote_batch_receipts_are_rejected() -> None:
    queue = _make_batch_queue(2)
    ledger = _make_batch_ledger(queue)
    first, second = (p.publication_id for p in queue.posts)
    when = datetime(2026, 12, 19, 7, 0, tzinfo=UTC)
    ledger.entries[first] = _published_entry(first, when_utc=when, message_id=8000)
    ledger.entries[second] = _published_entry(second, when_utc=when, message_id=8000)
    with pytest.raises(ValueError, match="duplicate quote batch intent_id"):
        QuoteBatchLedger.model_validate(ledger.model_dump())
    ledger.entries[second].intent_id = "protected-git-v1-" + "a" * 32
    with pytest.raises(ValueError, match="duplicate quote batch message_id"):
        QuoteBatchLedger.model_validate(ledger.model_dump())


def _bound_preview_fixture():
    predecessor_queue, predecessor = _make_terminal_v6_ledger()
    raw = predecessor.model_dump_json(indent=2).encode()
    queue = _make_batch_queue(2).model_copy(
        update={
            "predecessor_queue_digest": predecessor_queue.digest,
            "predecessor_ledger_sha256": sha256_prefixed(raw),
        }
    )
    ledger = _make_batch_ledger(queue)
    return predecessor_queue, predecessor, raw, queue, ledger


def _preview(queue, ledger, old_queue, old, raw, when, *, mode="scheduled", slot="morning"):
    return preview_batch_next(
        queue,
        ledger,
        predecessor_queue=old_queue,
        predecessor_ledger=old,
        predecessor_ledger_bytes=raw,
        now=when,
        mode=mode,
        scheduled_slot=slot,
    )


def test_preview_rejects_stale_29_to_30_snapshot_and_expired_slot() -> None:
    old_queue, old, raw, queue, ledger = _bound_preview_fixture()
    when = datetime(2026, 12, 19, 10, 5, tzinfo=MSK)
    # Same parsed ledger, changed exact protected snapshot: rebuild required.
    with pytest.raises(ValueError, match="predecessor binding"):
        _preview(queue, ledger, old_queue, old, raw + b"\n", when)
    # A 29/30 predecessor never authorizes successor selection.
    partial = old.model_copy(deep=True)
    last = old_queue.posts[-1]
    partial.entries[last.publication_id] = LedgerEntry(
        publication_id=last.publication_id, payload_sha256=last.payload_sha256
    )
    with pytest.raises(ValueError, match="not terminal"):
        _preview(queue, ledger, old_queue, partial, partial.model_dump_json().encode(), when)
    assert (
        _preview(queue, ledger, old_queue, old, raw, datetime(2026, 12, 19, 15, 1, tzinfo=MSK)).publication_id is None
    )


def test_preview_reread_prevents_same_day_second_selection() -> None:
    old_queue, old, raw, queue, ledger = _bound_preview_fixture()
    now = datetime(2026, 12, 19, 10, 5, tzinfo=MSK)
    before = ledger.model_dump_json()
    selection = _preview(queue, ledger, old_queue, old, raw, now)
    assert selection.publication_id == queue.posts[0].publication_id and selection.advisory_only
    assert ledger.model_dump_json() == before
    first = queue.posts[0]
    confirmed = _published_entry(first.publication_id, when_utc=now.astimezone(UTC), message_id=3001)
    confirmed.payload_sha256 = first.payload_sha256
    ledger.entries[first.publication_id] = confirmed
    # A waiting caller must reread this ledger after acquiring the real lock.
    second = _preview(queue, ledger, old_queue, old, raw, now, mode="manual", slot=None)
    assert second.publication_id is None and "already verified" in second.reason
    next_day = _preview(queue, ledger, old_queue, old, raw, now + timedelta(days=1))
    assert next_day.publication_id == queue.posts[1].publication_id


def test_preview_unknown_outcome_blocks_without_modifying_receipts() -> None:
    old_queue, old, raw, queue, ledger = _bound_preview_fixture()
    now = datetime(2026, 12, 19, 10, 5, tzinfo=MSK)
    first = queue.posts[0]
    entry = _published_entry(first.publication_id, when_utc=now.astimezone(UTC), message_id=3001)
    data = entry.model_dump()
    data.update(
        state="unknown",
        provider_effect="may_exist",
        message_id=None,
        message_url=None,
        published_at_utc=None,
        payload_sha256=first.payload_sha256,
    )
    ledger.entries[first.publication_id] = LedgerEntry.model_validate(data)
    before = ledger.model_dump_json()
    result = _preview(queue, ledger, old_queue, old, raw, now)
    assert result.publication_id is None and "unknown/may_exist" in result.reason
    assert ledger.model_dump_json() == before


def test_preview_rejects_tampered_ledger_and_v6_source_duplicate() -> None:
    old_queue, old, raw, queue, ledger = _bound_preview_fixture()
    now = datetime(2026, 12, 19, 10, 5, tzinfo=MSK)
    ledger.entries[queue.posts[0].publication_id].payload_sha256 = sha256_prefixed("incorrect")
    with pytest.raises(ValueError, match="payload differs"):
        _preview(queue, ledger, old_queue, old, raw, now)
    duplicate = queue.posts[0].model_copy(
        update={
            "source_span_sha256": old_queue.posts[0].source.original_english_span_sha256,
        }
    )
    dup_queue = queue.model_copy(update={"posts": (duplicate, queue.posts[1])})
    dup_ledger = _make_batch_ledger(dup_queue)
    with pytest.raises(ValueError, match="duplicates predecessor"):
        _preview(dup_queue, dup_ledger, old_queue, old, raw, now)


def test_preview_next_cli_is_inert_and_slot_specific(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _old_queue, _old, raw, queue, ledger = _bound_preview_fixture()
    old_path = tmp_path / "old.json"
    queue_path = tmp_path / "queue.json"
    ledger_path = tmp_path / "ledger.json"
    old_path.write_bytes(raw)
    queue_path.write_text(queue.model_dump_json(), encoding="utf-8")
    ledger_path.write_text(ledger.model_dump_json(), encoding="utf-8")
    before = {p: p.read_bytes() for p in (old_path, queue_path, ledger_path)}
    args = [
        "preview-next",
        "--root",
        str(ROOT),
        "--predecessor-ledger",
        str(old_path),
        "--queue",
        str(queue_path),
        "--ledger",
        str(ledger_path),
        "--now",
        "2026-12-19T10:05:00+03:00",
        "--mode",
        "scheduled",
        "--slot",
        "morning",
    ]
    assert successor_cli.main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["publication_id"] == queue.posts[0].publication_id
    assert result["advisory_only"] is True
    assert {p: p.read_bytes() for p in before} == before
    args[args.index("--now") + 1] = "2026-12-19T15:01:00+03:00"
    assert successor_cli.main(args) == 0
    assert json.loads(capsys.readouterr().out)["publication_id"] is None
    with pytest.raises(ValueError, match="explicit slot"):
        successor_cli.main(args[:-2])


def test_research_html_must_match_translation_and_attribution() -> None:
    item = _make_intake_item()
    manifest = {
        "schema": "lordchrist-golden-quotes.successor-intake-inert",
        "version": 1,
        "target": "@lordchrist",
        "timezone": "Europe/Moscow",
        "items": [item],
    }
    replacement = item["html_preview"].replace("наши грехи", "другие слова")
    tampered = dict(item, html_preview=replacement, html_preview_sha256=sha256_prefixed(replacement))
    with pytest.raises(ValueError, match="rendered quote differs"):
        validate_w27_intake_manifest(dict(manifest, items=[tampered]))
    bad_author = dict(item, author="Другой автор")
    with pytest.raises(ValueError, match="attribution differs"):
        validate_w27_intake_manifest(dict(manifest, items=[bad_author]))
    original = _post_from_item(_make_admitted_item())
    altered = original.model_dump(mode="json")
    altered["translation_sha256"] = sha256_prefixed("not the displayed quote")
    with pytest.raises(ValueError, match="does not match translation"):
        QuoteBatchPost.model_validate(altered)


def test_admission_is_bound_to_exact_runtime_item() -> None:
    item = _make_admitted_item()
    path = "content/telegram/lordchrist/successor-review.json"
    release = "lordchrist-quote-v7-christmas-pilot"
    raw = json.dumps({"release_id": release, "items": [item]}).encode()
    kwargs = dict(
        expected_release_id=release, github_get=lambda *_: {}, github_token="token", review_path=path, review_bytes=raw
    )
    with pytest.raises(QuoteBatchAdmissionError, match="post binding required"):
        require_successor_item_admission(item, **kwargs)
    different_post = _post_from_item(item).model_copy(update={"publication_id": "lordchrist-different-id"})
    with pytest.raises(QuoteBatchAdmissionError, match="exact successor post"):
        require_successor_item_admission(item, expected_post=different_post, **kwargs)


def test_single_writer_renderer_for_compact_quote_entities() -> None:
    from video_channel_manager.telegram_presentation import formatting_entities_match

    item = _make_admitted_item()
    post = _post_from_item(item)
    rich, plain, entities = make_rendered_batch(post)
    assert rich == item["html_preview"]
    assert plain == validate_format_a_html(rich).plain_text
    assert {entity.type for entity in entities} == {"bold", "italic"}
    assert formatting_entities_match(entities, [entity.model_dump(mode="json") for entity in entities])

    html_text = SAMPLE_MULTIPARA_HTML.replace("Первый абзац цитаты.", "Первый абзац цитаты. 🌟")
    body = validate_format_a_html(html_text).body_text
    multi = QuoteBatchPost(
        publication_id="lordchrist-bunyan-test",
        research_id="A13",
        sequence=1,
        author="Джон Баньян",
        work="Благодать, преизобилующая",
        source_url="https://example.org/book",
        source_span_sha256=sha256_prefixed("fixture-source"),
        translation_sha256=sha256_prefixed(body),
        html_text=html_text,
        preview_html_sha256=sha256_prefixed(html_text),
    )
    rich, plain, entities = make_rendered_batch(multi)
    assert {entity.type for entity in entities} == {"blockquote", "bold", "italic"}
    block = next(entity for entity in entities if entity.type == "blockquote")
    assert block.offset == 0 and block.length == len(body.encode("utf-16-le")) // 2
    assert plain.startswith(body + "\n\n— Джон Баньян")
    assert formatting_entities_match(entities, [entity.model_dump(mode="json") for entity in entities])

    empty_html = item["html_preview"].replace("<b>чтобы", "<b></b><b>чтобы")
    raw = post.model_dump(mode="json")
    raw.update(html_text=empty_html, preview_html_sha256=sha256_prefixed(empty_html))
    with pytest.raises(ValueError, match="empty formatting entity"):
        make_rendered_batch(QuoteBatchPost.model_validate(raw))


def _prepared_batch_fixture():
    from video_channel_manager.telegram_models import TargetProof

    old_queue, old = _make_terminal_v6_ledger()
    old_bytes = old.model_dump_json(indent=2).encode()
    item = _make_admitted_item()
    post = _post_from_item(item)
    queue = QuoteBatchQueue(
        schema_name="video-channel-manager.lordchrist-quote-batch-queue",
        schema_version=1,
        release_id="lordchrist-quote-v7-christmas-pilot",
        predecessor_queue_digest=old_queue.digest,
        predecessor_ledger_sha256=sha256_prefixed(old_bytes),
        posts=(post,),
    )
    ledger = _make_batch_ledger(queue)
    path = "content/telegram/lordchrist/successor-review.json"
    raw_review = json.dumps({"release_id": queue.release_id, "items": [item]}).encode()

    def fake_get(url, _token):
        if url.endswith("/pulls/1399"):
            return {
                "merged_at": "2026-12-19",
                "base": {"ref": "main"},
                "head": {"sha": "1" * 40},
                "user": {"login": "FedorMilovanov"},
            }
        if "/files?" in url:
            return [{"filename": path, "status": "modified"}]
        if "/contents/" in url:
            return {"encoding": "base64", "content": base64.b64encode(raw_review).decode()}
        return [
            {
                "id": 999123,
                "user": {"login": "independent-reviewer"},
                "state": "APPROVED",
                "commit_id": "1" * 40,
                "submitted_at": "2026-12-19",
            }
        ]

    now = datetime(2026, 12, 19, 10, 5, tzinfo=MSK)
    target = TargetProof(
        schema_name="video-channel-manager.telegram-target-proof",
        schema_version=2,
        bot_id=8716602202,
        bot_username="preaching_mp3_bot",
        chat_id=-1001295216957,
        chat_username="lordchrist",
        chat_title="fixture",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=now,
    )
    args = dict(
        predecessor_queue=old_queue,
        predecessor_ledger=old,
        predecessor_ledger_bytes=old_bytes,
        item=item,
        review_path=path,
        review_bytes=raw_review,
        github_get=fake_get,
        github_token="fixture",
        target=target,
        mode="manual",
        scheduled_slot=None,
        expected_id=post.publication_id,
        now=now,
        run_id="777",
        run_attempt="1",
        github_sha="b" * 40,
        github_workflow_sha="b" * 40,
    )
    return queue, ledger, args


def test_existing_writer_can_build_batch_intent_preview_without_mutation(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts import lordchrist_quote_v6_publisher as publisher

    queue, ledger, args = _prepared_batch_fixture()
    before = ledger.model_dump_json()
    old_before = args["predecessor_ledger"].model_dump_json()
    calls = []
    monkeypatch.setattr(publisher, "_api_call", lambda *a, **kw: calls.append(kw))
    envelope, proposed = publisher.prepare_batch_intent_preview(queue, ledger, **args)
    assert envelope.publication_id == queue.posts[0].publication_id
    assert envelope.intent_id.startswith("protected-git-v1-")
    assert proposed.entries[envelope.publication_id].state == "dispatching"
    assert proposed.entries[envelope.publication_id].provider_effect == "may_exist"
    assert ledger.model_dump_json() == before and args["predecessor_ledger"].model_dump_json() == old_before
    assert calls == []  # This is an in-memory draft, not a persisted or sent intent.


def test_batch_intent_preview_rejects_unadmitted_and_wrong_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts import lordchrist_quote_v6_publisher as publisher

    queue, ledger, args = _prepared_batch_fixture()
    before = ledger.model_dump_json()
    calls = []
    monkeypatch.setattr(publisher, "_api_call", lambda *a, **kw: calls.append(kw))
    with pytest.raises(QuoteBatchAdmissionError, match="not admitted"):
        publisher.prepare_batch_intent_preview(queue, ledger, **dict(args, item=dict(args["item"], admitted=False)))
    with pytest.raises(ValueError, match="refused exact selection"):
        publisher.prepare_batch_intent_preview(queue, ledger, **dict(args, expected_id="lordchrist-other-item"))
    with pytest.raises(ValueError, match="numeric run provenance"):
        publisher.prepare_batch_intent_preview(queue, ledger, **dict(args, run_id="0"))
    assert calls == [] and ledger.model_dump_json() == before


def test_batch_intent_preview_does_not_catch_up_or_overwrite_previous_receipt(monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts import lordchrist_quote_v6_publisher as publisher

    queue, ledger, args = _prepared_batch_fixture()
    calls = []
    monkeypatch.setattr(publisher, "_api_call", lambda *a, **kw: calls.append(kw))
    before_old = args["predecessor_ledger"].model_dump_json()
    previous_day = datetime(2026, 12, 18, 14, 0, tzinfo=MSK)
    target = args["target"].model_copy(update={"checked_at_utc": previous_day})
    with pytest.raises(ValueError, match="already verified"):
        publisher.prepare_batch_intent_preview(queue, ledger, **dict(args, now=previous_day, target=target))
    stale = args["predecessor_ledger_bytes"] + b"\n"
    with pytest.raises(ValueError, match="predecessor binding"):
        publisher.prepare_batch_intent_preview(queue, ledger, **dict(args, predecessor_ledger_bytes=stale))
    assert calls == []
    assert args["predecessor_ledger"].model_dump_json() == before_old
    assert ledger.entries[queue.posts[0].publication_id].state == "pending"


def test_advisory_calendar_two_and_three_slot_days_and_unknown_block() -> None:
    """Exercise planning only; these synthetic receipts are not provider sends."""
    from datetime import date

    old_queue, old_ledger = _make_terminal_v6_ledger()
    raw = old_ledger.model_dump_json(indent=2).encode()
    original = old_ledger.model_dump_json()
    base_queue = _make_batch_queue(5)
    queue = QuoteBatchQueue.model_validate(
        {
            **base_queue.model_dump(mode="json"),
            "predecessor_queue_digest": old_queue.digest,
            "predecessor_ledger_sha256": sha256_prefixed(raw),
        }
    )
    ledger = _make_batch_ledger(queue)
    calendar = QuoteBatchCalendar(
        schema_name="video-channel-manager.lordchrist-quote-batch-calendar",
        schema_version=1,
        release_id=queue.release_id,
        queue_digest=queue.digest,
        slots=tuple(
            QuoteBatchCalendarSlot(scheduled_on=day, slot=slot, publication_id=post.publication_id)
            for (day, slot), post in zip(
                (
                    (date(2026, 12, 19), "morning"),
                    (date(2026, 12, 19), "evening"),
                    (date(2026, 12, 20), "morning"),
                    (date(2026, 12, 20), "midday"),
                    (date(2026, 12, 20), "evening"),
                ),
                queue.posts,
                strict=True,
            )
        ),
    )

    def preview(day: int, hour: int):
        return preview_planned_batch_next(
            calendar,
            queue,
            ledger,
            predecessor_queue=old_queue,
            predecessor_ledger=old_ledger,
            predecessor_ledger_bytes=raw,
            now=datetime(2026, 12, day, hour, 5, tzinfo=MSK),
        )

    def fake_receipt(index: int, day: int, hour: int, slot: str) -> None:
        post = queue.posts[index]
        entry = _published_entry(
            post.publication_id,
            when_utc=datetime(2026, 12, day, hour, 5, tzinfo=MSK),
            slot=slot,
            message_id=9000 + index,
        )
        entry.payload_sha256 = post.payload_sha256
        ledger.entries[post.publication_id] = entry

    assert preview(19, 10).publication_id == queue.posts[0].publication_id
    missed = preview(19, 20)
    assert missed.publication_id is None and "without catch-up" in missed.reason
    fake_receipt(0, 19, 10, "morning")
    assert preview(19, 10).publication_id is None
    assert preview(19, 15).publication_id is None  # no midday on the two-post day
    assert preview(19, 20).publication_id == queue.posts[1].publication_id
    fake_receipt(1, 19, 20, "evening")
    # A complete same-release morning -> midday -> evening day remains eligible.
    assert preview(20, 10).publication_id == queue.posts[2].publication_id
    fake_receipt(2, 20, 10, "morning")
    assert preview(20, 15).publication_id == queue.posts[3].publication_id
    fake_receipt(3, 20, 15, "midday")
    assert preview(20, 15).publication_id is None
    assert preview(20, 20).publication_id == queue.posts[4].publication_id
    uncertain = _published_entry(
        queue.posts[4].publication_id,
        when_utc=datetime(2026, 12, 20, 20, 5, tzinfo=MSK),
        slot="evening",
        message_id=9004,
    ).model_copy(
        update={
            "state": "unknown",
            "provider_effect": "may_exist",
            "message_id": None,
            "message_url": None,
            "published_at_utc": None,
        }
    )
    uncertain.payload_sha256 = queue.posts[4].payload_sha256
    ledger.entries[queue.posts[4].publication_id] = uncertain
    blocked = preview(20, 20)
    assert blocked.publication_id is None and "unknown" in blocked.reason
    assert old_ledger.model_dump_json() == original


def test_advisory_calendar_fails_closed_on_missing_or_out_of_order_slots() -> None:
    from datetime import date

    queue = _make_batch_queue(2)
    slots = (
        QuoteBatchCalendarSlot(
            scheduled_on=date(2026, 12, 19), slot="morning", publication_id=queue.posts[0].publication_id
        ),
        QuoteBatchCalendarSlot(
            scheduled_on=date(2026, 12, 19), slot="evening", publication_id=queue.posts[1].publication_id
        ),
    )
    common = dict(
        schema_name="video-channel-manager.lordchrist-quote-batch-calendar",
        schema_version=1,
        release_id=queue.release_id,
        queue_digest=queue.digest,
    )
    # A one-card first or final day is valid, but still cannot cover a two-post queue.
    partial = QuoteBatchCalendar(**common, slots=slots[:1])
    from video_channel_manager.lordchrist_quote_batch import validate_batch_calendar

    with pytest.raises(ValueError, match="queue order"):
        validate_batch_calendar(partial, queue)
    with pytest.raises(ValueError, match="morning and evening"):
        QuoteBatchCalendar(**common, slots=(slots[0].model_copy(update={"slot": "midday"}),))
    with pytest.raises(ValueError, match="chronological"):
        QuoteBatchCalendar(**common, slots=slots[::-1])
    with pytest.raises(ValueError, match="repeats a publication"):
        QuoteBatchCalendar(
            **common, slots=(slots[0], slots[1].model_copy(update={"publication_id": slots[0].publication_id}))
        )
    calendar = QuoteBatchCalendar(**common, slots=slots)
    with pytest.raises(ValueError, match="release or queue"):
        validate_batch_calendar(calendar.model_copy(update={"queue_digest": sha256_prefixed("different")}), queue)
    with pytest.raises(ValueError, match="queue order"):
        validate_batch_calendar(
            calendar.model_copy(
                update={
                    "slots": (
                        slots[0].model_copy(update={"publication_id": slots[1].publication_id}),
                        slots[1].model_copy(update={"publication_id": slots[0].publication_id}),
                    )
                }
            ),
            queue,
        )


def test_scheduled_batch_intent_preview_uses_three_slot_policy_only_for_exact_calendar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The third in-memory intent uses the existing preparer, not the generic cap."""
    from datetime import date

    from scripts import lordchrist_quote_v6_publisher as publisher
    from video_channel_manager.telegram_models import TelegramLedger

    _single, _initial, args = _prepared_batch_fixture()
    predecessor = args["predecessor_ledger"].model_copy(deep=True)
    first_old = next(iter(predecessor.entries))
    predecessor.entries[first_old] = predecessor.entries[first_old].model_copy(
        update={"dispatch_mode": "manual", "scheduled_slot": None}
    )
    predecessor = TelegramLedger.model_validate(predecessor.model_dump(mode="json"))
    old_raw = predecessor.model_dump_json(indent=2).encode()
    reviewed_post = _post_from_item(args["item"]).model_copy(update={"sequence": 3})
    posts = (
        _make_batch_post(1, "lordchrist-fixture-morning", "A02"),
        _make_batch_post(2, "lordchrist-fixture-midday", "A03"),
        reviewed_post,
    )
    queue = QuoteBatchQueue(
        schema_name="video-channel-manager.lordchrist-quote-batch-queue",
        schema_version=1,
        release_id="lordchrist-quote-v7-christmas-pilot",
        predecessor_queue_digest=args["predecessor_queue"].digest,
        predecessor_ledger_sha256=sha256_prefixed(old_raw),
        posts=posts,
    )
    ledger = _make_batch_ledger(queue)
    for index, (slot, hour) in enumerate((("morning", 10), ("midday", 15))):
        post = queue.posts[index]
        entry = _published_entry(
            post.publication_id,
            when_utc=datetime(2026, 12, 19, hour, 5, tzinfo=MSK),
            slot=slot,
            message_id=9900 + index,
        )
        entry.payload_sha256 = post.payload_sha256
        ledger.entries[post.publication_id] = entry
    calendar = QuoteBatchCalendar(
        schema_name="video-channel-manager.lordchrist-quote-batch-calendar",
        schema_version=1,
        release_id=queue.release_id,
        queue_digest=queue.digest,
        slots=tuple(
            QuoteBatchCalendarSlot(scheduled_on=date(2026, 12, 19), slot=slot, publication_id=post.publication_id)
            for slot, post in zip(("morning", "midday", "evening"), queue.posts, strict=True)
        ),
    )
    review_raw = json.dumps(
        {"release_id": queue.release_id, "items": [args["item"]], "calendar": calendar.model_dump(mode="json")}
    ).encode()

    def review_get(url, token):
        if "/contents/" in url:
            return {"encoding": "base64", "content": base64.b64encode(review_raw).decode()}
        return args["github_get"](url, token)

    now = datetime(2026, 12, 19, 20, 5, tzinfo=MSK)
    target = args["target"].model_copy(update={"checked_at_utc": now})
    before, old_before = ledger.model_dump_json(), predecessor.model_dump_json()
    calls = []
    monkeypatch.setattr(publisher, "_api_call", lambda *a, **kw: calls.append(kw))
    kwargs = dict(
        args,
        predecessor_ledger=predecessor,
        predecessor_ledger_bytes=old_raw,
        mode="scheduled",
        scheduled_slot="evening",
        expected_id=None,
        calendar=calendar,
        now=now,
        target=target,
        review_bytes=review_raw,
        github_get=review_get,
    )
    envelope, proposed = publisher.prepare_batch_intent_preview(queue, ledger, **kwargs)
    assert envelope.publication_id == reviewed_post.publication_id
    assert envelope.scheduled_slot == "evening"
    assert proposed.entries[envelope.publication_id].state == "dispatching"
    assert ledger.model_dump_json() == before and predecessor.model_dump_json() == old_before
    assert calls == []
    with pytest.raises(ValueError, match="exact calendar"):
        publisher.prepare_batch_intent_preview(queue, ledger, **dict(kwargs, calendar=None))
    with pytest.raises(ValueError, match="lacks an exact batch calendar"):
        publisher.prepare_batch_intent_preview(queue, ledger, **dict(kwargs, review_bytes=args["review_bytes"]))
    altered_calendar = calendar.model_copy(
        update={"slots": tuple(slot.model_copy(update={"scheduled_on": date(2026, 12, 20)}) for slot in calendar.slots)}
    )
    with pytest.raises(ValueError, match="calendar differs from exact reviewed register"):
        publisher.prepare_batch_intent_preview(queue, ledger, **dict(kwargs, calendar=altered_calendar))
    with pytest.raises(ValueError, match="current window"):
        publisher.prepare_batch_intent_preview(queue, ledger, **dict(kwargs, scheduled_slot="midday"))
    with pytest.raises(QuoteBatchAdmissionError, match="not admitted"):
        publisher.prepare_batch_intent_preview(queue, ledger, **dict(kwargs, item=dict(args["item"], admitted=False)))
    generic = TelegramLedger(
        schema_name="video-channel-manager.telegram-publication-ledger",
        schema_version=3,
        project_key=ledger.project_key,
        channel_username=ledger.channel_username,
        queue_digest=ledger.queue_digest,
        entries=ledger.entries,
    )
    assert "two publications" in (
        daily_slot_closed_reason(generic, mode="scheduled", scheduled_slot="evening", now=now) or ""
    )


def _write_offline_charnock_ledger(state_root: Path) -> Path:
    path = state_root / "content/telegram/lordchrist/telegraph-v1/publication-ledger.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema_name": "video-channel-manager.lordchrist-telegraph-ledger",
                "schema_version": 1,
                "project_key": "lord-god-strength",
                "entries": {
                    "lordchrist-telegraph-charnock-09": {
                        "publication_id": "lordchrist-telegraph-charnock-09",
                        "telegram_chat_id": -1001295216957,
                        "scheduled_reissue": {
                            "state": "verified",
                            "provider_effect": "verified",
                            "new_message_id": 1630,
                            "verified_at_moscow": "2026-11-01T12:30:00+03:00",
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    return path


def _offline_batch_intent_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, prepared_input=None):
    """Create a local-only exact intent commit and bare remote; never contact GitHub."""
    from scripts import lordchrist_quote_v6_publisher as publisher

    if prepared_input is None:
        queue, ledger, args = _prepared_batch_fixture()
        envelope, prepared = publisher.prepare_batch_intent_preview(queue, ledger, **args)
    else:
        queue, envelope, prepared, args = prepared_input
    state_root = tmp_path / publisher.STATE_PATH
    state_root.mkdir(parents=True)
    origin = tmp_path / "batch-offline.git"
    origin.mkdir()
    git = publisher._state_git
    git(origin, "init", "--bare")
    git(state_root, "init")
    git(state_root, "config", "user.name", "Offline fixture")
    git(state_root, "config", "user.email", "fixture@example.test")
    git(state_root, "checkout", "-b", "state/lordchrist-telegram")
    ledger_path = state_root / publisher.BATCH_STATE_LEDGER
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    ledger_path.write_text(prepared.model_dump_json(indent=2), encoding="utf-8")
    predecessor_path = state_root / publisher.STATE_LEDGER
    predecessor_path.write_bytes(args["predecessor_ledger_bytes"])
    from video_channel_manager.telegram_state import load_queue

    legacy_queue = load_queue(ROOT / "content/telegram/lordchrist/archived-old-queues/verified-30-posts.json")
    (state_root / publisher.LEGACY_LEDGER).write_text(
        initialize_ledger(legacy_queue).model_dump_json(indent=2), encoding="utf-8"
    )
    charnock_path = _write_offline_charnock_ledger(state_root)
    evidence = Path("content/telegram/lordchrist/dispatches/quote-batch/777-1")
    (state_root / evidence).mkdir(parents=True)
    (state_root / evidence / "dispatch.json").write_text(envelope.model_dump_json(indent=2), encoding="utf-8")
    git(
        state_root,
        "add",
        "--",
        publisher.STATE_LEDGER.as_posix(),
        publisher.LEGACY_LEDGER.as_posix(),
        publisher.BATCH_STATE_LEDGER.as_posix(),
        charnock_path.relative_to(state_root).as_posix(),
        (evidence / "dispatch.json").as_posix(),
    )
    git(state_root, "commit", "--no-gpg-sign", "-m", "Exact offline batch intent")
    git(state_root, "remote", "add", "origin", str(origin))
    git(state_root, "push", "origin", "state/lordchrist-telegram")

    def verify_offline_origin(checkout):
        assert Path(git(checkout, "remote", "get-url", "origin")).resolve() == origin.resolve()

    from video_channel_manager import telegram_multichannel_cli

    monkeypatch.setattr(publisher, "_require_state_origin", verify_offline_origin)
    monkeypatch.setattr(telegram_multichannel_cli, "_require_state_origin", verify_offline_origin)
    return publisher, queue, prepared, envelope, state_root, origin, evidence


def test_batch_intent_claim_exact_committed_once_offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    publisher, queue, ledger, envelope, state_root, _origin, evidence = _offline_batch_intent_fixture(
        tmp_path, monkeypatch
    )
    calls = []
    monkeypatch.setattr(publisher, "_api_call", lambda *a, **kw: calls.append(kw))
    publisher._consume_batch_intent(tmp_path, queue, ledger, envelope)
    git = publisher._state_git
    remote_sha = git(state_root, "ls-remote", "origin", "refs/heads/state/lordchrist-telegram").split()[0]
    claimed = json.loads(git(state_root, "show", f"{remote_sha}:{(evidence / 'claim.json').as_posix()}"))
    assert claimed == envelope.model_dump(mode="json")
    with pytest.raises(ValueError, match="already claimed"):
        publisher._consume_batch_intent(tmp_path, queue, ledger, envelope)
    assert calls == []  # A claim is not a provider write or permission to send.


def test_batch_intent_claim_rejects_tampering_and_stale_state_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publisher, queue, ledger, envelope, state_root, origin, evidence = _offline_batch_intent_fixture(
        tmp_path, monkeypatch
    )
    calls = []
    monkeypatch.setattr(publisher, "_api_call", lambda *a, **kw: calls.append(kw))
    with pytest.raises(ValueError, match="text differs"):
        publisher._consume_batch_intent(
            tmp_path, queue, ledger, envelope.model_copy(update={"text": envelope.text + " tampered"})
        )
    altered = ledger.model_copy(update={"predecessor_ledger_sha256": sha256_prefixed("changed")})
    with pytest.raises(ValueError, match="ledger does not match"):
        publisher._consume_batch_intent(tmp_path, queue, altered, envelope)
    other = tmp_path / "competing-writer"
    git = publisher._state_git
    git(tmp_path, "clone", "--branch", "state/lordchrist-telegram", str(origin), str(other))
    git(other, "config", "user.name", "Offline competitor")
    git(other, "config", "user.email", "fixture@example.test")
    (other / "changed.txt").write_text("advance remote", encoding="utf-8")
    git(other, "add", "changed.txt")
    git(other, "commit", "--no-gpg-sign", "-m", "Competing offline state")
    git(other, "push", "origin", "HEAD:state/lordchrist-telegram")
    with pytest.raises(ValueError, match="not the exact current remote state"):
        publisher._consume_batch_intent(tmp_path, queue, ledger, envelope)
    assert not (state_root / evidence / "claim.json").exists()
    assert calls == []


def test_batch_claim_lost_readback_after_push_is_never_replayed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publisher, queue, ledger, envelope, state_root, _origin, evidence = _offline_batch_intent_fixture(
        tmp_path, monkeypatch
    )
    git = publisher._state_git
    readbacks = 0
    calls = []
    monkeypatch.setattr(publisher, "_api_call", lambda *a, **kw: calls.append(kw))

    def lost_readback(root, *args):
        nonlocal readbacks
        if args and args[0] == "ls-remote":
            readbacks += 1
            if readbacks == 2:
                raise RuntimeError("offline lost remote claim readback")
        return git(root, *args)

    monkeypatch.setattr(publisher, "_state_git", lost_readback)
    with pytest.raises(RuntimeError, match="lost remote claim readback"):
        publisher._consume_batch_intent(tmp_path, queue, ledger, envelope)
    assert readbacks == 2
    remote = git(state_root, "ls-remote", "origin", "refs/heads/state/lordchrist-telegram").split()[0]
    assert json.loads(
        git(state_root, "show", f"{remote}:{(evidence / 'claim.json').as_posix()}")
    ) == envelope.model_dump(mode="json")
    monkeypatch.setattr(publisher, "_state_git", git)
    with pytest.raises(ValueError, match="already claimed"):
        publisher._consume_batch_intent(tmp_path, queue, ledger, envelope)
    assert calls == []


@pytest.mark.parametrize("valid_response", [True, False])
def test_batch_outcome_saved_to_offline_remote_without_provider_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, valid_response: bool
) -> None:
    publisher, queue, ledger, envelope, state_root, _origin, evidence = _offline_batch_intent_fixture(
        tmp_path, monkeypatch
    )
    _, _, args = _prepared_batch_fixture()
    before = (state_root / publisher.STATE_LEDGER).read_bytes()
    calls = []
    monkeypatch.setattr(publisher, "_api_call", lambda *a, **kw: calls.append(kw))
    publisher._consume_batch_intent(tmp_path, queue, ledger, envelope)
    _, plain, entities = publisher.make_rendered_batch(queue.posts[0])
    response = {
        "chat": {"id": -1001295216957, "username": "lordchrist", "type": "channel"},
        "text": plain if valid_response else "unverified provider text",
        "entities": [entity.model_dump(mode="json") for entity in entities],
        "message_id": 99123,
    }
    outcome = publisher._persist_batch_provider_outcome(
        tmp_path,
        queue,
        ledger,
        envelope,
        predecessor_queue=args["predecessor_queue"],
        predecessor_ledger=args["predecessor_ledger"],
        predecessor_ledger_bytes=args["predecessor_ledger_bytes"],
        message=response,
        observed_at=args["now"] + timedelta(seconds=30),
    )
    git = publisher._state_git
    remote = git(state_root, "ls-remote", "origin", "refs/heads/state/lordchrist-telegram").split()[0]
    saved = json.loads(git(state_root, "show", f"{remote}:{publisher.BATCH_STATE_LEDGER.as_posix()}"))
    receipt = saved["entries"][envelope.publication_id]
    expected = ("published", "verified", 99123) if valid_response else ("unknown", "may_exist", None)
    assert (receipt["state"], receipt["provider_effect"], receipt["message_id"]) == expected
    assert json.loads(git(state_root, "show", f"{remote}:{(evidence / 'outcome.json').as_posix()}")) == outcome
    assert (state_root / publisher.STATE_LEDGER).read_bytes() == before
    with pytest.raises(ValueError):
        publisher._consume_batch_intent(tmp_path, queue, ledger, envelope)
    assert calls == []


def test_batch_outcome_without_exact_claim_never_modifies_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publisher, queue, ledger, envelope, state_root, _origin, _evidence = _offline_batch_intent_fixture(
        tmp_path, monkeypatch
    )
    _, _, args = _prepared_batch_fixture()
    git = publisher._state_git
    base = git(state_root, "rev-parse", "HEAD")
    with pytest.raises(ValueError, match="tracked exact state and claim"):
        publisher._persist_batch_provider_outcome(
            tmp_path,
            queue,
            ledger,
            envelope,
            predecessor_queue=args["predecessor_queue"],
            predecessor_ledger=args["predecessor_ledger"],
            predecessor_ledger_bytes=args["predecessor_ledger_bytes"],
            message=None,
            observed_at=args["now"] + timedelta(seconds=30),
        )
    assert git(state_root, "rev-parse", "HEAD") == base
    assert git(state_root, "status", "--porcelain=v1", "--untracked-files=all") == ""


def test_batch_outcome_push_failure_leaves_remote_claim_no_resend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publisher, queue, ledger, envelope, state_root, origin, evidence = _offline_batch_intent_fixture(
        tmp_path, monkeypatch
    )
    _, _, args = _prepared_batch_fixture()
    calls = []
    monkeypatch.setattr(publisher, "_api_call", lambda *a, **kw: calls.append(kw))
    publisher._consume_batch_intent(tmp_path, queue, ledger, envelope)
    git = publisher._state_git
    claim_head = git(state_root, "rev-parse", "HEAD")

    def refuse_push(root, *arguments):
        if arguments and arguments[0] == "push":
            raise RuntimeError("offline simulated push failure")
        return git(root, *arguments)

    monkeypatch.setattr(publisher, "_state_git", refuse_push)
    with pytest.raises(RuntimeError, match="simulated push failure"):
        publisher._persist_batch_provider_outcome(
            tmp_path,
            queue,
            ledger,
            envelope,
            predecessor_queue=args["predecessor_queue"],
            predecessor_ledger=args["predecessor_ledger"],
            predecessor_ledger_bytes=args["predecessor_ledger_bytes"],
            message=None,
            observed_at=args["now"] + timedelta(seconds=30),
        )
    monkeypatch.setattr(publisher, "_state_git", git)
    remote = git(state_root, "ls-remote", "origin", "refs/heads/state/lordchrist-telegram").split()[0]
    assert remote == claim_head
    assert json.loads(
        git(state_root, "show", f"{remote}:{(evidence / 'claim.json').as_posix()}")
    ) == envelope.model_dump(mode="json")
    retry_root = tmp_path / "fresh-recovery"
    (retry_root / ".state").mkdir(parents=True)
    git(tmp_path, "clone", "--branch", "state/lordchrist-telegram", str(origin), str(retry_root / publisher.STATE_PATH))
    with pytest.raises(ValueError, match="already claimed"):
        publisher._consume_batch_intent(retry_root, queue, ledger, envelope)
    assert calls == []


def test_cross_track_batch_witness_allows_only_exact_committed_own_intent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from video_channel_manager.lordchrist_cross_track_effect_guard import require_no_cross_track_unresolved_effects
    from video_channel_manager.telegram_dispatch_claim import claim_lease_path

    publisher, queue, ledger, envelope, state_root, _origin, _evidence = _offline_batch_intent_fixture(
        tmp_path, monkeypatch
    )
    old_queue = ROOT / "content/telegram/lordchrist/archived-old-queues/verified-30-posts.json"
    old_ledger = state_root / publisher.LEGACY_LEDGER
    monkeypatch.setenv("LORDCHRIST_PREDECESSOR_QUEUE_PATH", str(old_queue))
    monkeypatch.setenv("LORDCHRIST_PREDECESSOR_LEDGER_PATH", str(old_ledger))
    params = dict(
        profile_path=ROOT / publisher.PROFILE_PATH,
        legacy_queue_path=ROOT / publisher.LEGACY_QUEUE,
        legacy_ledger_path=old_ledger,
        research_ledger_path=state_root / "content/telegram/lordchrist/research-v2/publication-ledger.json",
    )
    with pytest.raises(ValueError, match="quote_batch="):
        require_no_cross_track_unresolved_effects(**params)
    assert require_no_cross_track_unresolved_effects(**params, own_quote_batch_intent=envelope)["clear"] is True
    with pytest.raises(ValueError, match="exact committed dispatch"):
        require_no_cross_track_unresolved_effects(
            **params, own_quote_batch_intent=envelope.model_copy(update={"text": envelope.text + " tampered"})
        )
    with pytest.raises(ValueError, match="tracked state and dispatch"):
        require_no_cross_track_unresolved_effects(
            **params, own_quote_batch_intent=envelope, require_quote_batch_claim=True
        )
    publisher._consume_batch_intent(tmp_path, queue, ledger, envelope)
    with pytest.raises(ValueError, match="already has a claim"):
        require_no_cross_track_unresolved_effects(**params, own_quote_batch_intent=envelope)
    assert (
        require_no_cross_track_unresolved_effects(
            **params, own_quote_batch_intent=envelope, require_quote_batch_claim=True
        )["clear"]
        is True
    )
    claim = state_root / _evidence / "claim.json"
    lease = claim_lease_path(claim)
    lease_document = json.loads(lease.read_text(encoding="utf-8"))
    lease_document["envelope_sha256"] = "sha256:" + "0" * 64
    lease.write_text(json.dumps(lease_document, sort_keys=True) + "\n", encoding="utf-8")
    git = publisher._state_git
    lease_relative = lease.relative_to(state_root).as_posix()
    git(state_root, "add", "--", lease_relative)
    git(
        state_root,
        "-c",
        "user.name=fixture",
        "-c",
        "user.email=fixture@example.test",
        "commit",
        "--no-gpg-sign",
        "-m",
        "mutated claim lease",
    )
    git(state_root, "push", "origin", "HEAD:state/lordchrist-telegram")
    with pytest.raises(ValueError, match="not the exact claim-and-lease commit"):
        require_no_cross_track_unresolved_effects(
            **params, own_quote_batch_intent=envelope, require_quote_batch_claim=True
        )
    with pytest.raises(ValueError, match="quote_batch="):
        require_no_cross_track_unresolved_effects(**params)


def test_cross_track_batch_witness_does_not_hide_another_track(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from video_channel_manager.lordchrist_cross_track_effect_guard import require_no_cross_track_unresolved_effects

    publisher, _queue, _ledger, envelope, state_root, _origin, _evidence = _offline_batch_intent_fixture(
        tmp_path, monkeypatch
    )
    old_queue = ROOT / "content/telegram/lordchrist/archived-old-queues/verified-30-posts.json"
    old_ledger_path = state_root / publisher.LEGACY_LEDGER
    old = TelegramLedger.model_validate_json(old_ledger_path.read_text(encoding="utf-8"))
    publication_id = next(iter(old.entries))
    partial = _published_entry(publication_id, when_utc=envelope.prepared_at_utc, message_id=9991).model_copy(
        update={
            "state": "unknown",
            "provider_effect": "may_exist",
            "message_id": None,
            "message_url": None,
            "published_at_utc": None,
        }
    )
    partial.payload_sha256 = old.entries[publication_id].payload_sha256
    old.entries[publication_id] = partial
    old_ledger_path.write_text(old.model_dump_json(indent=2), encoding="utf-8")
    git = publisher._state_git
    git(state_root, "add", "--", publisher.LEGACY_LEDGER.as_posix())
    git(state_root, "commit", "--no-gpg-sign", "-m", "Offline legacy uncertain effect")
    git(state_root, "push", "origin", "HEAD:state/lordchrist-telegram")
    monkeypatch.setenv("LORDCHRIST_PREDECESSOR_QUEUE_PATH", str(old_queue))
    monkeypatch.setenv("LORDCHRIST_PREDECESSOR_LEDGER_PATH", str(old_ledger_path))
    with pytest.raises(ValueError, match="legacy="):
        require_no_cross_track_unresolved_effects(
            profile_path=ROOT / publisher.PROFILE_PATH,
            legacy_queue_path=ROOT / publisher.LEGACY_QUEUE,
            legacy_ledger_path=old_ledger_path,
            research_ledger_path=state_root / "content/telegram/lordchrist/research-v2/publication-ledger.json",
            own_quote_batch_intent=envelope,
        )


def _offline_scheduled_batch_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, count: int = 2):
    from datetime import date

    from scripts import lordchrist_quote_v6_publisher as publisher

    _queue, _ledger, args = _prepared_batch_fixture()
    old = args["predecessor_ledger"].model_copy(deep=True)
    first_old = next(iter(old.entries))
    old.entries[first_old] = old.entries[first_old].model_copy(
        update={"dispatch_mode": "manual", "scheduled_slot": None}
    )
    old = TelegramLedger.model_validate(old.model_dump(mode="json"))
    raw = old.model_dump_json(indent=2).encode()
    assert count in (1, 2, 3)
    items = [args["item"]]
    posts = [_post_from_item(args["item"])]
    for index in range(2, count + 1):
        post = _make_batch_post(index, f"lordchrist-fixture-quote-{index}", f"A{index:02d}")
        item = _make_admitted_item()
        item.update(
            research_id=post.research_id,
            runtime_publication_id=post.publication_id,
            source_span=f"{SAMPLE_SPAN} [{index}]",
            source_span_sha256=post.source_span_sha256,
            russian_translation=validate_format_a_html(post.html_text).body_text,
            translation_sha256=post.translation_sha256,
            html_preview=post.html_text,
            html_preview_sha256=post.preview_html_sha256,
        )
        item["independent_review"] = dict(
            item["independent_review"],
            source_span_sha256=item["source_span_sha256"],
            translation_sha256=item["translation_sha256"],
            html_preview_sha256=item["html_preview_sha256"],
        )
        posts.append(post)
        items.append(item)
    queue = QuoteBatchQueue(
        schema_name="video-channel-manager.lordchrist-quote-batch-queue",
        schema_version=1,
        release_id="lordchrist-quote-v7-christmas-pilot",
        predecessor_queue_digest=args["predecessor_queue"].digest,
        predecessor_ledger_sha256=sha256_prefixed(raw),
        posts=posts,
    )
    ledger = _make_batch_ledger(queue)
    calendar = QuoteBatchCalendar(
        schema_name="video-channel-manager.lordchrist-quote-batch-calendar",
        schema_version=1,
        release_id=queue.release_id,
        queue_digest=queue.digest,
        slots=tuple(
            QuoteBatchCalendarSlot(scheduled_on=date(2026, 12, 19), slot=slot, publication_id=post.publication_id)
            for slot, post in zip(
                {1: ("evening",), 2: ("morning", "evening"), 3: ("morning", "midday", "evening")}[count],
                queue.posts,
                strict=True,
            )
        ),
    )
    review_raw = json.dumps(
        {"release_id": queue.release_id, "items": items, "calendar": calendar.model_dump(mode="json")}
    ).encode()

    original_get = args["github_get"]

    def review_get(url, token):
        if "/contents/" in url:
            return {"encoding": "base64", "content": base64.b64encode(review_raw).decode()}
        return original_get(url, token)

    now = datetime(2026, 12, 19, 20 if count == 1 else 10, 5, tzinfo=MSK)
    args.update(
        predecessor_ledger=old,
        predecessor_ledger_bytes=raw,
        mode="scheduled",
        scheduled_slot="evening" if count == 1 else "morning",
        expected_id=None,
        calendar=calendar,
        now=now,
        target=args["target"].model_copy(update={"checked_at_utc": now}),
        review_bytes=review_raw,
        github_get=review_get,
    )
    envelope, prepared = publisher.prepare_batch_intent_preview(queue, ledger, **args)
    fixture = _offline_batch_intent_fixture(tmp_path, monkeypatch, (queue, envelope, prepared, args))
    (tmp_path / "content").symlink_to(ROOT / "content", target_is_directory=True)
    # The symlinked content tree now contains the live v9 activation; these
    # synthetic v7-chain fixtures must keep selecting the v7 track explicitly.
    monkeypatch.setattr(publisher, "load_v9_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "load_v10_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "load_v11_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "load_v12_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "load_v13_release_context", lambda _root: None)
    for key, value in {
        "GITHUB_EVENT_NAME": "schedule",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_REPOSITORY": "FedorMilovanov/video-channel-manager",
        "GITHUB_RUN_ID": envelope.workflow_run_id,
        "GITHUB_RUN_ATTEMPT": envelope.workflow_run_attempt,
        "GITHUB_SHA": envelope.github_sha,
        "GITHUB_WORKFLOW_SHA": envelope.github_workflow_sha,
        "BATCH_TRIGGER_SCHEDULE": "0 17 * * *" if count == 1 else "0 7 * * *",
        "LORDCHRIST_TELEGRAM_BOT_TOKEN": "offline-fixture-token",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(publisher, "utc_now", lambda: now + timedelta(seconds=5))
    quality = []
    monkeypatch.setattr(publisher, "require_successful_quality_run", lambda **kw: quality.append(kw))
    return fixture, args, calendar, quality, items


@pytest.mark.parametrize("provider_result", ["success", "unknown", "not_admitted"])
def test_committed_batch_end_to_end_offline_single_send_and_replay_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider_result: str
) -> None:
    (publisher, queue, ledger, envelope, state_root, _origin, evidence), args, calendar, quality, _items = (
        _offline_scheduled_batch_fixture(tmp_path, monkeypatch)
    )
    _, plain, entities = publisher.make_rendered_batch(queue.posts[0])
    calls = []

    def fake_api(_client, **kwargs):
        calls.append(kwargs)
        assert kwargs["method"] == "sendMessage" and kwargs["mutation"] is True
        if provider_result == "unknown":
            raise TimeoutError("offline lost provider response")
        return {
            "chat": {"id": -1001295216957, "username": "lordchrist", "type": "channel"},
            "text": plain,
            "entities": [entity.model_dump(mode="json") for entity in entities],
            "message_id": 99412,
        }

    monkeypatch.setattr(publisher, "_api_call", fake_api)
    call_args = dict(
        calendar=calendar,
        predecessor_queue=args["predecessor_queue"],
        predecessor_ledger=args["predecessor_ledger"],
        predecessor_ledger_bytes=args["predecessor_ledger_bytes"],
        item=dict(args["item"], admitted=False) if provider_result == "not_admitted" else args["item"],
        review_path=args["review_path"],
        review_bytes=args["review_bytes"],
        github_get=args["github_get"],
        github_token=args["github_token"],
    )
    git = publisher._state_git
    before_old = (state_root / publisher.STATE_LEDGER).read_bytes()
    initial = _make_batch_ledger(queue)
    (state_root / publisher.BATCH_STATE_LEDGER).write_text(initial.model_dump_json(indent=2), encoding="utf-8")
    git(state_root, "rm", "--", (evidence / "dispatch.json").as_posix())
    git(state_root, "add", "--", publisher.BATCH_STATE_LEDGER.as_posix())
    git(state_root, "commit", "--no-gpg-sign", "-m", "Offline pending batch")
    git(state_root, "push", "origin", "HEAD:state/lordchrist-telegram")
    publisher._persist_batch_intent(tmp_path, queue, initial, ledger, envelope, predecessor_ledger_bytes=before_old)
    if provider_result == "not_admitted":
        with pytest.raises(QuoteBatchAdmissionError, match="not admitted"):
            publisher._send_committed_batch(tmp_path, queue, ledger, envelope, **call_args)
        assert calls == [] and quality == []
        assert not (state_root / evidence / "claim.json").exists()
        return
    outcome = publisher._send_committed_batch(tmp_path, queue, ledger, envelope, **call_args)
    assert len(calls) == 1 and len(quality) == 2
    expected = ("published", "verified", 99412) if provider_result == "success" else ("unknown", "may_exist", None)
    assert (outcome["state"], outcome["provider_effect"], outcome["message_id"]) == expected
    remote = git(state_root, "ls-remote", "origin", "refs/heads/state/lordchrist-telegram").split()[0]
    stored = json.loads(git(state_root, "show", f"{remote}:{publisher.BATCH_STATE_LEDGER.as_posix()}"))
    saved = stored["entries"][envelope.publication_id]
    assert (saved["state"], saved["provider_effect"], saved["message_id"]) == expected
    assert json.loads(git(state_root, "show", f"{remote}:{(evidence / 'outcome.json').as_posix()}")) == outcome
    assert (state_root / publisher.STATE_LEDGER).read_bytes() == before_old
    with pytest.raises(ValueError):
        publisher._send_committed_batch(tmp_path, queue, ledger, envelope, **call_args)
    assert len(calls) == 1


@pytest.mark.parametrize("count", [2, 3])
def test_two_or_three_scheduled_slots_use_one_mocked_writer_and_preserve_receipts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    (publisher, queue, prepared, envelope, state_root, _origin, _evidence), args, calendar, _quality, items = (
        _offline_scheduled_batch_fixture(tmp_path, monkeypatch, count=count)
    )
    git = publisher._state_git
    before_old = (state_root / publisher.STATE_LEDGER).read_bytes()
    calls = []

    def fake_api(_client, **kwargs):
        index = len(calls)
        calls.append(kwargs)
        _, plain, entities = publisher.make_rendered_batch(queue.posts[index])
        assert kwargs["method"] == "sendMessage" and kwargs["payload"]["text"] == queue.posts[index].html_text
        return {
            "chat": {"id": -1001295216957, "username": "lordchrist", "type": "channel"},
            "text": plain,
            "entities": [entity.model_dump(mode="json") for entity in entities],
            "message_id": 99420 + index,
        }

    monkeypatch.setattr(publisher, "_api_call", fake_api)
    initial = _make_batch_ledger(queue)
    (state_root / publisher.BATCH_STATE_LEDGER).write_text(initial.model_dump_json(indent=2), encoding="utf-8")
    git(state_root, "rm", "--", (_evidence / "dispatch.json").as_posix())
    git(state_root, "add", "--", publisher.BATCH_STATE_LEDGER.as_posix())
    git(state_root, "commit", "--no-gpg-sign", "-m", "Offline pending batch")
    git(state_root, "push", "origin", "HEAD:state/lordchrist-telegram")
    publisher._persist_batch_intent(tmp_path, queue, initial, prepared, envelope, predecessor_ledger_bytes=before_old)
    slots = (("morning", 10), ("evening", 20)) if count == 2 else (("morning", 10), ("midday", 15), ("evening", 20))
    for index, (slot, hour) in enumerate(slots):
        now = datetime(2026, 12, 19, hour, 5, tzinfo=MSK)
        monkeypatch.setenv("BATCH_TRIGGER_SCHEDULE", {10: "0 7 * * *", 15: "0 12 * * *", 20: "0 17 * * *"}[hour])
        monkeypatch.setattr(publisher, "utc_now", lambda now=now: now + timedelta(seconds=5))
        run_id = str(777 + index)
        monkeypatch.setenv("GITHUB_RUN_ID", run_id)
        if index:
            current = QuoteBatchLedger.model_validate_json((state_root / publisher.BATCH_STATE_LEDGER).read_text())
            envelope, prepared = publisher.prepare_batch_intent_preview(
                queue,
                current,
                **dict(
                    args,
                    item=items[index],
                    now=now,
                    run_id=run_id,
                    scheduled_slot=slot,
                    target=args["target"].model_copy(update={"checked_at_utc": now}),
                ),
            )
            publisher._persist_batch_intent(
                tmp_path, queue, current, prepared, envelope, predecessor_ledger_bytes=before_old
            )
        kwargs = dict(
            calendar=calendar,
            predecessor_queue=args["predecessor_queue"],
            predecessor_ledger=args["predecessor_ledger"],
            predecessor_ledger_bytes=args["predecessor_ledger_bytes"],
            item=items[index],
            review_path=args["review_path"],
            review_bytes=args["review_bytes"],
            github_get=args["github_get"],
            github_token=args["github_token"],
        )
        outcome = publisher._send_committed_batch(tmp_path, queue, prepared, envelope, **kwargs)
        assert (outcome["state"], outcome["message_id"]) == ("published", 99420 + index)
        assert len(calls) == index + 1
        with pytest.raises(ValueError):
            publisher._send_committed_batch(tmp_path, queue, prepared, envelope, **kwargs)
        assert len(calls) == index + 1
        if count == 2 and index == 0:
            stored = QuoteBatchLedger.model_validate_json((state_root / publisher.BATCH_STATE_LEDGER).read_text())
            midday = preview_planned_batch_next(
                calendar,
                queue,
                stored,
                predecessor_queue=args["predecessor_queue"],
                predecessor_ledger=args["predecessor_ledger"],
                predecessor_ledger_bytes=args["predecessor_ledger_bytes"],
                now=datetime(2026, 12, 19, 15, 5, tzinfo=MSK),
            )
            assert midday.publication_id is None and "no quote planned" in midday.reason
            assert len(calls) == 1
    remote = git(state_root, "ls-remote", "origin", "refs/heads/state/lordchrist-telegram").split()[0]
    stored = json.loads(git(state_root, "show", f"{remote}:{publisher.BATCH_STATE_LEDGER.as_posix()}"))
    assert [stored["entries"][post.publication_id]["message_id"] for post in queue.posts] == [
        99420 + i for i in range(count)
    ]
    assert (state_root / publisher.STATE_LEDGER).read_bytes() == before_old
    assert len(calls) == count


def test_batch_approval_revoked_after_claim_prevents_send_and_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (publisher, queue, ledger, envelope, state_root, _origin, evidence), args, calendar, _quality, _items = (
        _offline_scheduled_batch_fixture(tmp_path, monkeypatch)
    )
    calls = []
    reads = 0
    original = args["github_get"]

    def revoked(url, token):
        nonlocal reads
        if url.endswith("/pulls/1399"):
            reads += 1
            if reads == 2:
                data = dict(original(url, token))
                data["merged_at"] = None
                return data
        return original(url, token)

    monkeypatch.setattr(publisher, "_api_call", lambda *a, **kw: calls.append(kw))
    kwargs = dict(
        calendar=calendar,
        predecessor_queue=args["predecessor_queue"],
        predecessor_ledger=args["predecessor_ledger"],
        predecessor_ledger_bytes=args["predecessor_ledger_bytes"],
        item=args["item"],
        review_path=args["review_path"],
        review_bytes=args["review_bytes"],
        github_get=revoked,
        github_token=args["github_token"],
    )
    with pytest.raises(QuoteBatchAdmissionError, match="not merged"):
        publisher._send_committed_batch(tmp_path, queue, ledger, envelope, **kwargs)
    assert reads == 2 and calls == [] and (state_root / evidence / "claim.json").is_file()
    with pytest.raises(ValueError, match="already has a claim"):
        publisher._send_committed_batch(tmp_path, queue, ledger, envelope, **dict(kwargs, github_get=original))
    assert calls == []


def test_batch_provider_success_then_outcome_failure_never_replays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (publisher, queue, ledger, envelope, state_root, _origin, evidence), args, calendar, _quality, _items = (
        _offline_scheduled_batch_fixture(tmp_path, monkeypatch)
    )
    _, plain, entities = publisher.make_rendered_batch(queue.posts[0])
    calls = []

    def fake_api(_client, **kwargs):
        calls.append(kwargs)
        return {
            "chat": {"id": -1001295216957, "username": "lordchrist", "type": "channel"},
            "text": plain,
            "entities": [entity.model_dump(mode="json") for entity in entities],
            "message_id": 99500,
        }

    def fail_persist(*_args, **_kwargs):
        raise OSError("offline outcome persistence failed")

    monkeypatch.setattr(publisher, "_api_call", fake_api)
    monkeypatch.setattr(publisher, "_persist_batch_provider_outcome", fail_persist)
    kwargs = dict(
        calendar=calendar,
        predecessor_queue=args["predecessor_queue"],
        predecessor_ledger=args["predecessor_ledger"],
        predecessor_ledger_bytes=args["predecessor_ledger_bytes"],
        item=args["item"],
        review_path=args["review_path"],
        review_bytes=args["review_bytes"],
        github_get=args["github_get"],
        github_token=args["github_token"],
    )
    with pytest.raises(OSError, match="outcome persistence failed"):
        publisher._send_committed_batch(tmp_path, queue, ledger, envelope, **kwargs)
    assert len(calls) == 1 and (state_root / evidence / "claim.json").is_file()
    with pytest.raises(ValueError, match="already has a claim"):
        publisher._send_committed_batch(tmp_path, queue, ledger, envelope, **kwargs)
    assert len(calls) == 1


def test_batch_release_loader_binds_exact_activation_queue_and_review_without_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (publisher, queue, _ledger, _envelope, _state_root, _origin, _evidence), args, calendar, _quality, items = (
        _offline_scheduled_batch_fixture(tmp_path, monkeypatch, count=3)
    )
    root = tmp_path / "release-root"
    assert publisher.load_batch_release_context(root) is None
    activation = {
        "schema_name": "video-channel-manager.lordchrist-quote-batch-activation",
        "schema_version": 1,
        "release_id": queue.release_id,
        "channel_username": "@lordchrist",
        "queue_digest": queue.digest,
        "review_sha256": sha256_prefixed(args["review_bytes"]),
        "automatic_execution": True,
        "approvals": {
            post.publication_id: item["independent_review"] for post, item in zip(queue.posts, items, strict=True)
        },
    }
    for path in (publisher.BATCH_ACTIVATION_PATH, publisher.BATCH_QUEUE_PATH, publisher.BATCH_REVIEW_PATH):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / publisher.BATCH_ACTIVATION_PATH).write_text(json.dumps(activation), encoding="utf-8")
    (root / publisher.BATCH_QUEUE_PATH).write_text(queue.model_dump_json(indent=2), encoding="utf-8")
    (root / publisher.BATCH_REVIEW_PATH).write_bytes(args["review_bytes"])
    calls = []
    monkeypatch.setattr(publisher, "_api_call", lambda *a, **kw: calls.append(kw))
    context = publisher.load_batch_release_context(root)
    assert context is not None and context.queue == queue and context.calendar == calendar

    def exact_path_get(url, token):
        if "/files?" in url:
            return [{"filename": publisher.BATCH_REVIEW_PATH.as_posix(), "status": "modified"}]
        return args["github_get"](url, token)

    for post in queue.posts:
        require_successor_item_admission(
            context.items[post.publication_id],
            expected_release_id=queue.release_id,
            github_get=exact_path_get,
            github_token="fixture",
            review_path=publisher.BATCH_REVIEW_PATH.as_posix(),
            review_bytes=context.review_bytes,
            expected_post=post,
        )
    assert calls == []

    for value in (False, 1, "true"):
        (root / publisher.BATCH_ACTIVATION_PATH).write_text(json.dumps(dict(activation, automatic_execution=value)))
        with pytest.raises(ValueError, match="invalid batch activation"):
            publisher.load_batch_release_context(root)
    (root / publisher.BATCH_ACTIVATION_PATH).write_text(json.dumps(activation))
    (root / publisher.BATCH_REVIEW_PATH).write_bytes(args["review_bytes"] + b" ")
    with pytest.raises(ValueError, match="review bytes"):
        publisher.load_batch_release_context(root)
    (root / publisher.BATCH_REVIEW_PATH).unlink()
    (root / publisher.BATCH_REVIEW_PATH).symlink_to(tmp_path / "missing-review.json")
    with pytest.raises(ValueError, match="redirected"):
        publisher.load_batch_release_context(root)
    assert calls == []


def test_batch_schedule_preview_is_read_only_and_requires_exact_admission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (publisher, queue, prepared, _envelope, _state, _origin, _evidence), args, _calendar, _quality, items = (
        _offline_scheduled_batch_fixture(tmp_path, monkeypatch, count=2)
    )
    root = tmp_path / "read-only-preview"
    assert publisher.preview_batch_schedule(root, now=args["now"], github_get=lambda *_: None, github_token="") == {
        "status": "inactive",
        "publication_id": None,
        "advisory_only": True,
    }
    assert successor_cli.main(["preview-batch-schedule", "--root", str(root), "--now", args["now"].isoformat()]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "inactive"
    with pytest.raises(ValueError, match="timezone-aware"):
        publisher.preview_batch_schedule(root, now=datetime(2026, 12, 19), github_get=lambda *_: None, github_token="")
    activation = {
        "schema_name": "video-channel-manager.lordchrist-quote-batch-activation",
        "schema_version": 1,
        "release_id": queue.release_id,
        "channel_username": "@lordchrist",
        "queue_digest": queue.digest,
        "review_sha256": sha256_prefixed(args["review_bytes"]),
        "automatic_execution": True,
        "approvals": {
            post.publication_id: item["independent_review"] for post, item in zip(queue.posts, items, strict=True)
        },
    }
    for path in (publisher.BATCH_ACTIVATION_PATH, publisher.BATCH_QUEUE_PATH, publisher.BATCH_REVIEW_PATH):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / publisher.BATCH_ACTIVATION_PATH).write_text(json.dumps(activation), encoding="utf-8")
    (root / publisher.BATCH_QUEUE_PATH).write_text(queue.model_dump_json(indent=2), encoding="utf-8")
    (root / publisher.BATCH_REVIEW_PATH).write_bytes(args["review_bytes"])
    state = root / publisher.STATE_PATH
    (state / publisher.STATE_LEDGER).parent.mkdir(parents=True, exist_ok=True)
    (state / publisher.STATE_LEDGER).write_bytes(args["predecessor_ledger_bytes"])
    _write_offline_charnock_ledger(state)
    batch_path = state / publisher.BATCH_STATE_LEDGER
    batch_path.write_text(_make_batch_ledger(queue).model_dump_json(indent=2), encoding="utf-8")
    before = {path: path.read_bytes() for path in (state / publisher.STATE_LEDGER, batch_path)}
    reads, provider_calls, guards = [], [], []
    monkeypatch.setattr(publisher, "dispatch_release_and_queue", lambda _root: args["predecessor_queue"])
    monkeypatch.setattr(publisher, "guard_cross_track", lambda _root: guards.append(True))
    monkeypatch.setattr(publisher, "_api_call", lambda *a, **kw: provider_calls.append(kw))

    def exact_get(url, token):
        reads.append(url)
        if "/files?" in url:
            return [{"filename": publisher.BATCH_REVIEW_PATH.as_posix(), "status": "modified"}]
        return args["github_get"](url, token)

    result = publisher.preview_batch_schedule(root, now=args["now"], github_get=exact_get, github_token="fixture")
    assert result["status"] == "candidate" and result["publication_id"] == queue.posts[0].publication_id
    assert result["advisory_only"] is True and len(reads) == 4 and len(guards) == 1
    reads.clear()
    midday = publisher.preview_batch_schedule(
        root, now=datetime(2026, 12, 19, 15, 5, tzinfo=MSK), github_get=exact_get, github_token="fixture"
    )
    assert midday["status"] == "closed" and "no quote planned" in midday["reason"] and reads == []
    assert all(path.read_bytes() == raw for path, raw in before.items()) and provider_calls == []
    batch_path.write_text(prepared.model_dump_json(indent=2), encoding="utf-8")
    blocked = publisher.preview_batch_schedule(root, now=args["now"], github_get=exact_get, github_token="fixture")
    assert blocked["status"] == "closed" and "blocked" in blocked["reason"] and reads == []
    batch_path.unlink()
    missing = publisher.preview_batch_schedule(root, now=args["now"], github_get=exact_get, github_token="fixture")
    assert missing["status"] == "candidate" and missing["needs_initialization"] is True
    # A preview cannot prove absence of history or initialize protected state.
    assert not batch_path.exists() and provider_calls == []


def _offline_pre_intent_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    publisher, queue, prepared, envelope, state, origin, evidence = _offline_batch_intent_fixture(tmp_path, monkeypatch)
    git = publisher._state_git
    before = _make_batch_ledger(queue)
    (state / publisher.BATCH_STATE_LEDGER).write_text(before.model_dump_json(indent=2), encoding="utf-8")
    git(state, "rm", "--", (evidence / "dispatch.json").as_posix())
    git(state, "add", "--", publisher.BATCH_STATE_LEDGER.as_posix())
    git(state, "commit", "--no-gpg-sign", "-m", "Offline pristine pending state")
    git(state, "push", "origin", "HEAD:state/lordchrist-telegram")
    return publisher, queue, before, prepared, envelope, state, origin, evidence


def test_batch_persist_intent_offline_is_exact_one_shot_then_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publisher, queue, before, prepared, envelope, state, _origin, evidence = _offline_pre_intent_fixture(
        tmp_path, monkeypatch
    )
    git = publisher._state_git
    predecessor = (state / publisher.STATE_LEDGER).read_bytes()
    calls = []
    monkeypatch.setattr(publisher, "_api_call", lambda *a, **kw: calls.append(kw))
    base = git(state, "rev-parse", "HEAD")
    committed = publisher._persist_batch_intent(
        tmp_path, queue, before, prepared, envelope, predecessor_ledger_bytes=predecessor
    )
    assert git(state, "ls-remote", "origin", "refs/heads/state/lordchrist-telegram").split()[0] == committed
    assert git(state, "rev-list", "--parents", "-n", "1", committed).split() == [committed, base]
    assert set(git(state, "diff-tree", "--no-commit-id", "--name-only", "-r", committed).splitlines()) == {
        publisher.BATCH_STATE_LEDGER.as_posix(),
        (evidence / "dispatch.json").as_posix(),
    }
    assert json.loads(
        git(state, "show", f"{committed}:{(evidence / 'dispatch.json').as_posix()}")
    ) == envelope.model_dump(mode="json")
    assert (state / publisher.STATE_LEDGER).read_bytes() == predecessor
    with pytest.raises(ValueError, match="exact committed ledgers"):
        publisher._persist_batch_intent(
            tmp_path, queue, before, prepared, envelope, predecessor_ledger_bytes=predecessor
        )
    publisher._consume_batch_intent(tmp_path, queue, prepared, envelope)
    assert calls == []


def test_batch_persist_intent_rejects_tamper_and_competing_remote_without_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publisher, queue, before, prepared, envelope, state, origin, evidence = _offline_pre_intent_fixture(
        tmp_path, monkeypatch
    )
    git = publisher._state_git
    predecessor = (state / publisher.STATE_LEDGER).read_bytes()
    base = git(state, "rev-parse", "HEAD")
    with pytest.raises(ValueError, match="predecessor bytes"):
        publisher._persist_batch_intent(
            tmp_path, queue, before, prepared, envelope, predecessor_ledger_bytes=predecessor + b" "
        )
    altered = before.model_copy(deep=True)
    altered.entries[envelope.publication_id].payload_sha256 = sha256_prefixed("tampered pending payload")
    with pytest.raises(ValueError, match="change only"):
        publisher._persist_batch_intent(
            tmp_path, queue, altered, prepared, envelope, predecessor_ledger_bytes=predecessor
        )
    other = tmp_path / "competitor"
    git(tmp_path, "clone", "--branch", "state/lordchrist-telegram", str(origin), str(other))
    (other / "advance").write_text("race")
    git(other, "add", "advance")
    git(other, "-c", "user.name=offline", "-c", "user.email=offline@example.test", "commit", "-m", "advance")
    git(other, "push", "origin", "HEAD:state/lordchrist-telegram")
    with pytest.raises(ValueError, match="not the exact current remote"):
        publisher._persist_batch_intent(
            tmp_path, queue, before, prepared, envelope, predecessor_ledger_bytes=predecessor
        )
    assert git(state, "rev-parse", "HEAD") == base and not (state / evidence).exists()
    assert (state / publisher.STATE_LEDGER).read_bytes() == predecessor


def test_batch_persist_intent_lost_remote_readback_requires_reconciliation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publisher, queue, before, prepared, envelope, state, _origin, evidence = _offline_pre_intent_fixture(
        tmp_path, monkeypatch
    )
    git = publisher._state_git
    predecessor = (state / publisher.STATE_LEDGER).read_bytes()
    reads = 0

    def lost_readback(root, *args):
        nonlocal reads
        if args and args[0] == "ls-remote":
            reads += 1
            if reads == 2:
                raise RuntimeError("lost intent remote readback")
        return git(root, *args)

    monkeypatch.setattr(publisher, "_state_git", lost_readback)
    with pytest.raises(RuntimeError, match="lost intent remote readback"):
        publisher._persist_batch_intent(
            tmp_path, queue, before, prepared, envelope, predecessor_ledger_bytes=predecessor
        )
    remote = git(state, "ls-remote", "origin", "refs/heads/state/lordchrist-telegram").split()[0]
    assert json.loads(git(state, "show", f"{remote}:{(evidence / 'dispatch.json').as_posix()}")) == envelope.model_dump(
        mode="json"
    )
    monkeypatch.setattr(publisher, "_state_git", git)
    with pytest.raises(ValueError, match="exact committed ledgers"):
        publisher._persist_batch_intent(
            tmp_path, queue, before, prepared, envelope, predecessor_ledger_bytes=predecessor
        )


@pytest.mark.parametrize("trigger", ["0 7 * * *", "23 7 * * *"])
@pytest.mark.parametrize("provider_result", ["success", "unknown", "not_admitted"])
def test_scheduled_batch_entrypoint_offline_runs_full_transaction_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider_result: str, trigger: str
) -> None:
    (publisher, queue, _prepared, _envelope, state, _origin, evidence), args, calendar, quality, items = (
        _offline_scheduled_batch_fixture(tmp_path, monkeypatch)
    )
    git = publisher._state_git
    monkeypatch.setenv("BATCH_TRIGGER_SCHEDULE", trigger)
    if trigger == "23 7 * * *":
        fallback_now = datetime(2026, 12, 19, 10, 25, tzinfo=MSK)
        monkeypatch.setattr(publisher, "utc_now", lambda: fallback_now)
        args["target"] = args["target"].model_copy(update={"checked_at_utc": fallback_now})
    before = _make_batch_ledger(queue)
    (state / publisher.BATCH_STATE_LEDGER).write_text(before.model_dump_json(indent=2), encoding="utf-8")
    git(state, "rm", "--", (evidence / "dispatch.json").as_posix())
    git(state, "add", "--", publisher.BATCH_STATE_LEDGER.as_posix())
    git(state, "commit", "--no-gpg-sign", "-m", "offline pending batch")
    git(state, "push", "origin", "HEAD:state/lordchrist-telegram")
    before_old = (state / publisher.STATE_LEDGER).read_bytes()
    context_items = {post.publication_id: item for post, item in zip(queue.posts, items, strict=True)}
    if provider_result == "not_admitted":
        context_items[queue.posts[0].publication_id] = dict(items[0], admitted=False)
    context = publisher.BatchReleaseContext(
        queue=queue,
        calendar=calendar,
        review_bytes=args["review_bytes"],
        items=context_items,
    )
    monkeypatch.setattr(publisher, "load_batch_release_context", lambda _root: context)
    monkeypatch.setattr(publisher, "load_v8_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "dispatch_release_and_queue", lambda _root: args["predecessor_queue"])
    monkeypatch.setattr(publisher, "target_from_provider", lambda: (args["target"], "offline"))
    monkeypatch.setenv(
        "GITHUB_WORKFLOW_REF",
        "FedorMilovanov/video-channel-manager/.github/workflows/lordchrist-quote-v6-publisher.yml@refs/heads/main",
    )

    def source_git(path, *command):
        if path == tmp_path:
            if command == ("rev-parse", "--show-toplevel"):
                return str(tmp_path)
            if command == ("rev-parse", "HEAD"):
                return args["github_sha"]
            if command == ("status", "--porcelain=v1", "--untracked-files=no"):
                return ""
            if command[:3] == ("ls-files", "-v", "--"):
                return f"H {command[3]}"
            pytest.fail(f"unexpected source git command: {command}")
        return git(path, *command)

    def github_get(url, token):
        if "/files?" in url:
            return [{"filename": publisher.BATCH_REVIEW_PATH.as_posix(), "status": "modified"}]
        return args["github_get"](url, token)

    calls = []
    _, plain, entities = publisher.make_rendered_batch(queue.posts[0])

    def provider(_client, **kwargs):
        calls.append(kwargs)
        if provider_result == "unknown":
            raise TimeoutError("offline lost response")
        return {
            "chat": {"id": -1001295216957, "username": "lordchrist", "type": "channel"},
            "text": plain,
            "entities": [entity.model_dump(mode="json") for entity in entities],
            "message_id": 99701,
        }

    monkeypatch.setattr(publisher, "_state_git", source_git)
    monkeypatch.setattr(publisher, "_api_call", provider)
    if provider_result == "not_admitted":
        with pytest.raises(QuoteBatchAdmissionError, match="not admitted"):
            publisher.run_scheduled_batch(tmp_path, github_get=github_get, github_token="fixture")
        assert not calls and not quality and not (state / evidence).exists()
        assert (state / publisher.STATE_LEDGER).read_bytes() == before_old
        return
    result = publisher.run_scheduled_batch(tmp_path, github_get=github_get, github_token="fixture")
    assert result["sent"] is (provider_result == "success")
    assert result["outcome"]["state"] == ("published" if provider_result == "success" else "unknown")
    assert len(calls) == 1 and len(quality) == 4
    assert (state / publisher.STATE_LEDGER).read_bytes() == before_old
    # A later scheduled attempt must not repeat either a verified or uncertain effect.
    monkeypatch.setenv("BATCH_TRIGGER_SCHEDULE", "23 7 * * *" if trigger == "0 7 * * *" else "0 7 * * *")
    if provider_result == "unknown":
        with pytest.raises(ValueError, match="unresolved Lordchrist provider effect"):
            publisher.run_scheduled_batch(tmp_path, github_get=github_get, github_token="fixture")
    else:
        again = publisher.run_scheduled_batch(tmp_path, github_get=github_get, github_token="fixture")
        assert not again["sent"]
    assert len(calls) == 1 and (state / evidence / "outcome.json").is_file()


def test_batch_workflow_uses_shared_lock_and_exact_slot_triggers() -> None:
    import yaml

    workflow = yaml.safe_load((ROOT / ".github/workflows/lordchrist-quote-v6-publisher.yml").read_text())
    # YAML 1.1 parses the key 'on' as True.
    schedules = [item["cron"] for item in workflow[True]["schedule"]]
    assert {"0 7 * * *", "23 7 * * *", "0 12 * * *", "23 12 * * *", "0 17 * * *", "23 17 * * *"} <= set(schedules)
    assert "github.event.schedule" in workflow["run-name"]
    jobs = workflow["jobs"]
    writer = jobs["quote-v6"]
    assert writer["concurrency"] == {
        "group": "lordchrist-telegram-publisher",
        "cancel-in-progress": False,
        "queue": "max",
    }
    batch_step = next(step for step in writer["steps"] if "scheduled-batch" in step.get("run", ""))
    assert "writer_kind == 'batch'" in batch_step["if"]
    invocation = next(step for step in writer["steps"] if step.get("id") == "invocation")
    prepare = next(step for step in writer["steps"] if step.get("id") == "prepare")
    assert "writer_kind != 'batch'" in invocation["if"] and "writer_kind != 'batch'" in prepare["if"]
    assert "pull-requests" in jobs["scheduled-admission"]["permissions"]


@pytest.mark.parametrize("status", ["candidate", "closed"])
def test_workflow_batch_admission_is_advisory_and_never_falls_back_to_v6(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    import runpy
    import yaml
    from scripts import lordchrist_quote_v6_publisher as publisher

    workflow = yaml.safe_load((ROOT / ".github/workflows/lordchrist-quote-v6-publisher.yml").read_text())
    step = next(s for s in workflow["jobs"]["scheduled-admission"]["steps"] if s.get("id") == "admission")
    script = tmp_path / "admission.py"
    script.write_text(step["run"].split("python - <<'PY'\n", 1)[1].split("\nPY", 1)[0])
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("TRIGGER_SCHEDULE", "0 12 * * *")
    monkeypatch.setattr(publisher, "utc_now", lambda: datetime(2026, 12, 19, 15, 5, tzinfo=MSK))
    monkeypatch.setattr(
        publisher,
        "preview_batch_schedule",
        lambda *_a, **_kw: {
            "status": status,
            "publication_id": "test" if status == "candidate" else None,
            "reason": "no quote planned",
            "advisory_only": True,
        },
    )
    monkeypatch.setattr(publisher, "dispatch_release_and_queue", lambda *_a: pytest.fail("unexpected V6 fallback"))
    monkeypatch.setattr(publisher, "target_from_provider", lambda: pytest.fail("unexpected Telegram call"))
    with pytest.raises(SystemExit) as exited:
        runpy.run_path(str(script))
    assert exited.value.code == 0
    text = output.read_text()
    assert f"requires_writer={str(status == 'candidate').lower()}" in text
    assert "writer_kind=batch" in text
    assert ("deadline=2026-12-19T16:00:00+03:00" in text) is (status == "candidate")


@pytest.mark.parametrize("count", [1, 2, 3])
def test_scheduled_entrypoint_one_two_and_three_slots_end_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    (publisher, queue, _prepared, _envelope, state, _origin, evidence), args, calendar, _quality, items = (
        _offline_scheduled_batch_fixture(tmp_path, monkeypatch, count=count)
    )
    git = publisher._state_git
    before = _make_batch_ledger(queue)
    (state / publisher.BATCH_STATE_LEDGER).write_text(before.model_dump_json(indent=2), encoding="utf-8")
    git(state, "rm", "--", (evidence / "dispatch.json").as_posix())
    git(state, "add", "--", publisher.BATCH_STATE_LEDGER.as_posix())
    git(state, "commit", "--no-gpg-sign", "-m", "offline pending batch")
    git(state, "push", "origin", "HEAD:state/lordchrist-telegram")
    original = (state / publisher.STATE_LEDGER).read_bytes()
    context = publisher.BatchReleaseContext(
        queue=queue,
        calendar=calendar,
        review_bytes=args["review_bytes"],
        items={post.publication_id: item for post, item in zip(queue.posts, items, strict=True)},
    )
    monkeypatch.setattr(publisher, "load_batch_release_context", lambda _root: context)
    monkeypatch.setattr(publisher, "load_v8_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "dispatch_release_and_queue", lambda _root: args["predecessor_queue"])
    monkeypatch.setenv(
        "GITHUB_WORKFLOW_REF",
        "FedorMilovanov/video-channel-manager/.github/workflows/lordchrist-quote-v6-publisher.yml@refs/heads/main",
    )

    def source_git(path, *command):
        if path == tmp_path:
            if command[:3] == ("ls-files", "-v", "--"):
                return f"H {command[3]}"
            return {
                ("rev-parse", "--show-toplevel"): str(tmp_path),
                ("rev-parse", "HEAD"): args["github_sha"],
                ("status", "--porcelain=v1", "--untracked-files=no"): "",
            }[command]
        return git(path, *command)

    def github_get(url, token):
        if "/files?" in url:
            return [{"filename": publisher.BATCH_REVIEW_PATH.as_posix(), "status": "modified"}]
        return args["github_get"](url, token)

    calls = []

    def provider(_client, **kwargs):
        index = len(calls)
        calls.append(kwargs)
        _, plain, entities = publisher.make_rendered_batch(queue.posts[index])
        return {
            "chat": {"id": -1001295216957, "username": "lordchrist", "type": "channel"},
            "text": plain,
            "entities": [entity.model_dump(mode="json") for entity in entities],
            "message_id": 99801 + index,
        }

    monkeypatch.setattr(publisher, "_state_git", source_git)
    monkeypatch.setattr(publisher, "_api_call", provider)
    for index, hour in enumerate((10, 15, 20)):
        now = datetime(2026, 12, 19, hour, 5, tzinfo=MSK)
        monkeypatch.setenv("BATCH_TRIGGER_SCHEDULE", {10: "0 7 * * *", 15: "0 12 * * *", 20: "0 17 * * *"}[hour])
        monkeypatch.setattr(publisher, "utc_now", lambda now=now: now)
        monkeypatch.setattr(
            publisher,
            "target_from_provider",
            lambda now=now: (args["target"].model_copy(update={"checked_at_utc": now}), "offline"),
        )
        monkeypatch.setenv("GITHUB_RUN_ID", str(777 + index))
        result = publisher.run_scheduled_batch(tmp_path, github_get=github_get, github_token="fixture")
        planned = hour == 20 if count == 1 else count == 3 or hour != 15
        assert result["sent"] is planned
        if not planned:
            assert "no quote planned" in result["reason"]
        prior_calls = len(calls)
        again = publisher.run_scheduled_batch(tmp_path, github_get=github_get, github_token="fixture")
        assert not again["sent"] and len(calls) == prior_calls
    assert len(calls) == count and (state / publisher.STATE_LEDGER).read_bytes() == original
    saved = QuoteBatchLedger.model_validate_json((state / publisher.BATCH_STATE_LEDGER).read_text())
    assert [saved.entries[post.publication_id].message_id for post in queue.posts] == [99801 + i for i in range(count)]


def _offline_batch_initialization_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    seed = tmp_path / "seed"
    seed.mkdir()
    (publisher, queue, _prepared, _envelope, seed_state, _origin, _evidence), args, calendar, quality, items = (
        _offline_scheduled_batch_fixture(seed, monkeypatch)
    )
    root = tmp_path / "live-simulation"
    state = root / publisher.STATE_PATH
    state.mkdir(parents=True)
    (root / "content").symlink_to(ROOT / "content", target_is_directory=True)
    origin = tmp_path / "init-offline.git"
    origin.mkdir()
    git = publisher._state_git
    git(origin, "init", "--bare")
    git(state, "init")
    git(state, "config", "user.name", "Offline fixture")
    git(state, "config", "user.email", "fixture@example.test")
    git(state, "checkout", "-b", "state/lordchrist-telegram")
    for path in (publisher.STATE_LEDGER, publisher.LEGACY_LEDGER):
        (state / path).parent.mkdir(parents=True, exist_ok=True)
        (state / path).write_bytes((seed_state / path).read_bytes())
    charnock = _write_offline_charnock_ledger(state).relative_to(state)
    git(state, "add", "--", publisher.STATE_LEDGER.as_posix(), publisher.LEGACY_LEDGER.as_posix(), charnock.as_posix())
    git(state, "commit", "--no-gpg-sign", "-m", "offline initial state")
    git(state, "remote", "add", "origin", str(origin))
    git(state, "push", "origin", "state/lordchrist-telegram")
    base = git(state, "rev-parse", "HEAD")
    context = publisher.BatchReleaseContext(
        queue=queue,
        calendar=calendar,
        review_bytes=args["review_bytes"],
        items={post.publication_id: item for post, item in zip(queue.posts, items, strict=True)},
    )
    monkeypatch.setattr(publisher, "load_batch_release_context", lambda _root: context)
    monkeypatch.setattr(publisher, "load_v8_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "dispatch_release_and_queue", lambda _root: args["predecessor_queue"])

    def verify_offline_origin(checkout):
        assert git(checkout, "remote", "get-url", "origin") == str(origin)

    from video_channel_manager import telegram_multichannel_cli

    monkeypatch.setattr(publisher, "_require_state_origin", verify_offline_origin)
    monkeypatch.setattr(telegram_multichannel_cli, "_require_state_origin", verify_offline_origin)
    for key, value in {
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_ACTOR": "FedorMilovanov",
        "GITHUB_WORKFLOW_REF": "FedorMilovanov/video-channel-manager/.github/workflows/lordchrist-quote-v6-publisher.yml@refs/heads/main",
    }.items():
        monkeypatch.setenv(key, value)

    def source_git(path, *command):
        if path == root:
            if command[:3] == ("ls-files", "-v", "--"):
                return f"H {command[3]}"
            return {
                ("rev-parse", "--show-toplevel"): str(root),
                ("rev-parse", "HEAD"): args["github_sha"],
                ("status", "--porcelain=v1", "--untracked-files=no"): "",
            }[command]
        return git(path, *command)

    def github_get(url, token):
        if "/files?" in url:
            return [{"filename": publisher.BATCH_REVIEW_PATH.as_posix(), "status": "modified"}]
        return args["github_get"](url, token)

    monkeypatch.setattr(publisher, "_state_git", source_git)
    confirm = f"INIT-BATCH:{queue.digest}:{sha256_prefixed(args['review_bytes'])}:{base}"
    return publisher, root, state, origin, queue, context, args, quality, git, github_get, confirm


def test_batch_initialization_is_one_shot_exact_no_telegram_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publisher, root, state, _origin, queue, _context, _args, quality, git, getter, confirm = (
        _offline_batch_initialization_fixture(tmp_path, monkeypatch)
    )
    predecessor = (state / publisher.STATE_LEDGER).read_bytes()
    calls = []
    monkeypatch.setattr(publisher, "_api_call", lambda *a, **kw: calls.append(kw))
    monkeypatch.setattr(publisher, "target_from_provider", lambda: pytest.fail("initialization contacted Telegram"))
    base = git(state, "rev-parse", "HEAD")
    result = publisher.initialize_batch_ledger(root, confirm=confirm, github_get=getter, github_token="offline")
    head = result["state_commit"]
    assert (
        result["initialized"]
        and head == git(state, "ls-remote", "origin", "refs/heads/state/lordchrist-telegram").split()[0]
    )
    assert git(state, "rev-list", "--parents", "-n", "1", head).split() == [head, base]
    assert git(state, "diff-tree", "--no-commit-id", "--name-only", "-r", head).splitlines() == [
        publisher.BATCH_STATE_LEDGER.as_posix()
    ]
    saved = QuoteBatchLedger.model_validate_json((state / publisher.BATCH_STATE_LEDGER).read_text())
    assert saved == _make_batch_ledger(queue) and (state / publisher.STATE_LEDGER).read_bytes() == predecessor
    assert calls == [] and len(quality) == 2
    with pytest.raises(ValueError, match="exact queue, review and protected-state confirmation"):
        publisher.initialize_batch_ledger(root, confirm=confirm, github_get=getter, github_token="offline")
    current_confirm = confirm.rsplit(":", 1)[0] + ":" + head
    with pytest.raises(ValueError, match="already exists"):
        publisher.initialize_batch_ledger(root, confirm=current_confirm, github_get=getter, github_token="offline")
    assert calls == []


@pytest.mark.parametrize("failure", ["bad_confirmation", "wrong_actor", "revoked_review", "stale_state", "dirty_state"])
def test_batch_initialization_refuses_without_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    publisher, root, state, origin, _queue, _context, args, _quality, git, getter, confirm = (
        _offline_batch_initialization_fixture(tmp_path, monkeypatch)
    )
    base = git(state, "rev-parse", "HEAD")
    calls = []
    monkeypatch.setattr(publisher, "_api_call", lambda *a, **kw: calls.append(kw))
    if failure == "bad_confirmation":
        confirm += "x"
    elif failure == "wrong_actor":
        monkeypatch.setenv("GITHUB_ACTOR", "somebody-else")
    elif failure == "revoked_review":
        original_getter = getter

        def getter(url, token):
            if "/reviews?" in url:
                return []
            return original_getter(url, token)
    elif failure == "stale_state":
        other = tmp_path / "other"
        git(tmp_path, "clone", "--branch", "state/lordchrist-telegram", str(origin), str(other))
        (other / "advance").write_text("race")
        git(other, "add", "advance")
        git(other, "-c", "user.name=offline", "-c", "user.email=offline@example.test", "commit", "-m", "advance")
        git(other, "push", "origin", "HEAD:state/lordchrist-telegram")
    else:
        (state / "untracked").write_text("unknown state")
    with pytest.raises(ValueError):
        publisher.initialize_batch_ledger(root, confirm=confirm, github_get=getter, github_token="offline")
    assert git(state, "rev-parse", "HEAD") == base
    assert not (state / publisher.BATCH_STATE_LEDGER).exists() and calls == []
    assert (state / publisher.STATE_LEDGER).read_bytes() == args["predecessor_ledger_bytes"]


def test_batch_initialization_never_recreates_deleted_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    publisher, root, state, _origin, queue, _context, args, _quality, git, getter, confirm = (
        _offline_batch_initialization_fixture(tmp_path, monkeypatch)
    )
    path = state / publisher.BATCH_STATE_LEDGER
    path.write_text(_make_batch_ledger(queue).model_dump_json(indent=2))
    git(state, "add", "--", publisher.BATCH_STATE_LEDGER.as_posix())
    git(state, "commit", "--no-gpg-sign", "-m", "previous batch state")
    git(state, "rm", "--", publisher.BATCH_STATE_LEDGER.as_posix())
    git(state, "commit", "--no-gpg-sign", "-m", "deleted state does not erase history")
    git(state, "push", "origin", "HEAD:state/lordchrist-telegram")
    head = git(state, "rev-parse", "HEAD")
    confirm = confirm.rsplit(":", 1)[0] + ":" + head
    with pytest.raises(ValueError, match="existed in protected history"):
        publisher.initialize_batch_ledger(root, confirm=confirm, github_get=getter, github_token="offline")
    assert not path.exists() and (state / publisher.STATE_LEDGER).read_bytes() == args["predecessor_ledger_bytes"]
    assert git(state, "rev-parse", "HEAD") == head


def test_batch_initialization_lost_push_readback_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    publisher, root, state, _origin, queue, _context, _args, _quality, git, getter, confirm = (
        _offline_batch_initialization_fixture(tmp_path, monkeypatch)
    )
    original = publisher._state_git
    reads = 0

    def lost_readback(path, *args):
        nonlocal reads
        if path == state and args and args[0] == "ls-remote":
            reads += 1
            if reads == 3:
                raise RuntimeError("lost initialization remote readback")
        return original(path, *args)

    monkeypatch.setattr(publisher, "_state_git", lost_readback)
    with pytest.raises(RuntimeError, match="lost initialization remote readback"):
        publisher.initialize_batch_ledger(root, confirm=confirm, github_get=getter, github_token="offline")
    remote = git(state, "ls-remote", "origin", "refs/heads/state/lordchrist-telegram").split()[0]
    saved = QuoteBatchLedger.model_validate_json(
        git(state, "show", f"{remote}:{publisher.BATCH_STATE_LEDGER.as_posix()}")
    )
    assert saved == _make_batch_ledger(queue)
    monkeypatch.setattr(publisher, "_state_git", original)
    updated_confirm = confirm.rsplit(":", 1)[0] + ":" + remote
    with pytest.raises(ValueError, match="already exists"):
        publisher.initialize_batch_ledger(root, confirm=updated_confirm, github_get=getter, github_token="offline")


def test_batch_initialize_then_scheduled_publish_is_one_offline_shared_writer_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publisher, root, state, _origin, queue, _context, args, _quality, _git, getter, confirm = (
        _offline_batch_initialization_fixture(tmp_path, monkeypatch)
    )
    predecessor = (state / publisher.STATE_LEDGER).read_bytes()
    publisher.initialize_batch_ledger(root, confirm=confirm, github_get=getter, github_token="offline")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    monkeypatch.setattr(publisher, "target_from_provider", lambda: (args["target"], "offline"))
    calls = []
    _, plain, entities = publisher.make_rendered_batch(queue.posts[0])

    def provider(_client, **kwargs):
        calls.append(kwargs)
        return {
            "chat": {"id": -1001295216957, "username": "lordchrist", "type": "channel"},
            "text": plain,
            "entities": [entity.model_dump(mode="json") for entity in entities],
            "message_id": 99871,
        }

    monkeypatch.setattr(publisher, "_api_call", provider)
    result = publisher.run_scheduled_batch(root, github_get=getter, github_token="offline")
    assert result["sent"] and result["outcome"]["message_id"] == 99871
    assert len(calls) == 1 and (state / publisher.STATE_LEDGER).read_bytes() == predecessor
    assert not publisher.run_scheduled_batch(root, github_get=getter, github_token="offline")["sent"]
    assert len(calls) == 1


def test_manual_batch_initializer_is_a_separate_action_in_the_existing_writer_job() -> None:
    import yaml

    workflow = yaml.safe_load((ROOT / ".github/workflows/lordchrist-quote-v6-publisher.yml").read_text())
    writer = workflow["jobs"]["quote-v6"]
    init = next(step for step in writer["steps"] if "initialize-batch --confirm" in step.get("run", ""))
    assert "github.event_name == 'workflow_dispatch'" in init["if"]
    assert "inputs.action == 'initialize-batch'" in init["if"]
    assert "BATCH_PUBLICATION_ID" in init["run"] and "BATCH_REASON" in init["run"]
    invocation = next(step for step in writer["steps"] if step.get("id") == "invocation")
    prepare = next(step for step in writer["steps"] if step.get("id") == "prepare")
    assert "inputs.action != 'initialize-batch'" in invocation["if"]
    assert "inputs.action != 'initialize-batch'" in prepare["if"]


def test_batch_initialization_refuses_quality_failure_before_state_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publisher, root, state, _origin, _queue, _context, _args, _quality, git, getter, confirm = (
        _offline_batch_initialization_fixture(tmp_path, monkeypatch)
    )
    base = git(state, "rev-parse", "HEAD")

    def failed_quality(**_kwargs):
        raise ValueError("exact main CI unavailable")

    monkeypatch.setattr(publisher, "require_successful_quality_run", failed_quality)
    monkeypatch.setattr(publisher, "_api_call", lambda *_a, **_kw: pytest.fail("unexpected Telegram call"))
    with pytest.raises(ValueError, match="exact main CI unavailable"):
        publisher.initialize_batch_ledger(root, confirm=confirm, github_get=getter, github_token="offline")
    assert git(state, "rev-parse", "HEAD") == base and not (state / publisher.BATCH_STATE_LEDGER).exists()


def test_real_w27_candidate_builder_is_deterministic_inert_and_preserves_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = ROOT / "content/research/lordchrist-golden-quotes-20261217/W27-successor-intake.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    old_queue, old_ledger = _make_terminal_v6_ledger()
    old_raw = old_ledger.model_dump_json(indent=2).encode()
    selected = tuple(item["research_id"] for item in data["items"] if item["research_id"] != "A02")
    queue, review = successor_cli.build_inert_candidate(
        data,
        predecessor_queue=old_queue,
        predecessor_ledger=old_ledger,
        predecessor_ledger_bytes=old_raw,
        release_id="lordchrist-quote-v7-christmas-2026",
        selected_ids=selected,
    )
    assert len(queue.posts) == len(review["items"]) == 8 and review["calendar"] is None
    assert not queue.provider_writes_authorized and not review["provider_writes_authorized"]
    for post, item, row in zip(queue.posts, data["items"], review["items"], strict=False):
        assert post.research_id == item["research_id"] == row["research_id"]
        assert post.html_text == row["html_preview"] == item["html_preview"]
        assert row["admitted"] is False and row["formal_rights_clearance"] is False
        assert row["original_collation"] == "working_review_not_independent"
        assert row["contiguous_source_span_verified"] is False
        assert row["editorial_verdict"] == "REVIEW_REQUIRED"
    ledger_path = tmp_path / "old.json"
    ledger_path.write_bytes(old_raw)
    monkeypatch.setattr(successor_cli, "active_release_and_queue", lambda _root: old_queue)
    from scripts import lordchrist_quote_v6_publisher as publisher

    monkeypatch.setattr(publisher, "_api_call", lambda *_a, **_kw: pytest.fail("unexpected provider call"))
    command = [
        "build-inert-candidate",
        "--manifest",
        str(manifest),
        "--predecessor-ledger",
        str(ledger_path),
        "--release-id",
        queue.release_id,
    ]
    for rid in selected:
        command.extend(["--item", rid])
    assert successor_cli.main(command) == 0
    actual = json.loads(capsys.readouterr().out)
    assert actual == {"queue": queue.model_dump(mode="json"), "review": review}
    assert ledger_path.read_bytes() == old_raw and list(tmp_path.iterdir()) == [ledger_path]


def test_w27_candidate_builder_rejects_promoted_or_inconsistent_inputs() -> None:
    import copy

    data = json.loads(
        (ROOT / "content/research/lordchrist-golden-quotes-20261217/W27-successor-intake.json").read_text()
    )
    old_queue, old = _make_terminal_v6_ledger()
    raw = old.model_dump_json(indent=2).encode()
    args = dict(
        predecessor_queue=old_queue,
        predecessor_ledger=old,
        predecessor_ledger_bytes=raw,
        release_id="lordchrist-quote-v7-christmas-2026",
        selected_ids=("A13", "A01"),
    )
    with pytest.raises(ValueError, match="unique IDs"):
        successor_cli.build_inert_candidate(data, **dict(args, selected_ids=("A13", "A13")))
    exact_queue, _ = successor_cli.build_inert_candidate(data, **args)
    whitespace_queue, _ = successor_cli.build_inert_candidate(data, **dict(args, predecessor_ledger_bytes=raw + b" "))
    assert exact_queue.predecessor_ledger_sha256 != whitespace_queue.predecessor_ledger_sha256
    with pytest.raises(ValueError, match="invalid predecessor ledger bytes"):
        successor_cli.build_inert_candidate(data, **dict(args, predecessor_ledger_bytes=raw + b"x"))
    promoted = copy.deepcopy(data)
    promoted["items"][0]["provider_writes_authorized"] = True
    with pytest.raises(ValueError, match="non-inert"):
        successor_cli.build_inert_candidate(promoted, **args)
    altered = copy.deepcopy(data)
    altered["items"][0]["russian_translation"] += " изменение"
    with pytest.raises(ValueError, match="translation_sha256 mismatch"):
        successor_cli.build_inert_candidate(altered, **args)
    not_terminal = old.model_copy(deep=True)
    first = next(iter(not_terminal.entries.values()))
    not_terminal.entries[first.publication_id] = LedgerEntry(
        publication_id=first.publication_id, payload_sha256=first.payload_sha256
    )
    with pytest.raises(ValueError, match="not terminal"):
        successor_cli.build_inert_candidate(
            data,
            **dict(
                args,
                predecessor_ledger=not_terminal,
                predecessor_ledger_bytes=not_terminal.model_dump_json(indent=2).encode(),
            ),
        )


def test_editorial_candidate_adapter_builds_inert_exact_twelve_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base = ROOT / "content/research/lordchrist-golden-quotes-20261217"
    folder = base / "christmas-first-edition-review"
    editorial = json.loads((folder / "review-manifest.json").read_text())
    observations = json.loads((folder / "additional-source-observations.json").read_text())
    w27 = json.loads((base / "W27-successor-intake.json").read_text())
    old_queue, old_ledger = _make_terminal_v6_ledger()
    raw = old_ledger.model_dump_json(indent=2).encode()
    args = dict(
        predecessor_queue=old_queue,
        predecessor_ledger=old_ledger,
        predecessor_ledger_bytes=raw,
        release_id="lordchrist-quote-v7-christmas-review",
    )
    queue, review = successor_cli.build_editorial_inert_candidate(editorial, observations, w27, **args)
    assert len(queue.posts) == len(review["items"]) == 12
    assert [post.research_id for post in queue.posts] == [card["id"] for card in editorial["cards"]]
    assert review["calendar"] is None and review["release_authorized"] is False
    assert all(row["admitted"] is False and row["formal_rights_clearance"] is False for row in review["items"])
    assert all(row["open_gates"] for row in review["items"])
    old_file = tmp_path / "old.json"
    old_file.write_bytes(raw)
    monkeypatch.setattr(successor_cli, "active_release_and_queue", lambda _root: old_queue)
    from scripts import lordchrist_quote_v6_publisher as publisher

    monkeypatch.setattr(publisher, "_api_call", lambda *_a, **_kw: pytest.fail("unexpected provider call"))
    assert (
        successor_cli.main(
            [
                "build-editorial-inert-candidate",
                "--editorial",
                str(folder / "review-manifest.json"),
                "--observations",
                str(folder / "additional-source-observations.json"),
                "--w27",
                str(base / "W27-successor-intake.json"),
                "--predecessor-ledger",
                str(old_file),
                "--release-id",
                queue.release_id,
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out) == {"queue": queue.model_dump(mode="json"), "review": review}
    assert old_file.read_bytes() == raw and list(tmp_path.iterdir()) == [old_file]


def test_editorial_adapter_rejects_drift_promotion_and_incomplete_predecessor() -> None:
    import copy

    base = ROOT / "content/research/lordchrist-golden-quotes-20261217"
    folder = base / "christmas-first-edition-review"
    editorial = json.loads((folder / "review-manifest.json").read_text())
    observations = json.loads((folder / "additional-source-observations.json").read_text())
    w27 = json.loads((base / "W27-successor-intake.json").read_text())
    old_queue, old = _make_terminal_v6_ledger()
    raw = old.model_dump_json(indent=2).encode()
    args = dict(
        predecessor_queue=old_queue,
        predecessor_ledger=old,
        predecessor_ledger_bytes=raw,
        release_id="lordchrist-quote-v7-christmas-review",
    )
    bad = copy.deepcopy(editorial)
    bad["cards"][0]["telegram_html_proposed"] += " changed"
    with pytest.raises(ValueError, match="evidence does not bind"):
        successor_cli.build_editorial_inert_candidate(bad, observations, w27, **args)
    bad = copy.deepcopy(editorial)
    bad["cards"][0]["ready_for_upload"] = True
    with pytest.raises(ValueError, match="non-inert"):
        successor_cli.build_editorial_inert_candidate(bad, observations, w27, **args)
    bad = copy.deepcopy(editorial)
    bad["calendar"][0]["id"] = bad["calendar"][1]["id"]
    with pytest.raises(ValueError, match="calendar order"):
        successor_cli.build_editorial_inert_candidate(bad, observations, w27, **args)
    bad = copy.deepcopy(observations)
    bad["entries"][0]["source_span"] += " changed"
    with pytest.raises(ValueError, match="source span mismatch"):
        successor_cli.build_editorial_inert_candidate(editorial, bad, w27, **args)
    bad = copy.deepcopy(observations)
    bad["entries"][0]["formal_rights_clearance"] = True
    with pytest.raises(ValueError, match="not inert"):
        successor_cli.build_editorial_inert_candidate(editorial, bad, w27, **args)
    bad = copy.deepcopy(w27)
    bad["items"][0]["provider_writes_authorized"] = True
    with pytest.raises(ValueError, match="non-inert"):
        successor_cli.build_editorial_inert_candidate(editorial, observations, bad, **args)
    incomplete = old.model_copy(deep=True)
    first = next(iter(incomplete.entries.values()))
    incomplete.entries[first.publication_id] = LedgerEntry(
        publication_id=first.publication_id, payload_sha256=first.payload_sha256
    )
    with pytest.raises(ValueError, match="not terminal"):
        successor_cli.build_editorial_inert_candidate(
            editorial,
            observations,
            w27,
            **dict(
                args,
                predecessor_ledger=incomplete,
                predecessor_ledger_bytes=incomplete.model_dump_json(indent=2).encode(),
            ),
        )


def test_editorial_adapter_accepts_two_and_three_slots_and_rejects_bad_days() -> None:
    import copy

    base = ROOT / "content/research/lordchrist-golden-quotes-20261217"
    folder = base / "christmas-first-edition-review"
    editorial = json.loads((folder / "review-manifest.json").read_text())
    observations = json.loads((folder / "additional-source-observations.json").read_text())
    w27 = json.loads((base / "W27-successor-intake.json").read_text())
    a02 = next(item for item in w27["items"] if item["research_id"] == "A02")
    # Test-only slot, not an editorial recommendation or activation.
    card = {
        "id": "A02",
        "author": a02["author"],
        "work": a02["work"],
        "source_url": a02["source_url"],
        "source_locator": a02["source_locator"],
        "russian_working_text": a02["russian_translation"],
        "telegram_html_proposed": a02["html_preview"],
        "translation_sha256": a02["translation_sha256"],
        "html_sha256": a02["html_preview_sha256"],
        "ready_for_upload": False,
        "open_gates": ["not approved"],
    }
    three = copy.deepcopy(editorial)
    three["cards"].insert(1, card)
    three["reserve"].remove("A02")
    three["calendar"].insert(1, {"day": 1, "slot": "день", "time_moscow": "15:00", "id": "A02"})
    old_queue, old = _make_terminal_v6_ledger()
    raw = old.model_dump_json(indent=2).encode()
    args = dict(
        predecessor_queue=old_queue,
        predecessor_ledger=old,
        predecessor_ledger_bytes=raw,
        release_id="lordchrist-quote-v7-three-slot-test",
    )
    queue, review = successor_cli.build_editorial_inert_candidate(three, observations, w27, **args)
    assert len(queue.posts) == 13 and queue.posts[1].research_id == "A02"
    assert review["calendar"] is None and review["release_authorized"] is False
    # Calendar times, ordering and 2-3/day are validated, but the adapter cannot
    # decide editorially whether a third card adds a distinct thought.
    for change in ("wrong_time", "morning_missing", "duplicate_midday", "day_gap", "bool_day"):
        bad = copy.deepcopy(three)
        if change == "wrong_time":
            bad["calendar"][1]["time_moscow"] = "14:00"
        elif change == "morning_missing":
            bad["calendar"][0]["slot"] = "день"
        elif change == "duplicate_midday":
            bad["calendar"][2]["slot"] = "день"
            bad["calendar"][2]["time_moscow"] = "15:00"
        elif change == "day_gap":
            bad["calendar"][3]["day"] = 3
        else:
            bad["calendar"][0]["day"] = True
        with pytest.raises(ValueError, match="editorial"):
            successor_cli.build_editorial_inert_candidate(bad, observations, w27, **args)


def test_alternative_editorial_package_offline_rejects_unbound_or_promoted_cards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import copy

    base = ROOT / "content/research/lordchrist-golden-quotes-20261217"
    folder = base / "christmas-first-edition-review/vcm-alternative-inert"
    editorial = json.loads((folder / "editorial.json").read_text())
    observations = json.loads((folder / "observations.json").read_text())
    w27 = json.loads((base / "W27-successor-intake.json").read_text())
    saved = QuoteBatchQueue.model_validate_json((folder / "queue.json").read_text())
    old_queue, old_ledger = _make_terminal_v6_ledger()
    raw = old_ledger.model_dump_json(indent=2).encode()
    args = dict(
        predecessor_queue=old_queue,
        predecessor_ledger=old_ledger,
        predecessor_ledger_bytes=raw,
        release_id=saved.release_id,
    )
    queue, review = successor_cli.build_editorial_inert_candidate(editorial, observations, w27, **args)
    assert queue.posts == saved.posts
    assert review["calendar"] is None and review["provider_writes_authorized"] is False
    assert all(item["admitted"] is False for item in review["items"])
    assert [queue.posts[i].research_id for i in (0, 4)] == ["A02", "A09"]

    altered = copy.deepcopy(editorial)
    altered["cards"][4]["russian_working_text"] += " изменено"
    with pytest.raises(ValueError, match="evidence does not bind"):
        successor_cli.build_editorial_inert_candidate(altered, observations, w27, **args)
    altered = copy.deepcopy(observations)
    a09 = next(item for item in altered["entries"] if item["id"] == "A09")
    a09["source_span"] += " changed"
    with pytest.raises(ValueError, match="source span mismatch"):
        successor_cli.build_editorial_inert_candidate(editorial, altered, w27, **args)
    altered = copy.deepcopy(observations)
    a09 = next(item for item in altered["entries"] if item["id"] == "A09")
    a09["admitted"] = True
    with pytest.raises(ValueError, match="source observation is not inert"):
        successor_cli.build_editorial_inert_candidate(editorial, altered, w27, **args)
    altered = copy.deepcopy(editorial)
    altered["cards"][0]["ready_for_upload"] = True
    with pytest.raises(ValueError, match="non-inert"):
        successor_cli.build_editorial_inert_candidate(altered, observations, w27, **args)
    altered = copy.deepcopy(editorial)
    altered["reserve"].append("A02")
    with pytest.raises(ValueError, match="reserve conflicts"):
        successor_cli.build_editorial_inert_candidate(altered, observations, w27, **args)

    old_file = tmp_path / "predecessor.json"
    old_file.write_bytes(raw)
    monkeypatch.setattr(successor_cli, "active_release_and_queue", lambda _root: old_queue)
    from scripts import lordchrist_quote_v6_publisher as publisher

    monkeypatch.setattr(publisher, "_api_call", lambda *_a, **_kw: pytest.fail("unexpected provider call"))
    assert (
        successor_cli.main(
            [
                "build-editorial-inert-candidate",
                "--editorial",
                str(folder / "editorial.json"),
                "--observations",
                str(folder / "observations.json"),
                "--w27",
                str(base / "W27-successor-intake.json"),
                "--predecessor-ledger",
                str(old_file),
                "--release-id",
                saved.release_id,
            ]
        )
        == 0
    )
    actual = json.loads(capsys.readouterr().out)
    assert actual == {"queue": queue.model_dump(mode="json"), "review": review}
    assert old_file.read_bytes() == raw and list(tmp_path.iterdir()) == [old_file]


@pytest.mark.parametrize("trigger", ["", "untrusted", "* * * * *"])
def test_scheduled_batch_wrong_trigger_stops_before_any_claim_or_provider_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, trigger: str
) -> None:
    (publisher, queue, ledger, envelope, state, _origin, evidence), args, calendar, quality, _items = (
        _offline_scheduled_batch_fixture(tmp_path, monkeypatch)
    )
    before = publisher._state_git(state, "rev-parse", "HEAD")
    before_predecessor = (state / publisher.STATE_LEDGER).read_bytes()
    monkeypatch.setenv("BATCH_TRIGGER_SCHEDULE", trigger)
    monkeypatch.setattr(publisher, "_api_call", lambda *_a, **_kw: pytest.fail("unexpected provider call"))
    with pytest.raises(ValueError, match="trigger does not match"):
        publisher._send_committed_batch(
            tmp_path,
            queue,
            ledger,
            envelope,
            calendar=calendar,
            predecessor_queue=args["predecessor_queue"],
            predecessor_ledger=args["predecessor_ledger"],
            predecessor_ledger_bytes=args["predecessor_ledger_bytes"],
            item=args["item"],
            review_path=args["review_path"],
            review_bytes=args["review_bytes"],
            github_get=args["github_get"],
            github_token=args["github_token"],
        )
    assert quality == [] and not (state / evidence / "claim.json").exists()
    assert publisher._state_git(state, "rev-parse", "HEAD") == before
    assert (state / publisher.STATE_LEDGER).read_bytes() == before_predecessor


def test_scheduled_batch_late_window_stops_before_claim_or_provider_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (publisher, queue, ledger, envelope, state, _origin, evidence), args, calendar, quality, _items = (
        _offline_scheduled_batch_fixture(tmp_path, monkeypatch)
    )
    before = publisher._state_git(state, "rev-parse", "HEAD")
    monkeypatch.setattr(publisher, "utc_now", lambda: datetime(2026, 12, 19, 11, 0, tzinfo=MSK))
    monkeypatch.setattr(publisher, "_api_call", lambda *_a, **_kw: pytest.fail("unexpected provider call"))
    with pytest.raises(ValueError, match="planned strict-next item"):
        publisher._send_committed_batch(
            tmp_path,
            queue,
            ledger,
            envelope,
            calendar=calendar,
            predecessor_queue=args["predecessor_queue"],
            predecessor_ledger=args["predecessor_ledger"],
            predecessor_ledger_bytes=args["predecessor_ledger_bytes"],
            item=args["item"],
            review_path=args["review_path"],
            review_bytes=args["review_bytes"],
            github_get=args["github_get"],
            github_token=args["github_token"],
        )
    assert quality == [] and not (state / evidence / "claim.json").exists()
    assert publisher._state_git(state, "rev-parse", "HEAD") == before


@pytest.mark.parametrize("trigger", ["", "untrusted", "* * * * *"])
def test_workflow_admission_wrong_trigger_never_selects_another_slot_or_legacy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, trigger: str
) -> None:
    import runpy
    import yaml
    from scripts import lordchrist_quote_v6_publisher as publisher

    workflow = yaml.safe_load((ROOT / ".github/workflows/lordchrist-quote-v6-publisher.yml").read_text())
    step = next(s for s in workflow["jobs"]["scheduled-admission"]["steps"] if s.get("id") == "admission")
    script = tmp_path / "admission.py"
    script.write_text(step["run"].split("python - <<'PY'\n", 1)[1].split("\nPY", 1)[0])
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("TRIGGER_SCHEDULE", trigger)
    monkeypatch.setattr(publisher, "utc_now", lambda: datetime(2026, 12, 19, 15, 5, tzinfo=MSK))
    monkeypatch.setattr(publisher, "preview_batch_schedule", lambda *_a, **_kw: {"status": "candidate"})
    monkeypatch.setattr(publisher, "dispatch_release_and_queue", lambda *_a: pytest.fail("unexpected V6 fallback"))
    with pytest.raises(SystemExit) as exited:
        runpy.run_path(str(script))
    assert exited.value.code == 0
    assert output.read_text().splitlines() == ["requires_writer=false", "writer_kind=batch"]


@pytest.mark.parametrize("trigger", ["", "untrusted", "* * * * *"])
def test_scheduled_batch_entrypoint_rejects_foreign_trigger_before_preflight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, trigger: str
) -> None:
    (publisher, _queue, _ledger, _envelope, state, _origin, _evidence), args, _calendar, _quality, _items = (
        _offline_scheduled_batch_fixture(tmp_path, monkeypatch)
    )
    git = publisher._state_git
    before = git(state, "rev-parse", "HEAD")
    predecessor = (state / publisher.STATE_LEDGER).read_bytes()
    monkeypatch.setenv("BATCH_TRIGGER_SCHEDULE", trigger)
    monkeypatch.setenv(
        "GITHUB_WORKFLOW_REF",
        "FedorMilovanov/video-channel-manager/.github/workflows/lordchrist-quote-v6-publisher.yml@refs/heads/main",
    )

    def source_git(path, *command):
        if path == tmp_path:
            return {
                ("rev-parse", "--show-toplevel"): str(tmp_path),
                ("rev-parse", "HEAD"): args["github_sha"],
                ("status", "--porcelain=v1", "--untracked-files=no"): "",
            }[command]
        return git(path, *command)

    monkeypatch.setattr(publisher, "_state_git", source_git)
    monkeypatch.setattr(publisher, "load_batch_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "load_v8_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "load_v9_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "load_v10_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "load_v11_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "load_v12_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "load_v13_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "preview_batch_schedule", lambda *_a, **_kw: pytest.fail("unexpected state read"))
    monkeypatch.setattr(publisher, "target_from_provider", lambda: pytest.fail("unexpected provider read"))
    result = publisher.run_scheduled_batch(
        tmp_path, github_get=lambda *_a: pytest.fail("unexpected GitHub read"), github_token="offline"
    )
    assert result == {
        "sent": False,
        "status": "closed",
        "reason": "trigger does not match the canonical workflow schedule",
    }
    assert git(state, "rev-parse", "HEAD") == before
    assert (state / publisher.STATE_LEDGER).read_bytes() == predecessor


def test_canonical_batch_schedule_crons_match_workflow_and_accept_delayed_cron(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import yaml

    from video_channel_manager.lordchrist_quote_batch import CANONICAL_BATCH_SCHEDULE_CRONS

    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/lordchrist-quote-v6-publisher.yml").read_text(encoding="utf-8")
    )
    triggers = workflow.get("on", workflow.get(True))
    declared_crons = {entry["cron"] for entry in triggers["schedule"]}
    assert declared_crons == CANONICAL_BATCH_SCHEDULE_CRONS

    # Delayed canonical crons arriving during an open evening slot proceed to
    # live slot/selection eligibility instead of failing on trigger string mismatch.
    (publisher, _queue, _ledger, _envelope, _state, _origin, _evidence), args, _calendar, _quality, _items = (
        _offline_scheduled_batch_fixture(tmp_path, monkeypatch)
    )
    git = publisher._state_git
    monkeypatch.setenv("BATCH_TRIGGER_SCHEDULE", "0 12 * * *")
    monkeypatch.setenv(
        "GITHUB_WORKFLOW_REF",
        "FedorMilovanov/video-channel-manager/.github/workflows/lordchrist-quote-v6-publisher.yml@refs/heads/main",
    )

    def source_git(path, *command):
        if path == tmp_path:
            return {
                ("rev-parse", "--show-toplevel"): str(tmp_path),
                ("rev-parse", "HEAD"): args["github_sha"],
                ("status", "--porcelain=v1", "--untracked-files=no"): "",
            }[command]
        return git(path, *command)

    monkeypatch.setattr(publisher, "_state_git", source_git)
    monkeypatch.setattr(publisher, "load_batch_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "load_v8_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "load_v9_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "load_v10_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "load_v11_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "load_v12_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "load_v13_release_context", lambda _root: None)
    monkeypatch.setattr(publisher, "preview_batch_schedule", lambda *_a, **_kw: {"status": "inactive", "reason": "ok"})
    result = publisher.run_scheduled_batch(
        tmp_path, github_get=lambda *_a: pytest.fail("unexpected GitHub read"), github_token="offline"
    )
    assert result == {"sent": False, "status": "inactive", "reason": "ok"}


def test_batch_window_closes_after_claim_no_provider_or_replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (publisher, queue, ledger, envelope, state, _origin, evidence), args, calendar, _quality, _items = (
        _offline_scheduled_batch_fixture(tmp_path, monkeypatch)
    )
    before_predecessor = (state / publisher.STATE_LEDGER).read_bytes()
    original_consume = publisher._consume_batch_intent
    calls = []

    def claim_then_close(*positional, **keyword):
        result = original_consume(*positional, **keyword)
        monkeypatch.setattr(publisher, "utc_now", lambda: datetime(2026, 12, 19, 11, 0, tzinfo=MSK))
        return result

    monkeypatch.setattr(publisher, "_consume_batch_intent", claim_then_close)
    monkeypatch.setattr(publisher, "_api_call", lambda *_a, **_kw: calls.append("unexpected"))
    kwargs = dict(
        calendar=calendar,
        predecessor_queue=args["predecessor_queue"],
        predecessor_ledger=args["predecessor_ledger"],
        predecessor_ledger_bytes=args["predecessor_ledger_bytes"],
        item=args["item"],
        review_path=args["review_path"],
        review_bytes=args["review_bytes"],
        github_get=args["github_get"],
        github_token=args["github_token"],
    )
    with pytest.raises(ValueError, match="planned strict-next item"):
        publisher._send_committed_batch(tmp_path, queue, ledger, envelope, **kwargs)
    assert calls == [] and (state / evidence / "claim.json").is_file()
    assert not (state / evidence / "outcome.json").exists()
    assert (state / publisher.STATE_LEDGER).read_bytes() == before_predecessor
    monkeypatch.setattr(publisher, "utc_now", lambda: datetime(2026, 12, 19, 10, 5, 5, tzinfo=MSK))
    with pytest.raises(ValueError, match="already has a claim"):
        publisher._send_committed_batch(tmp_path, queue, ledger, envelope, **kwargs)
    assert calls == []


@pytest.mark.parametrize(
    ("slots", "missed", "probe"),
    [
        ([(19, "morning"), (19, "evening"), (20, "morning"), (20, "evening")], 0, 1),
        ([(19, "morning"), (19, "evening"), (20, "morning"), (20, "evening")], 1, 2),
        ([(19, "morning"), (19, "midday"), (19, "evening"), (20, "morning"), (20, "evening")], 1, 2),
        ([(19, "morning"), (19, "midday"), (19, "evening"), (20, "morning"), (20, "evening")], 2, 3),
    ],
)
def test_missed_planned_slot_never_catches_up_on_a_later_slot_or_day(slots, missed, probe) -> None:
    from datetime import date

    old_queue, old_ledger = _make_terminal_v6_ledger()
    raw = old_ledger.model_dump_json(indent=2).encode()
    original_predecessor = old_ledger.model_dump_json()
    queue = QuoteBatchQueue.model_validate(
        {
            **_make_batch_queue(len(slots)).model_dump(mode="json"),
            "predecessor_queue_digest": old_queue.digest,
            "predecessor_ledger_sha256": sha256_prefixed(raw),
        }
    )
    ledger = _make_batch_ledger(queue)
    calendar = QuoteBatchCalendar(
        schema_name="video-channel-manager.lordchrist-quote-batch-calendar",
        schema_version=1,
        release_id=queue.release_id,
        queue_digest=queue.digest,
        slots=tuple(
            QuoteBatchCalendarSlot(scheduled_on=date(2026, 12, day), slot=slot, publication_id=post.publication_id)
            for (day, slot), post in zip(slots, queue.posts, strict=True)
        ),
    )
    hours = {"morning": 10, "midday": 15, "evening": 20}
    for index in range(missed):
        day, slot = slots[index]
        post = queue.posts[index]
        entry = _published_entry(
            post.publication_id,
            when_utc=datetime(2026, 12, day, hours[slot], 5, tzinfo=MSK),
            slot=slot,
            message_id=31000 + index,
        )
        entry.payload_sha256 = post.payload_sha256
        ledger.entries[post.publication_id] = entry
    before = ledger.model_dump_json()
    day, slot = slots[probe]
    result = preview_planned_batch_next(
        calendar,
        queue,
        ledger,
        predecessor_queue=old_queue,
        predecessor_ledger=old_ledger,
        predecessor_ledger_bytes=raw,
        now=datetime(2026, 12, day, hours[slot], 5, tzinfo=MSK),
    )
    assert result.publication_id is None and "without catch-up" in result.reason
    assert ledger.entries[queue.posts[missed].publication_id].state == "pending"
    assert ledger.model_dump_json() == before
    assert old_ledger.model_dump_json() == original_predecessor


@pytest.mark.parametrize(
    ("trigger", "hour"),
    [
        ("23 7 * * *", 10),
        ("23 12 * * *", 15),
        ("23 17 * * *", 20),
        ("31 23 * * *", 10),
        ("19 0 * * *", 10),
        ("31 9 * * *", 20),
        ("47 10 * * *", 20),
    ],
)
def test_backup_trigger_admits_only_its_open_batch_slot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, trigger: str, hour: int
) -> None:
    import runpy
    import yaml
    from scripts import lordchrist_quote_v6_publisher as publisher

    workflow = yaml.safe_load((ROOT / ".github/workflows/lordchrist-quote-v6-publisher.yml").read_text())
    step = next(s for s in workflow["jobs"]["scheduled-admission"]["steps"] if s.get("id") == "admission")
    script = tmp_path / "admission.py"
    script.write_text(step["run"].split("python - <<'PY'\n", 1)[1].split("\nPY", 1)[0])
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("TRIGGER_SCHEDULE", trigger)
    monkeypatch.setattr(publisher, "utc_now", lambda: datetime(2026, 12, 19, hour, 25, tzinfo=MSK))
    monkeypatch.setattr(publisher, "preview_batch_schedule", lambda *_a, **_kw: {"status": "candidate"})
    monkeypatch.setattr(publisher, "dispatch_release_and_queue", lambda *_a: pytest.fail("unexpected V6 fallback"))
    with pytest.raises(SystemExit) as exited:
        runpy.run_path(str(script))
    assert exited.value.code == 0
    assert output.read_text().splitlines() == [
        "requires_writer=true",
        "writer_kind=batch",
        f"deadline=2026-12-19T{hour + 1:02d}:00:00+03:00",
    ]


@pytest.mark.parametrize(
    "trigger", ["23 12 * * *", "0 17 * * *", "23 17 * * *", "31 23 * * *", "19 0 * * *", "31 9 * * *", "47 10 * * *"]
)
def test_new_batch_only_triggers_do_not_activate_legacy_v6(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, trigger: str
) -> None:
    import runpy
    import yaml
    from scripts import lordchrist_quote_v6_publisher as publisher

    workflow = yaml.safe_load((ROOT / ".github/workflows/lordchrist-quote-v6-publisher.yml").read_text())
    step = next(s for s in workflow["jobs"]["scheduled-admission"]["steps"] if s.get("id") == "admission")
    script = tmp_path / "admission.py"
    script.write_text(step["run"].split("python - <<'PY'\n", 1)[1].split("\nPY", 1)[0])
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("TRIGGER_SCHEDULE", trigger)
    monkeypatch.setattr(publisher, "preview_batch_schedule", lambda *_a, **_kw: {"status": "inactive"})
    monkeypatch.setattr(publisher, "dispatch_release_and_queue", lambda *_a: pytest.fail("unexpected V6 fallback"))
    with pytest.raises(SystemExit) as exited:
        runpy.run_path(str(script))
    assert exited.value.code == 0
    assert output.read_text().splitlines() == ["requires_writer=false"]


@pytest.mark.parametrize(
    "receipt",
    [
        {"state": "claimed", "provider_effect": "may_exist_until_reconciled"},
        {"state": "unknown", "provider_effect": "may_exist_until_reconciled"},
        {"state": "sent", "provider_effect": "verified_by_api"},
        {"state": "verified", "provider_effect": "unknown"},
        None,
        "malformed",
        {},
    ],
)
def test_unresolved_charnock_reissue_blocks_quote_before_claim_or_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, receipt: object
) -> None:
    (publisher, queue, ledger, envelope, state, _origin, evidence), args, calendar, _quality, _items = (
        _offline_scheduled_batch_fixture(tmp_path, monkeypatch)
    )
    path = _write_offline_charnock_ledger(state)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["entries"]["lordchrist-telegraph-charnock-09"]["scheduled_reissue"] = receipt
    path.write_text(json.dumps(data), encoding="utf-8")
    git = publisher._state_git
    git(state, "add", "--", path.relative_to(state).as_posix())
    git(state, "commit", "--no-gpg-sign", "-m", "offline unresolved Charnock")
    git(state, "push", "origin", "HEAD:state/lordchrist-telegram")
    before = git(state, "rev-parse", "HEAD")
    predecessor = (state / publisher.STATE_LEDGER).read_bytes()
    calls: list[str] = []
    monkeypatch.setattr(publisher, "_api_call", lambda *_a, **_kw: calls.append("provider"))
    with pytest.raises(ValueError, match="Charnock reissue"):
        publisher._send_committed_batch(
            tmp_path,
            queue,
            ledger,
            envelope,
            calendar=calendar,
            predecessor_queue=args["predecessor_queue"],
            predecessor_ledger=args["predecessor_ledger"],
            predecessor_ledger_bytes=args["predecessor_ledger_bytes"],
            item=args["item"],
            review_path=args["review_path"],
            review_bytes=args["review_bytes"],
            github_get=args["github_get"],
            github_token=args["github_token"],
        )
    assert calls == [] and not (state / evidence / "claim.json").exists()
    assert git(state, "rev-parse", "HEAD") == before
    assert (state / publisher.STATE_LEDGER).read_bytes() == predecessor


def test_charnock_reissue_guard_fails_closed_without_valid_exact_state(tmp_path: Path) -> None:
    from scripts.lordchrist_quote_v6_publisher import require_resolved_charnock_reissues

    with pytest.raises(ValueError, match="missing"):
        require_resolved_charnock_reissues(tmp_path)
    path = _write_offline_charnock_ledger(tmp_path)
    require_resolved_charnock_reissues(tmp_path)
    initial = json.loads(path.read_text(encoding="utf-8"))
    for field, invalid in (("schema_version", True), ("project_key", "wrong"), ("entries", {})):
        path.write_text(json.dumps(dict(initial, **{field: invalid})), encoding="utf-8")
        with pytest.raises(ValueError, match="identity or entries"):
            require_resolved_charnock_reissues(tmp_path)
    broken = json.loads(json.dumps(initial))
    broken["entries"]["lordchrist-telegraph-charnock-09"]["scheduled_reissue"]["new_message_id"] = True
    path.write_text(json.dumps(broken), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid verified"):
        require_resolved_charnock_reissues(tmp_path)
    path.write_text('{"entries":{},"entries":{}}', encoding="utf-8")
    with pytest.raises(ValueError, match="invalid Charnock"):
        require_resolved_charnock_reissues(tmp_path)
    path.unlink()
    path.symlink_to(tmp_path / "missing")
    with pytest.raises(ValueError, match="redirected"):
        require_resolved_charnock_reissues(tmp_path)


def test_charnock_barrier_after_claim_prevents_provider_and_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (publisher, queue, ledger, envelope, state, _origin, evidence), args, calendar, _quality, _items = (
        _offline_scheduled_batch_fixture(tmp_path, monkeypatch)
    )
    original_guard = publisher.require_resolved_charnock_reissues
    checks: list[int] = []

    def blocked_after_claim(state_root):
        checks.append(1)
        if len(checks) == 2:
            raise ValueError("simulated unresolved Charnock reissue")
        return original_guard(state_root)

    calls: list[str] = []
    monkeypatch.setattr(publisher, "require_resolved_charnock_reissues", blocked_after_claim)
    monkeypatch.setattr(publisher, "_api_call", lambda *_a, **_kw: calls.append("provider"))
    kwargs = dict(
        calendar=calendar,
        predecessor_queue=args["predecessor_queue"],
        predecessor_ledger=args["predecessor_ledger"],
        predecessor_ledger_bytes=args["predecessor_ledger_bytes"],
        item=args["item"],
        review_path=args["review_path"],
        review_bytes=args["review_bytes"],
        github_get=args["github_get"],
        github_token=args["github_token"],
    )
    with pytest.raises(ValueError, match="unresolved Charnock"):
        publisher._send_committed_batch(tmp_path, queue, ledger, envelope, **kwargs)
    assert len(checks) == 2 and calls == []
    assert (state / evidence / "claim.json").is_file() and not (state / evidence / "outcome.json").exists()
    with pytest.raises(ValueError, match="already has a claim"):
        publisher._send_committed_batch(tmp_path, queue, ledger, envelope, **kwargs)
    assert calls == []


@pytest.mark.parametrize("provider_result", ["success", "unknown"])
def test_scheduled_auto_initializes_then_sends_exactly_once_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider_result: str
) -> None:
    publisher, root, state, _origin, queue, _context, args, _quality, git, getter, _confirm = (
        _offline_batch_initialization_fixture(tmp_path, monkeypatch)
    )
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    monkeypatch.setattr(publisher, "target_from_provider", lambda: (args["target"], "offline"))
    before_old = (state / publisher.STATE_LEDGER).read_bytes()
    base = git(state, "rev-parse", "HEAD")
    calls: list[str] = []
    _, plain, entities = publisher.make_rendered_batch(queue.posts[0])

    def provider(_client, **kwargs):
        calls.append(kwargs["method"])
        if provider_result == "unknown":
            raise TimeoutError("offline response lost")
        return {
            "chat": {"id": -1001295216957, "username": "lordchrist", "type": "channel"},
            "text": plain,
            "entities": [entity.model_dump(mode="json") for entity in entities],
            "message_id": 99881,
        }

    monkeypatch.setattr(publisher, "_api_call", provider)
    hint = publisher.preview_batch_schedule(root, now=args["now"], github_get=getter, github_token="fixture")
    assert hint["status"] == "candidate" and hint["needs_initialization"] is True
    assert not (state / publisher.BATCH_STATE_LEDGER).exists()
    result = publisher.run_scheduled_batch(root, github_get=getter, github_token="fixture")
    assert result["outcome"]["state"] == ("published" if provider_result == "success" else "unknown")
    assert result["sent"] is (provider_result == "success")
    assert calls == ["sendMessage"] and (state / publisher.STATE_LEDGER).read_bytes() == before_old
    assert git(state, "rev-parse", "HEAD") != base
    if provider_result == "unknown":
        with pytest.raises(ValueError, match="unresolved Lordchrist provider effect"):
            publisher.run_scheduled_batch(root, github_get=getter, github_token="fixture")
    else:
        assert not publisher.run_scheduled_batch(root, github_get=getter, github_token="fixture")["sent"]
    assert calls == ["sendMessage"]


@pytest.mark.parametrize("failure", ["wrong_trigger", "expired", "unknown_charnock", "target_error", "revoked"])
def test_scheduled_auto_initialization_failure_never_writes_or_sends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    publisher, root, state, _origin, _queue, _context, args, _quality, git, getter, _confirm = (
        _offline_batch_initialization_fixture(tmp_path, monkeypatch)
    )
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    monkeypatch.setattr(publisher, "target_from_provider", lambda: (args["target"], "offline"))
    if failure == "wrong_trigger":
        monkeypatch.setenv("BATCH_TRIGGER_SCHEDULE", "* * * * *")
    elif failure == "expired":
        monkeypatch.setattr(publisher, "utc_now", lambda: datetime(2026, 12, 19, 11, 0, tzinfo=MSK))
    elif failure == "unknown_charnock":
        path = _write_offline_charnock_ledger(state)
        data = json.loads(path.read_text(encoding="utf-8"))
        data["entries"]["lordchrist-telegraph-charnock-09"]["scheduled_reissue"] = {
            "state": "unknown",
            "provider_effect": "may_exist_until_reconciled",
        }
        path.write_text(json.dumps(data), encoding="utf-8")
        git(state, "add", "--", path.relative_to(state).as_posix())
        git(state, "commit", "--no-gpg-sign", "-m", "offline uncertain reissue")
        git(state, "push", "origin", "HEAD:state/lordchrist-telegram")
    elif failure == "target_error":
        monkeypatch.setattr(publisher, "target_from_provider", lambda: (_ for _ in ()).throw(ValueError("target")))
    else:
        original_getter = getter

        def getter(url, token):
            return [] if "/reviews?" in url else original_getter(url, token)

    base = git(state, "rev-parse", "HEAD")
    predecessor = (state / publisher.STATE_LEDGER).read_bytes()
    calls: list[str] = []
    monkeypatch.setattr(publisher, "_api_call", lambda *_a, **_kw: calls.append("provider"))
    with pytest.raises(ValueError):
        publisher.initialize_batch_ledger(root, confirm="", github_get=getter, github_token="fixture", automatic=True)
    assert git(state, "rev-parse", "HEAD") == base and not (state / publisher.BATCH_STATE_LEDGER).exists()
    assert (state / publisher.STATE_LEDGER).read_bytes() == predecessor and calls == []


def test_scheduled_auto_never_recreates_a_deleted_batch_ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    publisher, root, state, _origin, queue, _context, args, _quality, git, getter, _confirm = (
        _offline_batch_initialization_fixture(tmp_path, monkeypatch)
    )
    path = state / publisher.BATCH_STATE_LEDGER
    path.write_text(_make_batch_ledger(queue).model_dump_json(indent=2), encoding="utf-8")
    git(state, "add", "--", publisher.BATCH_STATE_LEDGER.as_posix())
    git(state, "commit", "--no-gpg-sign", "-m", "offline historic batch")
    git(state, "rm", "--", publisher.BATCH_STATE_LEDGER.as_posix())
    git(state, "commit", "--no-gpg-sign", "-m", "offline deleted batch")
    git(state, "push", "origin", "HEAD:state/lordchrist-telegram")
    base = git(state, "rev-parse", "HEAD")
    predecessor = (state / publisher.STATE_LEDGER).read_bytes()
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    monkeypatch.setattr(publisher, "target_from_provider", lambda: pytest.fail("unexpected target preflight"))
    monkeypatch.setattr(publisher, "_api_call", lambda *_a, **_kw: pytest.fail("unexpected provider mutation"))
    hint = publisher.preview_batch_schedule(root, now=args["now"], github_get=getter, github_token="fixture")
    assert hint["needs_initialization"] is True  # Advisory; it cannot inspect complete history.
    with pytest.raises(ValueError, match="existed in protected history"):
        publisher.run_scheduled_batch(root, github_get=getter, github_token="fixture")
    assert not path.exists() and git(state, "rev-parse", "HEAD") == base
    assert (state / publisher.STATE_LEDGER).read_bytes() == predecessor


def test_scheduled_auto_slot_expiring_during_quality_never_initializes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publisher, root, state, _origin, _queue, _context, args, _quality, git, getter, _confirm = (
        _offline_batch_initialization_fixture(tmp_path, monkeypatch)
    )
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    monkeypatch.setattr(publisher, "target_from_provider", lambda: (args["target"], "offline"))
    count = 0

    def quality(**_kwargs):
        nonlocal count
        count += 1
        if count == 2:
            monkeypatch.setattr(publisher, "utc_now", lambda: datetime(2026, 12, 19, 11, 0, tzinfo=MSK))

    monkeypatch.setattr(publisher, "require_successful_quality_run", quality)
    monkeypatch.setattr(publisher, "_api_call", lambda *_a, **_kw: pytest.fail("unexpected provider mutation"))
    base = git(state, "rev-parse", "HEAD")
    with pytest.raises(ValueError, match="slot expired before state write"):
        publisher.initialize_batch_ledger(root, confirm="", github_get=getter, github_token="fixture", automatic=True)
    assert count == 2 and git(state, "rev-parse", "HEAD") == base
    assert not (state / publisher.BATCH_STATE_LEDGER).exists()


def test_scheduled_auto_lost_initialization_readback_never_calls_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    publisher, root, state, _origin, queue, _context, args, _quality, git, getter, _confirm = (
        _offline_batch_initialization_fixture(tmp_path, monkeypatch)
    )
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    monkeypatch.setattr(publisher, "target_from_provider", lambda: (args["target"], "offline"))
    calls: list[str] = []
    monkeypatch.setattr(publisher, "_api_call", lambda *_a, **_kw: calls.append("provider"))
    original = publisher._state_git
    reads = 0

    def lost_readback(path, *arguments):
        nonlocal reads
        if path == state and arguments and arguments[0] == "ls-remote":
            reads += 1
            if reads == 3:
                raise RuntimeError("offline initialization readback lost")
        return original(path, *arguments)

    monkeypatch.setattr(publisher, "_state_git", lost_readback)
    with pytest.raises(RuntimeError, match="readback lost"):
        publisher.initialize_batch_ledger(root, confirm="", github_get=getter, github_token="fixture", automatic=True)
    remote = git(state, "ls-remote", "origin", "refs/heads/state/lordchrist-telegram").split()[0]
    recorded = QuoteBatchLedger.model_validate_json(
        git(state, "show", f"{remote}:{publisher.BATCH_STATE_LEDGER.as_posix()}")
    )
    assert recorded == _make_batch_ledger(queue) and calls == []
    monkeypatch.setattr(publisher, "_state_git", original)
    with pytest.raises(ValueError, match="already exists"):
        publisher.initialize_batch_ledger(root, confirm="", github_get=getter, github_token="fixture", automatic=True)
    assert calls == []


def test_preaccepted_intake_cannot_bypass_legacy_approval() -> None:
    item = dict(_make_admitted_item(), intake_acceptance={"schema_name": "lordchrist.quote-preaccepted-v1"})
    with pytest.raises(QuoteBatchAdmissionError, match="version 1 cannot mix preaccepted"):
        require_successor_item_admission(item, expected_release_id="lordchrist-quote-v7-christmas-pilot")


def test_activation_versions_reject_mixed_admission() -> None:
    from video_channel_manager.lordchrist_quote_batch import QuoteBatchActivation

    base = {
        "schema_name": "video-channel-manager.lordchrist-quote-batch-activation",
        "schema_version": 2,
        "release_id": "lordchrist-quote-v7-christmas-pilot",
        "channel_username": "@lordchrist",
        "queue_digest": "sha256:" + "0" * 64,
        "review_sha256": "sha256:" + "0" * 64,
        "automatic_execution": True,
        "intake_schema": "preaccepted-v1",
    }
    assert QuoteBatchActivation.model_validate(base).schema_version == 2
    for bad in (
        dict(base, approvals={}),
        dict(base, approvals=None),
        dict(base, intake_schema=None),
        dict(base, schema_version=1, approvals={}),
        dict(base, schema_version=True),
    ):
        with pytest.raises(ValueError):
            QuoteBatchActivation.model_validate(bad)


def _preaccepted_fixture() -> dict:
    item = _make_admitted_item()
    item.update(
        {
            "independent_review": None,
            "original_collation": "verified_before_intake",
            "russian_translation_review": "verified_before_intake",
            "intake_acceptance": {
                "schema_name": "lordchrist.quote-preaccepted-v1",
                "release_id": "lordchrist-quote-v7-christmas-pilot",
                "accepted_by": "fixture-editor",
                "accepted_at_utc": "2026-12-19T08:00:00Z",
                "source_evidence": "Fixture source verification, not evidence for real publication.",
                "translation_evidence": "Fixture translation verification, not evidence for real publication.",
                "meaning_evidence": "Fixture meaning verification, not evidence for real publication.",
                "rights_evidence": "Fixture rights verification, not evidence for real publication.",
            },
        }
    )
    return item


def _check_preaccepted_fixture(item: dict, *, post: QuoteBatchPost | None = None, raw: bytes | None = None) -> None:
    from video_channel_manager.lordchrist_quote_batch import validate_preaccepted_item_offline

    release = "lordchrist-quote-v7-christmas-pilot"
    validate_preaccepted_item_offline(
        item,
        expected_release_id=release,
        register_bytes=raw if raw is not None else json.dumps({"release_id": release, "items": [item]}).encode(),
        expected_post=post or _post_from_item(item),
        now=datetime.fromisoformat("2026-12-19T09:00:00+00:00"),
    )


def test_preaccepted_offline_is_inert_and_does_not_bypass_live_gate() -> None:
    item = _preaccepted_fixture()
    _check_preaccepted_fixture(item)
    with pytest.raises(QuoteBatchAdmissionError, match="version 1 cannot mix preaccepted"):
        require_successor_item_admission(item, expected_release_id="lordchrist-quote-v7-christmas-pilot")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("admitted", False),
        ("formal_rights_clearance", False),
        ("provider_writes_authorized", False),
        ("editorial_verdict", "HOLD_MEANING"),
        ("original_collation", "not_checked"),
        ("russian_translation_review", "not_checked"),
        ("contiguous_source_span_verified", False),
        ("independent_review", {"state": "APPROVED"}),
        ("source_span_sha256", "sha256:" + "0" * 64),
        ("translation_sha256", "sha256:" + "0" * 64),
        ("html_preview_sha256", "sha256:" + "0" * 64),
    ],
)
def test_preaccepted_offline_rejects_open_or_inconsistent_fields(field: str, value: object) -> None:
    item = _preaccepted_fixture()
    post = _post_from_item(item)
    item[field] = value
    with pytest.raises(QuoteBatchAdmissionError):
        _check_preaccepted_fixture(item, post=post)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("accepted_by", ""),
        ("source_evidence", ""),
        ("translation_evidence", None),
        ("meaning_evidence", " "),
        ("rights_evidence", ""),
        ("schema_name", "wrong"),
        ("release_id", "lordchrist-quote-v6-20261106"),
        ("accepted_at_utc", "2026-12-20T09:00:00Z"),
        ("accepted_at_utc", "2026-12-19T08:00:00+00:00"),
        ("accepted_at_utc", None),
    ],
)
def test_preaccepted_offline_rejects_missing_receipt_evidence(field: str, value: object) -> None:
    item = _preaccepted_fixture()
    item["intake_acceptance"][field] = value
    with pytest.raises(QuoteBatchAdmissionError):
        _check_preaccepted_fixture(item)


def test_preaccepted_offline_binds_register_and_post_exactly() -> None:
    item = _preaccepted_fixture()
    post = _post_from_item(item)
    release = "lordchrist-quote-v7-christmas-pilot"
    raw = json.dumps({"release_id": release, "items": [item]}).encode()
    for bad_raw in (
        b"not json",
        b'{"release_id":"wrong","release_id":"wrong","items":[]}',
        json.dumps({"release_id": release, "items": [item, item]}).encode(),
        json.dumps({"release_id": "wrong", "items": [item]}).encode(),
    ):
        with pytest.raises(QuoteBatchAdmissionError):
            _check_preaccepted_fixture(item, post=post, raw=bad_raw)
    altered = dict(item, author="Другой автор")
    with pytest.raises(QuoteBatchAdmissionError, match="register differs"):
        _check_preaccepted_fixture(altered, post=post, raw=raw)
    with pytest.raises(QuoteBatchAdmissionError, match="exact successor post"):
        _check_preaccepted_fixture(altered, post=post)


def _write_preaccepted_release(publisher, root: Path, queue, calendar, items: list[dict]) -> tuple[list[dict], bytes]:
    receipt = _preaccepted_fixture()["intake_acceptance"]
    rows = []
    for original in items:
        row = dict(original)
        row.update(
            independent_review=None,
            original_collation="verified_before_intake",
            russian_translation_review="verified_before_intake",
            intake_acceptance=dict(receipt, accepted_at_utc="2026-12-19T06:00:00Z"),
        )
        rows.append(row)
    raw = json.dumps(
        {"release_id": queue.release_id, "items": rows, "calendar": calendar.model_dump(mode="json")}
    ).encode()
    activation = {
        "schema_name": "video-channel-manager.lordchrist-quote-batch-activation",
        "schema_version": 2,
        "release_id": queue.release_id,
        "channel_username": "@lordchrist",
        "queue_digest": queue.digest,
        "review_sha256": sha256_prefixed(raw),
        "automatic_execution": True,
        "intake_schema": "preaccepted-v1",
    }
    for path in (publisher.BATCH_ACTIVATION_PATH, publisher.BATCH_QUEUE_PATH, publisher.BATCH_REVIEW_PATH):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / publisher.BATCH_ACTIVATION_PATH).write_text(json.dumps(activation), encoding="utf-8")
    (root / publisher.BATCH_QUEUE_PATH).write_text(queue.model_dump_json(), encoding="utf-8")
    (root / publisher.BATCH_REVIEW_PATH).write_bytes(raw)
    return rows, raw


def test_preaccepted_release_loader_binds_mode_and_exact_queue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (publisher, queue, _prepared, _envelope, _state, _origin, _evidence), _args, calendar, _quality, items = (
        _offline_scheduled_batch_fixture(tmp_path, monkeypatch)
    )
    root = tmp_path / "release-root"
    rows, raw = _write_preaccepted_release(publisher, root, queue, calendar, items)
    context = publisher.load_batch_release_context(root)
    assert context is not None and context.activation_version == 2
    for post, row in zip(queue.posts, rows, strict=True):
        require_successor_item_admission(
            row,
            expected_release_id=queue.release_id,
            review_bytes=raw,
            expected_post=post,
            github_get=lambda *_: pytest.fail("v2 must not require a second GitHub approval"),
            activation_version=2,
        )
        with pytest.raises(QuoteBatchAdmissionError, match="version 1 cannot mix"):
            require_successor_item_admission(row, expected_release_id=queue.release_id)
    activation_path = root / publisher.BATCH_ACTIVATION_PATH
    original = json.loads(activation_path.read_text())
    for altered in (dict(original, approvals={}), dict(original, schema_version=1, approvals={})):
        activation_path.write_text(json.dumps(altered))
        with pytest.raises(ValueError, match="invalid batch activation"):
            publisher.load_batch_release_context(root)
    activation_path.write_text(json.dumps(original))
    (root / publisher.BATCH_REVIEW_PATH).write_bytes(raw + b" ")
    with pytest.raises(ValueError, match="review bytes"):
        publisher.load_batch_release_context(root)


@pytest.mark.parametrize("drift", ["none", "before", "after_claim", "wrong_mode", "forged_v2"])
def test_preaccepted_dispatch_rechecks_tracked_activation_before_and_after_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, drift: str
) -> None:
    (publisher, queue, ledger, envelope, _state, _origin, _evidence), args, calendar, _quality, items = (
        _offline_scheduled_batch_fixture(tmp_path, monkeypatch)
    )
    # Replace only the fixture's own content symlink; never touch repository sources.
    (tmp_path / "content").unlink()
    rows, raw = _write_preaccepted_release(publisher, tmp_path, queue, calendar, items)
    if drift == "forged_v2":
        path = tmp_path / publisher.BATCH_ACTIVATION_PATH
        activation = json.loads(path.read_text())
        activation.pop("intake_schema")
        activation.update(
            schema_version=1,
            approvals={
                post.publication_id: item["independent_review"] for post, item in zip(queue.posts, items, strict=True)
            },
        )
        path.write_text(json.dumps(activation))
    git = publisher._state_git
    git(tmp_path, "init")
    git(tmp_path, "config", "user.name", "Fixture")
    git(tmp_path, "config", "user.email", "fixture@example.test")
    git(
        tmp_path,
        "add",
        "--",
        publisher.BATCH_ACTIVATION_PATH.as_posix(),
        publisher.BATCH_QUEUE_PATH.as_posix(),
        publisher.BATCH_REVIEW_PATH.as_posix(),
    )
    git(tmp_path, "commit", "--no-gpg-sign", "-m", "offline exact release")
    sha = git(tmp_path, "rev-parse", "HEAD")
    envelope = envelope.model_copy(update={"github_sha": sha, "github_workflow_sha": sha})
    ledger = ledger.model_copy(deep=True)
    ledger.entries[envelope.publication_id] = ledger.entries[envelope.publication_id].model_copy(
        update={"github_sha": sha, "github_workflow_sha": sha}
    )
    monkeypatch.setenv("GITHUB_SHA", sha)
    monkeypatch.setenv("GITHUB_WORKFLOW_SHA", sha)
    monkeypatch.setattr(publisher, "guard_cross_track", lambda *_a, **_kw: None)
    monkeypatch.setattr(publisher, "require_resolved_charnock_reissues", lambda *_a: None)
    calls: list[str] = []
    activation_path = tmp_path / publisher.BATCH_ACTIVATION_PATH

    def claim(*_a, **_kw):
        calls.append("claim")
        if drift == "after_claim":
            activation_path.write_text(activation_path.read_text() + " ")

    monkeypatch.setattr(publisher, "_consume_batch_intent", claim)
    monkeypatch.setattr(publisher, "_api_call", lambda *_a, **_kw: calls.append("provider") or {})
    monkeypatch.setattr(publisher, "_persist_batch_provider_outcome", lambda *_a, **_kw: {"recorded": True})
    if drift == "before":
        activation_path.write_text(activation_path.read_text() + " ")
    kwargs = dict(
        calendar=calendar,
        predecessor_queue=args["predecessor_queue"],
        predecessor_ledger=args["predecessor_ledger"],
        predecessor_ledger_bytes=args["predecessor_ledger_bytes"],
        item=rows[0],
        review_path=publisher.BATCH_REVIEW_PATH.as_posix(),
        review_bytes=raw,
        github_get=lambda *_: pytest.fail("unexpected second review"),
        github_token="fixture",
        activation_version=1 if drift == "wrong_mode" else 2,
    )
    if drift == "none":
        assert publisher._send_committed_batch(tmp_path, queue, ledger, envelope, **kwargs) == {"recorded": True}
        assert calls == ["claim", "provider"]
    else:
        with pytest.raises(ValueError):
            publisher._send_committed_batch(tmp_path, queue, ledger, envelope, **kwargs)
        assert calls == (["claim"] if drift == "after_claim" else [])


@pytest.mark.parametrize("provider_result", ["success", "unknown"])
def test_preaccepted_scheduled_auto_init_no_repeat_review_and_no_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider_result: str
) -> None:
    publisher, root, state, _origin, queue, context, args, _quality, _git, _getter, _confirm = (
        _offline_batch_initialization_fixture(tmp_path, monkeypatch)
    )
    originals = [context.items[post.publication_id] for post in queue.posts]
    rows, raw = _write_preaccepted_release(publisher, tmp_path / "release-input", queue, context.calendar, originals)
    v2 = publisher.BatchReleaseContext(
        queue=queue,
        calendar=context.calendar,
        review_bytes=raw,
        items={post.publication_id: row for post, row in zip(queue.posts, rows, strict=True)},
        activation_version=2,
    )
    monkeypatch.setattr(publisher, "load_batch_release_context", lambda _root: v2)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    monkeypatch.setattr(publisher, "target_from_provider", lambda: (args["target"], "offline"))
    before = (state / publisher.STATE_LEDGER).read_bytes()
    calls: list[str] = []
    _, plain, entities = publisher.make_rendered_batch(queue.posts[0])

    def provider(_client, **kwargs):
        calls.append(kwargs["method"])
        if provider_result == "unknown":
            raise TimeoutError("offline response lost")
        return {
            "chat": {"id": -1001295216957, "username": "lordchrist", "type": "channel"},
            "text": plain,
            "entities": [entity.model_dump(mode="json") for entity in entities],
            "message_id": 99882,
        }

    monkeypatch.setattr(publisher, "_api_call", provider)

    def no_repeat_review(*_a):
        pytest.fail("preaccepted release requested another GitHub review")

    result = publisher.run_scheduled_batch(root, github_get=no_repeat_review, github_token="fixture")
    assert result["outcome"]["state"] == ("published" if provider_result == "success" else "unknown")
    assert calls == ["sendMessage"] and (state / publisher.STATE_LEDGER).read_bytes() == before
    if provider_result == "unknown":
        with pytest.raises(ValueError, match="unresolved Lordchrist provider effect"):
            publisher.run_scheduled_batch(root, github_get=no_repeat_review, github_token="fixture")
    else:
        assert not publisher.run_scheduled_batch(root, github_get=no_repeat_review, github_token="fixture")["sent"]
    assert calls == ["sendMessage"]


@pytest.mark.parametrize("failure", ["unaccepted_second_item", "source_changed"])
def test_preaccepted_initialization_rejects_unaccepted_or_changed_source_without_state_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    publisher, root, state, _origin, queue, context, args, _quality, git, _getter, _confirm = (
        _offline_batch_initialization_fixture(tmp_path, monkeypatch)
    )
    originals = [context.items[post.publication_id] for post in queue.posts]
    rows, _raw = _write_preaccepted_release(publisher, tmp_path / "init-input", queue, context.calendar, originals)
    if failure == "unaccepted_second_item":
        rows[1]["admitted"] = False
    raw = json.dumps(
        {"release_id": queue.release_id, "items": rows, "calendar": context.calendar.model_dump(mode="json")}
    ).encode()
    v2 = publisher.BatchReleaseContext(
        queue=queue,
        calendar=context.calendar,
        review_bytes=raw,
        items={post.publication_id: row for post, row in zip(queue.posts, rows, strict=True)},
        activation_version=2,
    )
    selected = [v2]
    monkeypatch.setattr(publisher, "load_batch_release_context", lambda _root: selected[0])
    if failure == "source_changed":

        def quality(**_kw):
            selected[0] = publisher.BatchReleaseContext(
                queue=queue,
                calendar=context.calendar,
                review_bytes=raw + b" ",
                items=v2.items,
                activation_version=2,
            )

        monkeypatch.setattr(publisher, "require_successful_quality_run", quality)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    monkeypatch.setattr(publisher, "target_from_provider", lambda: (args["target"], "offline"))
    monkeypatch.setattr(publisher, "_api_call", lambda *_a, **_kw: pytest.fail("unexpected provider write"))
    base = git(state, "rev-parse", "HEAD")
    with pytest.raises(ValueError):
        publisher.initialize_batch_ledger(
            root,
            confirm="",
            github_get=lambda *_a: pytest.fail("unexpected repeated review"),
            github_token="fixture",
            automatic=True,
        )
    assert git(state, "rev-parse", "HEAD") == base and not (state / publisher.BATCH_STATE_LEDGER).exists()


@pytest.mark.parametrize("interruption", ["after_claim", "during_provider"])
def test_interrupted_batch_claim_blocks_repeat_without_provider_reconciliation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, interruption: str
) -> None:
    """Simulate process termination around send against a real local Git remote.

    SystemExit models abrupt control-flow loss, not a real OS kill or GitHub
    concurrency test. The remote claim, not this process's memory, must block
    replay even when the provider may have accepted the request.
    """
    (publisher, queue, ledger, envelope, state, _origin, evidence), args, calendar, _quality, _items = (
        _offline_scheduled_batch_fixture(tmp_path, monkeypatch)
    )
    git = publisher._state_git
    predecessor_before = (state / publisher.STATE_LEDGER).read_bytes()
    calls = []
    consume = publisher._consume_batch_intent

    def claim_then_interrupt(*a, **kw):
        consume(*a, **kw)
        if interruption == "after_claim":
            raise SystemExit("simulated interruption after durable claim")

    def provider_then_interrupt(_client, **kwargs):
        calls.append(kwargs)
        raise SystemExit("simulated interruption during provider request")

    monkeypatch.setattr(publisher, "_consume_batch_intent", claim_then_interrupt)
    monkeypatch.setattr(publisher, "_api_call", provider_then_interrupt)
    kwargs = dict(
        calendar=calendar,
        predecessor_queue=args["predecessor_queue"],
        predecessor_ledger=args["predecessor_ledger"],
        predecessor_ledger_bytes=args["predecessor_ledger_bytes"],
        item=args["item"],
        review_path=args["review_path"],
        review_bytes=args["review_bytes"],
        github_get=args["github_get"],
        github_token=args["github_token"],
    )
    with pytest.raises(SystemExit, match="simulated interruption"):
        publisher._send_committed_batch(tmp_path, queue, ledger, envelope, **kwargs)
    remote = git(state, "ls-remote", "origin", "refs/heads/state/lordchrist-telegram").split()[0]
    assert json.loads(git(state, "show", f"{remote}:{(evidence / 'claim.json').as_posix()}")) == envelope.model_dump(
        mode="json"
    )
    assert not (state / evidence / "outcome.json").exists()
    assert len(calls) == (0 if interruption == "after_claim" else 1)
    monkeypatch.setattr(publisher, "_consume_batch_intent", consume)
    with pytest.raises(ValueError, match="already has a claim"):
        publisher._send_committed_batch(tmp_path, queue, ledger, envelope, **kwargs)
    assert len(calls) == (0 if interruption == "after_claim" else 1)
    assert (state / publisher.STATE_LEDGER).read_bytes() == predecessor_before


@pytest.mark.parametrize("outcome_kind", ["file", "dangling_symlink"])
def test_cross_track_witness_rejects_existing_outcome_with_dispatching_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome_kind: str
) -> None:
    """A remote outcome cannot be hidden by a stale dispatching ledger."""
    from video_channel_manager.lordchrist_cross_track_effect_guard import require_no_cross_track_unresolved_effects

    publisher, _queue, _ledger, envelope, state, _origin, evidence = _offline_batch_intent_fixture(
        tmp_path, monkeypatch
    )
    outcome = state / evidence / "outcome.json"
    if outcome_kind == "file":
        outcome.write_text('{"state":"published"}\n', encoding="utf-8")
    else:
        outcome.symlink_to("missing-outcome")
    git = publisher._state_git
    git(state, "add", "--", outcome.relative_to(state).as_posix())
    git(state, "commit", "--no-gpg-sign", "-m", "Offline outcome with stale ledger")
    git(state, "push", "origin", "HEAD:state/lordchrist-telegram")
    old_queue = ROOT / "content/telegram/lordchrist/archived-old-queues/verified-30-posts.json"
    old_ledger = state / publisher.LEGACY_LEDGER
    monkeypatch.setenv("LORDCHRIST_PREDECESSOR_QUEUE_PATH", str(old_queue))
    monkeypatch.setenv("LORDCHRIST_PREDECESSOR_LEDGER_PATH", str(old_ledger))
    with pytest.raises(ValueError, match="already has an outcome"):
        require_no_cross_track_unresolved_effects(
            profile_path=ROOT / publisher.PROFILE_PATH,
            legacy_queue_path=ROOT / publisher.LEGACY_QUEUE,
            legacy_ledger_path=old_ledger,
            research_ledger_path=state / "content/telegram/lordchrist/research-v2/publication-ledger.json",
            own_quote_batch_intent=envelope,
        )


def test_single_card_evening_start_and_partial_boundary_days_never_backfill() -> None:
    from datetime import date

    old_queue, old_ledger = _make_terminal_v6_ledger()
    raw = old_ledger.model_dump_json(indent=2).encode()
    initial = _make_batch_queue(1)
    queue = QuoteBatchQueue.model_validate(
        {
            **initial.model_dump(mode="json"),
            "predecessor_queue_digest": old_queue.digest,
            "predecessor_ledger_sha256": sha256_prefixed(raw),
        }
    )
    slot = QuoteBatchCalendarSlot(
        scheduled_on=date(2026, 12, 20), slot="evening", publication_id=queue.posts[0].publication_id
    )
    common = dict(
        schema_name="video-channel-manager.lordchrist-quote-batch-calendar",
        schema_version=1,
        release_id=queue.release_id,
        queue_digest=queue.digest,
    )
    calendar = QuoteBatchCalendar(**common, slots=(slot,))
    ledger = _make_batch_ledger(queue)

    def preview(day: int, hour: int):
        return preview_planned_batch_next(
            calendar,
            queue,
            ledger,
            predecessor_queue=old_queue,
            predecessor_ledger=old_ledger,
            predecessor_ledger_bytes=raw,
            now=datetime(2026, 12, day, hour, 5, tzinfo=MSK),
        )

    assert preview(20, 10).publication_id is None
    assert preview(20, 15).publication_id is None
    assert preview(20, 20).publication_id == queue.posts[0].publication_id
    assert preview(21, 10).publication_id is None  # no backfill
    single_morning = slot.model_copy(update={"slot": "morning"})
    assert QuoteBatchCalendar(**common, slots=(single_morning,)).slots == (single_morning,)
    with pytest.raises(ValueError, match="morning and evening"):
        QuoteBatchCalendar(**common, slots=(slot.model_copy(update={"slot": "midday"}),))
    # A partial day cannot be used in the interior to quietly reduce daily cadence.
    middle = (
        slot.model_copy(update={"scheduled_on": date(2026, 12, 19), "publication_id": "a"}),
        slot.model_copy(update={"scheduled_on": date(2026, 12, 20), "publication_id": "b"}),
        slot.model_copy(update={"scheduled_on": date(2026, 12, 21), "publication_id": "c"}),
    )
    with pytest.raises(ValueError, match="morning and evening"):
        QuoteBatchCalendar(**common, slots=middle)

    # These shapes remain parseable for review, but are not selectable until
    # exact adjacent-release calendar and receipt/plan evidence is supported.
    continuation = (
        QuoteBatchCalendarSlot(scheduled_on=date(2026, 12, 21), slot="midday", publication_id="p1"),
        QuoteBatchCalendarSlot(scheduled_on=date(2026, 12, 21), slot="evening", publication_id="p2"),
        QuoteBatchCalendarSlot(scheduled_on=date(2026, 12, 22), slot="morning", publication_id="p3"),
        QuoteBatchCalendarSlot(scheduled_on=date(2026, 12, 22), slot="evening", publication_id="p4"),
        QuoteBatchCalendarSlot(scheduled_on=date(2026, 12, 23), slot="morning", publication_id="p5"),
        QuoteBatchCalendarSlot(scheduled_on=date(2026, 12, 23), slot="midday", publication_id="p6"),
    )
    continuation_calendar = QuoteBatchCalendar(**common, slots=continuation)
    assert len(continuation_calendar.slots) == 6
    assert quote_calendar_boundary_block_reason(continuation_calendar.slots) == (
        "partial_start_requires_adjacent_calendar_and_verified_morning_receipt"
    )
    end_boundary = continuation[-2:]
    assert (
        quote_calendar_boundary_block_reason(end_boundary) == "partial_end_requires_adjacent_calendar_and_evening_plan"
    )

    # Interior days may NOT omit morning or evening.
    bad_interior = (
        QuoteBatchCalendarSlot(scheduled_on=date(2026, 12, 21), slot="morning", publication_id="p1"),
        QuoteBatchCalendarSlot(scheduled_on=date(2026, 12, 21), slot="evening", publication_id="p2"),
        QuoteBatchCalendarSlot(scheduled_on=date(2026, 12, 22), slot="midday", publication_id="p3"),
        QuoteBatchCalendarSlot(scheduled_on=date(2026, 12, 22), slot="evening", publication_id="p4"),
        QuoteBatchCalendarSlot(scheduled_on=date(2026, 12, 23), slot="morning", publication_id="p5"),
        QuoteBatchCalendarSlot(scheduled_on=date(2026, 12, 23), slot="evening", publication_id="p6"),
    )
    with pytest.raises(ValueError, match="morning and evening"):
        QuoteBatchCalendar(**common, slots=bad_interior)


@pytest.mark.parametrize(
    "skip_terminal_predecessor",
    [False, True],
    ids=["missing-adjacent-morning-proof", "terminal-skip-is-not-a-receipt"],
)
def test_single_release_midday_evening_boundary_remains_non_authorizing(
    skip_terminal_predecessor: bool,
) -> None:
    """A standalone midday/evening boundary cannot borrow an unbound morning."""
    from datetime import date

    predecessor_queue, predecessor_ledger = _make_terminal_v6_ledger()
    if skip_terminal_predecessor:
        skipped_id = predecessor_queue.posts[-1].publication_id
        predecessor_ledger.entries[skipped_id] = LedgerEntry(
            publication_id=skipped_id,
            payload_sha256=predecessor_queue.posts[-1].payload_sha256,
            state="skipped",
            provider_effect="impossible",
        )
    predecessor_bytes = predecessor_ledger.model_dump_json(indent=2).encode()
    # A terminal skip is valid history, but it cannot stand in for a morning receipt.
    verify_predecessor_terminal(predecessor_queue, predecessor_ledger, raw_ledger_bytes=predecessor_bytes)

    initial_queue = _make_batch_queue(2)
    queue = QuoteBatchQueue.model_validate(
        {
            **initial_queue.model_dump(mode="json"),
            "predecessor_queue_digest": predecessor_queue.digest,
            "predecessor_ledger_sha256": sha256_prefixed(predecessor_bytes),
        }
    )
    ledger = _make_batch_ledger(queue)
    day = date(2026, 12, 21)
    calendar = QuoteBatchCalendar(
        schema_name="video-channel-manager.lordchrist-quote-batch-calendar",
        schema_version=1,
        release_id=queue.release_id,
        queue_digest=queue.digest,
        slots=(
            QuoteBatchCalendarSlot(scheduled_on=day, slot="midday", publication_id=queue.posts[0].publication_id),
            QuoteBatchCalendarSlot(scheduled_on=day, slot="evening", publication_id=queue.posts[1].publication_id),
        ),
    )

    selection = preview_planned_batch_next(
        calendar,
        queue,
        ledger,
        predecessor_queue=predecessor_queue,
        predecessor_ledger=predecessor_ledger,
        predecessor_ledger_bytes=predecessor_bytes,
        now=datetime(2026, 12, 21, 15, 5, tzinfo=MSK),
    )
    assert selection.publication_id is None
    assert selection.reason == "partial_start_requires_adjacent_calendar_and_verified_morning_receipt"


def test_partial_final_morning_midday_boundary_needs_adjacent_evening_plan() -> None:
    """A final midday slot cannot claim third-card status without its evening plan."""
    from datetime import date

    predecessor_queue, predecessor_ledger = _make_terminal_v6_ledger()
    predecessor_bytes = predecessor_ledger.model_dump_json(indent=2).encode()
    initial_queue = _make_batch_queue(2)
    queue = QuoteBatchQueue.model_validate(
        {
            **initial_queue.model_dump(mode="json"),
            "predecessor_queue_digest": predecessor_queue.digest,
            "predecessor_ledger_sha256": sha256_prefixed(predecessor_bytes),
        }
    )
    ledger = _make_batch_ledger(queue)
    day = date(2026, 12, 21)
    calendar = QuoteBatchCalendar(
        schema_name="video-channel-manager.lordchrist-quote-batch-calendar",
        schema_version=1,
        release_id=queue.release_id,
        queue_digest=queue.digest,
        slots=(
            QuoteBatchCalendarSlot(scheduled_on=day, slot="morning", publication_id=queue.posts[0].publication_id),
            QuoteBatchCalendarSlot(scheduled_on=day, slot="midday", publication_id=queue.posts[1].publication_id),
        ),
    )

    selection = preview_planned_batch_next(
        calendar,
        queue,
        ledger,
        predecessor_queue=predecessor_queue,
        predecessor_ledger=predecessor_ledger,
        predecessor_ledger_bytes=predecessor_bytes,
        now=datetime(2026, 12, 21, 15, 5, tzinfo=MSK),
    )
    assert selection.publication_id is None
    assert selection.reason == "partial_end_requires_adjacent_calendar_and_evening_plan"


def test_christmas_release_binds_exact_w27_and_owner_rights_confirmation() -> None:
    """Release files bind the two selected source spans; never access Telegram."""
    from scripts import lordchrist_quote_v6_publisher as publisher
    from video_channel_manager.lordchrist_quote_batch import validate_preaccepted_item_offline

    context = publisher.load_batch_release_context(ROOT)
    assert context is not None and context.activation_version == 2
    assert [post.research_id for post in context.queue.posts] == ["A01", "A47"]
    assert [(slot.scheduled_on.isoformat(), slot.slot) for slot in context.calendar.slots] == [
        ("2026-12-20", "evening"),
        ("2026-12-21", "morning"),
    ]
    original = json.loads(
        (ROOT / "content/research/lordchrist-golden-quotes-20261217/W27-successor-intake.json").read_text(
            encoding="utf-8"
        )
    )
    source = {item["research_id"]: item for item in original["items"]}
    for post in context.queue.posts:
        item = context.items[post.publication_id]
        for field in ("source_span", "russian_translation", "html_preview"):
            assert item[field] == source[post.research_id][field]
        assert item["formal_rights_clearance"] is True and item["admitted"] is True
        assert "Все допущено в плане прав" in item["intake_acceptance"]["rights_evidence"]
        validate_preaccepted_item_offline(
            item,
            expected_release_id=context.queue.release_id,
            register_bytes=context.review_bytes,
            expected_post=post,
            now=datetime(2026, 12, 20, 16, tzinfo=UTC),
        )
    assert context.queue.predecessor_ledger_sha256 == (
        "sha256:1f56a340c08bd40baf934af6cde04f3a9778205b46435075f9cc521a5c667335"
    )


def _offline_v9_effect_witness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Construct synthetic V9 state and exact dispatch on a local-only bare repo."""
    publisher, _queue, ledger, envelope, state_root, _origin, evidence = _offline_batch_intent_fixture(
        tmp_path, monkeypatch
    )
    git = publisher._state_git
    v9_ledger = state_root / "content/telegram/lordchrist/quote-batch-v9-publication-ledger.json"
    (state_root / publisher.BATCH_STATE_LEDGER).unlink()
    v9 = ledger.model_copy(update={"release_id": "lordchrist-quote-v9-christmas-2026"})
    v9_ledger.write_text(v9.model_dump_json(indent=2), encoding="utf-8")
    new_evidence = Path("content/telegram/lordchrist/dispatches/quote-batch-v9") / evidence.name
    (state_root / new_evidence).parent.mkdir(parents=True, exist_ok=True)
    (state_root / evidence).rename(state_root / new_evidence)
    git(state_root, "add", "-A")
    git(state_root, "commit", "--no-gpg-sign", "-m", "synthetic v9 dispatch")
    git(state_root, "push", "origin", "HEAD:state/lordchrist-telegram")
    old_queue = ROOT / "content/telegram/lordchrist/archived-old-queues/verified-30-posts.json"
    old_ledger = state_root / publisher.LEGACY_LEDGER
    monkeypatch.setenv("LORDCHRIST_PREDECESSOR_QUEUE_PATH", str(old_queue))
    monkeypatch.setenv("LORDCHRIST_PREDECESSOR_LEDGER_PATH", str(old_ledger))
    params = {
        "profile_path": ROOT / publisher.PROFILE_PATH,
        "legacy_queue_path": ROOT / publisher.LEGACY_QUEUE,
        "legacy_ledger_path": old_ledger,
        "research_ledger_path": state_root / "content/telegram/lordchrist/research-v2/publication-ledger.json",
    }
    return publisher, envelope, state_root, new_evidence, params


def test_v9_cross_track_witness_requires_exact_committed_dispatch_and_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from video_channel_manager.lordchrist_cross_track_effect_guard import require_no_cross_track_unresolved_effects
    from video_channel_manager.telegram_dispatch_claim import consume_dispatch_claim

    publisher, envelope, state_root, evidence, params = _offline_v9_effect_witness(tmp_path, monkeypatch)
    v9_filename = "quote-batch-v9-publication-ledger.json"
    with pytest.raises(ValueError, match="quote_batch_v9="):
        require_no_cross_track_unresolved_effects(**params)
    assert (
        require_no_cross_track_unresolved_effects(
            **params, own_quote_batch_intent=envelope, own_quote_batch_ledger_filename=v9_filename
        )["clear"]
        is True
    )
    with pytest.raises(ValueError, match="exact committed dispatch"):
        require_no_cross_track_unresolved_effects(
            **params,
            own_quote_batch_intent=envelope.model_copy(update={"text": envelope.text + " changed"}),
            own_quote_batch_ledger_filename=v9_filename,
        )
    with pytest.raises(ValueError, match="tracked state and dispatch"):
        require_no_cross_track_unresolved_effects(
            **params,
            own_quote_batch_intent=envelope,
            own_quote_batch_ledger_filename=v9_filename,
            require_quote_batch_claim=True,
        )
    git = publisher._state_git
    head = git(state_root, "rev-parse", "HEAD")
    consume_dispatch_claim(
        state_root,
        "state/lordchrist-telegram",
        state_root / evidence / "claim.json",
        envelope.model_dump_json(),
        head,
        git,
    )
    with pytest.raises(ValueError, match="already has a claim"):
        require_no_cross_track_unresolved_effects(
            **params, own_quote_batch_intent=envelope, own_quote_batch_ledger_filename=v9_filename
        )
    assert (
        require_no_cross_track_unresolved_effects(
            **params,
            own_quote_batch_intent=envelope,
            own_quote_batch_ledger_filename=v9_filename,
            require_quote_batch_claim=True,
        )["clear"]
        is True
    )


def test_v9_own_dispatch_cannot_hide_other_track_uncertainty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from test_lordchrist_charnock_quote_guard import _ledger

    from video_channel_manager.lordchrist_cross_track_effect_guard import require_no_cross_track_unresolved_effects

    publisher, envelope, state_root, _evidence, params = _offline_v9_effect_witness(tmp_path, monkeypatch)
    other = state_root / "content/telegram/lordchrist/quote-batch-v8-publication-ledger.json"
    other.write_text(_ledger("unknown").model_dump_json(), encoding="utf-8")
    git = publisher._state_git
    git(state_root, "add", "-A")
    git(state_root, "commit", "--no-gpg-sign", "-m", "synthetic uncertain v8")
    git(state_root, "push", "origin", "HEAD:state/lordchrist-telegram")
    with pytest.raises(ValueError, match="quote_batch_v8=lordchrist-guard-fixture"):
        require_no_cross_track_unresolved_effects(
            **params,
            own_quote_batch_intent=envelope,
            own_quote_batch_ledger_filename="quote-batch-v9-publication-ledger.json",
        )


def test_large_quote_batch_capacity_preserves_exact_bindings() -> None:
    """One batch can hold 100 while ledger/calendar remain exact and ordered."""
    queue = _make_batch_queue(100)
    ledger = _make_batch_ledger(queue)
    slots = tuple(
        QuoteBatchCalendarSlot(
            scheduled_on=date(2027, 1, 1) + timedelta(days=index // 2),
            slot="morning" if index % 2 == 0 else "evening",
            publication_id=post.publication_id,
        )
        for index, post in enumerate(queue.posts)
    )
    calendar = QuoteBatchCalendar(
        schema_name="video-channel-manager.lordchrist-quote-batch-calendar",
        schema_version=1,
        release_id=queue.release_id,
        queue_digest=queue.digest,
        slots=slots,
    )
    from video_channel_manager.lordchrist_quote_batch import validate_batch_calendar

    validate_batch_calendar(calendar, queue)
    assert len(ledger.entries) == len(calendar.slots) == 100
    assert DispatchEnvelope.model_json_schema()["properties"]["sequence"]["maximum"] == 100
    with pytest.raises(ValueError):
        _make_batch_post(101, "lordchrist-quote-item-101", "A101")
    with pytest.raises(ValueError):
        QuoteBatchCalendar.model_validate({**calendar.model_dump(), "slots": (*slots, slots[-1])})
    with pytest.raises(ValueError):
        QuoteBatchLedger.model_validate(
            {**ledger.model_dump(), "entries": {**ledger.entries, "extra": next(iter(ledger.entries.values()))}}
        )
    # No accidental reduction in duplicate protections when raising the limit.
    duplicate = queue.model_dump(mode="json")
    duplicate["posts"][-1]["source_span_sha256"] = duplicate["posts"][0]["source_span_sha256"]
    with pytest.raises(ValueError, match="duplicate source_span_sha256"):
        QuoteBatchQueue.model_validate(duplicate)


def _append_fixture() -> tuple[
    QuoteBatchQueue, QuoteBatchCalendar, QuoteBatchLedger, QuoteBatchQueue, QuoteBatchCalendar
]:
    old_queue = _make_batch_queue(2)
    new_queue = _make_batch_queue(4)

    def calendar(queue: QuoteBatchQueue) -> QuoteBatchCalendar:
        return QuoteBatchCalendar(
            schema_name="video-channel-manager.lordchrist-quote-batch-calendar",
            schema_version=1,
            release_id=queue.release_id,
            queue_digest=queue.digest,
            slots=tuple(
                QuoteBatchCalendarSlot(
                    scheduled_on=date(2027, 1, 1) + timedelta(days=i // 2),
                    slot="morning" if i % 2 == 0 else "evening",
                    publication_id=post.publication_id,
                )
                for i, post in enumerate(queue.posts)
            ),
        )

    ledger = _make_batch_ledger(old_queue)
    first = old_queue.posts[0]
    receipt = _published_entry(first.publication_id, when_utc=datetime(2026, 12, 21, 7, tzinfo=UTC))
    receipt.payload_sha256 = first.payload_sha256
    ledger.entries[first.publication_id] = receipt
    return old_queue, calendar(old_queue), ledger, new_queue, calendar(new_queue)


def test_append_preview_preserves_receipt_and_never_mutates_inputs() -> None:
    old_queue, old_calendar, ledger, new_queue, new_calendar = _append_fixture()
    before = ledger.model_dump(mode="json")
    updated = preview_quote_batch_append(old_queue, old_calendar, ledger, new_queue, new_calendar)
    assert ledger.model_dump(mode="json") == before
    assert updated.queue_digest == new_queue.digest != ledger.queue_digest
    assert all(updated.entries[post.publication_id] == ledger.entries[post.publication_id] for post in old_queue.posts)
    assert all(
        updated.entries[post.publication_id].state == "pending"
        and updated.entries[post.publication_id].provider_effect == "impossible"
        and updated.entries[post.publication_id].payload_sha256 == post.payload_sha256
        for post in new_queue.posts[2:]
    )
    updated.entries[old_queue.posts[0].publication_id].message_id = 9999
    assert ledger.model_dump(mode="json") == before


def test_append_preview_rejects_stale_and_mutated_snapshots() -> None:
    old_queue, old_calendar, ledger, new_queue, new_calendar = _append_fixture()
    with pytest.raises(ValueError, match="add at least one"):
        preview_quote_batch_append(old_queue, old_calendar, ledger, old_queue, old_calendar)
    stale = ledger.model_copy(update={"queue_digest": sha256_prefixed("stale")})
    with pytest.raises(ValueError, match="exact existing ledger"):
        preview_quote_batch_append(old_queue, old_calendar, stale, new_queue, new_calendar)
    bad_post = new_queue.posts[0].model_copy(update={"source_url": "https://example.org/changed"})
    bad_queue = new_queue.model_copy(update={"posts": (bad_post, *new_queue.posts[1:])})
    bad_calendar = new_calendar.model_copy(update={"queue_digest": bad_queue.digest})
    with pytest.raises(ValueError, match="preserve every existing post"):
        preview_quote_batch_append(old_queue, old_calendar, ledger, bad_queue, bad_calendar)
    other_release = new_queue.model_copy(update={"predecessor_ledger_sha256": sha256_prefixed("changed")})
    other_calendar = new_calendar.model_copy(update={"queue_digest": other_release.digest})
    with pytest.raises(ValueError, match="predecessor identity"):
        preview_quote_batch_append(old_queue, old_calendar, ledger, other_release, other_calendar)
    shifted_old = old_calendar.model_copy(
        update={
            "slots": (
                old_calendar.slots[0].model_copy(update={"scheduled_on": date(2026, 12, 31)}),
                old_calendar.slots[1],
            )
        }
    )
    with pytest.raises(ValueError, match="existing scheduled slot"):
        preview_quote_batch_append(old_queue, shifted_old, ledger, new_queue, new_calendar)


@pytest.mark.parametrize("state,effect", [("failed", "not_dispatched"), ("pending", "confirmed_absent")])
def test_append_preview_rejects_unresolved_or_retry_evidence(state: str, effect: str) -> None:
    old_queue, old_calendar, ledger, new_queue, new_calendar = _append_fixture()
    pid = old_queue.posts[-1].publication_id
    ledger.entries[pid] = LedgerEntry(
        publication_id=pid, payload_sha256=old_queue.posts[-1].payload_sha256, state=state, provider_effect=effect
    )
    with pytest.raises(ValueError, match="unresolved or out-of-order"):
        preview_quote_batch_append(old_queue, old_calendar, ledger, new_queue, new_calendar)


def test_append_preview_rejects_changed_receipt_and_queue_coverage() -> None:
    old_queue, old_calendar, ledger, new_queue, new_calendar = _append_fixture()
    pid = old_queue.posts[0].publication_id
    altered = ledger.model_copy(deep=True)
    altered.entries[pid].payload_sha256 = sha256_prefixed("changed")
    with pytest.raises(ValueError, match="existing payload or receipt"):
        preview_quote_batch_append(old_queue, old_calendar, altered, new_queue, new_calendar)
    del altered.entries[pid]
    with pytest.raises(ValueError, match="exact existing ledger"):
        preview_quote_batch_append(old_queue, old_calendar, altered, new_queue, new_calendar)


def test_append_preview_blocks_unknown_and_out_of_order_receipts() -> None:
    old_queue, old_calendar, ledger, new_queue, new_calendar = _append_fixture()
    pid = old_queue.posts[0].publication_id
    unknown = ledger.entries[pid].model_dump(mode="json")
    unknown.update(
        state="unknown", provider_effect="may_exist", message_id=None, message_url=None, published_at_utc=None
    )
    ledger.entries[pid] = LedgerEntry.model_validate(unknown)
    with pytest.raises(ValueError, match="unresolved or out-of-order"):
        preview_quote_batch_append(old_queue, old_calendar, ledger, new_queue, new_calendar)

    old_queue, old_calendar, ledger, new_queue, new_calendar = _append_fixture()
    first, second = old_queue.posts
    ledger.entries[first.publication_id] = LedgerEntry(
        publication_id=first.publication_id, payload_sha256=first.payload_sha256
    )
    receipt = _published_entry(second.publication_id, when_utc=datetime(2026, 12, 21, 7, tzinfo=UTC))
    receipt.payload_sha256 = second.payload_sha256
    ledger.entries[second.publication_id] = receipt
    with pytest.raises(ValueError, match="unresolved or out-of-order"):
        preview_quote_batch_append(old_queue, old_calendar, ledger, new_queue, new_calendar)


@pytest.mark.parametrize(
    "trigger, hour", [("31 23 * * *", 20), ("19 0 * * *", 9), ("31 9 * * *", 10), ("47 10 * * *", 15)]
)
def test_long_delay_probe_cannot_prepare_or_open_another_slot(tmp_path, monkeypatch, trigger, hour):
    import runpy
    import yaml
    from scripts import lordchrist_quote_v6_publisher as publisher
    from video_channel_manager.lordchrist_quote_batch import batch_trigger_matches

    workflow = yaml.safe_load((ROOT / ".github/workflows/lordchrist-quote-v6-publisher.yml").read_text())
    step = next(s for s in workflow["jobs"]["scheduled-admission"]["steps"] if s.get("id") == "admission")
    script = tmp_path / "admission.py"
    script.write_text(step["run"].split("python - <<'PY'\n", 1)[1].split("\nPY", 1)[0])
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("TRIGGER_SCHEDULE", trigger)
    now = datetime(2027, 1, 2, hour, 15, tzinfo=MSK)
    monkeypatch.setattr(publisher, "utc_now", lambda: now)
    for name in ("successor_preparation", "preview_batch_schedule", "dispatch_release_and_queue"):
        monkeypatch.setattr(publisher, name, lambda *_a, **_kw: pytest.fail("off-window probe must stop immediately"))
    with pytest.raises(SystemExit) as exited:
        runpy.run_path(str(script))
    assert exited.value.code == 0
    assert output.read_text().splitlines() == ["requires_writer=false"]
    slot = publisher.resolve_quote_slot(now)
    assert slot is None or not batch_trigger_matches(trigger, slot)


def test_quote_trigger_coverage_under_long_scheduler_lag():
    from video_channel_manager.lordchrist_quote_batch import (
        CANONICAL_BATCH_SCHEDULE_CRONS,
        batch_trigger_matches,
        quote_slot_window,
    )

    # Constant delay scenarios, not a delivery guarantee. Include ticks from
    # the previous UTC date and reserve five minutes for the existing gate.
    day = date(2027, 1, 2)
    for slot in ("morning", "evening"):
        start, end = quote_slot_window(day, slot)
        for minutes in range(375, 496):
            times = []
            for trigger in CANONICAL_BATCH_SCHEDULE_CRONS:
                if not batch_trigger_matches(trigger, slot):
                    continue
                minute, hour = map(int, trigger.split()[:2])
                tick = datetime(2027, 1, 2, hour, minute, tzinfo=UTC) + timedelta(minutes=minutes)
                times.extend((tick - timedelta(days=1), tick))
            assert any(start <= tick < end - timedelta(minutes=5) for tick in times), (minutes, slot)
