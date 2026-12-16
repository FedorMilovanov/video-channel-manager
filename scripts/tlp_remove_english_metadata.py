#!/usr/bin/env python3
"""Guarded exact-map English metadata retirement for The Legendary Poet."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from video_channel_manager.platforms.youtube import InstalledClientConfig, TokenStore, YouTubeDescriptionWriter
from video_channel_manager.platforms.youtube.tlp_metadata_policy import (
    TLP_ACCOUNT,
    TLP_CHANNEL,
    is_english_locale,
    remove_english_metadata,
)
from video_channel_manager.platforms.youtube.write_lock import local_youtube_write_lock


def digest(obj: Any) -> str:
    return hashlib.sha256(
        json.dumps(obj, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _stable_thumbnail_url(value: Any, video_id: str) -> Any:
    """Compare only the known expiry-only signed owner thumbnail URL format.

    This is metadata identity, not a byte-level image integrity proof. Unknown
    URLs, query fields, or protobuf shapes retain their full original value.
    """
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        return value
    try:
        url = urlsplit(value)
        if (
            url.scheme != "https"
            or not re.fullmatch(r"i[0-9]\.ytimg\.com", url.netloc)
            or not re.fullmatch(rf"/vi/{re.escape(video_id)}/[a-z0-9]+\.jpg", url.path)
            or url.fragment
        ):
            return value
        params = parse_qsl(url.query, keep_blank_values=True, strict_parsing=True)
        if len(params) != 2 or {key for key, _ in params} != {"sqp", "rs"}:
            return value
        fields = dict(params)
        sqp, signature = fields["sqp"], fields["rs"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+", sqp) or not re.fullmatch(r"AOn4CL[A-Za-z0-9_-]+", signature):
            return value
        wire = base64.b64decode(sqp + "=" * (-len(sqp) % 4), altchars=b"-_", validate=True)
        if base64.urlsafe_b64encode(wire).decode("ascii").rstrip("=") != sqp:
            return value
        # Observed sqp=CLjsidkG is precisely protobuf field 1 (varint)
        # with Unix timestamp 1797420600. Never ignore other wire fields.
        if len(wire) != 6 or wire[0] != 8 or any(byte < 128 for byte in wire[1:-1]) or wire[-1] >= 128:
            return value
        expiry = sum((byte & 127) << (7 * i) for i, byte in enumerate(wire[1:]))
        if not 946684800 <= expiry < 4102444800:
            return value
        # Use a structured marker so an unsigned URL cannot compare equal.
        return {"signed_thumbnail_identity": urlunsplit((url.scheme, url.netloc, url.path, "", ""))}
    except (ValueError, TypeError):
        return value


def _protected_snippet(raw: dict[str, Any]) -> dict[str, Any]:
    snippet = {key: val for key, val in raw["snippet"].items() if key != "localized"}
    thumbs = snippet.get("thumbnails")
    if isinstance(thumbs, dict):
        snippet["thumbnails"] = {
            name: {**entry, "url": _stable_thumbnail_url(entry["url"], raw["id"])}
            if isinstance(entry, dict) and "url" in entry
            else entry
            for name, entry in thumbs.items()
        }
    return snippet


def protected(raw: dict[str, Any]) -> dict[str, Any]:
    snippet = raw["snippet"]
    if snippet.get("channelId") != TLP_CHANNEL or snippet.get("defaultLanguage") != "ru":
        raise ValueError("Wrong owner or non-Russian master; no dispatch.")
    for key in ("title", "description", "tags", "categoryId", "defaultLanguage"):
        if key not in snippet:
            # Missing tags may be a valid tagless state, but cannot be assumed
            # identical without an exact field-presence comparison.
            if key != "tags":
                raise ValueError(f"Incomplete owner snippet: {key}")
    return {
        "id": raw["id"],
        "snippet": _protected_snippet(raw),
        "status": raw["status"],
        "contentDetails": raw["contentDetails"],
    }


def persist_once(path: Path, obj: Any) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(obj, stream, ensure_ascii=True, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())


def migration_state(raw: dict[str, Any], frozen: dict[str, Any], after: dict[str, Any]) -> str:
    if protected(raw) != protected(frozen):
        return "protected_drift"
    locales = raw.get("localizations")
    if locales == after:
        return "after"
    if locales == frozen["localizations"]:
        return "before"
    return "map_drift"


def execute_one(
    writer: YouTubeDescriptionWriter,
    frozen: dict[str, Any],
    journal: Path,
    *,
    execute: bool,
) -> str:
    vid = frozen["id"]
    expected = remove_english_metadata(frozen["localizations"])
    if expected == frozen["localizations"]:
        return "no_change"
    if not expected or "ru" not in expected:
        raise ValueError("Migration requires the retained exact Russian locale.")
    intent = journal / f"{vid}.intent.json"
    result = journal / f"{vid}.result.json"
    live = writer.read_description(vid).raw
    state = migration_state(live, frozen, expected)
    if state == "after":
        if execute and intent.exists() and not result.exists():
            persist_once(result, {"video_id": vid, "state": "readback_verified", "after_sha256": digest(expected)})
        return "already_verified"
    if state != "before":
        raise ValueError(f"{vid}: {state}; no dispatch.")
    if intent.exists() or result.exists():
        raise ValueError(f"{vid}: existing attempt, reconcile by GET only; no replay.")
    if not execute:
        return "ready"
    if writer._quota_guard is None:
        raise ValueError("Reviewed shared quota guard required.")
    with writer._quota_guard.reserve(50 + 7 * writer.retry_policy.max_attempts, require_reviewed=True):
        # The owner lock is held by the caller. Re-read inside the reservation.
        live = writer.read_description(vid).raw
        if migration_state(live, frozen, expected) != "before":
            raise ValueError(f"{vid}: pre-dispatch drift; no dispatch.")
        persist_once(
            intent,
            {
                "video_id": vid,
                "status": "dispatch_intent_no_replay",
                "before": live,
                "expected_after": expected,
                "after_sha256": digest(expected),
            },
        )
        observed = writer._put_localization_map(vid, expected).raw
        state = migration_state(observed, frozen, expected)
        for delay in (0.25, 0.5, 1, 2):
            if state == "after":
                break
            if state != "before":
                raise ValueError(f"{vid}: {state}; reconcile by GET; no replay.")
            time.sleep(delay)
            observed = writer.read_description(vid).raw
            state = migration_state(observed, frozen, expected)
        if state != "after":
            raise ValueError(f"{vid}: {state}; reconcile by GET; no replay.")
        # Independent owner read, never a repeated PUT.
        if migration_state(writer.read_description(vid).raw, frozen, expected) != "after":
            raise ValueError(f"{vid}: independent readback mismatch; no replay.")
        persist_once(result, {"video_id": vid, "state": "readback_verified", "after_sha256": digest(expected)})
    return "removed_verified"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--client-secret", type=Path, required=True)
    parser.add_argument("--confirm-channel", required=True)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--limit", type=int, default=0, help="Limit new verified writes; 0 means all.")
    args = parser.parse_args()
    if args.confirm_channel != TLP_CHANNEL or not args.data_dir.is_absolute() or args.limit < 0:
        raise ValueError("Explicit canonical channel and data directory required.")
    inv = json.loads(args.inventory.read_bytes())
    rows = inv["rows"]
    ids = inv["ids"]
    if inv["channel"] != TLP_CHANNEL or len(ids) != len(set(ids)) or set(ids) != {x["id"] for x in rows}:
        raise ValueError("Incomplete owner inventory.")
    candidates = [row for row in rows if any(is_english_locale(k) for k in row.get("localizations", {}))]
    for row in candidates:
        protected(row)
        remove_english_metadata(row["localizations"])
    candidates.sort(key=lambda row: row["snippet"]["publishedAt"], reverse=True)
    writer = YouTubeDescriptionWriter(
        client_config=InstalledClientConfig.from_file(args.client_secret),
        token_store=TokenStore(args.data_dir),
        account_alias=TLP_ACCOUNT,
    )
    journal = args.data_dir / "youtube" / "tlp-no-english-intents" / TLP_CHANNEL
    counts: dict[str, int] = {}
    try:
        if args.execute:
            journal.mkdir(parents=True, exist_ok=True)
        lock = args.data_dir / "locks" / f"youtube-{TLP_ACCOUNT}-{TLP_CHANNEL}.lock"
        with local_youtube_write_lock(lock, account=TLP_ACCOUNT, channel_id=TLP_CHANNEL):
            channels = writer._request("GET", "channels", params={"part": "id", "mine": "true"})["items"]
            if [x["id"] for x in channels] != [TLP_CHANNEL]:
                raise ValueError("Wrong authenticated owner.")
            if args.execute:
                writer._token(require_write=True)
            for row in candidates:
                # YouTube may populate a previously absent audio-language annotation
                # even on a localization-only PUT. Hold such sources for a separate
                # audio review; never synthesize or rewrite an annotation.
                if not row["snippet"].get("defaultAudioLanguage"):
                    vid = row["id"]
                    state = "held_missing_audio_annotation"
                    if (journal / f"{vid}.intent.json").exists():
                        live = writer.read_description(vid).raw
                        if live.get("localizations") == remove_english_metadata(row["localizations"]):
                            state = "removed_with_annotation_drift_unverified"
                        else:
                            state = "held_existing_intent_no_replay"
                    counts[state] = counts.get(state, 0) + 1
                    print(json.dumps({"video_id": vid, "state": state, "counts": counts}), flush=True)
                    continue
                try:
                    state = execute_one(writer, row, journal, execute=args.execute)
                except Exception as exc:
                    print(
                        json.dumps({"state": "stopped", "video_id": row["id"], "error": str(exc), "counts": counts}),
                        flush=True,
                    )
                    return 2
                counts[state] = counts.get(state, 0) + 1
                print(json.dumps({"video_id": row["id"], "state": state, "counts": counts}), flush=True)
                if args.limit and counts.get("removed_verified", 0) >= args.limit:
                    break
            print(json.dumps({"state": "finished_batch", "candidates": len(candidates), "counts": counts}), flush=True)
        return 0
    finally:
        writer.close()


if __name__ == "__main__":
    raise SystemExit(main())
