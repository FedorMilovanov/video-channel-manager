"""H20: a lane that stops reporting entirely is `unmonitored` and is dropped from
`review_lanes`, so the daily backlog report can stay green while a whole content
type is silently silent.
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))

from video_channel_manager.queue_lifecycle import evaluate_queue, load_registry  # noqa: E402


def main() -> int:
    registry = load_registry(ROOT)
    declaration = next(q for q in registry.queues if q.report_key == "quote_v6")
    # The producer stops emitting the lane (no workflow runs, no ledger movement).
    status = evaluate_queue(declaration, None, today=date(2026, 12, 19))
    print("observed=None ->", status.consistency, "|", status.reasons[0])
    review = [
        s.queue_id
        for s in (evaluate_queue(q, None, today=date(2026, 12, 19)) for q in registry.queues)
        if not s.terminal
        and (
            s.consistency.startswith("drift_")
            or s.consistency == "recovery_open"
            or s.blocked
            or s.skipped
            or s.pending_window_status == "expired"
        )
    ]
    print("quote_v6 in review_lanes when silent:", "lordchrist-quote-v6" in review)
    print("review_lanes size:", len(review))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
