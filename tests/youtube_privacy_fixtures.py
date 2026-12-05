from __future__ import annotations

import json
from datetime import UTC, datetime

from video_channel_manager.platforms.youtube.models import ChannelIdentity, YouTubeAccount
from video_channel_manager.platforms.youtube.privacy import (
    PRIVACY_POLICY_BLOB,
    PRIVACY_POLICY_URL,
    privacy_receipt_path,
)
from video_channel_manager.platforms.youtube.store import TokenStore


def record_test_privacy_consent(store: TokenStore, account_alias: str, channel_id: str) -> None:
    store.save_account(
        YouTubeAccount(
            alias=account_alias,
            token_file=str(store.token_path(account_alias)),
            channels=[
                ChannelIdentity(
                    channel_id=channel_id,
                    title="Test channel",
                    url=f"https://www.youtube.com/channel/{channel_id}",
                )
            ],
        )
    )
    path = privacy_receipt_path(store, account_alias)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "account_alias": account_alias,
                "channel_ids": [channel_id],
                "policy_git_blob": PRIVACY_POLICY_BLOB,
                "policy_url": PRIVACY_POLICY_URL,
                "accepted_at": datetime.now(UTC).isoformat(),
            }
        ),
        encoding="utf-8",
    )
