"""Editorial v3 (PR #1148) + owner publish-first policy regression tests."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from scripts import lordchrist_quote_v6_publisher as publisher
from scripts.lordchrist_quote_v6_native_readonly import (
    build_editorial_v3_quote_v6_native_queue,
    build_restyled_quote_v6_native_queue,
)
from scripts.lordchrist_quote_v6_semantic_gate import (
    OWNER_PUBLISH_FIRST_COMMENT_ID,
    OWNER_PUBLISH_FIRST_PR_NUMBER,
    SemanticApprovalHold,
    require_semantic_approval,
)
from video_channel_manager.telegram_state import initialize_ledger, strict_next_post

ROOT = Path(__file__).resolve().parents[1]
PUBLISHED_12_SEQUENCES = {1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 13, 14}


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


def test_v3_queue_preserves_all_12_published_entries_and_rebinds_18_pending() -> None:
    v2 = build_restyled_quote_v6_native_queue(ROOT)
    v3 = build_editorial_v3_quote_v6_native_queue(ROOT)
    assert v2.digest == publisher.PREVIOUS_V2_DIGEST
    assert v3.digest == publisher.EXPECTED_DIGEST
    assert v2.digest != v3.digest
    for old_post, new_post in zip(v2.posts, v3.posts, strict=True):
        assert old_post.publication_id == new_post.publication_id
        if old_post.sequence in PUBLISHED_12_SEQUENCES:
            assert old_post == new_post
        else:
            assert new_post.presentation_style in {"editorial_short_v3", "editorial_l1_v3"}
            assert old_post.payload_sha256 != new_post.payload_sha256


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
    v3 = publisher.release_and_queue(ROOT)
    assert rebound.queue_digest == v3.digest
    v3_by_id = {p.publication_id: p for p in v3.posts}
    for pid, before in original.entries.items():
        after = rebound.entries[pid]
        if before.state == "published":
            assert after == before
        else:
            assert after.state == "pending"
            assert after.provider_effect == "impossible"
            assert after.payload_sha256 == v3_by_id[pid].payload_sha256
    next_post, reason = strict_next_post(v3, rebound)
    assert next_post is not None
    assert next_post.publication_id == "lordchrist-matthew-henry-heart-work"
    assert reason == "next pending publication (editorial author rotation)"


@pytest.mark.parametrize("tamper", ["unmerged_pr", "wrong_comment_author", "wrong_comment_body"])
def test_owner_publish_first_gate_Verifies_pr_merge_and_owner_comment(
    monkeypatch: pytest.MonkeyPatch, tamper: str
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "fixture-token")
    v3 = publisher.release_and_queue(ROOT)
    henry = next(p for p in v3.posts if p.publication_id == "lordchrist-matthew-henry-heart-work")
    require_semantic_approval(ROOT, v3, henry, github_get=_owner_github_stub())

    stub = {
        "unmerged_pr": _owner_github_stub(merged=False),
        "wrong_comment_author": _owner_github_stub(author="someone-else"),
        "wrong_comment_body": _owner_github_stub(body_override="unrelated comment"),
    }[tamper]
    with pytest.raises(SemanticApprovalHold):
        require_semantic_approval(ROOT, v3, henry, github_get=stub)


def test_skip_rights_blocked_item_isolates_only_blocked_card_and_advances_rotation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    v3 = publisher.release_and_queue(ROOT)
    ledger = initialize_ledger(v3)
    # Mark everything except #28, #29, #30 as published so #28 becomes strict_next_post
    for post in v3.posts:
        if post.sequence not in {28, 29, 30}:
            entry = ledger.entries[post.publication_id]
            entry.state = "published"
            entry.provider_effect = "verified"
            entry.message_id = 1700 + post.sequence
            entry.published_at_utc = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)

    # Refuses skipping a rights-cleared item (#30 Whitefield)
    monkeypatch.setattr(publisher, "load_ledger", lambda path, queue: ledger)
    monkeypatch.setattr(publisher, "save_ledger", lambda path, value: None)
    monkeypatch.setattr(publisher, "guard_cross_track", lambda root: None)
    with pytest.raises(ValueError, match="cannot skip cleared"):
        publisher.skip_rights_blocked_item(
            ROOT,
            publication_id="lordchrist-whitefield-self-denial",
            reason="Attempting to skip cleared item",
            resolved_by="test",
        )

    # Isolates #28 Kuyper and #29 Bavinck so #30 Whitefield is immediately next
    publisher.skip_rights_blocked_item(
        ROOT,
        publication_id="lordchrist-kuyper-near-unto-god",
        reason="Intermediate English translation (de Vries 1918/1925) rights not cleared",
        resolved_by="owner-publish-first-rights-gate",
    )
    publisher.skip_rights_blocked_item(
        ROOT,
        publication_id="lordchrist-bavinck-revelation",
        reason="Intermediate English co-translator Vos (d. 1949) not cleared under RU 70+4 without Dutch collation",
        resolved_by="owner-publish-first-rights-gate",
    )
    assert ledger.entries["lordchrist-kuyper-near-unto-god"].state == "skipped"
    assert ledger.entries["lordchrist-bavinck-revelation"].state == "skipped"
    next_post, _ = strict_next_post(v3, ledger)
    assert next_post is not None
    assert next_post.publication_id == "lordchrist-whitefield-self-denial"
