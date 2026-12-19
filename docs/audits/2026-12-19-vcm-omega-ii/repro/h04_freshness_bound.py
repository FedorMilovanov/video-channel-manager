"""H04: the workflow configures a 720-minute lag; the runtime accepts only 1..360.

Uses the real reviewed Series 04 release artifact, so the probe is not synthetic.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))

from video_channel_manager.telegram_multichannel_release import load_release  # noqa: E402
from video_channel_manager.telegram_publication_freshness import publication_deadline  # noqa: E402

RELEASE = ROOT / "content/telegram/lordchrist/quiz/lordchrist-quiz-series-04-runtime.json"
WORKFLOW = ROOT / ".github/workflows/legendary-poet-illustrated-quiz.yml"


def main() -> int:
    release = load_release(RELEASE)
    pid = release.items[0].publication_id
    print(f"release={RELEASE.name} items={len(release.items)} sample={pid}")
    print("360 ->", publication_deadline(release, pid, max_lag_minutes=360).isoformat())
    try:
        publication_deadline(release, pid, max_lag_minutes=720)
        print("720 accepted (no defect)")
    except ValueError as exc:
        print("720 rejected:", exc)
    workflow = WORKFLOW.read_text(encoding="utf-8")
    print("workflow sets MAX_PUBLICATION_LAG_MINUTES: 720 ->", "MAX_PUBLICATION_LAG_MINUTES: 720" in workflow)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
