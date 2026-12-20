"""H19: internal `verified`/`published` is produced from the provider ACK alone.

The generic receipt's `verified_at_utc` is the local clock at ACK time; no public
readback is required. The Charnock path, by contrast, requires a public widget
readback. This probe shows the asymmetry on the durable quote-v6 ledger.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))

from video_channel_manager.telegram_models import TelegramLedger  # noqa: E402
from video_channel_manager.telegram_multichannel_transport import GenericSendReceipt  # noqa: E402

LEDGER = "content/telegram/lordchrist/quote-v6-publication-ledger.json"


def main() -> int:
    raw = subprocess.run(
        ["git", "show", f"origin/state/lordchrist-telegram:{LEDGER}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    ledger = TelegramLedger.model_validate(json.loads(raw))
    published = [e for e in ledger.entries.values() if e.state == "published"]
    print(f"quote-v6 ledger: {len(ledger.entries)} entries, {len(published)} published/verified")
    entry = published[-1]
    print(
        "sample:",
        entry.publication_id,
        "state=",
        entry.state,
        "effect=",
        entry.provider_effect,
        "published_at=",
        entry.published_at_utc,
    )
    print(
        "readback evidence fields on the entry:",
        [k for k in entry.model_dump() if "readback" in k or "public" in k] or "none",
    )
    receipt = GenericSendReceipt(
        schema_name="video-channel-manager.telegram-generic-send-receipt",
        schema_version=1,
        project_key="p",
        publication_id="x",
        provider_payload_sha256="sha256:" + "0" * 64,
        chat_id=-100,
        chat_username="c",
        message_id=1,
        message_url="https://t.me/c/1",
        verified_at_utc=__import__("datetime").datetime.now(__import__("datetime").UTC),
    )
    print("GenericSendReceipt has a public-readback field:", "readback" in GenericSendReceipt.model_fields)
    print(
        "receipt.verified_at_utc is set from the local ACK clock (see _receipt):", receipt.verified_at_utc is not None
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
