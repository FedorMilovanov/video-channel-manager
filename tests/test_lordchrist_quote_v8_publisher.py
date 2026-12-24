"""Offline publisher integration tests for chained v6 -> v7 -> v8 quote batches.

These tests never mutate the active v7 config, never activate v8 in the repo,
never touch the 24-25 Dec content drafts, and never contact Telegram.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from scripts import lordchrist_quote_v6_publisher as publisher
from video_channel_manager.lordchrist_charnock_quote_guard import require_clear_quote_batch_for_charnock
from video_channel_manager.lordchrist_cross_track_effect_guard import (
    QUOTE_BATCH_V8_LEDGER_FILENAME,
    require_no_cross_track_unresolved_effects,
)
from video_channel_manager.lordchrist_quote_batch import (
    QuoteBatchCalendar,
    QuoteBatchCalendarSlot,
    QuoteBatchLedger,
    QuoteBatchPost,
    QuoteBatchQueue,
    sha256_prefixed,
    validate_format_a_html,
    verify_predecessor_terminal,
)
from video_channel_manager.telegram_models import LedgerEntry, TargetProof, TelegramLedger

ROOT = Path(__file__).resolve().parents[1]
MSK = ZoneInfo("Europe/Moscow")
SHA = "2248fd2c919dba1cf2ae37bee0b7535ca4ec8031"
V6_REL = publisher.STATE_LEDGER
V7_REL = publisher.BATCH_STATE_LEDGER
V8_REL = publisher.V8_STATE_LEDGER
CHARNOCK_REL = Path("content/telegram/lordchrist/telegraph-v1/publication-ledger.json")
W27_PATH = ROOT / "content/research/lordchrist-golden-quotes-20261217/W27-successor-intake.json"
CANDIDATE_PATH = ROOT / publisher.V8_CANDIDATE_PATH


def _make_target_proof(checked_at: datetime) -> TargetProof:
    return TargetProof(
        schema_name="video-channel-manager.telegram-target-proof",
        schema_version=2,
        chat_id=publisher.EXPECTED_CHAT_ID,
        chat_username="lordchrist",
        chat_title="LordChrist",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        bot_id=publisher.EXPECTED_BOT_ID,
        bot_username=publisher.EXPECTED_BOT_USERNAME,
        checked_at_utc=checked_at,
    )


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _make_v6_ledger_with_manual_canary(v6_queue: Any) -> tuple[TelegramLedger, bytes]:
    entries: dict[str, LedgerEntry] = {}
    for idx, post in enumerate(v6_queue.posts, start=1):
        entries[post.publication_id] = LedgerEntry(
            publication_id=post.publication_id,
            payload_sha256=post.payload_sha256,
            state="published",
            provider_effect="verified",
            intent_id=f"protected-git-v1-{idx:032x}",
            dispatch_mode="manual" if idx == 1 else "scheduled",
            scheduled_slot=None if idx == 1 else "morning",
            workflow_run_id=str(40000000000 + idx),
            workflow_run_attempt="1",
            github_sha=SHA,
            github_workflow_sha=SHA,
            attempted_at_utc=datetime(2026, 11, 10, 7, 0, 0, tzinfo=UTC),
            published_at_utc=datetime(2026, 11, 10, 7, 0, 5, tzinfo=UTC),
            message_id=1600 + idx,
            message_url=f"https://t.me/lordchrist/{1600 + idx}",
            actual_chat_id=publisher.EXPECTED_CHAT_ID,
            actual_chat_username="lordchrist",
            bot_id=publisher.EXPECTED_BOT_ID,
            bot_username=publisher.EXPECTED_BOT_USERNAME,
        )
    ledger = TelegramLedger(
        schema_name="video-channel-manager.telegram-publication-ledger",
        schema_version=3,
        project_key="lord-god-strength",
        channel_username="@lordchrist",
        queue_digest=v6_queue.digest,
        entries=entries,
    )
    return ledger, (ledger.model_dump_json(indent=2) + "\n").encode("utf-8")


def _make_v7_ledger(
    v7_queue: QuoteBatchQueue,
    *,
    a47_state: str = "published",
    a47_effect: str = "verified",
    a47_mode: str | None = "scheduled",
    a47_slot: str | None = "morning",
    a47_msg_id: int = 1663,
) -> tuple[QuoteBatchLedger, bytes]:
    a01_post, a47_post = v7_queue.posts
    a01_entry = LedgerEntry(
        publication_id=a01_post.publication_id,
        payload_sha256=a01_post.payload_sha256,
        state="published",
        provider_effect="verified",
        intent_id="protected-git-v1-d69fd9c44f54c95325f5a419c0509e42",
        dispatch_mode="scheduled",
        scheduled_slot="evening",
        workflow_run_id="50656593487",
        workflow_run_attempt="1",
        github_sha="21bdfe5f8f1a1b946b3b141467fba27848ff413e",
        github_workflow_sha="21bdfe5f8f1a1b946b3b141467fba27848ff413e",
        attempted_at_utc=datetime(2026, 12, 20, 17, 27, 3, tzinfo=UTC),
        published_at_utc=datetime(2026, 12, 20, 17, 27, 11, tzinfo=UTC),
        message_id=1662,
        message_url="https://t.me/lordchrist/1662",
        actual_chat_id=publisher.EXPECTED_CHAT_ID,
        actual_chat_username="lordchrist",
        bot_id=publisher.EXPECTED_BOT_ID,
        bot_username=publisher.EXPECTED_BOT_USERNAME,
    )
    if a47_state == "published":
        a47_entry = LedgerEntry(
            publication_id=a47_post.publication_id,
            payload_sha256=a47_post.payload_sha256,
            state="published",
            provider_effect="verified",
            intent_id="protected-git-v1-a4700000000000000000000000000001",
            dispatch_mode=a47_mode,
            scheduled_slot=a47_slot,
            workflow_run_id="50700000001",
            workflow_run_attempt="1",
            github_sha=SHA,
            github_workflow_sha=SHA,
            attempted_at_utc=datetime(2026, 12, 21, 7, 5, 0, tzinfo=UTC),
            published_at_utc=datetime(2026, 12, 21, 7, 5, 10, tzinfo=UTC),
            message_id=a47_msg_id,
            message_url=f"https://t.me/lordchrist/{a47_msg_id}",
            actual_chat_id=publisher.EXPECTED_CHAT_ID,
            actual_chat_username="lordchrist",
            bot_id=publisher.EXPECTED_BOT_ID,
            bot_username=publisher.EXPECTED_BOT_USERNAME,
        )
    elif a47_state in {"dispatching", "unknown"}:
        a47_entry = LedgerEntry(
            publication_id=a47_post.publication_id,
            payload_sha256=a47_post.payload_sha256,
            state=a47_state,
            provider_effect="may_exist",
            intent_id="protected-git-v1-a4700000000000000000000000000002",
            dispatch_mode="scheduled",
            scheduled_slot="morning",
            workflow_run_id="50700000002",
            workflow_run_attempt="1",
            github_sha=SHA,
            github_workflow_sha=SHA,
            attempted_at_utc=datetime(2026, 12, 21, 7, 5, 0, tzinfo=UTC),
            actual_chat_id=publisher.EXPECTED_CHAT_ID,
            actual_chat_username="lordchrist",
            bot_id=publisher.EXPECTED_BOT_ID,
            bot_username=publisher.EXPECTED_BOT_USERNAME,
        )
    elif a47_state == "failed":
        a47_entry = LedgerEntry(
            publication_id=a47_post.publication_id,
            payload_sha256=a47_post.payload_sha256,
            state="failed",
            provider_effect=a47_effect,
            last_error="simulated 400 error",
        )
    else:
        a47_entry = LedgerEntry(
            publication_id=a47_post.publication_id,
            payload_sha256=a47_post.payload_sha256,
            state=a47_state,
            provider_effect=a47_effect,
        )
    ledger = QuoteBatchLedger(
        schema_name="video-channel-manager.telegram-quote-batch-ledger",
        schema_version=1,
        release_id=v7_queue.release_id,
        predecessor_queue_digest=v7_queue.predecessor_queue_digest,
        predecessor_ledger_sha256=v7_queue.predecessor_ledger_sha256,
        queue_digest=v7_queue.digest,
        entries={a01_post.publication_id: a01_entry, a47_post.publication_id: a47_entry},
    )
    return ledger, (ledger.model_dump_json(indent=2) + "\n").encode("utf-8")


def _build_v8_release_files(
    *,
    v7_queue: QuoteBatchQueue,
    v7_ledger_sha256: str,
) -> tuple[QuoteBatchQueue, QuoteBatchCalendar, dict[str, Any], dict[str, Any]]:
    candidate = json.loads(CANDIDATE_PATH.read_text(encoding="utf-8"))
    w27 = {item["research_id"]: item for item in json.loads(W27_PATH.read_text(encoding="utf-8"))["items"]}
    posts = tuple(QuoteBatchPost.model_validate(item) for item in candidate["posts"])
    v8_queue = QuoteBatchQueue(
        schema_name="video-channel-manager.lordchrist-quote-batch-queue",
        schema_version=1,
        release_id=candidate["release_id"],
        predecessor_queue_digest=v7_queue.digest,
        predecessor_ledger_sha256=v7_ledger_sha256,
        posts=posts,
    )
    calendar = QuoteBatchCalendar(
        schema_name="video-channel-manager.lordchrist-quote-batch-calendar",
        schema_version=1,
        release_id=v8_queue.release_id,
        queue_digest=v8_queue.digest,
        slots=tuple(QuoteBatchCalendarSlot.model_validate(item) for item in candidate["calendar_slots"]),
    )
    items: list[dict[str, Any]] = []
    for post in posts:
        src = w27[post.research_id]
        items.append(
            {
                "research_id": post.research_id,
                "runtime_publication_id": post.publication_id,
                "author": post.author,
                "work": post.work,
                "source_url": post.source_url,
                "source_span": src["source_span"],
                "source_span_sha256": post.source_span_sha256,
                "russian_translation": src["russian_translation"],
                "translation_sha256": post.translation_sha256,
                "html_preview": post.html_text,
                "html_preview_sha256": post.preview_html_sha256,
                "format": post.format_code,
                "editorial_verdict": "PASS_MEANING",
                "original_collation": "verified_before_intake",
                "russian_translation_review": "verified_before_intake",
                "contiguous_source_span_verified": True,
                "formal_rights_clearance": True,
                "admitted": True,
                "provider_writes_authorized": True,
                "independent_review": None,
                "intake_acceptance": {
                    "schema_name": "lordchrist.quote-preaccepted-v1",
                    "release_id": v8_queue.release_id,
                    "accepted_by": "Offline test fixture",
                    "accepted_at_utc": "2026-12-20T18:00:00Z",
                    "source_evidence": "test-source-evidence",
                    "translation_evidence": "test-translation-evidence",
                    "meaning_evidence": "test-meaning-evidence",
                    "rights_evidence": "test-rights-evidence",
                },
            }
        )
    review_doc = {
        "schema_name": "video-channel-manager.lordchrist-quote-batch-review-candidate",
        "schema_version": 1,
        "release_id": v8_queue.release_id,
        "queue_digest": v8_queue.digest,
        "calendar": calendar.model_dump(mode="json"),
        "items": items,
    }
    review_bytes = (json.dumps(review_doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    activation_doc = {
        "schema_name": "video-channel-manager.lordchrist-quote-batch-activation",
        "schema_version": 2,
        "release_id": v8_queue.release_id,
        "channel_username": "@lordchrist",
        "queue_digest": v8_queue.digest,
        "review_sha256": sha256_prefixed(review_bytes),
        "automatic_execution": True,
        "intake_schema": "preaccepted-v1",
    }
    return v8_queue, calendar, review_doc, activation_doc


def _setup_workspace(
    tmp_path: Path,
    *,
    activate_v8: bool = False,
    a47_state: str = "published",
    a47_effect: str = "verified",
    a47_mode: str | None = "scheduled",
    a47_slot: str | None = "morning",
    v8_ledger: QuoteBatchLedger | None = None,
    candidate_override: dict[str, Any] | None = None,
) -> tuple[Path, Path, Any, TelegramLedger, bytes, QuoteBatchQueue, QuoteBatchLedger, bytes, QuoteBatchQueue]:
    ws = tmp_path / "ws"
    ws.mkdir(parents=True)
    for rel in (
        publisher.BATCH_ACTIVATION_PATH,
        publisher.BATCH_QUEUE_PATH,
        publisher.BATCH_REVIEW_PATH,
        publisher.V8_CANDIDATE_PATH,
    ):
        dest = ws / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dest)
    if candidate_override is not None:
        (ws / publisher.V8_CANDIDATE_PATH).write_text(
            json.dumps(candidate_override, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    v6_queue = publisher.active_release_and_queue(ROOT)
    v6_ledger, v6_bytes = _make_v6_ledger_with_manual_canary(v6_queue)
    v6_proof = verify_predecessor_terminal(v6_queue, v6_ledger, raw_ledger_bytes=v6_bytes)

    v7_base = QuoteBatchQueue.model_validate_json((ROOT / publisher.BATCH_QUEUE_PATH).read_text(encoding="utf-8"))
    v7_queue = v7_base.model_copy(
        update={
            "predecessor_queue_digest": v6_proof.predecessor_queue_digest,
            "predecessor_ledger_sha256": v6_proof.predecessor_ledger_sha256,
        }
    )
    # Rewrite v7 activation/queue/review in the temp workspace to bind our offline v6 snapshot.
    v7_review = json.loads((ROOT / publisher.BATCH_REVIEW_PATH).read_text(encoding="utf-8"))
    v7_review["queue_digest"] = v7_queue.digest
    v7_review["calendar"]["queue_digest"] = v7_queue.digest
    v7_review_bytes = (json.dumps(v7_review, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    v7_activation = json.loads((ROOT / publisher.BATCH_ACTIVATION_PATH).read_text(encoding="utf-8"))
    v7_activation["queue_digest"] = v7_queue.digest
    v7_activation["review_sha256"] = sha256_prefixed(v7_review_bytes)
    (ws / publisher.BATCH_QUEUE_PATH).write_text(v7_queue.model_dump_json(indent=2) + "\n", encoding="utf-8")
    (ws / publisher.BATCH_REVIEW_PATH).write_bytes(v7_review_bytes)
    (ws / publisher.BATCH_ACTIVATION_PATH).write_text(json.dumps(v7_activation, indent=2) + "\n", encoding="utf-8")

    v7_ledger, v7_bytes = _make_v7_ledger(
        v7_queue, a47_state=a47_state, a47_effect=a47_effect, a47_mode=a47_mode, a47_slot=a47_slot
    )
    v7_ledger_sha = sha256_prefixed(v7_bytes)
    if candidate_override is None:
        bound_candidate = json.loads(CANDIDATE_PATH.read_text(encoding="utf-8"))
        bound_candidate["predecessor_queue_digest"] = v7_queue.digest
        (ws / publisher.V8_CANDIDATE_PATH).write_text(
            json.dumps(bound_candidate, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    v8_queue, _v8_cal, v8_review_doc, v8_activation_doc = _build_v8_release_files(
        v7_queue=v7_queue, v7_ledger_sha256=v7_ledger_sha
    )
    if activate_v8:
        (ws / publisher.V8_QUEUE_PATH).write_text(v8_queue.model_dump_json(indent=2) + "\n", encoding="utf-8")
        v8_review_bytes = (json.dumps(v8_review_doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        (ws / publisher.V8_REVIEW_PATH).write_bytes(v8_review_bytes)
        (ws / publisher.V8_ACTIVATION_PATH).write_text(json.dumps(v8_activation_doc, indent=2) + "\n", encoding="utf-8")

    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "--bare", "--initial-branch=state/lordchrist-telegram", str(bare))
    state_root = ws / publisher.STATE_PATH
    state_root.mkdir(parents=True)
    _git(state_root, "init", "--initial-branch=state/lordchrist-telegram")
    _git(state_root, "remote", "add", "origin", str(bare))

    (state_root / V6_REL).parent.mkdir(parents=True, exist_ok=True)
    (state_root / V6_REL).write_bytes(v6_bytes)
    (state_root / V7_REL).write_bytes(v7_bytes)
    if v8_ledger is not None:
        (state_root / V8_REL).write_text(v8_ledger.model_dump_json(indent=2) + "\n", encoding="utf-8")
    (state_root / CHARNOCK_REL).parent.mkdir(parents=True, exist_ok=True)
    (state_root / CHARNOCK_REL).write_text(
        json.dumps(
            {
                "schema_name": "video-channel-manager.lordchrist-telegraph-ledger",
                "schema_version": 1,
                "project_key": "lord-god-strength",
                "entries": {
                    "charnock-test-01": {
                        "publication_id": "charnock-test-01",
                        "state": "published",
                        "provider_effect": "verified",
                        "telegram_chat_id": publisher.EXPECTED_CHAT_ID,
                    }
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    _git(state_root, "add", ".")
    _git(state_root, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-m", "seed state")
    _git(state_root, "push", "-u", "origin", "state/lordchrist-telegram")
    return ws, state_root, v6_queue, v6_ledger, v6_bytes, v7_queue, v7_ledger, v7_bytes, v8_queue


def test_repo_v8_activation_binds_exact_v7_and_keeps_candidate_frozen() -> None:
    """Owner-authorized v8 activation binds exact terminal v7 while leaving v7 and frozen candidate intact."""
    v7 = publisher.load_batch_release_context(ROOT)
    assert v7 is not None
    assert v7.queue.release_id == "lordchrist-quote-v7-christmas-2026"
    assert [post.research_id for post in v7.queue.posts] == ["A01", "A47"]
    candidate = json.loads(CANDIDATE_PATH.read_text(encoding="utf-8"))
    assert candidate["release_state"] == "provider_inert_candidate"
    assert candidate["release_authorized"] is False
    assert candidate["provider_writes_authorized"] is False
    v8 = publisher.load_v8_release_context(ROOT)
    assert v8 is not None
    assert v8.queue.release_id == "lordchrist-quote-v8-christmas-2026"
    assert v8.queue.predecessor_queue_digest == v7.queue.digest
    assert (
        v8.queue.predecessor_ledger_sha256 == "sha256:6e95c954060a0c4373f9b289c34c10cff83d6f7f2a545d8ded8fb26e4ada8c5a"
    )
    assert [post.research_id for post in v8.queue.posts] == ["A12", "A58", "A29", "A02", "A56", "A23"]
    assert v8.activation_version == 2


def test_v8_inactive_preserves_v7_selection(tmp_path: Path) -> None:
    ws, _sr, _v6q, _v6l, _v6b, _v7q, _v7l, _v7b, _v8q = _setup_workspace(
        tmp_path,
        activate_v8=False,
        a47_state="pending",
        a47_effect="impossible",
    )
    with (
        patch.object(publisher, "guard_cross_track"),
        patch.object(publisher, "dispatch_release_and_queue", return_value=_v6q),
    ):
        hint = publisher.preview_batch_schedule(
            ws,
            now=datetime(2026, 12, 21, 10, 15, tzinfo=MSK),
            github_get=lambda *a, **k: {},
            github_token="",
        )
    assert hint["status"] == "candidate"
    assert hint["publication_id"] == "lordchrist-christmas-a47"
    assert hint["release_id"] == "lordchrist-quote-v7-christmas-2026"


@pytest.mark.parametrize(
    ("a47_state", "a47_effect", "match"),
    [
        ("pending", "impossible", "predecessor is not terminal: lordchrist-christmas-a47"),
        ("dispatching", "may_exist", "predecessor is not terminal: lordchrist-christmas-a47"),
        ("unknown", "may_exist", "predecessor is not terminal: lordchrist-christmas-a47"),
        ("failed", "confirmed_absent", "predecessor is not terminal: lordchrist-christmas-a47"),
        ("skipped", "impossible", "required upstream publication lacks a verified receipt: lordchrist-christmas-a47"),
    ],
)
def test_v8_transition_closed_without_verified_a47_receipt(
    tmp_path: Path, a47_state: str, a47_effect: str, match: str
) -> None:
    ws, _sr, v6_queue, _v6l, _v6b, _v7q, _v7l, _v7b, _v8q = _setup_workspace(
        tmp_path,
        activate_v8=True,
        a47_state=a47_state,
        a47_effect=a47_effect,
    )
    with (
        patch.object(publisher, "guard_cross_track"),
        patch.object(publisher, "dispatch_release_and_queue", return_value=v6_queue),
    ):
        with pytest.raises(ValueError, match=match):
            publisher.preview_batch_schedule(
                ws,
                now=datetime(2026, 12, 21, 20, 15, tzinfo=MSK),
                github_get=lambda *a, **k: {},
                github_token="",
            )


def test_v8_selects_exactly_first_card_a12_with_verified_a47_and_prepares_intent(tmp_path: Path) -> None:
    ws, _sr, v6_queue, v6_ledger, v6_bytes, v7_queue, v7_ledger, v7_bytes, _v8_queue = _setup_workspace(
        tmp_path,
        activate_v8=True,
        a47_state="published",
        a47_effect="verified",
        a47_mode="scheduled",
        a47_slot="morning",
    )
    with (
        patch.object(publisher, "guard_cross_track"),
        patch.object(publisher, "dispatch_release_and_queue", return_value=v6_queue),
    ):
        morning = publisher.preview_batch_schedule(
            ws,
            now=datetime(2026, 12, 21, 10, 15, tzinfo=MSK),
            github_get=lambda *a, **k: {},
            github_token="",
        )
        evening = publisher.preview_batch_schedule(
            ws,
            now=datetime(2026, 12, 21, 20, 15, tzinfo=MSK),
            github_get=lambda *a, **k: {},
            github_token="",
        )
    assert morning["status"] == "closed"
    assert evening["status"] == "candidate"
    assert evening["publication_id"] == "lordchrist-christmas-a12"
    assert evening["release_id"] == "lordchrist-quote-v8-christmas-2026"
    assert evening["needs_initialization"] is True

    v8_ctx = publisher.load_v8_release_context(ws)
    assert v8_ctx is not None
    v8_ledger = publisher._pending_batch_ledger(v8_ctx.queue)
    now = datetime(2026, 12, 21, 20, 15, tzinfo=MSK).astimezone(UTC)
    target = _make_target_proof(now)
    # Without root v6 ancestor, chained preview MUST fail closed.
    with pytest.raises(ValueError, match="requires exact root v6 and v7 ancestors"):
        publisher.prepare_batch_intent_preview(
            v8_ctx.queue,
            v8_ledger,
            predecessor_queue=v7_queue,
            predecessor_ledger=v7_ledger,
            predecessor_ledger_bytes=v7_bytes,
            item=v8_ctx.items["lordchrist-christmas-a12"],
            review_path=publisher.V8_REVIEW_PATH.as_posix(),
            review_bytes=v8_ctx.review_bytes,
            github_get=lambda *a, **k: {},
            github_token="",
            target=target,
            mode="scheduled",
            scheduled_slot="evening",
            expected_id=None,
            now=now,
            run_id="50700000099",
            run_attempt="1",
            github_sha=SHA,
            github_workflow_sha=SHA,
            calendar=v8_ctx.calendar,
            activation_version=2,
        )
    # With root v6 ancestor, manual canary is satisfied and A12 intent is prepared.
    envelope, prepared = publisher.prepare_batch_intent_preview(
        v8_ctx.queue,
        v8_ledger,
        predecessor_queue=v7_queue,
        predecessor_ledger=v7_ledger,
        predecessor_ledger_bytes=v7_bytes,
        item=v8_ctx.items["lordchrist-christmas-a12"],
        review_path=publisher.V8_REVIEW_PATH.as_posix(),
        review_bytes=v8_ctx.review_bytes,
        github_get=lambda *a, **k: {},
        github_token="",
        target=target,
        mode="scheduled",
        scheduled_slot="evening",
        expected_id=None,
        now=now,
        run_id="50700000099",
        run_attempt="1",
        github_sha=SHA,
        github_workflow_sha=SHA,
        calendar=v8_ctx.calendar,
        activation_version=2,
        root_queue=v6_queue,
        root_ledger=v6_ledger,
        root_ledger_bytes=v6_bytes,
    )
    assert envelope.publication_id == "lordchrist-christmas-a12"
    assert prepared.entries["lordchrist-christmas-a12"].state == "dispatching"
    assert prepared.entries["lordchrist-christmas-a12"].provider_effect == "may_exist"
    assert prepared.entries["lordchrist-christmas-a58"].state == "pending"


def test_v8_manual_a47_closes_remaining_day_and_rejects_candidate_drift(tmp_path: Path) -> None:
    ws, _sr, v6_queue, _v6l, _v6b, _v7q, _v7l, _v7b, _v8q = _setup_workspace(
        tmp_path,
        activate_v8=True,
        a47_state="published",
        a47_effect="verified",
        a47_mode="manual",
        a47_slot=None,
    )
    with (
        patch.object(publisher, "guard_cross_track"),
        patch.object(publisher, "dispatch_release_and_queue", return_value=v6_queue),
    ):
        closed = publisher.preview_batch_schedule(
            ws,
            now=datetime(2026, 12, 21, 20, 15, tzinfo=MSK),
            github_get=lambda *a, **k: {},
            github_token="",
        )
    assert closed["status"] == "closed"
    assert "manual quote publication already verified" in closed["reason"]

    # Mutating the inert candidate flag makes load_v8_release_context fail closed.
    bad_candidate = json.loads(CANDIDATE_PATH.read_text(encoding="utf-8"))
    bad_candidate["provider_writes_authorized"] = True
    (ws / publisher.V8_CANDIDATE_PATH).write_text(json.dumps(bad_candidate), encoding="utf-8")
    with pytest.raises(ValueError, match="must remain provider_inert_candidate"):
        publisher.load_v8_release_context(ws)


def test_v8_uncertain_outcome_never_retries_and_blocks_cross_track_and_charnock(tmp_path: Path) -> None:
    ws_seed, _sr, v6_queue, v6_ledger, v6_bytes, v7_queue, v7_ledger, v7_bytes, _v8_queue = _setup_workspace(
        tmp_path / "seed",
        activate_v8=True,
    )
    v8_ctx = publisher.load_v8_release_context(ws_seed)
    assert v8_ctx is not None
    v8_pending = publisher._pending_batch_ledger(v8_ctx.queue)
    now = datetime(2026, 12, 21, 20, 15, tzinfo=MSK).astimezone(UTC)
    target = _make_target_proof(now)
    envelope, prepared = publisher.prepare_batch_intent_preview(
        v8_ctx.queue,
        v8_pending,
        predecessor_queue=v7_queue,
        predecessor_ledger=v7_ledger,
        predecessor_ledger_bytes=v7_bytes,
        item=v8_ctx.items["lordchrist-christmas-a12"],
        review_path=publisher.V8_REVIEW_PATH.as_posix(),
        review_bytes=v8_ctx.review_bytes,
        github_get=lambda *a, **k: {},
        github_token="",
        target=target,
        mode="scheduled",
        scheduled_slot="evening",
        expected_id=None,
        now=now,
        run_id="50700000100",
        run_attempt="1",
        github_sha=SHA,
        github_workflow_sha=SHA,
        calendar=v8_ctx.calendar,
        activation_version=2,
        root_queue=v6_queue,
        root_ledger=v6_ledger,
        root_ledger_bytes=v6_bytes,
    )
    # 1) Missing/timeout provider response becomes unknown/may_exist.
    uncertain_ledger, outcome = publisher._prepare_batch_provider_outcome(
        v8_ctx.queue,
        prepared,
        envelope,
        predecessor_queue=v7_queue,
        predecessor_ledger=v7_ledger,
        predecessor_ledger_bytes=v7_bytes,
        message=None,
        observed_at=datetime(2026, 12, 21, 20, 15, 30, tzinfo=MSK).astimezone(UTC),
        root_ledger=v6_ledger,
        root_ledger_bytes=v6_bytes,
    )
    assert outcome["state"] == "unknown"
    assert outcome["provider_effect"] == "may_exist"

    # 2) Reusing an older v6 message_id also stays unknown/may_exist (never verified!).
    v6_msg_id = next(e.message_id for e in v6_ledger.entries.values() if e.message_id is not None)
    _, plain, _ = publisher.make_rendered_batch(v8_ctx.queue.posts[0])
    replayed_ledger, replayed_outcome = publisher._prepare_batch_provider_outcome(
        v8_ctx.queue,
        prepared,
        envelope,
        predecessor_queue=v7_queue,
        predecessor_ledger=v7_ledger,
        predecessor_ledger_bytes=v7_bytes,
        message={
            "chat": {"id": publisher.EXPECTED_CHAT_ID, "username": "lordchrist", "type": "channel"},
            "text": plain,
            "entities": [],
            "message_id": v6_msg_id,
        },
        observed_at=datetime(2026, 12, 21, 20, 15, 30, tzinfo=MSK).astimezone(UTC),
        root_ledger=v6_ledger,
        root_ledger_bytes=v6_bytes,
    )
    assert replayed_outcome["state"] == "unknown"
    assert replayed_outcome["provider_effect"] == "may_exist"
    assert replayed_ledger.entries["lordchrist-christmas-a12"].message_id is None

    # 3) Persisting uncertain v8 ledger blocks future preview, cross-track guard, and Charnock!
    ws_blocked, state_blocked, *_ = _setup_workspace(
        tmp_path / "blocked",
        activate_v8=True,
        v8_ledger=uncertain_ledger,
    )
    with (
        patch.object(publisher, "guard_cross_track"),
        patch.object(publisher, "dispatch_release_and_queue", return_value=v6_queue),
    ):
        later = publisher.preview_batch_schedule(
            ws_blocked,
            now=datetime(2026, 12, 22, 10, 15, tzinfo=MSK),
            github_get=lambda *a, **k: {},
            github_token="",
        )
    assert later["status"] == "closed"
    assert "lordchrist-christmas-a12 in unknown/may_exist" in later["reason"]

    with patch(
        "video_channel_manager.lordchrist_charnock_quote_guard._require_state_origin",
        return_value=None,
    ):
        with pytest.raises(ValueError, match="unresolved quote batch effect blocks Charnock: lordchrist-christmas-a12"):
            require_clear_quote_batch_for_charnock(state_blocked)

    # Cross-track guard blocks on uncertain v8 ledger and rejects bogus witness filenames.
    with pytest.raises(ValueError, match="unsupported quote batch effect witness ledger"):
        require_no_cross_track_unresolved_effects(
            profile_path=ROOT / publisher.PROFILE_PATH,
            legacy_queue_path=ROOT / publisher.LEGACY_QUEUE,
            legacy_ledger_path=state_blocked / publisher.LEGACY_LEDGER,
            research_ledger_path=state_blocked / "content/telegram/lordchrist/research-v2/publication-ledger.json",
            own_quote_batch_ledger_filename="arbitrary.json",
        )
    # Cross-track guard detects unresolved quote_batch_v8 directly.
    from video_channel_manager.lordchrist_cross_track_effect_guard import (
        load_optional_quote_batch_ledger,
        require_no_unresolved_provider_effects_across_tracks,
    )
    from video_channel_manager.telegram_channel_profile import load_channel_profile

    profile = load_channel_profile(ROOT / publisher.PROFILE_PATH)
    loaded_v8 = load_optional_quote_batch_ledger(state_blocked / V8_REL, profile=profile)
    assert loaded_v8 is not None
    with pytest.raises(ValueError, match="quote_batch_v8=lordchrist-christmas-a12"):
        require_no_unresolved_provider_effects_across_tracks(tracks={"quote_batch_v8": loaded_v8.entries.values()})


def test_v8_track_persistence_and_outcome_use_separate_ledger_and_dispatch_dir(tmp_path: Path) -> None:
    """Persist -> claim -> outcome on v8 keeps v6 and v7 ledgers byte-for-byte intact."""
    ws, state_root, v6_queue, v6_ledger, v6_bytes, v7_queue, v7_ledger, v7_bytes, _v8q = _setup_workspace(
        tmp_path,
        activate_v8=True,
    )
    v8_ctx = publisher.load_v8_release_context(ws)
    assert v8_ctx is not None
    v8_pending = publisher._pending_batch_ledger(v8_ctx.queue)
    (state_root / V8_REL).write_text(v8_pending.model_dump_json(indent=2) + "\n", encoding="utf-8")
    _git(state_root, "add", V8_REL.as_posix())
    _git(state_root, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-m", "init v8")
    _git(state_root, "push", "origin", "state/lordchrist-telegram")

    now = datetime(2026, 12, 21, 20, 15, tzinfo=MSK).astimezone(UTC)
    target = _make_target_proof(now)
    envelope, prepared = publisher.prepare_batch_intent_preview(
        v8_ctx.queue,
        v8_pending,
        predecessor_queue=v7_queue,
        predecessor_ledger=v7_ledger,
        predecessor_ledger_bytes=v7_bytes,
        item=v8_ctx.items["lordchrist-christmas-a12"],
        review_path=publisher.V8_REVIEW_PATH.as_posix(),
        review_bytes=v8_ctx.review_bytes,
        github_get=lambda *a, **k: {},
        github_token="",
        target=target,
        mode="scheduled",
        scheduled_slot="evening",
        expected_id=None,
        now=now,
        run_id="50700000200",
        run_attempt="1",
        github_sha=SHA,
        github_workflow_sha=SHA,
        calendar=v8_ctx.calendar,
        activation_version=2,
        root_queue=v6_queue,
        root_ledger=v6_ledger,
        root_ledger_bytes=v6_bytes,
    )
    # Persist and consume strictly on _V8_BATCH_TRACK.
    with (
        patch.object(publisher, "_require_state_origin", return_value=None),
        patch(
            "video_channel_manager.telegram_multichannel_cli._require_state_origin",
            return_value=None,
        ),
    ):
        # Missing or tampered root v6 ledger bytes must fail closed before writing intent.
        with pytest.raises(ValueError, match="root v6 ledger bytes"):
            publisher._persist_batch_intent(
                ws,
                v8_ctx.queue,
                v8_pending,
                prepared,
                envelope,
                predecessor_ledger_bytes=v7_bytes,
                track=publisher._V8_BATCH_TRACK,
            )
        with pytest.raises(ValueError, match="exact committed ledgers"):
            publisher._persist_batch_intent(
                ws,
                v8_ctx.queue,
                v8_pending,
                prepared,
                envelope,
                predecessor_ledger_bytes=v7_bytes,
                track=publisher._V8_BATCH_TRACK,
                root_ledger_bytes=v6_bytes + b" ",
            )
        publisher._persist_batch_intent(
            ws,
            v8_ctx.queue,
            v8_pending,
            prepared,
            envelope,
            predecessor_ledger_bytes=v7_bytes,
            track=publisher._V8_BATCH_TRACK,
            root_ledger_bytes=v6_bytes,
        )
        publisher._consume_batch_intent(
            ws,
            v8_ctx.queue,
            prepared,
            envelope,
            track=publisher._V8_BATCH_TRACK,
        )
        assert (state_root / publisher.V8_DISPATCH_DIR / "50700000200-1/dispatch.json").is_file()
        assert (state_root / publisher.V8_DISPATCH_DIR / "50700000200-1/claim.json").is_file()
        assert not (state_root / publisher.BATCH_DISPATCH_DIR / "50700000200-1").exists()

        # Cross-track witness with mismatched track fails; matching v8 track succeeds.
        assert publisher._V8_BATCH_TRACK.ledger_filename == QUOTE_BATCH_V8_LEDGER_FILENAME
        with pytest.raises(ValueError, match="unsupported quote batch track binding"):
            publisher._require_canonical_batch_track(
                publisher._BatchTrackSpec(
                    name="v8",
                    activation_path=publisher.V8_ACTIVATION_PATH,
                    queue_path=publisher.V8_QUEUE_PATH,
                    review_path=publisher.V8_REVIEW_PATH,
                    state_ledger_path=publisher.BATCH_STATE_LEDGER,  # mismatched!
                    predecessor_ledger_path=publisher.BATCH_STATE_LEDGER,
                    dispatch_dir=publisher.V8_DISPATCH_DIR,
                    ledger_filename=QUOTE_BATCH_V8_LEDGER_FILENAME,
                )
            )

        # Missing or tampered root v6 ledger bytes must fail closed before writing outcome.
        with pytest.raises(ValueError, match="root v6 ledger and bytes"):
            publisher._persist_batch_provider_outcome(
                ws,
                v8_ctx.queue,
                prepared,
                envelope,
                predecessor_queue=v7_queue,
                predecessor_ledger=v7_ledger,
                predecessor_ledger_bytes=v7_bytes,
                message=None,
                observed_at=datetime(2026, 12, 21, 20, 15, 25, tzinfo=MSK).astimezone(UTC),
                track=publisher._V8_BATCH_TRACK,
                root_ledger=v6_ledger,
            )
        with pytest.raises(ValueError, match="exact committed ledgers"):
            publisher._persist_batch_provider_outcome(
                ws,
                v8_ctx.queue,
                prepared,
                envelope,
                predecessor_queue=v7_queue,
                predecessor_ledger=v7_ledger,
                predecessor_ledger_bytes=v7_bytes,
                message=None,
                observed_at=datetime(2026, 12, 21, 20, 15, 25, tzinfo=MSK).astimezone(UTC),
                track=publisher._V8_BATCH_TRACK,
                root_ledger=v6_ledger,
                root_ledger_bytes=v6_bytes + b" ",
            )
        # Record uncertain outcome (timeout) -> v8 ledger stays unknown/may_exist; v6 & v7 untouched.
        outcome = publisher._persist_batch_provider_outcome(
            ws,
            v8_ctx.queue,
            prepared,
            envelope,
            predecessor_queue=v7_queue,
            predecessor_ledger=v7_ledger,
            predecessor_ledger_bytes=v7_bytes,
            message=None,
            observed_at=datetime(2026, 12, 21, 20, 15, 25, tzinfo=MSK).astimezone(UTC),
            track=publisher._V8_BATCH_TRACK,
            root_ledger=v6_ledger,
            root_ledger_bytes=v6_bytes,
        )
        assert outcome["state"] == "unknown"
        assert outcome["provider_effect"] == "may_exist"
        assert (state_root / publisher.V8_DISPATCH_DIR / "50700000200-1/outcome.json").is_file()
        assert (state_root / V6_REL).read_bytes() == v6_bytes
        assert (state_root / V7_REL).read_bytes() == v7_bytes
        saved_v8 = QuoteBatchLedger.model_validate_json((state_root / V8_REL).read_text(encoding="utf-8"))
        assert saved_v8.entries["lordchrist-christmas-a12"].state == "unknown"
        assert saved_v8.entries["lordchrist-christmas-a12"].provider_effect == "may_exist"
        assert saved_v8.entries["lordchrist-christmas-a58"].state == "pending"
        # Second outcome persist for same run must fail closed (no replay / overwrite).
        with pytest.raises(ValueError, match="already exists"):
            publisher._persist_batch_provider_outcome(
                ws,
                v8_ctx.queue,
                prepared,
                envelope,
                predecessor_queue=v7_queue,
                predecessor_ledger=v7_ledger,
                predecessor_ledger_bytes=v7_bytes,
                message=None,
                observed_at=datetime(2026, 12, 21, 20, 15, 30, tzinfo=MSK).astimezone(UTC),
                track=publisher._V8_BATCH_TRACK,
                root_ledger=v6_ledger,
                root_ledger_bytes=v6_bytes,
            )
    # Verify rendered HTML matches Format-A for A12.
    rich, plain, _entities = publisher.make_rendered_batch(v8_ctx.queue.posts[0])
    assert plain == validate_format_a_html(rich).plain_text


def test_v8_outcome_rejects_mismatched_root_v6_ledger_model_and_bytes(tmp_path: Path) -> None:
    """Exact protected v6 bytes paired with a forged empty root_ledger must fail before outcome write."""
    ws, state_root, v6_queue, v6_ledger, v6_bytes, v7_queue, v7_ledger, v7_bytes, _v8q = _setup_workspace(
        tmp_path,
        activate_v8=True,
    )
    v8_ctx = publisher.load_v8_release_context(ws)
    assert v8_ctx is not None
    v8_pending = publisher._pending_batch_ledger(v8_ctx.queue)
    (state_root / V8_REL).write_text(v8_pending.model_dump_json(indent=2) + "\n", encoding="utf-8")
    _git(state_root, "add", V8_REL.as_posix())
    _git(state_root, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-m", "init v8")
    _git(state_root, "push", "origin", "state/lordchrist-telegram")

    now = datetime(2026, 12, 21, 20, 15, tzinfo=MSK).astimezone(UTC)
    envelope, prepared = publisher.prepare_batch_intent_preview(
        v8_ctx.queue,
        v8_pending,
        predecessor_queue=v7_queue,
        predecessor_ledger=v7_ledger,
        predecessor_ledger_bytes=v7_bytes,
        item=v8_ctx.items["lordchrist-christmas-a12"],
        review_path=publisher.V8_REVIEW_PATH.as_posix(),
        review_bytes=v8_ctx.review_bytes,
        github_get=lambda *a, **k: {},
        github_token="",
        target=_make_target_proof(now),
        mode="scheduled",
        scheduled_slot="evening",
        expected_id=None,
        now=now,
        run_id="50700000201",
        run_attempt="1",
        github_sha=SHA,
        github_workflow_sha=SHA,
        calendar=v8_ctx.calendar,
        activation_version=2,
        root_queue=v6_queue,
        root_ledger=v6_ledger,
        root_ledger_bytes=v6_bytes,
    )
    reused_v6_mid = next(entry.message_id for entry in v6_ledger.entries.values() if entry.message_id is not None)
    forged_root = TelegramLedger(
        schema_name=v6_ledger.schema_name,
        schema_version=v6_ledger.schema_version,
        project_key=v6_ledger.project_key,
        channel_username=v6_ledger.channel_username,
        queue_digest=v6_ledger.queue_digest,
        entries={
            key: LedgerEntry(publication_id=key, payload_sha256=entry.payload_sha256)
            for key, entry in v6_ledger.entries.items()
        },
    )
    _, plain, entities = publisher.make_rendered_batch(v8_ctx.queue.posts[0])
    reused_message = {
        "message_id": reused_v6_mid,
        "chat": {"id": publisher.EXPECTED_CHAT_ID, "username": "lordchrist", "type": "channel"},
        "text": plain,
        "entities": [entity.model_dump(mode="json", exclude_none=True) for entity in entities],
    }
    with (
        patch.object(publisher, "_require_state_origin", return_value=None),
        patch(
            "video_channel_manager.telegram_multichannel_cli._require_state_origin",
            return_value=None,
        ),
    ):
        publisher._persist_batch_intent(
            ws,
            v8_ctx.queue,
            v8_pending,
            prepared,
            envelope,
            predecessor_ledger_bytes=v7_bytes,
            track=publisher._V8_BATCH_TRACK,
            root_ledger_bytes=v6_bytes,
        )
        publisher._consume_batch_intent(
            ws,
            v8_ctx.queue,
            prepared,
            envelope,
            track=publisher._V8_BATCH_TRACK,
        )
        with pytest.raises(ValueError, match="root v6 ledger differs from exact root ledger bytes"):
            publisher._persist_batch_provider_outcome(
                ws,
                v8_ctx.queue,
                prepared,
                envelope,
                predecessor_queue=v7_queue,
                predecessor_ledger=v7_ledger,
                predecessor_ledger_bytes=v7_bytes,
                message=reused_message,
                observed_at=datetime(2026, 12, 21, 20, 15, 25, tzinfo=MSK).astimezone(UTC),
                track=publisher._V8_BATCH_TRACK,
                root_ledger=forged_root,
                root_ledger_bytes=v6_bytes,
            )
    assert not (state_root / publisher.V8_DISPATCH_DIR / "50700000201-1/outcome.json").exists()
    persisted_v8 = QuoteBatchLedger.model_validate_json((state_root / V8_REL).read_text(encoding="utf-8"))
    assert persisted_v8.entries["lordchrist-christmas-a12"].state == "dispatching"
    # Direct helper checks: missing root_ledger, missing root_ledger_bytes, or corrupt bytes fail closed.
    with pytest.raises(ValueError, match="chained quote batch outcome requires exact root v6 ledger and bytes"):
        publisher._prepare_batch_provider_outcome(
            v8_ctx.queue,
            prepared,
            envelope,
            predecessor_queue=v7_queue,
            predecessor_ledger=v7_ledger,
            predecessor_ledger_bytes=v7_bytes,
            message=None,
            observed_at=datetime(2026, 12, 21, 20, 15, 25, tzinfo=MSK).astimezone(UTC),
            root_ledger=None,
            root_ledger_bytes=v6_bytes,
        )
    with pytest.raises(ValueError, match="chained quote batch outcome requires exact root v6 ledger and bytes"):
        publisher._prepare_batch_provider_outcome(
            v8_ctx.queue,
            prepared,
            envelope,
            predecessor_queue=v7_queue,
            predecessor_ledger=v7_ledger,
            predecessor_ledger_bytes=v7_bytes,
            message=reused_message,
            observed_at=datetime(2026, 12, 21, 20, 15, 25, tzinfo=MSK).astimezone(UTC),
            root_ledger=forged_root,
            root_ledger_bytes=None,
        )
    with pytest.raises(ValueError, match="invalid root v6 ledger bytes"):
        publisher._prepare_batch_provider_outcome(
            v8_ctx.queue,
            prepared,
            envelope,
            predecessor_queue=v7_queue,
            predecessor_ledger=v7_ledger,
            predecessor_ledger_bytes=v7_bytes,
            message=None,
            observed_at=datetime(2026, 12, 21, 20, 15, 25, tzinfo=MSK).astimezone(UTC),
            root_ledger=v6_ledger,
            root_ledger_bytes=b"{corrupt",
        )


def test_v8_daily_budget_and_manual_lock_include_root_v6_ledger(tmp_path: Path) -> None:
    """Root v6 publications on the same Moscow date must count toward v8 daily cap and manual lock."""
    from video_channel_manager.lordchrist_quote_batch import preview_planned_batch_next

    ws, _state_root, v6_queue, v6_ledger, _v6_bytes, v7_queue, v7_ledger, _v7_bytes, _v8q = _setup_workspace(
        tmp_path,
        activate_v8=True,
    )
    v8_ctx = publisher.load_v8_release_context(ws)
    assert v8_ctx is not None
    v8_pending = publisher._pending_batch_ledger(v8_ctx.queue)
    now = datetime(2026, 12, 21, 20, 15, tzinfo=MSK).astimezone(UTC)

    # Case 1: v6 manual post on 2026-12-21 closes the scheduled v8 evening slot.
    v6_manual = v6_ledger.model_copy(deep=True)
    last_v6_key = list(v6_manual.entries)[-1]
    v6_manual.entries[last_v6_key].published_at_utc = datetime(2026, 12, 21, 10, 5, tzinfo=MSK).astimezone(UTC)
    v6_manual.entries[last_v6_key].dispatch_mode = "manual"
    v6_manual.entries[last_v6_key].scheduled_slot = None
    v6_manual_bytes = (v6_manual.model_dump_json(indent=2) + "\n").encode("utf-8")
    v7_q_manual = v7_queue.model_copy(update={"predecessor_ledger_sha256": sha256_prefixed(v6_manual_bytes)})
    v7_l_manual = v7_ledger.model_copy(
        update={
            "predecessor_ledger_sha256": sha256_prefixed(v6_manual_bytes),
            "queue_digest": v7_q_manual.digest,
        }
    )
    v7_l_manual_bytes = (v7_l_manual.model_dump_json(indent=2) + "\n").encode("utf-8")
    v8_q_manual = v8_ctx.queue.model_copy(
        update={
            "predecessor_queue_digest": v7_q_manual.digest,
            "predecessor_ledger_sha256": sha256_prefixed(v7_l_manual_bytes),
        }
    )
    v8_cal_manual = v8_ctx.calendar.model_copy(update={"queue_digest": v8_q_manual.digest})
    v8_l_manual = v8_pending.model_copy(
        update={
            "predecessor_queue_digest": v7_q_manual.digest,
            "predecessor_ledger_sha256": sha256_prefixed(v7_l_manual_bytes),
            "queue_digest": v8_q_manual.digest,
        }
    )
    manual_preview = preview_planned_batch_next(
        v8_cal_manual,
        v8_q_manual,
        v8_l_manual,
        predecessor_queue=v7_q_manual,
        predecessor_ledger=v7_l_manual,
        predecessor_ledger_bytes=v7_l_manual_bytes,
        now=now,
        additional_ledgers=(v6_manual,),
    )
    assert manual_preview.publication_id is None
    assert "manual quote publication already verified" in manual_preview.reason

    # Duplicate additional_ledgers must fail closed instead of double-counting receipts.
    with pytest.raises(ValueError, match="duplicate ledger in daily budget calculation"):
        preview_planned_batch_next(
            v8_cal_manual,
            v8_q_manual,
            v8_l_manual,
            predecessor_queue=v7_q_manual,
            predecessor_ledger=v7_l_manual,
            predecessor_ledger_bytes=v7_l_manual_bytes,
            now=now,
            additional_ledgers=(v6_manual, v6_manual),
        )

    # Case 2: v6(evening) + v7(morning + midday) = 3 verified posts on 2026-12-21 blocks a 4th v8 post.
    v6_cap = v6_manual.model_copy(deep=True)
    v6_cap.entries[last_v6_key].dispatch_mode = "scheduled"
    v6_cap.entries[last_v6_key].scheduled_slot = "evening"
    v6_cap_bytes = (v6_cap.model_dump_json(indent=2) + "\n").encode("utf-8")
    v7_q_cap = v7_queue.model_copy(update={"predecessor_ledger_sha256": sha256_prefixed(v6_cap_bytes)})
    v7_l_cap = v7_ledger.model_copy(deep=True).model_copy(
        update={
            "predecessor_ledger_sha256": sha256_prefixed(v6_cap_bytes),
            "queue_digest": v7_q_cap.digest,
        }
    )
    v7_l_cap.entries["lordchrist-christmas-a01"].published_at_utc = datetime(
        2026, 12, 21, 10, 10, tzinfo=MSK
    ).astimezone(UTC)
    v7_l_cap.entries["lordchrist-christmas-a01"].scheduled_slot = "morning"
    v7_l_cap.entries["lordchrist-christmas-a47"].published_at_utc = datetime(
        2026, 12, 21, 15, 10, tzinfo=MSK
    ).astimezone(UTC)
    v7_l_cap.entries["lordchrist-christmas-a47"].scheduled_slot = "midday"
    v7_l_cap_bytes = (v7_l_cap.model_dump_json(indent=2) + "\n").encode("utf-8")
    v8_q_cap = v8_ctx.queue.model_copy(
        update={
            "predecessor_queue_digest": v7_q_cap.digest,
            "predecessor_ledger_sha256": sha256_prefixed(v7_l_cap_bytes),
        }
    )
    v8_cal_cap = v8_ctx.calendar.model_copy(update={"queue_digest": v8_q_cap.digest})
    v8_l_cap = v8_pending.model_copy(
        update={
            "predecessor_queue_digest": v7_q_cap.digest,
            "predecessor_ledger_sha256": sha256_prefixed(v7_l_cap_bytes),
            "queue_digest": v8_q_cap.digest,
        }
    )
    cap_preview = preview_planned_batch_next(
        v8_cal_cap,
        v8_q_cap,
        v8_l_cap,
        predecessor_queue=v7_q_cap,
        predecessor_ledger=v7_l_cap,
        predecessor_ledger_bytes=v7_l_cap_bytes,
        now=now,
        additional_ledgers=(v6_cap,),
    )
    assert cap_preview.publication_id is None
    assert "3 quote publications are already verified" in cap_preview.reason

    # Same protection through prepare_batch_intent_preview with a review bound to v8_cal_cap.
    review_cap = json.loads(v8_ctx.review_bytes.decode("utf-8"))
    review_cap["calendar"] = v8_cal_cap.model_dump(mode="json")
    review_cap_bytes = (json.dumps(review_cap, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    with pytest.raises(ValueError, match="3 quote publications are already verified"):
        publisher.prepare_batch_intent_preview(
            v8_q_cap,
            v8_l_cap,
            predecessor_queue=v7_q_cap,
            predecessor_ledger=v7_l_cap,
            predecessor_ledger_bytes=v7_l_cap_bytes,
            item=v8_ctx.items["lordchrist-christmas-a12"],
            review_path=publisher.V8_REVIEW_PATH.as_posix(),
            review_bytes=review_cap_bytes,
            github_get=lambda *a, **k: {},
            github_token="",
            target=_make_target_proof(now),
            mode="scheduled",
            scheduled_slot="evening",
            expected_id=None,
            now=now,
            run_id="50700000301",
            run_attempt="1",
            github_sha=SHA,
            github_workflow_sha=SHA,
            calendar=v8_cal_cap,
            activation_version=2,
            root_queue=v6_queue,
            root_ledger=v6_cap,
            root_ledger_bytes=v6_cap_bytes,
        )


def test_daily_budget_rejects_duplicate_and_extra_root_ledgers(tmp_path: Path) -> None:
    """Direct quote_daily_slot_closed_reason must reject duplicate digests and extra legacy ledgers."""
    from video_channel_manager.lordchrist_quote_batch import quote_daily_slot_closed_reason

    ws, _state_root, _v6_queue, v6_ledger, _v6_bytes, v7_queue, v7_ledger, v7_bytes, _v8q = _setup_workspace(
        tmp_path,
        activate_v8=True,
    )
    v8_ctx = publisher.load_v8_release_context(ws)
    assert v8_ctx is not None
    v8_pending = publisher._pending_batch_ledger(v8_ctx.queue)
    now = datetime(2026, 12, 21, 20, 15, tzinfo=MSK).astimezone(UTC)

    v6_today = v6_ledger.model_copy(deep=True)
    first_key = next(iter(v6_today.entries))
    v6_today.entries[first_key].published_at_utc = datetime(2026, 12, 21, 10, 15, tzinfo=MSK).astimezone(UTC)
    v6_today.entries[first_key].dispatch_mode = "scheduled"
    v6_today.entries[first_key].scheduled_slot = "morning"
    v6_today = TelegramLedger.model_validate(v6_today.model_dump(mode="json"))

    with pytest.raises(ValueError, match="duplicate ledger in daily budget calculation"):
        quote_daily_slot_closed_reason(
            [v7_ledger, v6_today, v6_today, v8_pending],
            mode="scheduled",
            scheduled_slot="evening",
            now=now,
            max_daily_quotes=2,
            predecessor_queue=v7_queue,
            predecessor_ledger_bytes=v7_bytes,
        )

    with pytest.raises(ValueError, match="duplicate ledger in daily budget calculation"):
        quote_daily_slot_closed_reason(
            [v7_ledger, v8_pending, v8_pending],
            mode="scheduled",
            scheduled_slot="evening",
            now=now,
            max_daily_quotes=2,
            predecessor_queue=v7_queue,
            predecessor_ledger_bytes=v7_bytes,
        )

    extra_legacy = v6_today.model_copy(deep=True)
    extra_legacy.queue_digest = "sha256:" + "f" * 64
    extra_legacy = TelegramLedger.model_validate(extra_legacy.model_dump(mode="json"))
    with pytest.raises(ValueError, match="at most one root legacy ledger is permitted"):
        quote_daily_slot_closed_reason(
            [v7_ledger, v6_today, extra_legacy, v8_pending],
            mode="scheduled",
            scheduled_slot="evening",
            now=now,
            max_daily_quotes=3,
            predecessor_queue=v7_queue,
            predecessor_ledger_bytes=v7_bytes,
        )


def test_batch_track_and_root_ledger_args_must_match(tmp_path: Path) -> None:
    """Reject mismatched track/predecessor combinations and stray root ledger arguments."""
    ws, _state_root, v6_queue, v6_ledger, v6_bytes, v7_queue, v7_ledger, v7_bytes, _v8q = _setup_workspace(
        tmp_path,
        activate_v8=True,
    )
    v8_ctx = publisher.load_v8_release_context(ws)
    assert v8_ctx is not None
    v8_pending = publisher._pending_batch_ledger(v8_ctx.queue)
    now = datetime(2026, 12, 21, 20, 15, tzinfo=MSK).astimezone(UTC)
    envelope, prepared = publisher.prepare_batch_intent_preview(
        v8_ctx.queue,
        v8_pending,
        predecessor_queue=v7_queue,
        predecessor_ledger=v7_ledger,
        predecessor_ledger_bytes=v7_bytes,
        item=v8_ctx.items["lordchrist-christmas-a12"],
        review_path=publisher.V8_REVIEW_PATH.as_posix(),
        review_bytes=v8_ctx.review_bytes,
        github_get=lambda *a, **k: {},
        github_token="",
        target=_make_target_proof(now),
        mode="scheduled",
        scheduled_slot="evening",
        expected_id=None,
        now=now,
        run_id="50700000401",
        run_attempt="1",
        github_sha=SHA,
        github_workflow_sha=SHA,
        calendar=v8_ctx.calendar,
        activation_version=2,
        root_queue=v6_queue,
        root_ledger=v6_ledger,
        root_ledger_bytes=v6_bytes,
    )

    # _persist_batch_intent forbids stray root_ledger_bytes on non-v8 track.
    with pytest.raises(ValueError, match="root v6 ledger bytes are only valid for chained quote batches"):
        publisher._persist_batch_intent(
            ws,
            v8_ctx.queue,
            v8_pending,
            prepared,
            envelope,
            predecessor_ledger_bytes=v7_bytes,
            track=publisher._V7_BATCH_TRACK,
            root_ledger_bytes=v6_bytes,
        )

    # _persist_batch_provider_outcome forbids QuoteBatchQueue predecessor or root args on non-v8 track.
    with pytest.raises(ValueError, match="root v6 ledger arguments are only valid for chained quote batches"):
        publisher._persist_batch_provider_outcome(
            ws,
            v8_ctx.queue,
            prepared,
            envelope,
            predecessor_queue=v7_queue,
            predecessor_ledger=v7_ledger,
            predecessor_ledger_bytes=v7_bytes,
            message=None,
            observed_at=datetime(2026, 12, 21, 20, 15, 30, tzinfo=MSK).astimezone(UTC),
            track=publisher._V7_BATCH_TRACK,
            root_ledger=v6_ledger,
            root_ledger_bytes=v6_bytes,
        )

    # _persist_batch_provider_outcome forbids non-chained predecessor on v8 track.
    with pytest.raises(ValueError, match="v8 batch outcome requires exact root v6 ledger and bytes"):
        publisher._persist_batch_provider_outcome(
            ws,
            v8_ctx.queue,
            prepared,
            envelope,
            predecessor_queue=v6_queue,
            predecessor_ledger=v6_ledger,
            predecessor_ledger_bytes=v6_bytes,
            message=None,
            observed_at=datetime(2026, 12, 21, 20, 15, 30, tzinfo=MSK).astimezone(UTC),
            track=publisher._V8_BATCH_TRACK,
            root_ledger=v6_ledger,
            root_ledger_bytes=v6_bytes,
        )

    # _prepare_batch_provider_outcome forbids stray root_ledger on non-chained predecessor.
    with pytest.raises(ValueError, match="root v6 ledger arguments are only valid for chained quote batches"):
        publisher._prepare_batch_provider_outcome(
            v8_ctx.queue,
            prepared,
            envelope,
            predecessor_queue=v6_queue,
            predecessor_ledger=v6_ledger,
            predecessor_ledger_bytes=v6_bytes,
            message=None,
            observed_at=datetime(2026, 12, 21, 20, 15, 30, tzinfo=MSK).astimezone(UTC),
            root_ledger=v6_ledger,
            root_ledger_bytes=None,
        )
