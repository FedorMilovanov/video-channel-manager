#!/usr/bin/env python3
"""Reproducible non-destructive verification script for OMEGA II/III findings."""

from __future__ import annotations

import json
import os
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
    env = os.environ.copy()
    env["PYTHONPATH"] = f"{ROOT / 'src'}:{ROOT}"
    cold_out = subprocess.check_output([sys.executable, "-c", code_cold], cwd=ROOT, env=env, text=True).strip()
    warm_out = subprocess.check_output([sys.executable, "-c", code_warm], cwd=ROOT, env=env, text=True).strip()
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


def _is_remediated_in_head(patch_name: str) -> bool:
    if patch_name == "patch-1-legendary-poet-quiz.diff":
        wf = (ROOT / ".github/workflows/legendary-poet-illustrated-quiz.yml").read_text(encoding="utf-8")
        return "MAX_PUBLICATION_LAG_MINUTES" in wf and "360" in wf and "outputs.exit_code != ''" in wf
    if patch_name == "patch-2-vk-flood-control-lock.diff":
        src = (ROOT / "src/video_channel_manager/platforms/vk/flood_control.py").read_text(encoding="utf-8")
        return "_pid_is_running" in src and "nonce" in src
    if patch_name == "patch-3-charnock-receipt-durability.diff":
        wf = (ROOT / ".github/workflows/lordchrist-charnock-scheduled-reissue.yml").read_text(encoding="utf-8")
        return "upload-artifact" in wf and "reissue_outcome" in wf
    return False


def check_patch_diffs_apply_cleanly() -> dict[str, dict[str, bool]]:
    patches_dir = Path(__file__).resolve().parent / "patches"
    status: dict[str, dict[str, bool]] = {}
    for diff in sorted(patches_dir.glob("*.diff")):
        proc = subprocess.run(
            ["git", "apply", "--check", str(diff)],
            check=False,
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        applicable = proc.returncode == 0
        remediated = False if applicable else _is_remediated_in_head(diff.name)
        status[diff.name] = {
            "git_apply_check": applicable,
            "remediated_in_head": remediated,
            "valid": applicable or remediated,
        }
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
    assert all(entry["valid"] for entry in report["patch_apply_check"].values())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
