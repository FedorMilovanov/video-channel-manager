"""H08: message_id 1595 is a single control point for every Charnock reissue.

`_prove_owner_deletion` requires the public widget for 1595 to be `visible`
before it will even inspect the target article. If 1595 becomes unavailable,
every Charnock prepare fails closed, including for unrelated articles.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))

import video_channel_manager.lordchrist_charnock_reschedule as m  # noqa: E402

MANIFEST = ROOT / m.MANIFEST


def main() -> int:
    entry = json.loads(MANIFEST.read_text(encoding="utf-8"))["items"][0]
    target_id = entry["deleted_telegram_message_id"]

    def get(url, **kwargs):
        if "/1595?" in url:
            return m.httpx.Response(
                404, text="Not Found", headers={"content-type": "text/plain"}, request=m.httpx.Request("GET", url)
            )
        return m.httpx.Response(
            200,
            text='<div class="tgme_widget_message_error">Post not found</div>',
            headers={"content-type": "text/html"},
            request=m.httpx.Request("GET", url),
        )

    original = m.httpx.get
    m.httpx.get = get
    try:
        m._prove_owner_deletion(entry, ROOT)
        print("prepare allowed (no defect)")
    except Exception as exc:
        print(f"target {target_id} is not_found, yet prepare fails: {type(exc).__name__}: {exc}")
    finally:
        m.httpx.get = original
    print("control message id used for every item:", 1595)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
