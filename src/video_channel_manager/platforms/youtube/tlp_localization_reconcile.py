"""Read-only, exact localization reconciliation; never grants replay authority."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from video_channel_manager.editorial._project_profiles import require_youtube_project_identity

_PROTECTED = ("title", "categoryId", "tags", "defaultLanguage", "defaultAudioLanguage")


def sha(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError("Expected reconciliation evidence object.")
    return value


def load_reconciliation(
    plan_path: Path, backup_path: Path, result_path: Path, *, data_dir: Path, account: str, channel: str
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], Path]:
    """Bind immutable intent, exact plan bytes and frozen backup; no provider access."""
    require_youtube_project_identity(project_key="legendary-poet", account_alias=account, channel_id=channel)
    if account != "legendary-poet" or channel != "UC-78ys2S3cQ3lpqgXfo-SvQ" or not data_dir.is_absolute():
        raise ValueError("Exact canonical identity and absolute data directory required.")
    raw = plan_path.read_bytes()
    plan = json.loads(raw)
    if not isinstance(plan, dict) or (
        plan.get("schema_name"),
        plan.get("schema_version"),
        plan.get("project_key"),
        plan.get("channel_id"),
        plan.get("language"),
    ) != ("video-manager.youtube-localization-fix-plan", 2, "legendary-poet", channel, "en-US"):
        raise ValueError("Invalid reconciliation plan identity.")
    vid = plan["video_id"]
    if not isinstance(vid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
        raise ValueError("Invalid exact video ID.")
    intent_path = data_dir / "youtube" / "localization-intents" / channel / f"{vid}@en-US.json"
    if len({p.resolve() for p in (plan_path, backup_path, result_path, intent_path)}) != 4:
        raise ValueError("Reconciliation evidence paths must be distinct.")
    intent = read_object(intent_path)
    digest = "sha256:" + hashlib.sha256(raw).hexdigest()
    binding = {
        "channel_id": channel,
        "video_id": vid,
        "locale": "en-US",
        "plan_sha256": digest,
        "review_sha256": plan["review_sha256"],
    }
    if any(intent.get(k) != v for k, v in binding.items()) or (intent.get("schema"), intent.get("status")) != (
        "tlp-localization-one-shot-intent-v1",
        "dispatch_intent_no_replay",
    ):
        raise ValueError("Immutable intent does not bind this plan.")
    if intent.get("backup") != str(backup_path.resolve()) or intent.get("result") != str(result_path.resolve()):
        raise ValueError("Intent evidence paths differ.")
    backup = read_object(backup_path)
    if backup.get("schema_name") != "video-manager.youtube-localization-before" or any(
        backup.get(k) != binding[k] for k in ("video_id", "channel_id", "locale")
    ):
        raise ValueError("Backup identity mismatch.")
    snap = backup["snapshot"]
    if not isinstance(snap, dict) or snap.get("id") != vid:
        raise ValueError("Backup snapshot identity mismatch.")
    sn = snap["snippet"]
    before = plan["expected_localizations"]
    if not isinstance(before, dict) or not isinstance(before.get("en-US"), dict):
        raise ValueError("Missing frozen locale.")
    target = before["en-US"]
    after = {"title": plan["after_title"], "description": plan["after_description"]}
    hashes = {
        "expected_primary_sha256": sha(plan["expected_primary_description"]),
        "before_sha256": sha(target["description"]),
        "after_sha256": sha(after["description"]),
        "before_title_sha256": sha(target["title"]),
        "after_title_sha256": sha(after["title"]),
    }
    if any(plan.get(k) != v for k, v in hashes.items()) or target == after:
        raise ValueError("Plan text hashes or changed scope mismatch.")
    if (
        sn.get("channelId") != channel
        or sn.get("title") != plan["expected_title"]
        or sn.get("description") != plan["expected_primary_description"]
        or sn.get("defaultLanguage") != "ru"
        or {k: sn[k] for k in _PROTECTED if k in sn} != plan["expected_snippet_fields"]
        or [k for k in _PROTECTED if k not in sn] != plan.get("absent_snippet_fields", [])
        or snap.get("localizations") != before
        or snap.get("status", {}).get("privacyStatus") != plan["expected_privacy"]
        or snap.get("contentDetails", {}).get("duration") != plan["expected_duration"]
    ):
        raise ValueError("Backup does not match frozen plan.")
    # Missing or damaged terminal receipt cannot establish a completed write.
    # An intact intent and matching backup still permit a read-only observation.
    receipt = {}
    receipt_state = "missing_or_unreadable"
    try:
        receipt = read_object(result_path)
    except (OSError, ValueError):
        pass
    else:
        expected = {
            **binding,
            "schema_name": "video-manager.youtube-localization-result",
            "before_sha256": hashes["before_sha256"],
            "after_sha256": hashes["after_sha256"],
            "before_title_sha256": hashes["before_title_sha256"],
            "after_title_sha256": hashes["after_title_sha256"],
        }
        if (
            any(receipt.get(k) != v for k, v in expected.items())
            or Path(str(receipt.get("backup", ""))).resolve() != backup_path.resolve()
        ):
            raise ValueError("Result receipt is not bound to this intent.")
        status = receipt.get("status")
        if not isinstance(status, str) or status not in ("pending_reconciliation", "completed"):
            raise ValueError("Unexpected receipt status.")
        receipt_state = status
        if receipt_state == "completed" and (
            receipt.get("provider_dispatch") != "verified"
            or receipt.get("verified_locale_sha256") != hashes["after_sha256"]
            or receipt.get("verified_title_sha256") != hashes["after_title_sha256"]
            or "error" in receipt
        ):
            receipt_state = "inconsistent_completed_receipt"
    return plan, snap, {"state": receipt_state, "plan_sha256": digest}, intent_path


def classify_localization(
    plan: dict[str, Any], before: dict[str, Any], live: dict[str, Any], receipt_state: str
) -> dict[str, Any]:
    """Exact before/after/third state of protected metadata; never infer dispatch."""
    if live.get("id") != before["id"] or live.get("snippet", {}).get("channelId") != plan["channel_id"]:
        raise ValueError("Live owner/video identity mismatch.")
    old_sn = before["snippet"]
    sn = live.get("snippet", {})
    keys = (*_PROTECTED, "channelId", "description")
    drift = [f"snippet.{k}" for k in keys if (k in old_sn, old_sn.get(k)) != (k in sn, sn.get(k))]
    if live.get("status", {}).get("privacyStatus") != plan["expected_privacy"]:
        drift.append("privacy")
    if live.get("contentDetails", {}).get("duration") != plan["expected_duration"]:
        drift.append("duration")
    old_map = before["localizations"]
    live_map = live.get("localizations")
    after_map = {**old_map, "en-US": {"title": plan["after_title"], "description": plan["after_description"]}}
    if not isinstance(live_map, dict) or {k: v for k, v in live_map.items() if k != "en-US"} != {
        k: v for k, v in old_map.items() if k != "en-US"
    }:
        drift.append("other_localizations")
    if drift:
        state = "protected_metadata_drift"
    elif live_map == after_map:
        state = "live_after"
    elif live_map == old_map:
        state = "live_before"
    else:
        state = "live_third_state"
    return {
        "video_id": before["id"],
        "channel_id": plan["channel_id"],
        "state": state,
        "protected_drift": drift,
        "receipt_state": receipt_state,
        "completed_live_verified": state == "live_after" and receipt_state == "completed",
        "provider_mutations": 0,
        "safe_to_replay": False,
        "intent_retained": True,
    }
