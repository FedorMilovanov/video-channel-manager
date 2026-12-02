"""Local consent validation shared by CLI and future API admission gates."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from video_channel_manager.platforms.youtube.store import TokenStore

# Pin the policy shown to the user to immutable repository content, not moving main.
PRIVACY_POLICY_BLOB = "45fa3560e4f728690ad98310a77b902aff248438"
PRIVACY_POLICY_URL = (
    "https://github.com/FedorMilovanov/video-channel-manager/blob/"
    "6e15cd37ddbfa9d9bdf63c7b994caee4a718aeb9/PRIVACY.md"
)


def privacy_receipt_path(store: TokenStore, account: str) -> Path:
    return store.data_dir / "youtube" / "privacy-consent" / f"{store.validate_alias(account)}.json"


def require_current_privacy_consent(store: TokenStore, account: str) -> None:
    """Reject missing or invalid local consent evidence without touching Google or credentials.

    This proves only local acceptance, not current provider authorization.
    """
    account = store.validate_alias(account)
    registered = store.get_account(account)
    channel_ids = sorted({item.channel_id for item in registered.channels})
    if not channel_ids or any(not item for item in channel_ids) or not store.token_exists(account):
        raise ValueError("Existing account, token and exact registered channels are required")
    receipt = json.loads(privacy_receipt_path(store, account).read_text(encoding="utf-8"))
    if not isinstance(receipt, dict) or (
        type(receipt.get("schema_version")) is not int
        or receipt.get("schema_version") != 1
        or receipt.get("account_alias") != account
        or receipt.get("channel_ids") != channel_ids
        or receipt.get("policy_git_blob") != PRIVACY_POLICY_BLOB
        or receipt.get("policy_url") != PRIVACY_POLICY_URL
    ):
        raise ValueError("Privacy consent is stale, invalid or bound to a different identity")
    accepted_at = receipt.get("accepted_at")
    if not isinstance(accepted_at, str):
        raise ValueError("Privacy consent has no valid acceptance timestamp")
    timestamp = datetime.fromisoformat(accepted_at)
    if timestamp.utcoffset() is None or timestamp > datetime.now(UTC):
        raise ValueError("Privacy consent has no valid acceptance timestamp")
