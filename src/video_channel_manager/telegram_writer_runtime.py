from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from video_channel_manager.telegram_state_ref import StateRefError

_METADATA_FIELDS = {
    "schema_name",
    "schema_version",
    "project_key",
    "channel_username",
    "publication_id",
    "profile_sha256",
    "provider_payload_sha256",
    "media_path",
    "thumbnail_path",
}


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sha256_evidence(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical_bytes(value)).hexdigest()


def canonical_content_sha256(payload: BaseModel) -> str:
    """Hash reader-visible content and media bytes, independent of queue identity."""
    data = payload.model_dump(mode="json")
    schema = str(data.get("schema_name") or type(payload).__name__)
    if "expected_plain_text" in data:
        # Keep the existing immediate-message digest stable across both lanes.
        return sha256_evidence(
            {
                "kind": "message",
                "text": data["expected_plain_text"],
                "entities": data.get("expected_entities", []),
                "link_preview_disabled": data.get("link_preview_disabled", True),
            }
        )
    elif "expected_plain_caption" in data:
        content = {
            "caption": data["expected_plain_caption"],
            "entities": data.get("expected_caption_entities", []),
            "media_sha256": data.get("media_sha256"),
            "thumbnail_sha256": data.get("thumbnail_sha256"),
            "title": data.get("title"),
            "performer": data.get("performer"),
            "duration": data.get("duration"),
        }
    elif "question" in data and "options" in data:
        content = {
            key: data.get(key)
            for key in (
                "question",
                "options",
                "poll_type",
                "correct_option_ids",
                "explanation",
                "description",
                "is_anonymous",
                "allows_multiple_answers",
                "allows_revoting",
            )
        }
    else:
        content = {key: value for key, value in data.items() if key not in _METADATA_FIELDS}
        content.pop("media_filename", None)
    return sha256_evidence({"schema": schema, "content": content})


def writer_attempt_path(chat_id: int, attempt_id: str) -> str:
    if chat_id >= 0 or len(attempt_id) != 32 or any(ch not in "0123456789abcdef" for ch in attempt_id):
        raise ValueError("invalid Telegram writer attempt identity")
    return f"telegram-writer/v1/{abs(chat_id)}/attempts/{attempt_id}.json"


def writer_receipt_path(chat_id: int, attempt_id: str) -> str:
    if chat_id >= 0 or len(attempt_id) != 32 or any(ch not in "0123456789abcdef" for ch in attempt_id):
        raise ValueError("invalid Telegram writer receipt identity")
    return f"telegram-writer/v1/{abs(chat_id)}/receipts/{attempt_id}.json"


def state_artifact_bytes(value: Any) -> bytes:
    return _canonical_bytes(value) + b"\n"


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode:
        raise StateRefError(f"Telegram state checkout git {args[0]} failed: {result.stderr.strip()[:500]}")
    return result.stdout.strip()


def _state_checkout_for_ledger(ledger_path: Path) -> Path | None:
    resolved = ledger_path.resolve()
    for parent in resolved.parents:
        if not (parent / ".git").exists():
            continue
        try:
            relative = resolved.relative_to(parent)
        except ValueError:
            continue
        if len(relative.parts) >= 3 and relative.parts[0] == "content" and relative.parts[1] == "telegram":
            return parent
    return None


def refresh_state_checkout_for_ledger(ledger_path: Path, state_branch: str) -> bool:
    """Fast-forward a clean Actions state worktree after a remote CAS claim commit."""
    if not state_branch.startswith("state/"):
        raise ValueError("Telegram writer state branch must use the state/ namespace")
    root = _state_checkout_for_ledger(ledger_path)
    if root is None:
        return False
    if _git(root, "status", "--porcelain", "--untracked-files=all"):
        raise StateRefError("Telegram state checkout is dirty; refusing to refresh after writer claim")
    remote_ref = f"refs/remotes/origin/{state_branch}"
    refspec = f"refs/heads/{state_branch}:{remote_ref}"
    _git(root, "fetch", "--no-tags", "origin", refspec)
    remote_tip = _git(root, "rev-parse", remote_ref)
    local_tip = _git(root, "rev-parse", "HEAD")
    if local_tip != remote_tip:
        ancestry = subprocess.run(
            ["git", "-C", str(root), "merge-base", "--is-ancestor", local_tip, remote_tip],
            capture_output=True,
            check=False,
        )
        if ancestry.returncode != 0:
            raise StateRefError("Telegram state checkout is not an ancestor of the protected remote state ref")
        _git(root, "reset", "--hard", remote_tip)
    if _git(root, "rev-parse", "HEAD") != remote_tip:
        raise StateRefError("Telegram state checkout did not reach the exact remote state tip")
    if _git(root, "status", "--porcelain", "--untracked-files=all"):
        raise StateRefError("Telegram state checkout is not clean after remote refresh")
    return True


__all__ = [
    "canonical_content_sha256",
    "refresh_state_checkout_for_ledger",
    "sha256_evidence",
    "state_artifact_bytes",
    "writer_attempt_path",
    "writer_receipt_path",
]
