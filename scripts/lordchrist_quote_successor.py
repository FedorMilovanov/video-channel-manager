"""Read-only validator CLI for @lordchrist quote successor intake, terminality, and slots.

Never sends Telegram messages, never mutates state branches, and never promotes
an unadmitted candidate to a live release.
"""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
import re
from typing import Any

from scripts.lordchrist_quote_v6_publisher import active_release_and_queue, make_rendered_batch, preview_batch_schedule
from scripts.lordchrist_quote_v6_semantic_gate import _get_json
from video_channel_manager.lordchrist_quote_batch import (
    QuoteBatchLedger,
    QuoteBatchPost,
    QuoteBatchQueue,
    preview_batch_next,
    quote_daily_slot_closed_reason,
    sha256_prefixed,
    resolve_quote_slot,
    validate_w27_intake_manifest,
    verify_predecessor_terminal,
)
from video_channel_manager.telegram_evidence import unique_json_object
from video_channel_manager.telegram_models import LedgerEntry, TelegramLedger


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


def build_inert_candidate(
    document: dict[str, Any],
    *,
    predecessor_queue: Any,
    predecessor_ledger: TelegramLedger,
    predecessor_ledger_bytes: bytes,
    release_id: str,
    selected_ids: tuple[str, ...],
) -> tuple[QuoteBatchQueue, dict[str, Any]]:
    """Build an unsigned queue/review draft; no network, writes or admission.

    The caller must independently verify where the predecessor bytes came from.
    This function checks the exact terminal snapshot and source duplicates, but
    never marks research, rights or an independent review as approved.
    """
    report = validate_w27_intake_manifest(document)
    if (
        document.get("release_authorized") is not False
        or document.get("provider_writes_authorized") is not False
        or report.admitted_count != 0
        or report.formal_rights_cleared_count != 0
    ):
        raise ValueError("candidate builder accepts only an entirely inert intake")
    items = document["items"]
    by_id = {item["research_id"]: item for item in items}
    if not selected_ids or len(set(selected_ids)) != len(selected_ids) or any(rid not in by_id for rid in selected_ids):
        raise ValueError("candidate selection must contain unique IDs from the exact intake")
    for item in items:
        if (
            item.get("admitted") is not False
            or item.get("formal_rights_clearance") is not False
            or item.get("provider_writes_authorized") is not False
            or item.get("editorial_verdict") != "REVIEW_REQUIRED"
            or item.get("independent_review") is not None
            or item.get("runtime_publication_id") is not None
        ):
            raise ValueError("candidate intake contains non-inert item assertions")
    proof = verify_predecessor_terminal(
        predecessor_queue, predecessor_ledger, raw_ledger_bytes=predecessor_ledger_bytes
    )
    posts: list[QuoteBatchPost] = []
    rows: list[dict[str, Any]] = []
    for rid in selected_ids:
        item = by_id[rid]
        semantic, rights = item.get("semantic"), item.get("rights_evidence")
        if not isinstance(semantic, dict) or not isinstance(rights, dict):
            raise ValueError(f"{rid}: missing preliminary semantic or rights evidence")
        for key in ("thesis", "reason", "misreading", "context"):
            if not isinstance(semantic.get(key), str) or not semantic[key].strip():
                raise ValueError(f"{rid}: incomplete preliminary semantic evidence")
        if not isinstance(rights.get("assessment"), str) or not rights["assessment"].strip():
            raise ValueError(f"{rid}: incomplete preliminary rights evidence")
        publication_id = f"lordchrist-christmas-{rid.lower()}"
        post = QuoteBatchPost(
            publication_id=publication_id,
            research_id=rid,
            sequence=len(posts) + 1,
            author=item["author"],
            work=item["work"],
            source_url=item["source_url"],
            source_span_sha256=item["source_span_sha256"],
            translation_sha256=item["translation_sha256"],
            html_text=item["html_preview"],
            preview_html_sha256=item["html_preview_sha256"],
            format_code=item["format"],
        )
        make_rendered_batch(post)
        posts.append(post)
        rows.append(
            {
                "research_id": rid,
                "runtime_publication_id": publication_id,
                **{
                    key: item[key]
                    for key in (
                        "author",
                        "work",
                        "source_url",
                        "source_locator",
                        "source_span",
                        "source_span_sha256",
                        "russian_translation",
                        "translation_sha256",
                        "html_preview",
                        "html_preview_sha256",
                        "format",
                    )
                },
                "reader_thesis": semantic["thesis"],
                "reasoning_link": semantic["reason"],
                "reader_misreading": semantic["misreading"],
                "scripture_and_historical_context": semantic["context"],
                "edition_and_rights_note": rights["assessment"],
                "original_collation": "working_review_not_independent",
                "russian_translation_review": "not_independently_reviewed",
                "contiguous_source_span_verified": False,
                "editorial_verdict": "REVIEW_REQUIRED",
                "formal_rights_clearance": False,
                "admitted": False,
                "provider_writes_authorized": False,
            }
        )
    queue = QuoteBatchQueue(
        schema_name="video-channel-manager.lordchrist-quote-batch-queue",
        schema_version=1,
        release_id=release_id,
        predecessor_queue_digest=proof.predecessor_queue_digest,
        predecessor_ledger_sha256=proof.predecessor_ledger_sha256,
        posts=tuple(posts),
    )
    ledger = QuoteBatchLedger(
        schema_name="video-channel-manager.telegram-quote-batch-ledger",
        schema_version=1,
        release_id=queue.release_id,
        predecessor_queue_digest=queue.predecessor_queue_digest,
        predecessor_ledger_sha256=queue.predecessor_ledger_sha256,
        queue_digest=queue.digest,
        entries={
            post.publication_id: LedgerEntry(publication_id=post.publication_id, payload_sha256=post.payload_sha256)
            for post in posts
        },
    )
    # Selection checks exact predecessor hashes and duplicate IDs/source/translation.
    # A daily-budget closure is not an authorization or a reason to edit history.
    preview_batch_next(
        queue,
        ledger,
        predecessor_queue=predecessor_queue,
        predecessor_ledger=predecessor_ledger,
        predecessor_ledger_bytes=predecessor_ledger_bytes,
        now=datetime.now(UTC),
        mode="manual",
        max_daily_quotes=3,
    )
    review = {
        "schema_name": "video-channel-manager.lordchrist-quote-batch-review-candidate",
        "schema_version": 1,
        "release_id": queue.release_id,
        "queue_digest": queue.digest,
        "candidate_state": "inert_not_approved",
        "calendar": None,
        "items": rows,
        "release_authorized": False,
        "provider_writes_authorized": False,
    }
    return queue, review


def build_editorial_inert_candidate(
    editorial: dict[str, Any],
    observations: dict[str, Any],
    w27: dict[str, Any],
    *,
    predecessor_queue: Any,
    predecessor_ledger: TelegramLedger,
    predecessor_ledger_bytes: bytes,
    release_id: str,
) -> tuple[QuoteBatchQueue, dict[str, Any]]:
    """Convert an inert editorial proposal to an unsigned, unscheduled batch draft.

    Local consistency is not source provenance, independent review or rights.
    The caller must independently establish the origin of all inputs and ledger.
    """
    if (
        editorial.get("schema") != "editorial-review-only-not-vcm-import"
        or editorial.get("status") != "HOLD_NOT_READY_FOR_UPLOAD"
        or editorial.get("target") != "@lordchrist"
        or editorial.get("timezone") != "Europe/Moscow"
        or editorial.get("calendar_is_active") is not False
        or editorial.get("provider_writes_authorized") is not False
        or observations.get("schema") != "editorial-source-observation-not-review-approval"
        or observations.get("status") != "HOLD"
        or observations.get("pr_head") != editorial.get("source_pr_head")
    ):
        raise ValueError("editorial inputs must be inert and bind the same source head")
    validate_w27_intake_manifest(w27)
    if w27.get("release_authorized") is not False or w27.get("provider_writes_authorized") is not False:
        raise ValueError("W27 must be inert")
    for item in w27["items"]:
        if (
            item.get("admitted") is not False
            or item.get("formal_rights_clearance") is not False
            or item.get("provider_writes_authorized") is not False
            or item.get("editorial_verdict") != "REVIEW_REQUIRED"
            or item.get("independent_review") is not None
            or item.get("runtime_publication_id") is not None
        ):
            raise ValueError("W27 contains non-inert assertions")
    cards = editorial.get("cards")
    schedule = editorial.get("calendar")
    evidence = observations.get("entries")
    if not isinstance(cards, list) or not cards or not isinstance(schedule, list) or not isinstance(evidence, list):
        raise ValueError("editorial cards, calendar and evidence must be non-empty lists")
    if len(cards) != len(schedule) or any(not isinstance(card, dict) for card in cards):
        raise ValueError("calendar must exactly cover cards")
    ids = [card.get("id") for card in cards]
    if any(not isinstance(rid, str) or not re.fullmatch(r"A[0-9]{2,3}", rid) for rid in ids):
        raise ValueError("invalid editorial research ID")
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate editorial research ID")
    reserve = editorial.get("reserve")
    if not isinstance(reserve, list) or len(set(reserve)) != len(reserve) or set(ids) & set(reserve):
        raise ValueError("reserve conflicts with selected cards")
    slots_by_day: dict[int, list[tuple[str, str]]] = {}
    current_day = 1
    for index, slot in enumerate(schedule):
        if not isinstance(slot, dict) or slot.get("id") != ids[index]:
            raise ValueError("calendar order must exactly match card order")
        day = slot.get("day")
        if type(day) is not int or day not in (current_day, current_day + 1):
            raise ValueError("editorial calendar days must be consecutive and ordered from day 1")
        if day != current_day:
            if current_day not in slots_by_day:
                raise ValueError("editorial calendar must start on day 1")
            current_day = day
        slot_name, slot_time = slot.get("slot"), slot.get("time_moscow")
        if not isinstance(slot_name, str) or not isinstance(slot_time, str):
            raise ValueError("editorial slot and time must be strings")
        slots_by_day.setdefault(day, []).append((slot_name, slot_time))
    for slots in slots_by_day.values():
        if slots not in (
            [("утро", "10:00"), ("вечер", "20:00")],
            [("утро", "10:00"), ("день", "15:00"), ("вечер", "20:00")],
        ):
            raise ValueError("each editorial day requires morning and evening and at most one midday slot")
    if any(not isinstance(item, dict) for item in evidence):
        raise ValueError("invalid source observation")
    by_observation = {item.get("id"): item for item in evidence}
    if len(by_observation) != len(evidence):
        raise ValueError("duplicate source observation")
    by_w27 = {item["research_id"]: item for item in w27["items"]}
    proof = verify_predecessor_terminal(
        predecessor_queue, predecessor_ledger, raw_ledger_bytes=predecessor_ledger_bytes
    )
    posts: list[QuoteBatchPost] = []
    rows: list[dict[str, Any]] = []
    normalized_spans: set[str] = set()
    for card in cards:
        rid = card["id"]
        if (
            card.get("ready_for_upload") is not False
            or not isinstance(card.get("open_gates"), list)
            or not card["open_gates"]
        ):
            raise ValueError(f"{rid}: non-inert or missing editorial gates")
        source = by_w27.get(rid) or by_observation.get(rid)
        if not isinstance(source, dict):
            raise ValueError(f"{rid}: missing source evidence")
        if rid not in by_w27 and (
            source.get("independent_review") is not False
            or source.get("formal_rights_clearance") is not False
            or source.get("admitted") is not False
            or source.get("selection_status") == "withdrawn"
        ):
            raise ValueError(f"{rid}: source observation is not inert")
        span = source.get("source_span")
        if not isinstance(span, str) or not span.strip() or sha256_prefixed(span) != source.get("source_span_sha256"):
            raise ValueError(f"{rid}: source span mismatch")
        normalized = " ".join(span.split()).casefold()
        if normalized in normalized_spans:
            raise ValueError(f"{rid}: duplicate normalized source span")
        normalized_spans.add(normalized)
        ru, html_text = card.get("russian_working_text"), card.get("telegram_html_proposed")
        if not isinstance(ru, str) or not isinstance(html_text, str):
            raise ValueError(f"{rid}: missing Russian text or HTML")
        if (
            source.get("source_url") != card.get("source_url")
            or source.get("translation_sha256" if rid in by_w27 else "russian_translation_sha256")
            != card.get("translation_sha256")
            or source.get("html_preview_sha256" if rid in by_w27 else "html_sha256") != card.get("html_sha256")
            or sha256_prefixed(ru) != card.get("translation_sha256")
            or sha256_prefixed(html_text) != card.get("html_sha256")
        ):
            raise ValueError(f"{rid}: evidence does not bind exact candidate bytes")
        if rid in by_w27 and (source.get("russian_translation") != ru or source.get("html_preview") != html_text):
            raise ValueError(f"{rid}: W27 text mismatch")
        post = QuoteBatchPost(
            publication_id=f"lordchrist-christmas-{rid.lower()}",
            research_id=rid,
            sequence=len(posts) + 1,
            author=card["author"],
            work=card["work"],
            source_url=card["source_url"],
            source_span_sha256=source["source_span_sha256"],
            translation_sha256=card["translation_sha256"],
            html_text=html_text,
            preview_html_sha256=card["html_sha256"],
            format_code="А",
        )
        make_rendered_batch(post)
        posts.append(post)
        rows.append(
            {
                "research_id": rid,
                "runtime_publication_id": post.publication_id,
                "author": post.author,
                "work": post.work,
                "source_url": post.source_url,
                "source_locator": card.get("source_locator"),
                "source_span": span,
                "source_span_sha256": post.source_span_sha256,
                "russian_translation": ru,
                "translation_sha256": post.translation_sha256,
                "html_preview": html_text,
                "html_preview_sha256": post.preview_html_sha256,
                "format": "А",
                "editorial_verdict": "REVIEW_REQUIRED",
                "formal_rights_clearance": False,
                "admitted": False,
                "provider_writes_authorized": False,
                "original_collation": "working_review_not_independent",
                "russian_translation_review": "not_independently_reviewed",
                "contiguous_source_span_verified": False,
                "edition_and_rights_note": "Not independently reviewed; source witness, translation and rights require decision.",
                "open_gates": card["open_gates"],
            }
        )
    queue = QuoteBatchQueue(
        schema_name="video-channel-manager.lordchrist-quote-batch-queue",
        schema_version=1,
        release_id=release_id,
        predecessor_queue_digest=proof.predecessor_queue_digest,
        predecessor_ledger_sha256=proof.predecessor_ledger_sha256,
        posts=tuple(posts),
    )
    ledger = QuoteBatchLedger(
        schema_name="video-channel-manager.telegram-quote-batch-ledger",
        schema_version=1,
        release_id=release_id,
        predecessor_queue_digest=queue.predecessor_queue_digest,
        predecessor_ledger_sha256=queue.predecessor_ledger_sha256,
        queue_digest=queue.digest,
        entries={
            p.publication_id: LedgerEntry(publication_id=p.publication_id, payload_sha256=p.payload_sha256)
            for p in posts
        },
    )
    preview_batch_next(
        queue,
        ledger,
        predecessor_queue=predecessor_queue,
        predecessor_ledger=predecessor_ledger,
        predecessor_ledger_bytes=predecessor_ledger_bytes,
        now=datetime.now(UTC),
        mode="manual",
        max_daily_quotes=3,
    )
    review = {
        "schema_name": "video-channel-manager.lordchrist-quote-batch-review-candidate",
        "schema_version": 1,
        "release_id": release_id,
        "queue_digest": queue.digest,
        "candidate_state": "inert_not_approved",
        "calendar": None,
        "items": rows,
        "release_authorized": False,
        "provider_writes_authorized": False,
    }
    return queue, review


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only @lordchrist quote successor validator")
    sub = parser.add_subparsers(dest="command", required=True)

    intake = sub.add_parser("validate-intake", help="Verify W27 intake SHA-256 digests and Format-A structure")
    intake.add_argument("--manifest", type=Path, required=True)

    candidate = sub.add_parser("build-inert-candidate", help="Print an unsigned queue and review draft; never sends")
    candidate.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    candidate.add_argument("--manifest", type=Path, required=True)
    candidate.add_argument("--predecessor-ledger", type=Path, required=True)
    candidate.add_argument("--release-id", required=True)
    candidate.add_argument("--item", action="append", required=True, help="Exact research ID in requested order")

    editorial_candidate = sub.add_parser(
        "build-editorial-inert-candidate", help="Convert reviewed draft to inert JSON on stdout"
    )
    editorial_candidate.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    editorial_candidate.add_argument("--editorial", type=Path, required=True)
    editorial_candidate.add_argument("--observations", type=Path, required=True)
    editorial_candidate.add_argument("--w27", type=Path, required=True)
    editorial_candidate.add_argument("--predecessor-ledger", type=Path, required=True)
    editorial_candidate.add_argument("--release-id", required=True)

    predecessor = sub.add_parser("check-predecessor", help="Prove quote-v6 predecessor ledger is 30/30 terminal")
    predecessor.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    predecessor.add_argument("--ledger", type=Path, required=True)

    preview = sub.add_parser(
        "preview-next", help="Preview strict-next successor selection without publication authority"
    )
    preview.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    preview.add_argument("--predecessor-ledger", type=Path, required=True)
    preview.add_argument("--queue", type=Path, required=True)
    preview.add_argument("--ledger", type=Path, required=True)
    preview.add_argument("--now", required=True, help="Timezone-aware ISO-8601 timestamp")
    preview.add_argument("--mode", choices=("scheduled", "manual"), required=True)
    preview.add_argument("--slot", choices=("morning", "midday", "evening"))

    scheduled_preview = sub.add_parser(
        "preview-batch-schedule", help="Read-only exact batch schedule and admission preview; never sends"
    )
    scheduled_preview.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    scheduled_preview.add_argument("--now", required=True, help="Timezone-aware ISO-8601 timestamp")

    slot = sub.add_parser("check-slot", help="Evaluate 10/15/20 MSK slot and combined 3/day quote budget")
    slot.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    slot.add_argument("--now", required=True, help="Timezone-aware ISO-8601 timestamp")
    slot.add_argument("--ledger", type=Path, action="append", required=True)
    slot.add_argument("--mode", choices=("scheduled", "manual"), default="scheduled")

    args = parser.parse_args(argv)
    if args.command == "preview-batch-schedule":
        scheduled_result = preview_batch_schedule(
            args.root.resolve(),
            now=datetime.fromisoformat(args.now),
            github_get=_get_json,
            github_token=os.environ.get("GITHUB_TOKEN", ""),
        )
        print(json.dumps(scheduled_result, ensure_ascii=False, indent=2))
        return 0

    if args.command == "build-editorial-inert-candidate":
        raw = args.predecessor_ledger.read_bytes()
        old = TelegramLedger.model_validate(json.loads(raw, object_pairs_hook=unique_json_object))
        draft_queue, draft_review = build_editorial_inert_candidate(
            _load_json(args.editorial),
            _load_json(args.observations),
            _load_json(args.w27),
            predecessor_queue=active_release_and_queue(args.root.resolve()),
            predecessor_ledger=old,
            predecessor_ledger_bytes=raw,
            release_id=args.release_id,
        )
        print(
            json.dumps(
                {"queue": draft_queue.model_dump(mode="json"), "review": draft_review}, ensure_ascii=False, indent=2
            )
        )
        return 0

    if args.command == "build-inert-candidate":
        raw = args.predecessor_ledger.read_bytes()
        old = TelegramLedger.model_validate(json.loads(raw, object_pairs_hook=unique_json_object))
        draft_queue, draft_review = build_inert_candidate(
            _load_json(args.manifest),
            predecessor_queue=active_release_and_queue(args.root.resolve()),
            predecessor_ledger=old,
            predecessor_ledger_bytes=raw,
            release_id=args.release_id,
            selected_ids=tuple(args.item),
        )
        print(
            json.dumps(
                {"queue": draft_queue.model_dump(mode="json"), "review": draft_review}, ensure_ascii=False, indent=2
            )
        )
        return 0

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

    if args.command == "preview-next":
        if (args.mode == "scheduled") != (args.slot is not None):
            raise ValueError("scheduled preview requires an explicit slot; manual preview forbids one")
        old_raw = args.predecessor_ledger.read_bytes()
        old = TelegramLedger.model_validate(json.loads(old_raw, object_pairs_hook=unique_json_object))
        candidate_queue = QuoteBatchQueue.model_validate(_load_json(args.queue))
        batch_ledger = QuoteBatchLedger.model_validate(_load_json(args.ledger))
        result = preview_batch_next(
            candidate_queue,
            batch_ledger,
            predecessor_queue=active_release_and_queue(args.root.resolve()),
            predecessor_ledger=old,
            predecessor_ledger_bytes=old_raw,
            now=datetime.fromisoformat(args.now),
            mode=args.mode,
            scheduled_slot=args.slot,
        )
        print(json.dumps(asdict(result), ensure_ascii=False, indent=2))
        return 0

    now = datetime.fromisoformat(args.now)
    ledgers = [_load_any_ledger(path) for path in args.ledger]
    predecessor_paths = [
        path for path, ledger in zip(args.ledger, ledgers, strict=True) if isinstance(ledger, TelegramLedger)
    ]
    if len(predecessor_paths) != 1:
        raise ValueError("exactly one predecessor ledger is required")
    predecessor_queue = active_release_and_queue(args.root.resolve())
    predecessor_bytes = predecessor_paths[0].read_bytes()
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
    reason = quote_daily_slot_closed_reason(
        ledgers,
        mode=args.mode,
        scheduled_slot=active_slot,
        now=now,
        predecessor_queue=predecessor_queue,
        predecessor_ledger_bytes=predecessor_bytes,
    )
    print(
        json.dumps(
            {
                "mode": args.mode,
                "slot": active_slot,
                "eligible": False,
                "slot_budget_open": reason is None,
                "advisory_only": True,
                "reason": reason or "budget_open_only_not_publication_authority",
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
