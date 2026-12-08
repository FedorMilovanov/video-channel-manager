"""Local consent validation shared by CLI and every stored-token API boundary."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from video_channel_manager.platforms.youtube.models import OAuthToken
from video_channel_manager.platforms.youtube.store import AccountNotFoundError, TokenStore

# Pin the policy shown to the user to immutable repository content, not moving main.
PRIVACY_POLICY_BLOB = "45fa3560e4f728690ad98310a77b902aff248438"
PRIVACY_POLICY_URL = (
    "https://github.com/FedorMilovanov/video-channel-manager/blob/6e15cd37ddbfa9d9bdf63c7b994caee4a718aeb9/PRIVACY.md"
)


@dataclass(frozen=True)
class PendingPrivacyAcceptance:
    """One-use in-memory acceptance used only to discover the new OAuth identity."""

    account_alias: str
    accepted_at: str
    policy_git_blob: str
    policy_url: str


class CandidateOAuthTokenStore(TokenStore):
    """Ephemeral OAuth candidate token; never writes credentials or a receipt to disk."""

    def __init__(
        self,
        data_dir: Path,
        token: OAuthToken,
        *,
        account_alias: str,
        accepted_at: str | None = None,
    ) -> None:
        super().__init__(data_dir)
        self.account_alias = self.validate_alias(account_alias)
        self._candidate_token = token
        self._identity_read_claimed = False
        self._identity_read_active = False
        self.pending_acceptance = (
            PendingPrivacyAcceptance(
                account_alias=self.account_alias,
                accepted_at=accepted_at,
                policy_git_blob=PRIVACY_POLICY_BLOB,
                policy_url=PRIVACY_POLICY_URL,
            )
            if accepted_at is not None
            else None
        )

    def claim_identity_read(self) -> None:
        if self._identity_read_claimed:
            raise ValueError("Candidate OAuth identity read has already been consumed")
        self._identity_read_claimed = True
        self._identity_read_active = True

    def finish_identity_read(self) -> None:
        if not self._identity_read_active:
            raise ValueError("Candidate OAuth identity read is not active")
        self._identity_read_active = False

    def load_token(self, alias: str) -> OAuthToken:
        if self.validate_alias(alias) != self.account_alias:
            raise ValueError("Candidate OAuth token is bound to another account alias")
        return self._candidate_token

    def save_token(self, alias: str, token: OAuthToken) -> Path:
        if self.validate_alias(alias) != self.account_alias:
            raise ValueError("Candidate OAuth token is bound to another account alias")
        self._candidate_token = token
        return Path(":not-persisted:")


def privacy_receipt_path(store: TokenStore, account: str) -> Path:
    return store.data_dir / "youtube" / "privacy-consent" / f"{store.validate_alias(account)}.json"


def _validate_acceptance_timestamp(value: object) -> None:
    if not isinstance(value, str):
        raise ValueError("Privacy consent has no valid acceptance timestamp")
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Privacy consent has no valid acceptance timestamp") from exc
    if timestamp.utcoffset() is None or timestamp > datetime.now(UTC):
        raise ValueError("Privacy consent has no valid acceptance timestamp")


def _require_pending_candidate_acceptance(
    store: CandidateOAuthTokenStore,
    account: str,
) -> None:
    proof = store.pending_acceptance
    if (
        not store._identity_read_active
        or proof is None
        or proof.account_alias != account
        or proof.policy_git_blob != PRIVACY_POLICY_BLOB
        or proof.policy_url != PRIVACY_POLICY_URL
    ):
        raise ValueError("A fresh interactive privacy acceptance is required before candidate OAuth identity read")
    _validate_acceptance_timestamp(proof.accepted_at)


def require_current_privacy_consent(
    store: TokenStore,
    account: str,
    *,
    allow_candidate_oauth: bool = False,
) -> None:
    """Require exact local consent before every stored-token provider request.

    Candidate OAuth is the sole exception: after the user has just accepted the
    pinned policy, one read-only client may discover the exact owner channel
    identity needed to bind the durable receipt. Callers must restrict that
    exception to the authenticated `channels?mine=true` identity endpoint.
    """
    account = store.validate_alias(account)
    if isinstance(store, CandidateOAuthTokenStore):
        if not allow_candidate_oauth:
            raise ValueError("Candidate OAuth consent cannot authorize this provider boundary")
        _require_pending_candidate_acceptance(store, account)
        return

    try:
        registered = store.get_account(account)
    except AccountNotFoundError as exc:
        raise ValueError("Existing account, token and exact registered channels are required") from exc
    channel_ids = sorted({item.channel_id for item in registered.channels})
    if not channel_ids or any(not item for item in channel_ids) or not store.token_exists(account):
        raise ValueError("Existing account, token and exact registered channels are required")
    try:
        receipt = json.loads(privacy_receipt_path(store, account).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("Current privacy consent is missing or invalid") from exc
    if not isinstance(receipt, dict) or (
        type(receipt.get("schema_version")) is not int
        or receipt.get("schema_version") != 1
        or receipt.get("account_alias") != account
        or receipt.get("channel_ids") != channel_ids
        or receipt.get("policy_git_blob") != PRIVACY_POLICY_BLOB
        or receipt.get("policy_url") != PRIVACY_POLICY_URL
    ):
        raise ValueError("Privacy consent is stale, invalid or bound to a different identity")
    _validate_acceptance_timestamp(receipt.get("accepted_at"))
