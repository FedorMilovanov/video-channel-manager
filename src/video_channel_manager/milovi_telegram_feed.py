from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from video_channel_manager.telegram_evidence import unique_json_object
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue, load_release
from video_channel_manager.telegram_multichannel_state import (
    initialize_ledger,
    load_ledger,
    GenericPublicationLedger,
    verify_ledger_against_release,
    save_ledger,
)
from video_channel_manager.telegram_multichannel_transport import (
    GenericMessagePayload,
    GenericPhotoPayload,
    render_message_payload,
)
from video_channel_manager.telegram_multichannel_video import GenericVideoPayload, render_video_payload
from video_channel_manager.telegram_target_binding import load_target_binding

PROJECT_KEY = "milovi-cake"
CHANNEL_USERNAME = "@MiloviCake"
STATE_BRANCH = "state/milovi-cake-telegram"
CONCURRENCY_GROUP = "milovi-cake-telegram-publisher"
EXPECTED_CHAT_ID = -1002215328390
EXPECTED_BOT_ID = 8716602202
EXPECTED_BOT_USERNAME = "preaching_mp3_bot"
PUBLICATION_RE = re.compile(r"^milovi-feed-\d{8}-\d{3}$")
RELEASE_ROOT = Path("content/telegram/milovi-cake/releases")
STATE_ROOT = Path("content/telegram/milovi-cake/feed")
INDEX_RELATIVE_PATH = STATE_ROOT / "index.json"
VIDEO_ARTIFACT_REPOSITORY = "FedorMilovanov/video-channel-manager"
VIDEO_ARTIFACT_REF = "agent/milovi-video-accepted-73c578eff825"
VIDEO_EVIDENCE_SHA256 = "sha256:73c578eff82563300c463361bd3998caeba8a083ce0de4ed29cc271617dfd6ae"
MUTED_VIDEO_VARIANTS_PATH = Path("content/telegram/milovi-cake/accepted-video-variants-2026-11.json")
VIDEO_REVIEWS_PATH = RELEASE_ROOT / "video-reviews.json"
MUTED15_EDITORIAL_PLAN_PATH = Path("content/telegram/milovi-cake/november-muted15-editorial-plan-20261106.json")
MUTED15_PUBLICATION_IDS = frozenset(
    {
        "milovi-feed-20261108-001",
        "milovi-feed-20261109-001",
        "milovi-feed-20261110-001",
        "milovi-feed-20261111-001",
        "milovi-feed-20261112-001",
        "milovi-feed-20261113-001",
        "milovi-feed-20261114-001",
        "milovi-feed-20261115-001",
        "milovi-feed-20261116-001",
        "milovi-feed-20261117-001",
        "milovi-feed-20261118-001",
        "milovi-feed-20261119-001",
        "milovi-feed-20261120-001",
        "milovi-feed-20261121-001",
        "milovi-feed-20261122-001",
    }
)
RETIRED_PUBLICATIONS_PATH = Path("content/telegram/milovi-cake/retired-publications-2026-11.json")
MUTED_PROVENANCE_SHA256 = "sha256:9657c47381b923394cee72d7dd832174f69de8293e648b0ae68876a58f8309be"
PENDING_NULL_ATTEMPT_FIELDS = (
    "intent_id",
    "dispatch_mode",
    "workflow_run_id",
    "workflow_run_attempt",
    "github_sha",
    "github_workflow_sha",
    "attempted_at_utc",
    "published_at_utc",
    "message_id",
    "message_url",
    "actual_chat_id",
    "actual_chat_username",
    "bot_id",
    "bot_username",
    "last_error",
)


def _sha256_bytes(value: bytes) -> str:
    return "sha256:" + hashlib.sha256(value).hexdigest()


def _git_blob_sha1(value: bytes) -> str:
    return hashlib.sha1(f"blob {len(value)}\0".encode("ascii") + value, usedforsecurity=False).hexdigest()


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_json_object)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid Milovi feed JSON {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"Milovi feed JSON must contain an object: {path}")
    return value


def exact_paths(publication_id: str) -> dict[str, Path]:
    if PUBLICATION_RE.fullmatch(publication_id) is None:
        raise ValueError("Milovi feed publication_id must match milovi-feed-YYYYMMDD-NNN")
    return {
        "release": RELEASE_ROOT / f"{publication_id}-runtime.json",
        "authority": RELEASE_ROOT / f"{publication_id}-execution-authority.json",
        "media": RELEASE_ROOT / f"{publication_id}-media.json",
        "message": RELEASE_ROOT / f"{publication_id}-message.json",
        "video": RELEASE_ROOT / f"{publication_id}-video.json",
        "ledger": STATE_ROOT / f"{publication_id}.json",
        "index": INDEX_RELATIVE_PATH,
    }


def require_never_attempted_pending(publication_id: str, *, state_checkout: Path) -> None:
    """Reject missing or contradictory raw provenance without changing the ledger.

    This is stricter than generic ``pending/not_dispatched`` recovery: it is
    only for an explicitly ``pending/impossible`` never-attempted record. The
    caller must separately validate its exact release and index identities.
    """
    paths = exact_paths(publication_id)
    ledger = _read_json(state_checkout / paths["ledger"])
    entries = ledger.get("entries")
    entry = entries.get(publication_id) if isinstance(entries, dict) else None
    if not (
        isinstance(entry, dict)
        and entry.get("state") == "pending"
        and entry.get("provider_effect") == "impossible"
        and all(field in entry and entry[field] is None for field in PENDING_NULL_ATTEMPT_FIELDS)
    ):
        raise ValueError(
            f"pending record has an unresolved provider intent or provenance: {publication_id}; "
            "reconcile without replay"
        )


def require_raw_receipt_identifiers(publication_id: str, *, state_checkout: Path) -> None:
    """Reject JSON coercion of message, chat and bot identifiers in both state files."""
    paths = exact_paths(publication_id)
    ledger_entries = _read_json(state_checkout / paths["ledger"]).get("entries")
    index_entries = _read_json(state_checkout / paths["index"]).get("entries")
    entry = ledger_entries.get(publication_id) if isinstance(ledger_entries, dict) else None
    indexed = index_entries.get(publication_id) if isinstance(index_entries, dict) else None
    if not (
        isinstance(entry, dict)
        and isinstance(indexed, dict)
        and type(entry.get("message_id")) is int
        and type(entry.get("actual_chat_id")) is int
        and type(entry.get("bot_id")) is int
        and type(indexed.get("message_id")) is int
    ):
        raise ValueError(f"Milovi receipt has non-integer raw identities: {publication_id}; reconcile without replay")


class MiloviExecutionAuthority(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.milovi-telegram-execution-authority"]
    schema_version: Literal[1]
    project_key: Literal["milovi-cake"]
    publication_id: str
    release_id: str
    release_candidate_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    release_digest: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")
    provider_payload_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    execution_authorized: bool = False
    provider_mutation_allowed: bool = False
    authorized_by: str | None = Field(default=None, max_length=200)
    authorized_publication_id: str | None = Field(default=None, min_length=5, max_length=96)
    authorized_at: datetime | None = None
    authority_source: Literal["fresh_exact_human_authorization_only"]
    historical_authorization_inherits: Literal[False]
    automation_is_execution_authority: Literal[False]
    max_provider_attempts: Literal[1]
    blind_mutation_retries: Literal[0]

    @model_validator(mode="after")
    def validate_authority(self) -> "MiloviExecutionAuthority":
        if self.execution_authorized != self.provider_mutation_allowed:
            raise ValueError("execution_authorized and provider_mutation_allowed must change together")
        if self.execution_authorized:
            if self.release_digest is None or not self.authorized_by or self.authorized_at is None:
                raise ValueError("active execution authority requires exact release digest and human provenance")
            if self.authorized_at.tzinfo is None:
                raise ValueError("execution authorization timestamp must be timezone-aware")
        elif (
            self.release_digest is not None
            or self.authorized_by is not None
            or self.authorized_publication_id is not None
            or self.authorized_at is not None
        ):
            raise ValueError("inactive execution authority must not claim active authorization metadata")
        return self


class MiloviMediaSource(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    repository: str = Field(pattern=r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
    commit: str = Field(pattern=r"^[0-9a-f]{40}$")
    path: str = Field(min_length=1, max_length=500)
    git_blob_sha1: str = Field(pattern=r"^[0-9a-f]{40}$")
    byte_size: int = Field(gt=0)
    sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    media_type: Literal["image/webp"]
    pixel_width: int = Field(gt=0)
    pixel_height: int = Field(gt=0)


class MiloviOwnedCoverSource(BaseModel):
    """Exactly one owner-selected art asset, from this very immutable checked-out repository.

    Git blob and SHA256 are verified before conversion. No external file or
    ephemeral Git commit is trusted for this first-party cover.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    repository: Literal["FedorMilovanov/video-channel-manager"]
    provenance: Literal["owner_selected_original_vintage_pastry_cover_20261107"]
    path: Literal["content/telegram/milovi-cake/assets/patisserie-history-cover-20261107.webp"]
    git_blob_sha1: str = Field(pattern=r"^[0-9a-f]{40}$")
    byte_size: int = Field(gt=0, le=10_000_000)
    sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    media_type: Literal["image/webp"]
    pixel_width: Literal[1672]
    pixel_height: Literal[941]


class MiloviMediaTransport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    format: Literal["image/jpeg"]
    byte_size: int = Field(gt=0, le=10_000_000)
    sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    media_path: str = Field(min_length=1, max_length=500)
    filename: str = Field(min_length=5, max_length=128)
    encoder: Literal["Pillow/JPEG quality=95 subsampling=0 optimize=false progressive=false exif=empty"]


class MiloviFeedMediaBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.milovi-telegram-feed-media"]
    schema_version: Literal[1]
    project_key: Literal["milovi-cake"]
    publication_id: str
    media_id: str
    candidate_path: str
    caption_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    source: MiloviMediaSource | MiloviOwnedCoverSource
    transport: MiloviMediaTransport
    provider_write_performed: Literal[False]


class MiloviFeedMessageBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.milovi-telegram-feed-message"]
    schema_version: Literal[1]
    project_key: Literal["milovi-cake"]
    publication_id: str
    candidate_path: str
    text_field: Literal["text", "caption"]
    text_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    provider_write_performed: Literal[False]


class MiloviFeedVideoBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.milovi-telegram-feed-video"]
    schema_version: Literal[1]
    project_key: Literal["milovi-cake"]
    publication_id: str
    media_id: str = Field(pattern=r"^v(?:0[1-9]|1[0-6])$")
    candidate_path: str
    caption_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    artifact_repository: Literal["FedorMilovanov/video-channel-manager"]
    artifact_ref: Literal["agent/milovi-video-accepted-73c578eff825"]
    artifact_path: str = Field(min_length=1, max_length=500)
    artifact_git_blob_sha1: str = Field(pattern=r"^[0-9a-f]{40}$")
    artifact_byte_size: int = Field(gt=0, le=50_000_000)
    artifact_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    evidence_sha256: Literal["sha256:73c578eff82563300c463361bd3998caeba8a083ce0de4ed29cc271617dfd6ae"]
    local_media_path: str = Field(min_length=1, max_length=500)
    filename: str = Field(min_length=5, max_length=128, pattern=r"^[A-Za-z0-9._-]+$")
    provider_write_performed: Literal[False]

    @model_validator(mode="after")
    def validate_artifact_identity(self) -> "MiloviFeedVideoBinding":
        expected_name = f"milovi-{self.media_id}.mp4"
        if Path(self.artifact_path).name != expected_name or self.filename != expected_name:
            raise ValueError("Milovi video binding filename differs from accepted artifact identity")
        local = Path(self.local_media_path)
        if local.is_absolute() or ".." in local.parts or local.suffix.casefold() != ".mp4":
            raise ValueError("Milovi video local path must be a repository-relative MP4 path")
        return self


class MiloviFeedMutedVideoBinding(BaseModel):
    """Separate exact muted video identity; never overrides the legacy 16/16 reservoir."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.milovi-telegram-feed-video"]
    schema_version: Literal[2]
    project_key: Literal["milovi-cake"]
    publication_id: str
    media_id: Literal["v12-muted"]
    candidate_path: str
    caption_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    artifact_repository: Literal["FedorMilovanov/video-channel-manager"]
    artifact_ref: Literal["agent/milovi-video-muted-v12-3b680fe94b50"]
    artifact_commit: Literal["686223b41c01ce365853f2e2bf22c20240a1df01"]
    artifact_path: Literal["artifacts/milovi-telegram/video/milovi-v12-muted.mp4"]
    artifact_git_blob_sha1: Literal["832d7632cac63a2302f045b8bec0fc1b41344328"]
    artifact_byte_size: Literal[2_195_289]
    artifact_sha256: Literal["sha256:3b680fe94b5007daea9860eeaf16159abf17712887fa3b1714511b48b84143d7"]
    provenance_sha256: Literal["sha256:9657c47381b923394cee72d7dd832174f69de8293e648b0ae68876a58f8309be"]
    local_media_path: str = Field(min_length=1, max_length=500)
    filename: Literal["milovi-v12-muted.mp4"]
    provider_write_performed: Literal[False]

    @model_validator(mode="after")
    def validate_muted_media_path(self) -> "MiloviFeedMutedVideoBinding":
        local = Path(self.local_media_path)
        if local.is_absolute() or ".." in local.parts or local.suffix.casefold() != ".mp4":
            raise ValueError("Milovi muted video local path must be repository-relative MP4")
        return self


class MiloviFeedAdditionalMutedVideoBinding(BaseModel):
    """An immutable audio-free video from the separate pinned 15-source evidence ref."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.milovi-telegram-feed-video"]
    schema_version: Literal[3]
    project_key: Literal["milovi-cake"]
    publication_id: str
    media_id: str = Field(pattern=r"^v(?:0[1-9]|1[0-6])-muted$")
    candidate_path: str = Field(min_length=5, max_length=500)
    caption_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    artifact_repository: Literal["FedorMilovanov/video-channel-manager"]
    artifact_ref: Literal["agent/milovi-video-muted15-80ee7f9fea"]
    artifact_commit: Literal["9331af0c6015404bfda0cd2c6392066b78dc68b3"]
    artifact_path: str = Field(
        pattern=r"^artifacts/milovi-telegram/video-muted15/milovi-v(?:0[1-9]|1[0-6])-muted\.mp4$"
    )
    artifact_git_blob_sha1: str = Field(pattern=r"^[0-9a-f]{40}$")
    artifact_byte_size: int = Field(gt=0, le=50_000_000)
    artifact_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    provenance_sha256: Literal["sha256:c62a03c876dfee047f39890d8837056a95f96d2f2a34062db7e5fa5f83ef31ba"]
    local_media_path: str = Field(min_length=1, max_length=500)
    filename: str = Field(pattern=r"^milovi-v(?:0[1-9]|1[0-6])-muted\.mp4$")
    provider_write_performed: Literal[False]

    @model_validator(mode="after")
    def validate_variant_identity(self) -> "MiloviFeedAdditionalMutedVideoBinding":
        variant_id = self.media_id
        if variant_id == "v12-muted":
            raise ValueError("v12-muted must retain its separate legacy v2 binding")
        if self.artifact_path != f"artifacts/milovi-telegram/video-muted15/milovi-{variant_id}.mp4":
            raise ValueError("muted15 artifact path differs from exact media ID")
        if self.filename != f"milovi-{variant_id}.mp4":
            raise ValueError("muted15 filename differs from exact media ID")
        local = Path(self.local_media_path)
        if local.is_absolute() or ".." in local.parts or local.name != self.filename:
            raise ValueError("muted15 local path must be relative and use exact filename")
        return self


FeedStateName = Literal["pending", "dispatching", "published", "unknown", "failed", "skipped"]
FeedProviderEffect = Literal["impossible", "not_dispatched", "confirmed_absent", "may_exist", "verified"]


class MiloviFeedIndexEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    publication_id: str
    release_id: str
    release_candidate_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    provider_payload_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    ledger_relative_path: str
    state: FeedStateName = "pending"
    provider_effect: FeedProviderEffect = "impossible"
    intent_id: str | None = None
    message_id: int | None = Field(default=None, strict=True)
    message_url: str | None = None
    updated_at_utc: datetime | None = None


class MiloviFeedIndex(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_name: Literal["video-channel-manager.milovi-telegram-feed-index"]
    schema_version: Literal[1]
    project_key: Literal["milovi-cake"]
    channel_username: Literal["@MiloviCake"]
    entries: dict[str, MiloviFeedIndexEntry]


def _load_authority(path: Path) -> MiloviExecutionAuthority:
    try:
        return MiloviExecutionAuthority.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError) as exc:
        raise ValueError(f"invalid Milovi execution authority {path}: {exc}") from exc


def _load_media(path: Path) -> MiloviFeedMediaBinding:
    try:
        return MiloviFeedMediaBinding.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError) as exc:
        raise ValueError(f"invalid Milovi feed media binding {path}: {exc}") from exc


def _load_message(path: Path) -> MiloviFeedMessageBinding:
    try:
        return MiloviFeedMessageBinding.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError) as exc:
        raise ValueError(f"invalid Milovi feed message binding {path}: {exc}") from exc


def _load_video(
    path: Path,
) -> MiloviFeedVideoBinding | MiloviFeedMutedVideoBinding | MiloviFeedAdditionalMutedVideoBinding:
    try:
        raw = _read_json(path)
        if raw.get("schema_version") == 3:
            return MiloviFeedAdditionalMutedVideoBinding.model_validate(raw)
        if raw.get("schema_version") == 2:
            return MiloviFeedMutedVideoBinding.model_validate(raw)
        return MiloviFeedVideoBinding.model_validate(raw)
    except (OSError, ValidationError, ValueError) as exc:
        raise ValueError(f"invalid Milovi feed video binding {path}: {exc}") from exc


def _load_index(path: Path) -> MiloviFeedIndex:
    try:
        return MiloviFeedIndex.model_validate(_read_json(path))
    except ValueError as exc:
        raise ValueError(f"invalid Milovi feed index {path}; reconcile without replay: {exc}") from exc


def _save_index(path: Path, index: MiloviFeedIndex) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(index.model_dump_json(indent=2) + "\n", encoding="utf-8")


def _require_provider_inert_candidate(candidate: dict[str, Any], publication_id: str) -> None:
    if (
        candidate.get("publication_id") != publication_id
        or candidate.get("project_key") != PROJECT_KEY
        or candidate.get("publication_authorized") is not False
        or candidate.get("execution_authorized") is not False
        or candidate.get("provider_mutation_allowed") is not False
    ):
        raise ValueError("frozen Milovi content candidate must remain provider-inert")


def _require_only_binding(paths: dict[str, Path], allowed: str) -> None:
    for binding_name in ("media", "message", "video"):
        if binding_name != allowed and paths[binding_name].exists():
            raise ValueError(f"{allowed} Milovi feed bundle must not carry a {binding_name} binding")


def retired_publication_ids() -> set[str]:
    """Enumerate only immutable, evidence-backed tombstones; never auto-retry."""
    data = _read_json(RETIRED_PUBLICATIONS_PATH)
    if data.get("schema_name") != "video-channel-manager.milovi-feed-retired-publications":
        raise ValueError("unexpected Milovi retired-publications contract")
    entries = data.get("retired_publication_ids")
    if not isinstance(entries, dict):
        raise ValueError("Milovi retired-publications registry must be a dictionary")
    return set(entries)


def validate_retired_bundle(publication_id: str) -> dict[str, Any]:
    """Verify a retired historical release is held, not merely skip validation."""
    entry = _read_json(RETIRED_PUBLICATIONS_PATH)["retired_publication_ids"].get(publication_id)
    if not isinstance(entry, dict):
        raise ValueError("Milovi publication is not in the exact retired registry")
    if entry.get("restore_or_retry_allowed") is not False or entry.get("provider_write_performed") is not False:
        raise ValueError("retired publication registry must forbid replay and provider writes")
    path = Path(str(entry["candidate_path"]))
    # Text-mode input normalizes Windows CRLF into repository-canonical LF.
    # The registry binds the tracked Git blob's UTF-8 bytes, not an OS-specific checkout.
    canonical_candidate_text = path.read_text(encoding="utf-8")
    if _sha256_bytes(canonical_candidate_text.encode("utf-8")) != entry["candidate_file_sha256"]:
        raise ValueError("retired Milovi candidate was changed after terminalization")
    candidate = _read_json(path)
    if (
        candidate.get("publication_id") != publication_id
        or candidate.get("project_key") != PROJECT_KEY
        or not isinstance(candidate.get("caption"), str)
        or candidate["caption"].count("?") < 10
    ):
        raise ValueError("retired Milovi candidate is no longer the proven corrupt transcript")
    _require_provider_inert_candidate(candidate, publication_id)
    paths = exact_paths(publication_id)
    release = load_release(paths["release"])
    authority = _load_authority(paths["authority"])
    if (
        release.release_id != publication_id
        or release.release_authorized
        or authority.execution_authorized
        or authority.provider_mutation_allowed
        or authority.release_id != publication_id
    ):
        raise ValueError("retired Milovi publication unexpectedly contains an active authorization")
    return {
        "publication_id": publication_id,
        "status": "retired_proven_never_send",
        "candidate_sha256": entry["candidate_file_sha256"],
        "provider_access_performed": False,
        "provider_write_performed": False,
    }


def _reviewed_video(
    release: GenericReleaseQueue,
    video: MiloviFeedMutedVideoBinding | MiloviFeedAdditionalMutedVideoBinding,
) -> dict[str, Any] | None:
    """Keep the original variant registry frozen. A new review applies to exactly one release."""
    if release.release_id in MUTED15_PUBLICATION_IDS or release.release_id in {
        "milovi-feed-20261107-002",
        "milovi-feed-20261124-001",
    }:
        return None
    reviews = _read_json(VIDEO_REVIEWS_PATH)
    if reviews.get("channel_username") != CHANNEL_USERNAME or reviews.get("project_key") != PROJECT_KEY:
        raise ValueError("Milovi video review target mismatch")
    row = reviews["releases"].get(release.release_id)
    if row is None:
        return None
    if not isinstance(row, dict):
        raise ValueError("Invalid Milovi video review entry")
    item = release.items[0]
    canonical_candidate = Path(video.candidate_path).read_text(encoding="utf-8").encode("utf-8")
    source_id = row["source_publication_id"]
    source = load_release(exact_paths(source_id)["release"])
    if (
        source_id == release.release_id
        or source.release_id != source_id
        or source.chat_id != release.chat_id
        or len(source.items) != 1
        or not isinstance(source.items[0].payload, GenericVideoPayload)
        or source.items[0].payload.media_sha256 != video.artifact_sha256
        or row.get("media_sha256") != video.artifact_sha256
        or row.get("release_digest") != release.digest
        or row.get("candidate_sha256") != _sha256_bytes(canonical_candidate)
        or row.get("scheduled_at") != item.scheduled_at.isoformat()
        or row.get("media_id") != video.media_id
        or row.get("duplicate_clearance_verified") is not True
        or row.get("source_visual_rights_verified") is not True
    ):
        raise ValueError("Milovi video review does not match the exact candidate, source or release")
    return row


def validate_bundle(
    publication_id: str,
    *,
    require_release_authorized: bool = False,
    require_execution_authorized: bool = False,
) -> dict[str, Any]:
    paths = exact_paths(publication_id)
    if publication_id in retired_publication_ids():
        raise ValueError("Milovi publication identity is permanently retired: unreadable UTF-8 candidate")
    profile = load_channel_profile(Path("content/telegram/channels/milovi-cake.json"))
    if (
        profile.project_key != PROJECT_KEY
        or profile.channel_username.casefold() != CHANNEL_USERNAME.casefold()
        or profile.state_branch != STATE_BRANCH
        or profile.concurrency_group != CONCURRENCY_GROUP
    ):
        raise ValueError("Milovi profile differs from permanent feed namespace")

    binding = load_target_binding(Path("content/telegram/channels/milovi-cake-target-binding.json"), profile)
    if (
        binding.chat_id != EXPECTED_CHAT_ID
        or binding.bot_id != EXPECTED_BOT_ID
        or binding.bot_username.casefold() != EXPECTED_BOT_USERNAME.casefold()
    ):
        raise ValueError("Milovi target binding differs from exact feed target")

    release = load_release(paths["release"])
    if (
        release.release_id != publication_id
        or release.project_key != PROJECT_KEY
        or release.channel_username.casefold() != CHANNEL_USERNAME.casefold()
        or release.profile_sha256 != profile.digest
        or release.target_binding_sha256 != binding.digest
        or release.chat_id != binding.chat_id
        or release.bot_id != binding.bot_id
        or (release.bot_username or "").casefold() != binding.bot_username.casefold()
        or len(release.items) != 1
        or release.items[0].publication_id != publication_id
    ):
        raise ValueError("Milovi runtime release differs from exact permanent feed binding")

    authority = _load_authority(paths["authority"])
    item = release.items[0]
    if (
        authority.publication_id != publication_id
        or authority.release_id != release.release_id
        or authority.release_candidate_sha256 != release.candidate_digest()
        or authority.provider_payload_sha256 != item.payload.provider_payload_sha256
    ):
        raise ValueError("Milovi execution authority differs from exact release/payload")

    payload_kind: Literal["photo", "message", "video"]
    muted_variant_rights_approved: bool | None = None
    muted_variant_editorial_blockers: list[str] = []
    if isinstance(item.payload, GenericPhotoPayload):
        _require_only_binding(paths, "media")
        media = _load_media(paths["media"])
        if media.publication_id != publication_id:
            raise ValueError("Milovi media binding publication_id differs from release")
        candidate = _read_json(Path(media.candidate_path))
        _require_provider_inert_candidate(candidate, publication_id)
        caption = str(candidate.get("caption") or "")
        if _sha256_bytes(caption.encode("utf-8")) != media.caption_sha256:
            raise ValueError("Milovi candidate caption digest differs from media binding")
        if (
            item.payload.caption != caption
            or item.payload.media_path != media.transport.media_path
            or item.payload.media_sha256 != media.transport.sha256
            or item.payload.media_byte_size != media.transport.byte_size
            or item.payload.media_filename != media.transport.filename
            or item.source_sha256 != media.source.sha256
        ):
            raise ValueError("Milovi release payload differs from exact content/media binding")

        candidate_media = candidate.get("media")
        if not isinstance(candidate_media, dict) or (
            candidate_media.get("media_id") != media.media_id
            or candidate_media.get("source_path") != media.source.path
            or candidate_media.get("source_git_blob_sha1") != media.source.git_blob_sha1
            or candidate_media.get("source_sha256") != media.source.sha256
            or candidate_media.get("transport_sha256") != media.transport.sha256
            or candidate_media.get("transport_byte_size") != media.transport.byte_size
        ):
            raise ValueError("Milovi candidate media differs from exact feed media binding")
        payload_kind = "photo"
    elif isinstance(item.payload, GenericMessagePayload):
        _require_only_binding(paths, "message")
        message = _load_message(paths["message"])
        if message.publication_id != publication_id:
            raise ValueError("Milovi message binding publication_id differs from release")
        candidate = _read_json(Path(message.candidate_path))
        _require_provider_inert_candidate(candidate, publication_id)
        if candidate.get("operation") != "sendMessage":
            raise ValueError("Milovi message candidate operation must be sendMessage")
        raw_text = candidate.get(message.text_field)
        if not isinstance(raw_text, str) or not raw_text:
            raise ValueError("Milovi message candidate has no exact bound text")
        if _sha256_bytes(raw_text.encode("utf-8")) != message.text_sha256:
            raise ValueError("Milovi message candidate text digest differs from message binding")
        expected_message_payload = render_message_payload(profile, publication_id=publication_id, html_text=raw_text)
        if item.payload != expected_message_payload or item.source_sha256 != message.text_sha256:
            raise ValueError("Milovi release payload differs from exact content/message binding")
        payload_kind = "message"
    elif isinstance(item.payload, GenericVideoPayload):
        _require_only_binding(paths, "video")
        video = _load_video(paths["video"])
        if publication_id in MUTED15_PUBLICATION_IDS and not isinstance(video, MiloviFeedAdditionalMutedVideoBinding):
            raise ValueError("Milovi muted15 publication requires the exact additional-muted video binding")
        if video.publication_id != publication_id:
            raise ValueError("Milovi video binding publication_id differs from release")
        candidate = _read_json(Path(video.candidate_path))
        _require_provider_inert_candidate(candidate, publication_id)
        if candidate.get("operation") != "sendVideo" or candidate.get("media_id") != video.media_id:
            raise ValueError("Milovi video candidate differs from exact accepted media identity")
        caption = str(candidate.get("caption") or "")
        if _sha256_bytes(caption.encode("utf-8")) != video.caption_sha256:
            raise ValueError("Milovi video candidate caption digest differs from video binding")
        if isinstance(video, (MiloviFeedMutedVideoBinding, MiloviFeedAdditionalMutedVideoBinding)):
            variants = _read_json(MUTED_VIDEO_VARIANTS_PATH)
            accepted = variants.get("variants", {}).get(video.media_id)
            if not isinstance(accepted, dict):
                raise ValueError("Milovi muted video lacks exact accepted variant record")
            required = (
                ("artifact_ref", "artifact_ref"),
                ("artifact_commit", "artifact_commit"),
                ("artifact_path", "artifact_path"),
                ("artifact_git_blob_sha1", "git_blob_sha1"),
                ("artifact_sha256", "sha256"),
                ("artifact_byte_size", "byte_size"),
                ("provenance_sha256", "provenance_sha256"),
            )
            if any(getattr(video, field) != accepted[key] for field, key in required):
                raise ValueError("Milovi muted video differs from exact pinned accepted variant")
            muted_variant_rights_approved = (
                accepted.get("content_approved") is True and accepted.get("rights_verified") is True
            )
            if (
                candidate.get("variant_media_id") != video.media_id
                or candidate.get("audio_removed") is not True
                or accepted.get("audio_streams") != 0
                or candidate.get("accepted_video", {}).get("artifact_sha256") != video.artifact_sha256
                or candidate.get("accepted_video", {}).get("artifact_commit") != video.artifact_commit
                or candidate.get("accepted_video", {}).get("artifact_git_blob_sha1") != video.artifact_git_blob_sha1
            ):
                raise ValueError("Milovi muted candidate lacks exact audio-free source binding")
            review = _reviewed_video(release, video)
            if review is not None:
                guards = candidate.get("editorial_guards")
                if (
                    not isinstance(guards, dict)
                    or guards.get("source_visual_rights_verified") is not True
                    or guards.get("historical_duplicate_reconciliation_required") is not False
                    or candidate.get("scheduled_at") != item.scheduled_at.isoformat()
                ):
                    raise ValueError("Milovi video review contradicts the candidate")
            elif isinstance(video, MiloviFeedMutedVideoBinding) and publication_id != "milovi-feed-20261107-002":
                muted_variant_editorial_blockers.append("historical_duplicate_reconciliation_pending")
            if isinstance(video, MiloviFeedAdditionalMutedVideoBinding):
                if candidate.get("source", {}).get("parent_sha256") != accepted.get("source_sha256") or accepted.get(
                    "source_video_stream_sha256"
                ) != accepted.get("muted_video_stream_sha256"):
                    raise ValueError("Milovi muted candidate lacks exact parent video-stream identity")
                plan_item: dict[str, Any] | None = None
                if publication_id in MUTED15_PUBLICATION_IDS:
                    editorial_plan = _read_json(MUTED15_EDITORIAL_PLAN_PATH)
                    plan_rows = editorial_plan.get("items")
                    if not isinstance(plan_rows, list):
                        raise ValueError("Milovi muted15 editorial plan has no exact item list")
                    plan_matches = [
                        row
                        for row in plan_rows
                        if isinstance(row, dict) and row.get("publication_id") == publication_id
                    ]
                    if len(plan_matches) != 1:
                        raise ValueError("Milovi muted15 candidate lacks one exact editorial plan row")
                    plan_item = plan_matches[0]
                    if (
                        editorial_plan.get("schema_name")
                        != "video-channel-manager.milovi-telegram-muted15-editorial-plan"
                        or editorial_plan.get("target") != CHANNEL_USERNAME
                        or editorial_plan.get("artifact_commit") != accepted.get("artifact_commit")
                        or editorial_plan.get("artifact_ref") != accepted.get("artifact_ref")
                        or plan_item.get("media_id") != video.media_id
                        or plan_item.get("candidate_path") != str(video.candidate_path)
                        or plan_item.get("sha256") != accepted.get("sha256")
                    ):
                        raise ValueError("Milovi muted15 candidate differs from its exact editorial plan binding")
                # Preserve structural validation of the exact historical Books
                # release (message 30), not a reusable exemption for its media.
                historical_books_release = (
                    publication_id == "milovi-feed-20261124-001"
                    and video.media_id == "v01-muted"
                    and release.digest == "sha256:67b45480a5a583e2dd4210ff955cd1f117a583d582e2e4f9da2c359356e63050"
                )
                if not historical_books_release:
                    editorial_guards = candidate.get("editorial_guards")
                    if (
                        not isinstance(editorial_guards, dict)
                        or editorial_guards.get("source_visual_rights_verified") is not True
                        or (plan_item is not None and plan_item.get("rights_verified") is not True)
                    ):
                        muted_variant_editorial_blockers.append("source_visual_rights_not_verified")
                    if (
                        (review is None and accepted.get("historical_duplicates_reconciled") is not True)
                        or not isinstance(editorial_guards, dict)
                        or editorial_guards.get("historical_duplicate_reconciliation_required") is not False
                        or (plan_item is not None and plan_item.get("duplicate_clearance_verified") is not True)
                    ):
                        muted_variant_editorial_blockers.append("historical_duplicate_reconciliation_pending")
        elif (
            video.artifact_repository != VIDEO_ARTIFACT_REPOSITORY
            or video.artifact_ref != VIDEO_ARTIFACT_REF
            or video.evidence_sha256 != VIDEO_EVIDENCE_SHA256
        ):
            raise ValueError("Milovi video binding differs from the accepted 16/16 artifact reservoir")
        expected_video_payload = render_video_payload(
            profile,
            publication_id=publication_id,
            caption=caption,
            media_path=video.local_media_path,
            media_sha256=video.artifact_sha256,
            media_byte_size=video.artifact_byte_size,
            media_filename=video.filename,
        )
        if item.payload != expected_video_payload or item.source_sha256 != video.artifact_sha256:
            raise ValueError("Milovi release payload differs from exact content/video binding")
        payload_kind = "video"
    else:
        raise ValueError("permanent Milovi feed supports only exact photo, message or accepted-video payloads")

    if require_release_authorized or require_execution_authorized:
        if not release.release_authorized:
            raise ValueError("Milovi release is not freshly authorized")
        if release.reviewed_publication_id != publication_id:
            raise ValueError("Milovi release review provenance does not bind exact publication_id")
        if muted_variant_rights_approved is False:
            raise ValueError("Milovi muted video still lacks exact content and visual-rights approval")
        if muted_variant_editorial_blockers:
            raise ValueError(
                "Milovi muted video still requires exact source visual-rights and historical duplicate clearance: "
                + ", ".join(muted_variant_editorial_blockers)
            )
    if require_execution_authorized:
        if not authority.execution_authorized or not authority.provider_mutation_allowed:
            raise ValueError("fresh exact Milovi execution authority is missing")
        if authority.authorized_publication_id != publication_id:
            raise ValueError("Milovi execution provenance does not bind exact publication_id")
        if authority.release_digest != release.digest:
            raise ValueError("Milovi execution authority does not bind exact authorized release digest")

    blockers: list[str] = list(muted_variant_editorial_blockers)
    if muted_variant_rights_approved is False:
        blockers.append("muted_variant_rights_not_approved")
    if not release.release_authorized:
        blockers.append("release_authorized=false")
    if not authority.execution_authorized:
        blockers.append("execution_authorized=false")
    if not authority.provider_mutation_allowed:
        blockers.append("provider_mutation_allowed=false")
    return {
        "valid": True,
        "publishable": not blockers,
        "publication_id": publication_id,
        "payload_kind": payload_kind,
        "release_digest": release.digest,
        "release_candidate_sha256": release.candidate_digest(),
        "provider_payload_sha256": item.payload.provider_payload_sha256,
        "release_authorized": release.release_authorized,
        "execution_authorized": authority.execution_authorized,
        "provider_mutation_allowed": authority.provider_mutation_allowed,
        "provider_access_performed": False,
        "blockers": blockers,
    }


def materialize_photo(publication_id: str, *, source_path: Path, output_path: Path | None = None) -> dict[str, Any]:
    paths = exact_paths(publication_id)
    media = _load_media(paths["media"])
    source = source_path.read_bytes()
    if len(source) != media.source.byte_size or _sha256_bytes(source) != media.source.sha256:
        raise ValueError("Milovi source bytes differ from exact feed media binding")
    if _git_blob_sha1(source) != media.source.git_blob_sha1:
        raise ValueError("Milovi source Git blob differs from exact feed media binding")
    try:
        from PIL import Image
    except ImportError as exc:
        raise ValueError("Pillow is required to materialize exact Milovi feed photo bytes") from exc
    with Image.open(io.BytesIO(source)) as image:
        image.load()
        if image.format != "WEBP" or image.size != (media.source.pixel_width, media.source.pixel_height):
            raise ValueError("Milovi source media type/dimensions differ from exact binding")
        rgb = image.convert("RGB")
    encoded = io.BytesIO()
    rgb.save(encoded, format="JPEG", quality=95, subsampling=0, optimize=False, progressive=False, exif=b"")
    jpeg = encoded.getvalue()
    if len(jpeg) != media.transport.byte_size or _sha256_bytes(jpeg) != media.transport.sha256:
        raise ValueError("Milovi generated JPEG differs from exact reviewed transport bytes")
    effective_output = output_path or Path(media.transport.media_path)
    if effective_output.as_posix() != media.transport.media_path:
        raise ValueError("Milovi output path differs from exact release-bound media path")
    effective_output.parent.mkdir(parents=True, exist_ok=True)
    effective_output.write_bytes(jpeg)
    return {
        "verified": True,
        "publication_id": publication_id,
        "output": str(effective_output),
        "transport_sha256": media.transport.sha256,
        "transport_byte_size": len(jpeg),
        "provider_write_performed": False,
    }


def materialize_video(publication_id: str, *, source_path: Path, output_path: Path | None = None) -> dict[str, Any]:
    paths = exact_paths(publication_id)
    video = _load_video(paths["video"])
    source = source_path.read_bytes()
    if len(source) != video.artifact_byte_size or _sha256_bytes(source) != video.artifact_sha256:
        raise ValueError("Milovi accepted video bytes differ from exact feed video binding")
    if _git_blob_sha1(source) != video.artifact_git_blob_sha1:
        raise ValueError("Milovi accepted video Git blob differs from exact feed video binding")
    effective_output = output_path or Path(video.local_media_path)
    if effective_output.as_posix() != video.local_media_path:
        raise ValueError("Milovi video output path differs from exact release-bound media path")
    effective_output.parent.mkdir(parents=True, exist_ok=True)
    effective_output.write_bytes(source)
    return {
        "verified": True,
        "publication_id": publication_id,
        "output": str(effective_output),
        "artifact_sha256": video.artifact_sha256,
        "artifact_byte_size": len(source),
        "provider_write_performed": False,
    }


def _index_entry(release: GenericReleaseQueue, ledger_relative_path: Path) -> MiloviFeedIndexEntry:
    item = release.items[0]
    return MiloviFeedIndexEntry(
        publication_id=item.publication_id,
        release_id=release.release_id,
        release_candidate_sha256=release.candidate_digest(),
        provider_payload_sha256=item.payload.provider_payload_sha256,
        ledger_relative_path=ledger_relative_path.as_posix(),
    )


def _require_index_identity(
    existing: MiloviFeedIndexEntry,
    release: GenericReleaseQueue,
    ledger_relative_path: Path,
) -> None:
    expected = _index_entry(release, ledger_relative_path)
    immutable = (
        "publication_id",
        "release_id",
        "release_candidate_sha256",
        "provider_payload_sha256",
        "ledger_relative_path",
    )
    for field in immutable:
        if getattr(existing, field) != getattr(expected, field):
            raise ValueError(f"channel-wide Milovi duplicate guard collision on {field}")


def _bound_ledger(path: Path, release: GenericReleaseQueue) -> GenericPublicationLedger:
    try:
        return load_ledger(path, release)
    except ValueError as exc:
        raise ValueError(f"invalid Milovi receipt target or message identity; reconcile without replay: {exc}") from exc


def verify_index_receipt(
    existing: MiloviFeedIndexEntry, release: GenericReleaseQueue, ledger: GenericPublicationLedger
) -> None:
    """Check both sides of the duplicate guard, without updating either."""
    verify_ledger_against_release(ledger, release)
    publication_id = existing.publication_id
    if (
        release.project_key != PROJECT_KEY
        or release.channel_username != CHANNEL_USERNAME
        or release.chat_id != EXPECTED_CHAT_ID
        or release.release_id != publication_id
        or set(ledger.entries) != {publication_id}
    ):
        raise ValueError("unbound Milovi release target or coverage")
    _require_index_identity(existing, release, exact_paths(publication_id)["ledger"])
    ledger_entry = ledger.entries[publication_id]
    if any(
        getattr(existing, field) != getattr(ledger_entry, field)
        for field in ("state", "provider_effect", "intent_id", "message_id", "message_url")
    ):
        raise ValueError("channel-wide Milovi feed index differs from exact durable release ledger")


def _require_inventory(index: MiloviFeedIndex, directory: Path) -> None:
    files = list(directory.glob("milovi-feed-*.json"))
    recorded = {file.stem for file in files}
    if set(index.entries) - recorded:
        raise ValueError("incomplete Milovi feed inventory: ledger is missing; reconcile without replay")
    if set(index.entries) != recorded or any(file.is_symlink() or not file.is_file() for file in files):
        raise ValueError("incomplete Milovi feed inventory; reconcile without reinitializing")
    for pid, entry in index.entries.items():
        if entry.publication_id != pid or entry.ledger_relative_path != exact_paths(pid)["ledger"].as_posix():
            raise ValueError("misbound Milovi feed inventory")
    messages = [entry.message_id for entry in index.entries.values() if entry.message_id is not None]
    if len(messages) != len(set(messages)):
        raise ValueError("duplicate Milovi feed message_id")


def _check_video_history(release: GenericReleaseQueue, index: MiloviFeedIndex, state_checkout: Path) -> None:
    """Recheck the original protected slot, all effects and the Moscow day under the writer lock."""
    item = release.items[0]
    if not isinstance(item.payload, GenericVideoPayload):
        return
    reviews = _read_json(VIDEO_REVIEWS_PATH)
    review = reviews["releases"].get(release.release_id)
    if review is not None:
        baseline = set(reviews["baseline_publication_ids"])
        if not baseline.issubset(index.entries):
            raise ValueError("Milovi video recovery requires the complete protected baseline")
        for original, message_id in reviews["baseline_receipts"].items():
            if original not in baseline or index.entries[original].message_id != message_id:
                raise ValueError("Milovi historical receipt changed; reconcile without replay")
        source_id = review["source_publication_id"]
        if source_id not in index.entries:
            raise ValueError("Milovi video recovery lacks its original ledger")
        require_never_attempted_pending(source_id, state_checkout=state_checkout)
    zone = ZoneInfo("Europe/Moscow")
    day = item.scheduled_at.astimezone(zone).date()
    for pid, entry in index.entries.items():
        if pid == release.release_id:
            continue
        paths = exact_paths(pid)
        other = load_release(paths["release"])
        ledger = _bound_ledger(state_checkout / paths["ledger"], other)
        verify_index_receipt(entry, other, ledger)
        prior = ledger.entries[pid]
        if prior.provider_effect == "may_exist" or prior.state in {"dispatching", "unknown"}:
            raise ValueError("Milovi feed has an unresolved attempt; reconcile without replay")
        if prior.state == "pending" and prior.pending_blocker():
            raise ValueError("Milovi feed contains a pending attempt; reconcile without replay")
        if prior.provider_effect == "verified":
            require_raw_receipt_identifiers(pid, state_checkout=state_checkout)
            if prior.published_at_utc is None or prior.published_at_utc.astimezone(zone).date() == day:
                raise ValueError("Milovi feed already has a publication on this Moscow day")
            if any(
                isinstance(row.payload, GenericVideoPayload) and row.payload.media_sha256 == item.payload.media_sha256
                for row in other.items
            ):
                raise ValueError("Milovi video was already published under another identity")


def state_init(publication_id: str, *, state_checkout: Path) -> dict[str, Any]:
    validate_bundle(publication_id, require_release_authorized=True)
    paths = exact_paths(publication_id)
    release = load_release(paths["release"])
    ledger_path = state_checkout / paths["ledger"]
    index_path = state_checkout / paths["index"]
    if index_path.exists():
        index = _load_index(index_path)
    else:
        index = MiloviFeedIndex(
            schema_name="video-channel-manager.milovi-telegram-feed-index",
            schema_version=1,
            project_key=PROJECT_KEY,
            channel_username=CHANNEL_USERNAME,
            entries={},
        )
    existing = index.entries.get(publication_id)
    # Never reconstruct one side as pristine when history exists on the other.
    _require_inventory(index, ledger_path.parent)
    if existing is None:
        _check_video_history(release, index, state_checkout)
        ledger = initialize_ledger(release)
        index.entries[publication_id] = _index_entry(release, paths["ledger"])
        save_ledger(ledger_path, ledger)
        _save_index(index_path, index)
    else:
        verify_index_receipt(existing, release, _bound_ledger(ledger_path, release))
    return {
        "initialized": True,
        "publication_id": publication_id,
        "ledger": paths["ledger"].as_posix(),
        "index": paths["index"].as_posix(),
        "provider_access_performed": False,
    }


def state_check(publication_id: str, *, state_checkout: Path, require_publishable: bool = False) -> dict[str, Any]:
    if require_publishable:
        validate_bundle(publication_id, require_execution_authorized=True)
    paths = exact_paths(publication_id)
    release = load_release(paths["release"])
    ledger = _bound_ledger(state_checkout / paths["ledger"], release)
    index = _load_index(state_checkout / paths["index"])
    existing = index.entries.get(publication_id)
    if existing is None:
        raise ValueError("channel-wide Milovi feed index has no exact publication registration")
    _require_inventory(index, state_checkout / STATE_ROOT)
    verify_index_receipt(existing, release, ledger)
    if require_publishable and existing.state == "pending" and existing.provider_effect == "impossible":
        require_never_attempted_pending(publication_id, state_checkout=state_checkout)
    if require_publishable and (
        existing.state != "pending"
        or existing.provider_effect not in {"impossible", "not_dispatched", "confirmed_absent"}
    ):
        raise ValueError("channel-wide Milovi duplicate guard blocks another provider attempt")
    if require_publishable:
        _check_video_history(release, index, state_checkout)
    return {
        "valid": True,
        "publication_id": publication_id,
        "state": existing.state,
        "provider_effect": existing.provider_effect,
        "provider_access_performed": False,
    }


def sync_index(publication_id: str, *, state_checkout: Path) -> dict[str, Any]:
    paths = exact_paths(publication_id)
    release = load_release(paths["release"])
    ledger = _bound_ledger(state_checkout / paths["ledger"], release)
    index_path = state_checkout / paths["index"]
    index = _load_index(index_path)
    existing = index.entries.get(publication_id)
    if existing is None:
        raise ValueError("refusing to auto-register publication during dispatch; initialize state explicitly first")
    _require_index_identity(existing, release, paths["ledger"])
    ledger_entry = ledger.entries[publication_id]
    if existing.state == "published" or existing.message_id is not None or existing.message_url is not None:
        verify_index_receipt(existing, release, ledger)
    if existing.provider_effect == "may_exist" and ledger_entry.state == "pending":
        raise ValueError("cannot overwrite unresolved Milovi dispatch with pending state")
    existing.state = ledger_entry.state
    existing.provider_effect = ledger_entry.provider_effect
    existing.intent_id = ledger_entry.intent_id
    existing.message_id = ledger_entry.message_id
    existing.message_url = ledger_entry.message_url
    existing.updated_at_utc = datetime.now(tz=UTC)
    _require_inventory(index, index_path.parent)
    _save_index(index_path, index)
    return {
        "synced": True,
        "publication_id": publication_id,
        "state": existing.state,
        "provider_effect": existing.provider_effect,
        "provider_access_performed": False,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Permanent single-writer Milovi Telegram feed contract")
    sub = parser.add_subparsers(dest="command", required=True)

    validate = sub.add_parser("validate")
    validate.add_argument("--publication-id", required=True)
    validate.add_argument("--require-release-authorized", action="store_true")
    validate.add_argument("--require-execution-authorized", action="store_true")

    materialize = sub.add_parser("materialize-photo")
    materialize.add_argument("--publication-id", required=True)
    materialize.add_argument("--source", type=Path, required=True)
    materialize.add_argument("--output", type=Path)

    materialize_video_parser = sub.add_parser("materialize-video")
    materialize_video_parser.add_argument("--publication-id", required=True)
    materialize_video_parser.add_argument("--source", type=Path, required=True)
    materialize_video_parser.add_argument("--output", type=Path)

    init = sub.add_parser("state-init")
    init.add_argument("--publication-id", required=True)
    init.add_argument("--state-checkout", type=Path, required=True)

    check = sub.add_parser("state-check")
    check.add_argument("--publication-id", required=True)
    check.add_argument("--state-checkout", type=Path, required=True)
    check.add_argument("--require-publishable", action="store_true")

    sync = sub.add_parser("sync-index")
    sync.add_argument("--publication-id", required=True)
    sync.add_argument("--state-checkout", type=Path, required=True)
    return parser


def main() -> int:
    args = _parser().parse_args()
    if args.command == "validate":
        result = validate_bundle(
            args.publication_id,
            require_release_authorized=args.require_release_authorized or args.require_execution_authorized,
            require_execution_authorized=args.require_execution_authorized,
        )
    elif args.command == "materialize-photo":
        result = materialize_photo(args.publication_id, source_path=args.source, output_path=args.output)
    elif args.command == "materialize-video":
        result = materialize_video(args.publication_id, source_path=args.source, output_path=args.output)
    elif args.command == "state-init":
        result = state_init(args.publication_id, state_checkout=args.state_checkout)
    elif args.command == "state-check":
        result = state_check(
            args.publication_id,
            state_checkout=args.state_checkout,
            require_publishable=args.require_publishable,
        )
    elif args.command == "sync-index":
        result = sync_index(args.publication_id, state_checkout=args.state_checkout)
    else:
        raise AssertionError(f"unhandled command: {args.command}")
    print(json.dumps(result, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
