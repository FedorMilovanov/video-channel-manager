"""Historical v3/v4 baselines and current owner publish-first policy regression tests."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from scripts import lordchrist_quote_v6_publisher as publisher
from scripts.lordchrist_quote_v6_native_readonly import (
    build_editorial_v3_quote_v6_native_queue,
    build_editorial_v4_quote_v6_native_queue,
    build_restyled_quote_v6_native_queue,
)
from scripts.lordchrist_quote_v6_semantic_gate import (
    OWNER_PUBLISH_FIRST_COMMENT_ID,
    OWNER_PUBLISH_FIRST_PR_NUMBER,
    REVIEW_PATH,
    SemanticApprovalHold,
    require_semantic_approval,
)
from video_channel_manager.telegram_state import initialize_ledger

ROOT = Path(__file__).resolve().parents[1]
PUBLISHED_12_SEQUENCES = {1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 13, 14}
PUBLISHED_13_SEQUENCES = PUBLISHED_12_SEQUENCES | {15}


def _v2_live_12_18_state():
    v2 = build_restyled_quote_v6_native_queue(ROOT)
    ledger = initialize_ledger(v2)
    for post in v2.posts:
        if post.sequence in PUBLISHED_12_SEQUENCES:
            entry = ledger.entries[post.publication_id]
            entry.state = "published"
            entry.provider_effect = "verified"
            entry.message_id = 1600 + post.sequence
            entry.published_at_utc = datetime(2026, 11, 19, 10, 0, tzinfo=UTC)
    return v2, ledger


def _v3_live_13_17_state():
    v3 = build_editorial_v3_quote_v6_native_queue(ROOT)
    ledger = initialize_ledger(v3)
    for post in v3.posts:
        if post.sequence in PUBLISHED_13_SEQUENCES:
            entry = ledger.entries[post.publication_id]
            entry.state = "published"
            entry.provider_effect = "verified"
            entry.message_id = 1634 if post.sequence == 15 else 1600 + post.sequence
            entry.published_at_utc = datetime(2026, 11, 30, 19, 50, tzinfo=UTC)
    return v3, ledger


def _owner_github_stub(
    *, merged: bool = True, author: str = "FedorMilovanov", body_override: str | None = None, **changes
):
    def get_json(url: str, token: str):
        assert token == "fixture-token"
        if url.endswith(f"/pulls/{OWNER_PUBLISH_FIRST_PR_NUMBER}"):
            return {
                "merged_at": "2026-11-30T19:04:08Z" if merged else None,
                "base": {"ref": "main"},
                "merge_commit_sha": "d3b68e70d84e75a348c0bf7bd7d2f514c0cdbac7",
            }
        if url.endswith(f"/issues/comments/{OWNER_PUBLISH_FIRST_COMMENT_ID}"):
            return {
                "id": OWNER_PUBLISH_FIRST_COMMENT_ID,
                "html_url": f"https://github.com/FedorMilovanov/video-channel-manager/pull/{OWNER_PUBLISH_FIRST_PR_NUMBER}#issuecomment-{OWNER_PUBLISH_FIRST_COMMENT_ID}",
                "user": {"login": author},
                "body": body_override
                or "Owner policy decision: switch to publish-first editorial acceptance (post-publication human review).",
                **changes,
            }
        raise AssertionError(f"unexpected GitHub URL: {url}")

    return get_json


def test_v3_and_v4_queues_preserve_published_history_and_rebind_only_intended_entries() -> None:
    v2 = build_restyled_quote_v6_native_queue(ROOT)
    v3 = build_editorial_v3_quote_v6_native_queue(ROOT)
    v4 = build_editorial_v4_quote_v6_native_queue(ROOT)
    assert v2.digest == publisher.PREVIOUS_V2_DIGEST
    assert v3.digest == publisher.PREVIOUS_V3_DIGEST
    assert v4.digest == publisher.PREVIOUS_V4_DIGEST
    for old_post, v3_post, v4_post in zip(v2.posts, v3.posts, v4.posts, strict=True):
        assert old_post.publication_id == v3_post.publication_id == v4_post.publication_id
        if old_post.sequence in PUBLISHED_12_SEQUENCES:
            assert old_post == v3_post == v4_post
        elif old_post.sequence in {28, 29}:
            assert v4_post.presentation_style == "editorial_short_v3"
            assert v4_post.payload_sha256 != v3_post.payload_sha256
            assert "dbnl.org" in v4_post.source.url
        else:
            assert v4_post == v3_post


def test_migrate_editorial_v3_preserves_12_published_and_rebinds_18_pending(monkeypatch: pytest.MonkeyPatch) -> None:
    _v2, ledger = _v2_live_12_18_state()
    original = ledger.model_copy(deep=True)
    saved = []
    monkeypatch.setattr(publisher, "load_ledger", lambda path, queue: ledger)
    monkeypatch.setattr(publisher, "save_ledger", lambda path, value: saved.append(value.model_copy(deep=True)))
    monkeypatch.setattr(publisher, "guard_cross_track", lambda root: None)
    publisher.migrate_editorial_v3(ROOT)
    assert len(saved) == 1
    rebound = saved[0]
    v3 = build_editorial_v3_quote_v6_native_queue(ROOT)
    assert rebound.queue_digest == v3.digest
    for pid, before in original.entries.items():
        if before.state == "published":
            assert rebound.entries[pid] == before


@pytest.mark.parametrize(
    "tamper", ["unmerged_pr", "wrong_comment_author", "wrong_comment_body", "other_repo", "wrong_anchor", "float_id"]
)
def test_owner_publish_first_gate_verifies_pr_merge_and_owner_comment(
    monkeypatch: pytest.MonkeyPatch, tamper: str
) -> None:
    fixture = "Owner policy decision: switch to publish-first editorial acceptance (post-publication human review)."
    monkeypatch.setattr(
        "scripts.lordchrist_quote_v6_semantic_gate.OWNER_DECISION_SHA256", hashlib.sha256(fixture.encode()).hexdigest()
    )
    monkeypatch.setenv("GITHUB_TOKEN", "fixture-token")
    queue = publisher.release_and_queue(ROOT)
    kuyper = next(p for p in queue.posts if p.publication_id == "lordchrist-kuyper-near-unto-god")
    bavinck = next(p for p in queue.posts if p.publication_id == "lordchrist-bavinck-revelation")
    require_semantic_approval(ROOT, queue, kuyper, github_get=_owner_github_stub())
    require_semantic_approval(ROOT, queue, bavinck, github_get=_owner_github_stub())

    stub = {
        "other_repo": _owner_github_stub(html_url="https://github.com/other/repo/pull/1148#issuecomment-7287596085"),
        "wrong_anchor": _owner_github_stub(
            html_url="https://github.com/FedorMilovanov/video-channel-manager/pull/1148#issuecomment-1"
        ),
        "float_id": _owner_github_stub(id=float(OWNER_PUBLISH_FIRST_COMMENT_ID)),
        "unmerged_pr": _owner_github_stub(merged=False),
        "wrong_comment_author": _owner_github_stub(author="someone-else"),
        "wrong_comment_body": _owner_github_stub(body_override="Withdrawn: " + fixture),
    }[tamper]
    with pytest.raises(SemanticApprovalHold):
        require_semantic_approval(ROOT, queue, kuyper, github_get=stub)


def test_skip_rights_blocked_item_refuses_cleared_items_and_isolates_hypothetical_blocker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    queue = publisher.active_release_and_queue(ROOT)
    ledger = initialize_ledger(queue)
    for p in (
        publisher.RELEASE_PATH,
        publisher.SPACING_V6_CANDIDATE_PATH,
        Path("content/telegram/lordchrist/quote-v6-dutch-primary-retranslation-v4.json"),
        REVIEW_PATH,
        Path(".github/workflows/lordchrist-telegram-poster.yml"),
        Path("docs/audits/2026-11-20-lordchrist-quote-v6-18-bilingual-lexical-and-format-previews-inert.json"),
        Path("content/telegram/lordchrist/quote-v6-pending-restyle-v2.json"),
        Path("content/telegram/lordchrist/quote-v6-quote-only-editorial-v5-candidate.json"),
        Path("docs/audits/2026-11-06-lordchrist-quote-v6-provider-payload-candidate-inert.json"),
    ):
        dest = tmp_path / p
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes((ROOT / p).read_bytes())

    def load_active_ledger(path, actual_queue):
        assert actual_queue == queue
        assert ledger.queue_digest == actual_queue.digest
        return ledger

    monkeypatch.setattr(publisher, "dispatch_release_and_queue", lambda _root: queue)
    monkeypatch.setattr(publisher, "load_ledger", load_active_ledger)
    monkeypatch.setattr(publisher, "save_ledger", lambda path, value: None)
    monkeypatch.setattr(publisher, "guard_cross_track", lambda root: None)

    # The exact active pending Ryle item is rights-cleared under the owner policy.
    with pytest.raises(ValueError, match="cannot skip cleared"):
        publisher.skip_rights_blocked_item(
            tmp_path,
            publication_id="lordchrist-ryle-nature-of-sin",
            reason="Attempting to skip cleared active Ryle item",
            resolved_by="test",
        )

    rev = json.loads((tmp_path / REVIEW_PATH).read_text(encoding="utf-8"))
    pid = "lordchrist-ryle-nature-of-sin"
    row = next(x for x in rev["entries"] if x["publication_id"] == pid)
    row["rights_clearance"] = "not_cleared"
    others = [x for x in rev["entries"] if x is not row]
    for invalid in ([row, row], [{**row, "rights_clearance": None}], [{**row, "payload_sha256": "stale"}]):
        (tmp_path / REVIEW_PATH).write_text(json.dumps({**rev, "entries": others + invalid}), encoding="utf-8")
        with pytest.raises(ValueError, match=r"duplicate|cannot skip cleared|SHA binding"):
            publisher.skip_rights_blocked_item(
                tmp_path, publication_id=pid, reason="Invalid rights evidence", resolved_by="test"
            )
        assert ledger.entries[pid].state == "pending"
    (tmp_path / REVIEW_PATH).write_text(json.dumps(rev, ensure_ascii=False), encoding="utf-8")
    publisher.skip_rights_blocked_item(
        tmp_path,
        publication_id="lordchrist-ryle-nature-of-sin",
        reason="Hypothetical rights hold in isolated test fixture",
        resolved_by="test",
    )
    assert ledger.entries["lordchrist-ryle-nature-of-sin"].state == "skipped"
