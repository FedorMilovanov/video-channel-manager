"""Editorial v3 & v4 (1908 Dutch PD retranslation) + owner publish-first policy regression tests."""

from __future__ import annotations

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
from video_channel_manager.telegram_state import initialize_ledger, strict_next_post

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


def _owner_github_stub(*, merged: bool = True, author: str = "FedorMilovanov", body_override: str | None = None):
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
            }
        raise AssertionError(f"unexpected GitHub URL: {url}")

    return get_json


def test_v3_and_v4_queues_preserve_published_history_and_rebind_only_intended_entries() -> None:
    v2 = build_restyled_quote_v6_native_queue(ROOT)
    v3 = build_editorial_v3_quote_v6_native_queue(ROOT)
    v4 = build_editorial_v4_quote_v6_native_queue(ROOT)
    assert v2.digest == publisher.PREVIOUS_V2_DIGEST
    assert v3.digest == publisher.PREVIOUS_V3_DIGEST
    assert v4.digest == publisher.EXPECTED_DIGEST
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


def test_migrate_editorial_v4_preserves_13_published_and_clears_all_17_remaining_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "fixture-token")
    _v3, ledger = _v3_live_13_17_state()
    original = ledger.model_copy(deep=True)
    saved = []
    monkeypatch.setattr(publisher, "load_ledger", lambda path, queue: ledger)
    monkeypatch.setattr(publisher, "save_ledger", lambda path, value: saved.append(value.model_copy(deep=True)))
    monkeypatch.setattr(publisher, "guard_cross_track", lambda root: None)
    publisher.migrate_editorial_v4(ROOT)
    assert len(saved) == 1
    rebound = saved[0]
    v4 = publisher.release_and_queue(ROOT)
    assert rebound.queue_digest == v4.digest
    v4_by_id = {p.publication_id: p for p in v4.posts}
    changed_ids = []
    for pid, before in original.entries.items():
        after = rebound.entries[pid]
        if before.state == "published":
            assert after == before
        else:
            assert after.state == "pending"
            assert after.provider_effect == "impossible"
            assert after.payload_sha256 == v4_by_id[pid].payload_sha256
            # Every single one of the 17 remaining pending cards passes semantic + rights gate!
            require_semantic_approval(ROOT, v4, v4_by_id[pid], github_get=_owner_github_stub())
            if before.payload_sha256 != after.payload_sha256:
                changed_ids.append(pid)
    assert set(changed_ids) == {"lordchrist-kuyper-near-unto-god", "lordchrist-bavinck-revelation"}

    # Simulate publishing all 17 remaining cards in strict author rotation: zero holds, zero stalls!
    sim = rebound.model_copy(deep=True)
    dispatched_order = []
    for step in range(17):
        nxt, reason = strict_next_post(v4, sim)
        assert nxt is not None, f"stalled at step {step}: {reason}"
        require_semantic_approval(ROOT, v4, nxt, github_get=_owner_github_stub())
        dispatched_order.append(nxt.publication_id)
        entry = sim.entries[nxt.publication_id]
        entry.state = "published"
        entry.provider_effect = "verified"
        entry.message_id = 1700 + step
        entry.published_at_utc = datetime(2026, 12, 1 + (step % 28), 10, 0, tzinfo=UTC)
    assert len(dispatched_order) == 17
    assert strict_next_post(v4, sim)[0] is None


@pytest.mark.parametrize("tamper", ["unmerged_pr", "wrong_comment_author", "wrong_comment_body"])
def test_owner_publish_first_gate_verifies_pr_merge_and_owner_comment(
    monkeypatch: pytest.MonkeyPatch, tamper: str
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "fixture-token")
    v4 = publisher.release_and_queue(ROOT)
    kuyper = next(p for p in v4.posts if p.publication_id == "lordchrist-kuyper-near-unto-god")
    bavinck = next(p for p in v4.posts if p.publication_id == "lordchrist-bavinck-revelation")
    require_semantic_approval(ROOT, v4, kuyper, github_get=_owner_github_stub())
    require_semantic_approval(ROOT, v4, bavinck, github_get=_owner_github_stub())

    stub = {
        "unmerged_pr": _owner_github_stub(merged=False),
        "wrong_comment_author": _owner_github_stub(author="someone-else"),
        "wrong_comment_body": _owner_github_stub(body_override="unrelated comment"),
    }[tamper]
    with pytest.raises(SemanticApprovalHold):
        require_semantic_approval(ROOT, v4, kuyper, github_get=stub)


def test_skip_rights_blocked_item_refuses_cleared_items_and_isolates_hypothetical_blocker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    v4 = publisher.release_and_queue(ROOT)
    ledger = initialize_ledger(v4)
    for p in (
        publisher.RELEASE_PATH,
        Path("content/telegram/lordchrist/quote-v6-dutch-primary-retranslation-v4.json"),
        REVIEW_PATH,
        Path(".github/workflows/lordchrist-telegram-poster.yml"),
        Path("docs/audits/2026-11-20-lordchrist-quote-v6-18-bilingual-lexical-and-format-previews-inert.json"),
        Path("content/telegram/lordchrist/quote-v6-pending-restyle-v2.json"),
        Path("docs/audits/2026-11-06-lordchrist-quote-v6-provider-payload-candidate-inert.json"),
    ):
        dest = tmp_path / p
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes((ROOT / p).read_bytes())

    monkeypatch.setattr(publisher, "load_ledger", lambda path, queue: ledger)
    monkeypatch.setattr(publisher, "save_ledger", lambda path, value: None)
    monkeypatch.setattr(publisher, "guard_cross_track", lambda root: None)

    # All 18 items in repo are cleared, so skipping Kuyper must be refused!
    with pytest.raises(ValueError, match="cannot skip cleared"):
        publisher.skip_rights_blocked_item(
            tmp_path,
            publication_id="lordchrist-kuyper-near-unto-god",
            reason="Attempting to skip cleared Dutch 1908 item",
            resolved_by="test",
        )

    # If a hypothetical item in tmp_path had rights_clearance != documented_cleared, skip_rights_blocked_item isolates it.
    rev = json.loads((tmp_path / REVIEW_PATH).read_text(encoding="utf-8"))
    next(x for x in rev["entries"] if x["publication_id"] == "lordchrist-kuyper-near-unto-god")["rights_clearance"] = (
        "not_cleared"
    )
    (tmp_path / REVIEW_PATH).write_text(json.dumps(rev, ensure_ascii=False), encoding="utf-8")
    publisher.skip_rights_blocked_item(
        tmp_path,
        publication_id="lordchrist-kuyper-near-unto-god",
        reason="Hypothetical rights hold in isolated test fixture",
        resolved_by="test",
    )
    assert ledger.entries["lordchrist-kuyper-near-unto-god"].state == "skipped"
