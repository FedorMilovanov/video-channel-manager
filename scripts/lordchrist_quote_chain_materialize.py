"""Materialize chained quote-batch activation files (v10/v11/v12/v13) on main.

Each successor queue binds the exact SHA-256 of its predecessor's terminal
protected ledger bytes, so activation files can only be produced after the
predecessor batch is fully published/verified. This tool performs that one
step: it proves the predecessor terminal from caller-supplied ledger bytes,
derives the exact queue posts (v10 candidate, or v11/v12/v13 continuation
proposal + verified intakes), synthesizes the owner-authorized preaccepted
review register in the established v8/v9 shape, and writes queue, review and
activation files. It never dispatches, never touches protected state, and
refuses to overwrite an existing activation.

Run it in the window after a predecessor goes terminal and before the
successor's first scheduled slot, then commit the three files. The scheduled
writer revalidates everything under lock; this tool is not send authority.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, UTC
from pathlib import Path
from typing import Any

from scripts import lordchrist_quote_v6_publisher as publisher
from video_channel_manager.lordchrist_quote_batch import (
    QuoteBatchActivation,
    QuoteBatchCalendar,
    QuoteBatchLedger,
    QuoteBatchPost,
    QuoteBatchQueue,
    preview_reviewed_quote_batch_append,
    sha256_prefixed,
    validate_batch_calendar,
    validate_format_a_html,
    verify_predecessor_terminal,
)
from video_channel_manager.telegram_evidence import unique_json_object

ACCEPTED_BY = (
    "Owner (FedorMilovanov), MAX SOLO directive 2026-12-26 in Arena session: autonomous "
    "development and release of existing VCM publication lanes, explicitly including "
    "quotes V9-V13 and the Christmas cycle, within existing authority"
)
RIGHTS_EVIDENCE_SUFFIX = "Owner directed quotes V9-V13 lane completion on 2026-12-26 (MAX SOLO)."
V10_RESEARCH_DIR = Path("content/research/lordchrist-golden-quotes-20261217/christmas-first-edition-review")
V10_ALT_FILES = {
    "A18": ("a18-continuous-alternative.json", "source_description"),
    "A33": ("a33-continuous-alternative.json", "source_location"),
}

_TRACKS: dict[str, dict[str, Any]] = {
    "v10": {
        "release_id": publisher.V10_RELEASE_ID,
        "expected_ids": publisher.V10_EXPECTED_RESEARCH_IDS,
        "queue_path": publisher.V10_QUEUE_PATH,
        "review_path": publisher.V10_REVIEW_PATH,
        "activation_path": publisher.V10_ACTIVATION_PATH,
        "predecessor_loader": publisher.load_v9_release_context,
        "loader": publisher.load_v10_release_context,
    },
    "v11": {
        "release_id": publisher.V11_RELEASE_ID,
        "expected_ids": publisher.V11_EXPECTED_RESEARCH_IDS,
        "queue_path": publisher.V11_QUEUE_PATH,
        "review_path": publisher.V11_REVIEW_PATH,
        "activation_path": publisher.V11_ACTIVATION_PATH,
        "predecessor_loader": publisher.load_v10_release_context,
        "loader": publisher.load_v11_release_context,
        "proposal_path": publisher.V11_PROPOSAL_PATH,
        "proposal_release_id": publisher.V11_PROPOSAL_RELEASE_ID,
        "predecessor_release_ids": (publisher.V10_RELEASE_ID,),
    },
    "v12": {
        "release_id": publisher.V12_RELEASE_ID,
        "expected_ids": publisher.V12_EXPECTED_RESEARCH_IDS,
        "queue_path": publisher.V12_QUEUE_PATH,
        "review_path": publisher.V12_REVIEW_PATH,
        "activation_path": publisher.V12_ACTIVATION_PATH,
        "predecessor_loader": publisher.load_v11_release_context,
        "loader": publisher.load_v12_release_context,
        "proposal_path": publisher.V12_PROPOSAL_PATH,
        "proposal_release_id": publisher.V12_PROPOSAL_RELEASE_ID,
        # The v12 proposal names its predecessor by the inert v11 proposal id.
        "predecessor_release_ids": (publisher.V11_RELEASE_ID, publisher.V11_PROPOSAL_RELEASE_ID),
    },
    "v13": {
        "release_id": publisher.V13_RELEASE_ID,
        "expected_ids": publisher.V13_EXPECTED_RESEARCH_IDS,
        "queue_path": publisher.V13_QUEUE_PATH,
        "review_path": publisher.V13_REVIEW_PATH,
        "activation_path": publisher.V13_ACTIVATION_PATH,
        "predecessor_loader": publisher.load_v12_release_context,
        "loader": publisher.load_v13_release_context,
        "proposal_path": publisher.V13_PROPOSAL_PATH,
        "proposal_release_id": publisher.V13_PROPOSAL_RELEASE_ID,
        # The v13 proposal names its predecessor by the inert v12 proposal id.
        "predecessor_release_ids": (publisher.V12_RELEASE_ID, publisher.V12_PROPOSAL_RELEASE_ID),
    },
}

# Verified intake statuses accepted for proposal-derived review synthesis. The
# COXE EEBO witness intakes (A40/A41) carry the text-witness-verified status.
VERIFIED_INTAKE_STATUSES = ("PROVIDER_INERT_VERIFIED_INTAKE", "PROVIDER_INERT_TEXT_WITNESS_VERIFIED")


def _load_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_bytes(), object_pairs_hook=unique_json_object)
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a JSON object")
    return data


def _dump(data: dict[str, Any]) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _intake_acceptance(
    *,
    release_id: str,
    accepted_at: str,
    source_evidence: str,
    meaning_evidence: str,
    rights_evidence: str,
) -> dict[str, Any]:
    return {
        "schema_name": "lordchrist.quote-preaccepted-v1",
        "release_id": release_id,
        "accepted_by": ACCEPTED_BY,
        "accepted_at_utc": accepted_at,
        "source_evidence": source_evidence,
        "translation_evidence": (
            "Exact translation_sha256 and html_preview_sha256 retained from the verified "
            "intake/staged candidate; body text re-derived from html_text and hash-verified."
        ),
        "meaning_evidence": meaning_evidence,
        "rights_evidence": rights_evidence,
    }


def _base_review_item(post: QuoteBatchPost, *, source_locator: str, source_span: str) -> dict[str, Any]:
    if sha256_prefixed(source_span) != post.source_span_sha256:
        raise ValueError(f"source span sha mismatch for {post.publication_id}")
    return {
        "research_id": post.research_id,
        "runtime_publication_id": post.publication_id,
        "author": post.author,
        "work": post.work,
        "source_url": post.source_url,
        "source_locator": source_locator,
        "source_span": source_span,
        "source_span_sha256": post.source_span_sha256,
        "russian_translation": validate_format_a_html(post.html_text).body_text,
        "translation_sha256": post.translation_sha256,
        "html_preview": post.html_text,
        "html_preview_sha256": post.preview_html_sha256,
        "format": post.format_code,
    }


def _finish_review_item(
    item: dict[str, Any], *, editorial_note: str, rights_note: str, acceptance: dict[str, Any]
) -> None:
    item.update(
        {
            "editorial_note": editorial_note,
            "edition_and_rights_note": rights_note,
            "original_collation": "verified_before_intake",
            "russian_translation_review": "verified_before_intake",
            "contiguous_source_span_verified": True,
            "editorial_verdict": "PASS_MEANING",
            "formal_rights_clearance": True,
            "admitted": True,
            "provider_writes_authorized": True,
            "independent_review": None,
            "intake_acceptance": acceptance,
        }
    )


def _v10_review_items(
    root: Path, posts: tuple[QuoteBatchPost, ...], *, release_id: str, accepted_at: str
) -> list[dict[str, Any]]:
    candidate = _load_json(root / publisher.V10_CANDIDATE_PATH)
    provenance = {row["research_id"]: row for row in candidate["provenance"]}
    items: list[dict[str, Any]] = []
    for post in posts:
        row = provenance.get(post.research_id)
        alt_name, locator_field = V10_ALT_FILES[post.research_id]
        alt = _load_json(root / V10_RESEARCH_DIR / alt_name)
        if (
            row is None
            or row.get("publication_id") != post.publication_id
            or row.get("editorial_verdict") != "PASS_MEANING"
            or row.get("rights_verdict") != "HISTORICAL_ORIGINAL_PD_BASIS_SUPPORTED"
            or row.get("source_span_sha256") != post.source_span_sha256
            or row.get("translation_sha256") != post.translation_sha256
            or row.get("preview_html_sha256") != post.preview_html_sha256
        ):
            raise ValueError(f"v10 candidate provenance differs for {post.research_id}")
        item = _base_review_item(post, source_locator=str(alt[locator_field]), source_span=str(alt["source_span"]))
        if sha256_prefixed(item["russian_translation"]) != post.translation_sha256:
            raise ValueError(f"derived russian translation mismatch for {post.publication_id}")
        acceptance = _intake_acceptance(
            release_id=release_id,
            accepted_at=accepted_at,
            source_evidence=(
                f"{post.source_url}; collation provenance: {V10_RESEARCH_DIR.as_posix()}/{alt_name} "
                f"({alt[locator_field]}); origin: {row['origin_note']}"
            ),
            meaning_evidence=(
                f"Editorial verdict PASS_MEANING in staged v10 candidate provenance ({row['editorial_review_ref']}); "
                f"editorial_note: {row['origin_note']}"
            ),
            rights_evidence=f"{row['rights_note']} {RIGHTS_EVIDENCE_SUFFIX}",
        )
        _finish_review_item(
            item, editorial_note=str(row["origin_note"]), rights_note=str(row["rights_note"]), acceptance=acceptance
        )
        items.append(item)
    return items


def _proposal_review_items(
    root: Path,
    proposal: dict[str, Any],
    posts: tuple[QuoteBatchPost, ...],
    *,
    release_id: str,
    accepted_at: str,
) -> list[dict[str, Any]]:
    intake_cache: dict[str, dict[str, Any]] = {}
    items: list[dict[str, Any]] = []
    for post, proposal_post in zip(posts, proposal["posts"], strict=True):
        intake_path = str(proposal_post["intake_path"])
        if intake_path not in intake_cache:
            intake_cache[intake_path] = _load_json(root / intake_path)
        intake_item = next(
            (row for row in intake_cache[intake_path]["items"] if row.get("research_id") == post.research_id), None
        )
        if (
            intake_item is None
            or intake_item.get("publication_id") != post.publication_id
            or intake_item.get("status") not in VERIFIED_INTAKE_STATUSES
            or intake_item.get("rights_verdict") != "HISTORICAL_ORIGINAL_PD_BASIS_SUPPORTED"
            or intake_item.get("source_span_sha256") != post.source_span_sha256
            or intake_item.get("translation_sha256") != post.translation_sha256
            or intake_item.get("preview_html_sha256") != post.preview_html_sha256
            or intake_item.get("html_text") != post.html_text
        ):
            raise ValueError(f"verified intake entry differs for {post.research_id}")
        editorial_note = " ".join(
            part
            for part in (
                str(intake_item.get("editorial_review_note") or ""),
                str(intake_item.get("context_note") or ""),
            )
            if part
        ) or str(intake_item.get("editorial_review_ref") or "")
        if str(intake_item["russian_text"]) != validate_format_a_html(post.html_text).body_text:
            raise ValueError(f"intake russian text differs from rendered body for {post.publication_id}")
        item = _base_review_item(
            post, source_locator=str(intake_item["source_locator"]), source_span=str(intake_item["source_span"])
        )
        acceptance = _intake_acceptance(
            release_id=release_id,
            accepted_at=accepted_at,
            source_evidence=(
                f"{post.source_url}; verified intake: {intake_path} "
                f"(status {intake_item['status']}); locator: {intake_item['source_locator']}"
            ),
            meaning_evidence=(
                f"Editorial admission in verified intake {intake_path} "
                f"(editorial_review_ref: {intake_item.get('editorial_review_ref')}); "
                f"editorial_note: {editorial_note}"
            ),
            rights_evidence=f"{intake_item['rights_note']} {RIGHTS_EVIDENCE_SUFFIX}",
        )
        _finish_review_item(
            item, editorial_note=editorial_note, rights_note=str(intake_item["rights_note"]), acceptance=acceptance
        )
        items.append(item)
    return items


def materialize(
    root: Path,
    track_name: str,
    *,
    predecessor_ledger_bytes: bytes,
    accepted_at: str,
) -> dict[str, Any]:
    """Build exact queue/review/activation bytes for one chained track.

    Raises ValueError unless the supplied predecessor ledger bytes prove a
    fully terminal predecessor bound to the intact predecessor release.
    """
    config = _TRACKS.get(track_name)
    if config is None:
        raise ValueError(f"unsupported track {track_name!r}")
    root = root.resolve()
    predecessor = config["predecessor_loader"](root)
    if predecessor is None:
        raise ValueError(f"{track_name} materialization requires intact predecessor release inputs")
    ledger = QuoteBatchLedger.model_validate(json.loads(predecessor_ledger_bytes, object_pairs_hook=unique_json_object))
    proof = verify_predecessor_terminal(predecessor.queue, ledger, raw_ledger_bytes=predecessor_ledger_bytes)

    slots: list[dict[str, Any]]
    if track_name == "v10":
        candidate = _load_json(root / publisher.V10_CANDIDATE_PATH)
        if (
            candidate.get("schema_name") != "video-channel-manager.lordchrist-quote-batch-staged-candidate"
            or type(candidate.get("schema_version")) is not int
            or candidate.get("schema_version") != 1
            or candidate.get("release_state") != "provider_inert_candidate"
            or candidate.get("release_authorized") is not False
            or candidate.get("provider_writes_authorized") is not False
            or candidate.get("predecessor_ledger_sha256") is not None
            or candidate.get("release_id") != config["release_id"]
            or candidate.get("predecessor_release_id") != predecessor.queue.release_id
            or candidate.get("predecessor_queue_digest") != predecessor.queue.digest
        ):
            raise ValueError("v10 candidate differs from intact v9 predecessor binding")
        posts = tuple(QuoteBatchPost.model_validate(item) for item in candidate["posts"])
        slots = list(candidate["calendar_slots"])
        review_items = _v10_review_items(root, posts, release_id=config["release_id"], accepted_at=accepted_at)
    else:
        proposal = _load_json(root / config["proposal_path"])
        if (
            proposal.get("schema_name") != "video-channel-manager.lordchrist-quote-continuation-proposal"
            or type(proposal.get("schema_version")) is not int
            or proposal.get("schema_version") != 1
            or proposal.get("release_state") != "provider_inert_proposal_not_a_queue"
            or proposal.get("release_authorized") is not False
            or proposal.get("provider_writes_authorized") is not False
            or proposal.get("predecessor_ledger_sha256") is not None
            or proposal.get("release_id") != config["proposal_release_id"]
            or proposal.get("predecessor_release_id") not in config["predecessor_release_ids"]
            or proposal.get("predecessor_queue_digest") not in (None, predecessor.queue.digest)
        ):
            raise ValueError(f"staged {track_name} proposal differs from intact predecessor binding")
        derived = publisher.proposal_derived_queue_posts(root, proposal)
        posts = tuple(QuoteBatchPost.model_validate(item) for item in derived)
        slots = publisher.proposal_derived_slots(proposal)
        review_items = _proposal_review_items(
            root, proposal, posts, release_id=config["release_id"], accepted_at=accepted_at
        )

    if tuple(post.research_id for post in posts) != config["expected_ids"]:
        raise ValueError(f"{track_name} posts must retain the exact research IDs in order")
    queue = QuoteBatchQueue(
        schema_name="video-channel-manager.lordchrist-quote-batch-queue",
        schema_version=1,
        release_id=config["release_id"],
        predecessor_queue_digest=predecessor.queue.digest,
        predecessor_ledger_sha256=proof.predecessor_ledger_sha256,
        posts=posts,
    )
    calendar = QuoteBatchCalendar.model_validate(
        {
            "schema_name": "video-channel-manager.lordchrist-quote-batch-calendar",
            "schema_version": 1,
            "release_id": queue.release_id,
            "queue_digest": queue.digest,
            "slots": slots,
        }
    )
    validate_batch_calendar(calendar, queue)

    queue_bytes = _dump(queue.model_dump(mode="json"))
    review = {
        "schema_name": "video-channel-manager.lordchrist-quote-batch-review-candidate",
        "schema_version": 1,
        "release_id": queue.release_id,
        "queue_digest": queue.digest,
        "candidate_state": "owner_authorized_preaccepted",
        "release_authorized": True,
        "provider_writes_authorized": True,
        "calendar": calendar.model_dump(mode="json"),
        "items": review_items,
    }
    review_bytes = _dump(review)
    activation = QuoteBatchActivation(
        schema_name="video-channel-manager.lordchrist-quote-batch-activation",
        schema_version=2,
        release_id=queue.release_id,
        channel_username="@lordchrist",
        queue_digest=queue.digest,
        review_sha256=sha256_prefixed(review_bytes),
        automatic_execution=True,
        intake_schema="preaccepted-v1",
    )
    activation_bytes = _dump(activation.model_dump(mode="json", exclude_none=True))
    parsed = publisher.parse_batch_release_context(activation_bytes, queue_bytes, review_bytes)
    if parsed.queue != queue:
        raise ValueError(f"{track_name} materialized context differs from built queue")
    return {
        "track": track_name,
        "release_id": queue.release_id,
        "queue_digest": queue.digest,
        "predecessor_queue_digest": predecessor.queue.digest,
        "predecessor_ledger_sha256": proof.predecessor_ledger_sha256,
        "predecessor_published_count": proof.published_count,
        "predecessor_skipped_count": proof.skipped_count,
        "files": {
            str(config["queue_path"]): queue_bytes,
            str(config["review_path"]): review_bytes,
            str(config["activation_path"]): activation_bytes,
        },
    }


def _append_track_config(track_name: str) -> dict[str, Any]:
    """Resolve append-mode track config from the publisher spec.

    Successor materialization keeps its explicit _TRACKS table (candidate /
    proposal derivations differ per generation), but append mode is uniform:
    any chained publisher track can be extended through the same reviewed
    preview, so its loader and paths derive from the canonical track spec
    instead of a second hardcoded table.
    """
    spec = next((item for item in publisher._CHAINED_TRACKS if item.name == track_name), None)
    if spec is None:
        raise ValueError(f"no chained publisher track named {track_name!r}")
    loader = getattr(publisher, f"load_{track_name}_release_context", None)
    if loader is None:
        raise ValueError(f"no publisher loader for chained track {track_name!r}")
    return {
        "loader": loader,
        "queue_path": spec.queue_path,
        "review_path": spec.review_path,
        "activation_path": spec.activation_path,
    }


def materialize_append(
    root: Path,
    track_name: str,
    *,
    ledger_bytes: bytes,
    appendix_proposal: dict[str, Any],
    accepted_at: str,
    now: datetime,
) -> dict[str, Any]:
    """Build appended queue/review/activation bytes for a materialized track.

    The appendix is a continuation-proposal-shaped document whose posts carry
    verified intake references (same derivation as v11-v13 proposals), with
    sequences continuing the existing queue. The reviewed append preview
    proves existing payloads, receipts, slots and editorial evidence are
    preserved and that no ancestor publication is replayed. This tool never
    writes protected state: the returned ledger bytes are an artifact the
    caller must install through the writer boundary under lock.
    """
    config = _TRACKS.get(track_name) or _append_track_config(track_name)
    spec = next(item for item in publisher._CHAINED_TRACKS if item.name == track_name)
    root = root.resolve()
    context = config["loader"](root)
    if context is None:
        raise ValueError(f"{track_name} append requires an intact materialized release")
    old_queue = context.queue
    old_calendar = context.calendar
    old_review_bytes = context.review_bytes
    ancestors = publisher._load_chain_ancestors(root, spec)

    appendix_rows = appendix_proposal.get("posts")
    if not isinstance(appendix_rows, list) or not appendix_rows:
        raise ValueError("appendix proposal must contain at least one post")
    derived = publisher.proposal_derived_queue_posts(root, {"posts": appendix_rows})
    appended = tuple(QuoteBatchPost.model_validate(item) for item in derived)
    expected_sequences = list(range(len(old_queue.posts) + 1, len(old_queue.posts) + len(appended) + 1))
    if [post.sequence for post in appended] != expected_sequences:
        raise ValueError("appendix sequences must continue the existing queue exactly")
    new_queue = QuoteBatchQueue(
        schema_name=old_queue.schema_name,
        schema_version=old_queue.schema_version,
        release_id=old_queue.release_id,
        predecessor_queue_digest=old_queue.predecessor_queue_digest,
        predecessor_ledger_sha256=old_queue.predecessor_ledger_sha256,
        posts=old_queue.posts + appended,
    )
    slots = [slot.model_dump(mode="json") for slot in old_calendar.slots]
    slots.extend(publisher.proposal_derived_slots({"posts": appendix_rows}))
    new_calendar = QuoteBatchCalendar.model_validate(
        {
            "schema_name": "video-channel-manager.lordchrist-quote-batch-calendar",
            "schema_version": 1,
            "release_id": new_queue.release_id,
            "queue_digest": new_queue.digest,
            "slots": slots,
        }
    )
    validate_batch_calendar(new_calendar, new_queue)

    old_review = _load_json_bytes(old_review_bytes)
    old_items = old_review.get("items")
    if not isinstance(old_items, list) or len(old_items) != len(old_queue.posts):
        raise ValueError("existing review register does not cover the exact queue")
    appended_items = _proposal_review_items(
        root, {"posts": appendix_rows}, appended, release_id=new_queue.release_id, accepted_at=accepted_at
    )
    new_review = {
        **old_review,
        "calendar": new_calendar.model_dump(mode="json"),
        "queue_digest": new_queue.digest,
        "items": [*old_items, *appended_items],
    }
    new_review_bytes = _dump(new_review)

    ledger = QuoteBatchLedger.model_validate(json.loads(ledger_bytes, object_pairs_hook=unique_json_object))
    result_ledger = preview_reviewed_quote_batch_append(
        old_queue,
        old_calendar,
        ledger,
        old_review_bytes,
        new_queue,
        new_calendar,
        new_review_bytes,
        ancestors=ancestors,
        now=now,
    )

    queue_bytes = _dump(new_queue.model_dump(mode="json"))
    activation = QuoteBatchActivation(
        schema_name="video-channel-manager.lordchrist-quote-batch-activation",
        schema_version=2,
        release_id=new_queue.release_id,
        channel_username="@lordchrist",
        queue_digest=new_queue.digest,
        review_sha256=sha256_prefixed(new_review_bytes),
        automatic_execution=True,
        intake_schema="preaccepted-v1",
    )
    activation_bytes = _dump(activation.model_dump(mode="json", exclude_none=True))
    parsed = publisher.parse_batch_release_context(activation_bytes, queue_bytes, new_review_bytes)
    if parsed.queue != new_queue:
        raise ValueError(f"{track_name} appended context differs from built queue")
    return {
        "track": track_name,
        "release_id": new_queue.release_id,
        "queue_digest": new_queue.digest,
        "appended_count": len(appended),
        "files": {
            str(config["queue_path"]): queue_bytes,
            str(config["review_path"]): new_review_bytes,
            str(config["activation_path"]): activation_bytes,
            "appended_ledger": _dump(result_ledger.model_dump(mode="json")),
        },
    }


def _load_json_bytes(data: bytes) -> dict[str, Any]:
    value = json.loads(data, object_pairs_hook=unique_json_object)
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--track",
        choices=sorted(set(_TRACKS) | {item.name for item in publisher._CHAINED_TRACKS}),
        required=True,
    )
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--predecessor-ledger", type=Path, help="terminal predecessor ledger JSON")
    parser.add_argument("--append-proposal", type=Path, help="appendix proposal JSON (append mode)")
    parser.add_argument("--ledger", type=Path, help="current ledger JSON (append mode)")
    parser.add_argument(
        "--ledger-out",
        type=Path,
        help="where to write the appended ledger artifact (required with --write in append mode)",
    )
    parser.add_argument("--accepted-at-utc", default=None, help="ISO-8601 acceptance timestamp (default: now)")
    parser.add_argument("--write", action="store_true", help="write files (default: dry run)")
    args = parser.parse_args()

    accepted_at = args.accepted_at_utc or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    append_mode = args.append_proposal is not None
    if append_mode:
        if args.ledger is None:
            raise SystemExit("--ledger is required in append mode")
        if args.write and args.ledger_out is None:
            raise SystemExit("--ledger-out is required with --write in append mode")
        result = materialize_append(
            args.root,
            args.track,
            ledger_bytes=args.ledger.read_bytes(),
            appendix_proposal=_load_json(args.append_proposal),
            accepted_at=accepted_at,
            now=datetime.now(UTC),
        )
    else:
        if args.predecessor_ledger is None:
            raise SystemExit("--predecessor-ledger is required outside append mode")
        result = materialize(
            args.root,
            args.track,
            predecessor_ledger_bytes=args.predecessor_ledger.read_bytes(),
            accepted_at=accepted_at,
        )
    if args.track in _TRACKS:
        config = _TRACKS[args.track]
    elif append_mode:
        config = _append_track_config(args.track)
    else:
        raise SystemExit(
            f"--track {args.track} is append-only; successor materialization requires one of {sorted(_TRACKS)}"
        )
    summary = {key: value for key, value in result.items() if key != "files"}
    summary["files"] = {path: sha256_prefixed(data) for path, data in result["files"].items()}
    summary["mode"] = "write" if args.write else "dry_run"
    if args.write:
        if append_mode:
            for relative, data in result["files"].items():
                if relative == "appended_ledger":
                    continue
                target = args.root.resolve() / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            assert args.ledger_out is not None
            args.ledger_out.write_bytes(result["files"]["appended_ledger"])
            summary["appended_ledger"] = f"{args.ledger_out} ({sha256_prefixed(result['files']['appended_ledger'])})"
        else:
            activation_target = args.root.resolve() / config["activation_path"]
            if activation_target.exists():
                raise ValueError(f"{args.track} activation already exists; refusing to overwrite")
            for relative, data in result["files"].items():
                target = args.root.resolve() / relative
                target.write_bytes(data)
        reloaded = config["loader"](args.root.resolve())
        if reloaded is None or reloaded.queue.digest != result["queue_digest"]:
            raise ValueError(f"{args.track} written files do not round-trip through the publisher inspector")
        summary["roundtrip"] = "ok"
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
