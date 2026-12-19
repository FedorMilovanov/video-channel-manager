"""Read-only validator CLI for @lordchrist quote successor intake, terminality, and slots.

Never sends Telegram messages, never mutates state branches, and never promotes
an unadmitted candidate to a live release.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from scripts.lordchrist_quote_v6_publisher import active_release_and_queue
from video_channel_manager.lordchrist_quote_batch import (
    QuoteBatchLedger,
    quote_daily_slot_closed_reason,
    resolve_quote_slot,
    validate_w27_intake_manifest,
    verify_predecessor_terminal,
)
from video_channel_manager.telegram_evidence import unique_json_object
from video_channel_manager.telegram_models import TelegramLedger


def _load_json(path: Path) -> dict[str, object]:
    raw = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_json_object)
    if not isinstance(raw, dict):
        raise ValueError(f"expected JSON object in {path}")
    return raw


def _load_any_ledger(path: Path) -> TelegramLedger | QuoteBatchLedger:
    data = _load_json(path)
    schema = data.get("schema_name")
    if schema == "video-channel-manager.telegram-publication-ledger":
        return TelegramLedger.model_validate(data)
    if schema == "video-channel-manager.telegram-quote-batch-ledger":
        return QuoteBatchLedger.model_validate(data)
    raise ValueError(f"unsupported quote ledger schema in {path}: {schema!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only @lordchrist quote successor validator")
    sub = parser.add_subparsers(dest="command", required=True)

    intake = sub.add_parser("validate-intake", help="Verify W27 intake SHA-256 digests and Format-A structure")
    intake.add_argument("--manifest", type=Path, required=True)

    predecessor = sub.add_parser("check-predecessor", help="Prove quote-v6 predecessor ledger is 30/30 terminal")
    predecessor.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    predecessor.add_argument("--ledger", type=Path, required=True)

    slot = sub.add_parser("check-slot", help="Evaluate 10/15/20 MSK slot and combined 3/day quote budget")
    slot.add_argument("--now", required=True, help="Timezone-aware ISO-8601 timestamp")
    slot.add_argument("--ledger", type=Path, action="append", required=True)
    slot.add_argument("--mode", choices=("scheduled", "manual"), default="scheduled")

    args = parser.parse_args(argv)
    if args.command == "validate-intake":
        report = validate_w27_intake_manifest(_load_json(args.manifest))
        print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
        return 0

    if args.command == "check-predecessor":
        queue = active_release_and_queue(args.root.resolve())
        raw_bytes = args.ledger.read_bytes()
        ledger = TelegramLedger.model_validate(json.loads(raw_bytes, object_pairs_hook=unique_json_object))
        proof = verify_predecessor_terminal(queue, ledger, raw_ledger_bytes=raw_bytes)
        print(json.dumps(asdict(proof), ensure_ascii=False, indent=2))
        return 0

    now = datetime.fromisoformat(args.now)
    ledgers = [_load_any_ledger(path) for path in args.ledger]
    active_slot = resolve_quote_slot(now) if args.mode == "scheduled" else None
    if args.mode == "scheduled" and active_slot is None:
        print(
            json.dumps(
                {
                    "mode": args.mode,
                    "slot": None,
                    "eligible": False,
                    "reason": "no_quote_slot_open_at_timestamp",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    reason = quote_daily_slot_closed_reason(ledgers, mode=args.mode, scheduled_slot=active_slot, now=now)
    print(
        json.dumps(
            {
                "mode": args.mode,
                "slot": active_slot,
                "eligible": reason is None,
                "reason": reason,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
