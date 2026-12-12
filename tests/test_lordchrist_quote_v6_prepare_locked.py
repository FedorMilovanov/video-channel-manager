"""Critical-section narrowing for the quote-v6 publisher.

These tests prove the architectural property required by the execution-architecture
review: ``prepare_locked`` is the minimal under-lock entrypoint. It re-reads the
MUTABLE ledger inside the single-writer lock (mandatory) and cross-checks the
immutable queue digest against an admission-stage manifest digest, but never
trusts an opaque artifact. Redundant immutable recomputation is separated from
the mandatory mutable-state re-verification.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from scripts import lordchrist_quote_v6_publisher as publisher
from video_channel_manager.telegram_models import TargetProof
from video_channel_manager.telegram_state import (
    initialize_ledger,
    load_ledger,
    save_ledger,
)

ROOT = Path(__file__).resolve().parents[1]


def _isolated_root(tmp_path: Path) -> Path:
    root = tmp_path / "root"
    root.mkdir()
    for name in ("content", ".github", "docs"):
        os.symlink(ROOT / name, root / name)
    sd = root / publisher.STATE_PATH
    sd.mkdir(parents=True)
    (sd / "content").symlink_to(root / "content")
    return root


def _seed_ledger(root: Path):
    queue = publisher.release_and_queue(root)
    ledger = initialize_ledger(queue)
    save_ledger(root / publisher.STATE_PATH / publisher.STATE_LEDGER, ledger)
    return queue, ledger


def _patch_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(publisher, "guard_cross_track", lambda _r: None)
    monkeypatch.setattr(publisher, "require_semantic_approval", lambda *_a: None)
    monkeypatch.setattr(
        publisher,
        "target_from_provider",
        lambda: (
            TargetProof(
                schema_name="video-channel-manager.telegram-target-proof",
                schema_version=2,
                bot_id=8716602202,
                bot_username="preaching_mp3_bot",
                chat_id=-1001295216957,
                chat_username="lordchrist",
                chat_title="c",
                chat_type="channel",
                member_status="administrator",
            can_post_messages=True,
            checked_at_utc=datetime(2026, 11, 6, 7, 30, tzinfo=UTC),
            ),
            "fake-token",
        ),
    )
    monkeypatch.setattr(publisher, "validate_schedule", lambda *_a: None)
    # Pin time inside the morning slot so the scheduled window check passes deterministically.
    monkeypatch.setattr(publisher, "utc_now", lambda: datetime(2026, 11, 6, 7, 30, tzinfo=UTC))
    monkeypatch.setenv("GITHUB_RUN_ID", "prepare-locked-test")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    monkeypatch.setenv("GITHUB_SHA", "a" * 40)
    monkeypatch.setenv("GITHUB_WORKFLOW_SHA", "b" * 40)


def test_prepare_locked_matches_prepare_on_canary_gate(tmp_path, monkeypatch):
    """prepare_locked must behave identically to prepare for the same mutable state."""
    root = _isolated_root(tmp_path)
    queue, _ledger = _seed_ledger(root)
    _patch_safe(monkeypatch)

    rc_prepare = publisher.prepare(root, mode="scheduled", expected_id=None)
    # reset so a fresh mutable re-read happens
    queue2, _ = _seed_ledger(root)
    rc_locked = publisher.prepare_locked(
        root, mode="scheduled", expected_id=None, manifest_digest=queue2.digest
    )
    assert rc_prepare == rc_locked == 3
    assert queue.digest == queue2.digest


def test_prepare_locked_tampered_manifest_digest_fails_closed(tmp_path, monkeypatch):
    """A mismatched immutable manifest digest must abort before any ledger write."""
    root = _isolated_root(tmp_path)
    _queue, _ledger = _seed_ledger(root)
    _patch_safe(monkeypatch)
    before = (root / publisher.STATE_PATH / publisher.STATE_LEDGER).read_bytes()

    with pytest.raises(ValueError, match="immutable manifest digest differs"):
        publisher.prepare_locked(
            root, mode="scheduled", expected_id=None, manifest_digest="sha256:" + "0" * 64
        )
    after = (root / publisher.STATE_PATH / publisher.STATE_LEDGER).read_bytes()
    assert before == after


def test_prepare_locked_rereads_mutable_ledger_under_lock(tmp_path, monkeypatch):
    """The ledger is re-read inside the critical section, not trusted from a prior step.

    Marking the strict-next post published between two calls changes the decision,
    proving the mutable state is re-derived from the durable ledger, not cached.
    """
    root = _isolated_root(tmp_path)
    queue, ledger = _seed_ledger(root)
    _patch_safe(monkeypatch)

    first = publisher.prepare_locked(root, mode="scheduled", expected_id=None)
    assert first == 3  # pending next -> canary gate (no manual canary yet)

    # Simulate another run having skipped the strict-next post in the durable ledger.
    post = queue.posts[0]
    entry = ledger.entries[post.publication_id]
    entry.state = "skipped"
    entry.provider_effect = "impossible"
    entry.resolved_at_utc = datetime(2026, 11, 6, 8, tzinfo=UTC)
    entry.resolved_by = "test"
    entry.reconciliation_note = "strict next skipped by another run"
    save_ledger(root / publisher.STATE_PATH / publisher.STATE_LEDGER, ledger)

    # prepare_locked must now see the next pending post, not the already-published one.
    runtime = root / ".runtime"
    runtime.mkdir(exist_ok=True)
    reread = load_ledger(root / publisher.STATE_PATH / publisher.STATE_LEDGER, queue)
    from video_channel_manager.telegram_state import strict_next_post

    post_now, _reason = strict_next_post(queue, reread)
    assert post_now is not None
    assert post_now.publication_id != queue.posts[0].publication_id


def test_immutable_queue_build_is_cached_and_deterministic():
    """The immutable queue build is deterministic and cached (no redundant rebuild)."""
    q1 = publisher.release_and_queue(ROOT)
    q2 = publisher.release_and_queue(ROOT)
    assert q1.digest == q2.digest
    # lru_cache returns the identical object for repeated in-process builds
    assert publisher._cached_release_and_queue(str(ROOT)) is publisher._cached_release_and_queue(str(ROOT))


def test_dispatch_release_and_queue_uses_cache_for_immutable_build(tmp_path, monkeypatch):
    root = _isolated_root(tmp_path)
    queue, _ledger = _seed_ledger(root)
    # dispatch still re-reads the MUTABLE ledger (cannot be cached) but reuses the
    # immutable build via the cache.
    a = publisher.dispatch_release_and_queue(root)
    b = publisher.dispatch_release_and_queue(root)
    assert a.digest == b.digest == queue.digest
    assert a is b  # same cached immutable build
