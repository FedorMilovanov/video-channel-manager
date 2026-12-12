"""Instrumented measurement of the Telegram quote-v6 publisher critical section.

Local-only: no provider API calls. Measures the immutable rebuild vs the
mandatory mutable-state re-read so we can separate redundant computation
from required re-verification.

Run:  PYTHONPATH=src:. python3 tools/_bench_publisher_critical_section.py
"""

from __future__ import annotations

import os
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from scripts import lordchrist_quote_v6_publisher as publisher  # noqa: E402
from video_channel_manager import telegram_state as ts  # noqa: E402
from video_channel_manager.lordchrist_cross_track_effect_guard import (  # noqa: E402
    require_no_cross_track_unresolved_effects,
)

MOSCOW = publisher.MOSCOW


def _timed(label, fn, n=7):
    samples = []
    for _ in range(n):
        t0 = time.perf_counter()
        result = fn()
        samples.append(time.perf_counter() - t0)
    samples_ms = [s * 1000 for s in samples]
    print(
        f"  {label:42s} min={min(samples_ms):7.2f}ms  median={statistics.median(samples_ms):7.2f}ms  "
        f"max={max(samples_ms):7.2f}ms  (n={n})"
    )
    return result


def main() -> None:
    # Build an isolated root that reuses the real content + workflow files via symlinks,
    # but keeps a local state ledger so we can measure load_ledger / prepare_next safely.
    tmp = Path(tempfile.mkdtemp(prefix="vcm-bench-"))
    try:
        root = tmp / "root"
        root.mkdir()
        # symlink entire repo tree (except .git/.venv) so every builder path resolves
        for entry in REPO.iterdir():
            if entry.name in {".git", ".venv", "node_modules"}:
                continue
            os.symlink(entry, root / entry.name)
        state_dir = root / publisher.STATE_PATH
        state_dir.mkdir(parents=True)
        # mirror content layout under state so STATE_LEDGER resolves
        (state_dir / "content").symlink_to(root / "content")

        print("=== Phase 1: immutable queue build (dispatch_release_and_queue) ===")
        queue = _timed("release_and_queue (v5 build)", lambda: publisher.release_and_queue(root))
        print(f"    queue.digest = {queue.digest}")
        print(f"    posts = {len(queue.posts)}")
        # determinism check: rebuild and compare digest
        q2 = publisher.release_and_queue(root)
        print(f"    deterministic rebuild same digest: {q2.digest == queue.digest}")

        print("\n=== Phase 2: initialize ledger once (baseline) ===")
        ledger_path = root / publisher.STATE_PATH / publisher.STATE_LEDGER
        ts.save_ledger(ledger_path, ts.initialize_ledger(queue))
        print(f"    ledger entries = {len(ts.load_ledger(ledger_path, queue).entries)}")

        print("\n=== Phase 3: per-run critical-section phases ===")
        # (a) immutable rebuild that admission AND writer both perform
        _timed("dispatch_release_and_queue (immutable)", lambda: publisher.dispatch_release_and_queue(root))
        # (b) MANDATORY mutable-state re-read + full validation
        _timed("load_ledger (mutable, validated)", lambda: ts.load_ledger(ledger_path, queue))
        # (c) immutable cross-track guard (content-only; may be skipped if legacy ledgers absent)
        try:
            _timed(
                "guard_cross_track (immutable, content-only)",
                lambda: require_no_cross_track_unresolved_effects(
                    profile_path=root / publisher.PROFILE_PATH,
                    legacy_queue_path=root / publisher.LEGACY_QUEUE,
                    legacy_ledger_path=root / publisher.STATE_PATH / publisher.LEGACY_LEDGER,
                    research_ledger_path=root
                    / publisher.STATE_PATH
                    / "content/telegram/lordchrist/research-v2/publication-ledger.json",
                ),
            )
        except Exception as exc:  # legacy ledgers live in state ref, not repo
            print(f"    guard_cross_track skipped (legacy ledger absent in repo): {type(exc).__name__}")
        # (d) gating (strict_next_post + daily_slot_closed_reason)
        ledger = ts.load_ledger(ledger_path, queue)
        _timed(
            "strict_next_post + daily_slot_closed_reason",
            lambda: (
                ts.strict_next_post(queue, ledger),
                ts.daily_slot_closed_reason(ledger, mode="scheduled", scheduled_slot="morning", now=publisher.utc_now()),
            ),
        )
        # (e) prepare_next: the actual intent mutation (no provider call)
        now = publisher.utc_now()

        def do_prepare_next():
            ld = ts.load_ledger(ledger_path, queue)
            post, _reason = ts.strict_next_post(queue, ld)
            if post is None:
                return None
            closed = ts.daily_slot_closed_reason(ld, mode="scheduled", scheduled_slot="morning", now=now)
            if closed is not None:
                return None
            # fake a fresh target proof so prepare_next can run without provider
            from video_channel_manager.telegram_models import TargetProof

            proof = TargetProof(
                schema_name="video-channel-manager.telegram-target-proof",
                schema_version=2,
                bot_id=publisher.EXPECTED_BOT_ID,
                bot_username=publisher.EXPECTED_BOT_USERNAME,
                chat_id=publisher.EXPECTED_CHAT_ID,
                chat_username="lordchrist",
                chat_title="Lord Christ",
                chat_type="channel",
                member_status="administrator",
                can_post_messages=True,
                checked_at_utc=now,
            )
            return ts.prepare_next(
                queue,
                ld,
                run_id="bench",
                run_attempt="1",
                github_sha="0" * 40,
                github_workflow_sha="0" * 40,
                mode="scheduled",
                target=proof,
                scheduled_slot="morning",
                now=now,
            )

        res = _timed("prepare_next (intent mutation, no provider)", do_prepare_next)
        print(f"    prepare_next -> prepared={res.envelope is not None} reason={res.reason}")

        print("\n=== Phase 4: redundant recomputation multiplier ===")
        # Current design: admission + prepare + send each rebuild the immutable queue.
        # admission: dispatch_release_and_queue + load_ledger + guard_cross_track
        # prepare:   dispatch_release_and_queue + load_ledger + guard_cross_track + prepare_next
        # send:     dispatch_release_and_queue + load_ledger (+ verify_persisted_intent + guard_cross_track)
        print("    Current per-publish immutable queue rebuilds: admission(1) + prepare(1) + send(1) = 3x")
        print("    Of those, only load_ledger + prepare_next touch mutable state and MUST stay under the lock.")
        print("    dispatch_release_and_queue + guard_cross_track are deterministic from repo content only.")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
