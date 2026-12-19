#!/usr/bin/env python3
"""Reproducible non-destructive verification script for OMEGA II/III findings."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def check_h04_lag_limit() -> dict[str, object]:
    from video_channel_manager.telegram_multichannel_release import load_release
    from video_channel_manager.telegram_publication_freshness import publication_deadline

    release = load_release(ROOT / "content/telegram/legendary-poet/quiz/borodino-mamluks/release.json")
    pub_id = release.items[0].publication_id
    rejected_720 = False
    try:
        publication_deadline(release, pub_id, max_lag_minutes=720)
    except ValueError:
        rejected_720 = True
    accepted_360 = publication_deadline(release, pub_id, max_lag_minutes=360).isoformat()
    assert rejected_720, "H04 failed: 720 was not rejected"
    return {"rejected_720": rejected_720, "accepted_360": accepted_360}


def check_h10_cold_schema_import_order() -> dict[str, object]:
    code_cold = (
        "import tempfile; from pathlib import Path; "
        "from video_channel_manager.persistence.database import Database; "
        "d = tempfile.TemporaryDirectory(); "
        "p = Path(d.name)/'cold.db'; "
        "db = Database(f'sqlite:///{p}'); db.create_schema(); "
        "import sqlite3; c = sqlite3.connect(p); "
        "print(sorted(r[0] for r in c.execute(\"SELECT name FROM sqlite_master WHERE type='table'\")))"
    )
    code_warm = (
        "import tempfile; from pathlib import Path; "
        "import video_channel_manager.instagram.local_resumable; "
        "from video_channel_manager.persistence.database import Database; "
        "d = tempfile.TemporaryDirectory(); "
        "p = Path(d.name)/'warm.db'; "
        "db = Database(f'sqlite:///{p}'); db.create_schema(); "
        "import sqlite3; c = sqlite3.connect(p); "
        "print(sorted(r[0] for r in c.execute(\"SELECT name FROM sqlite_master WHERE type='table'\")))"
    )
    cold_out = subprocess.check_output([sys.executable, "-c", code_cold], cwd=ROOT, text=True).strip()
    warm_out = subprocess.check_output([sys.executable, "-c", code_warm], cwd=ROOT, text=True).strip()
    return {
        "cold_has_resumable": "instagram_resumable_uploads" in cold_out,
        "warm_has_resumable": "instagram_resumable_uploads" in warm_out,
    }


def check_h13_three_runtime_matrix() -> dict[str, object]:
    import httpx
    from video_channel_manager.lordchrist_telegraph_staged import HttpxLiveTransport
    from video_channel_manager.platforms.http import HttpTransportFailure
    from video_channel_manager.telegram_rich_provider import TelegramRichProviderTransportError
    from video_channel_manager.telegram_transport import TelegramApiError

    return {
        "core_exception": TelegramApiError.__name__,
        "rich_exception": TelegramRichProviderTransportError.__name__,
        "staged_transport": HttpxLiveTransport.__name__,
        "platform_exception": HttpTransportFailure.__name__,
        "httpx_status_error": httpx.HTTPStatusError.__name__,
    }


def check_patch_diffs_apply_cleanly() -> dict[str, bool]:
    patches_dir = Path(__file__).resolve().parent / "patches"
    status: dict[str, bool] = {}
    for diff in sorted(patches_dir.glob("*.diff")):
        proc = subprocess.run(
            ["git", "apply", "--check", str(diff)],
            check=False,
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        status[diff.name] = proc.returncode == 0
    return status


def main() -> int:
    report = {
        "checked_at_utc": datetime.now(UTC).isoformat(),
        "h04_lag_limit": check_h04_lag_limit(),
        "h10_cold_schema_import_order": check_h10_cold_schema_import_order(),
        "h13_three_runtime_matrix": check_h13_three_runtime_matrix(),
        "patch_apply_check": check_patch_diffs_apply_cleanly(),
    }
    print(json.dumps(report, indent=2))
    assert report["h04_lag_limit"]["rejected_720"] is True
    assert report["h10_cold_schema_import_order"]["warm_has_resumable"] is True
    assert all(report["patch_apply_check"].values())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
