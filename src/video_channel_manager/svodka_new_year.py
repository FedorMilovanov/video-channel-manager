"""Svodka New Year 2027 special: guarded manual rich-article publisher.

Generalized from the retired one-shot successor machinery (svodka_rich_production
+ svodka_rich_successor_v4, removed in the 2026-11-30 audit) for one reviewed
release: 12 sequential items (6 articles + 6 quiz cards), manual dispatch of
the exact strict-next publication inside its 360-minute window, durable intent
before the single sendRichMessage mutation, zero blind retry. Provider-free
commands (preview/ensure-ledger/select/media-proof/status) never touch Telegram.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast
from collections.abc import Callable, Sequence

import httpx

from video_channel_manager.platforms.http import HttpClientOwner, HttpOperationClass, RetryPolicy, execute_http_request
from video_channel_manager.svodka_rich_loader import load_svodka_rich_article
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_custom_emoji_catalog import load_custom_emoji_catalog
from video_channel_manager.telegram_evidence import parse_evidence
from video_channel_manager.telegram_multichannel_transport import GenericTargetProof
from video_channel_manager.telegram_rich_models import (
    RichArticleDocument,
    RichBlockCaption,
    RichBlockHeading,
    RichBlockMedia,
    RichMediaItem,
    RichTextContent,
    RichTextNode,
)
from video_channel_manager.telegram_rich_provider import (
    HttpxTelegramRichMutationProvider,
    TelegramRichOutcomeArchiveReceipt,
    TelegramRichProviderOutcome,
    TelegramRichTargetBinding,
    _base_outcome,
    publish_rich_once,
)
from video_channel_manager.telegram_rich_renderer import render_rich_document
from video_channel_manager.telegram_target_binding import load_target_binding

PROJECT = "svodka"
CHANNEL = "@deep_info_life"
CHAT_USERNAME = "deep_info_life"
CHAT_ID = -1003527567039
BOT_ID = 8716602202
BOT_USERNAME = "preaching_mp3_bot"
REPOSITORY = "FedorMilovanov/video-channel-manager"
RELEASE_ID = "svodka-new-year-2027"
RELEASE_SCHEMA = "video-channel-manager.svodka-new-year-release"
LEDGER_SCHEMA = "video-channel-manager.svodka-new-year-ledger"
EXPECTED_ITEM_COUNT = 12
WINDOW_MINUTES = 360
DAILY_LIMIT = 2
PREDECESSOR_RELEASE_ID = "svodka-rich-v4-cdn-finalizer-2026-08"
PREDECESSOR_PUBLICATION_ID = "svodka-rich-wombat-cubic-poop"
PREDECESSOR_MESSAGE_ID = 29


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_json(value).encode()).hexdigest()


def _blob(data: bytes) -> str:
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def _read(path: Path) -> dict[str, Any]:
    value = parse_evidence(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON root must be object: {path}")
    return value


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _verify(root: Path, identity: dict[str, Any]) -> Path:
    path = root / str(identity["path"])
    actual = _blob(path.read_bytes())
    if actual != identity.get("git_blob_sha"):
        raise ValueError(f"release-bound Git blob differs: {path} ({actual})")
    return path


def _target(root: Path, release: dict[str, Any]) -> TelegramRichTargetBinding:
    profile = load_channel_profile(_verify(root, cast(dict[str, Any], release["profile"])))
    binding = load_target_binding(_verify(root, cast(dict[str, Any], release["target_binding"])), profile)
    if not profile.provider_writes_authorized:
        raise ValueError("Svodka provider write gate is disabled")
    if (binding.chat_id, binding.bot_id, binding.bot_username.casefold()) != (CHAT_ID, BOT_ID, BOT_USERNAME.casefold()):
        raise ValueError("Svodka target binding mismatch")
    return TelegramRichTargetBinding(
        schema_name="video-channel-manager.telegram-rich-target-binding",
        schema_version=1,
        project_key=PROJECT,
        channel_username=CHANNEL,
        profile_sha256=profile.digest,
        target_binding_sha256=binding.digest,
        source_binding=binding,
        chat_id=CHAT_ID,
        chat_username=CHAT_USERNAME,
        bot_id=BOT_ID,
        bot_username=BOT_USERNAME,
    )


_PREMIUM_DIGIT_GLYPHS = {
    1: "❶",
    2: "❷",
    3: "❸",
    4: "❹",
    5: "❺",
    6: "❻",
    7: "❼",
    8: "❽",
    9: "❾",
}


def _prepend(text: RichTextContent, *prefix: RichTextNode) -> RichTextContent:
    rest = text if isinstance(text, tuple) else (text,)
    return cast(RichTextContent, tuple(prefix) + rest)


def _decorate(article: RichArticleDocument, catalog_path: Path, role: str) -> RichArticleDocument:
    catalog = load_custom_emoji_catalog(catalog_path)
    themed = catalog.item_for_role(role)
    # Bot API permits custom emoji in channel posts only for bots with an additional
    # Fragment username. This bot does not have that capability, so production uses
    # the catalog's reviewed Unicode fallback instead of emitting an invalid entity.
    icon = themed.fallback_emoji
    section = 0
    blocks: list[Any] = []
    for block in article.blocks:
        if isinstance(block, RichBlockHeading) and block.size == 1:
            blocks.append(block.model_copy(update={"text": _prepend(block.text, icon, " ")}))
        elif isinstance(block, RichBlockHeading) and block.size == 2:
            section += 1
            if section > 9:
                raise ValueError("more than nine numbered sections")
            catalog.item_for_digit(section, style="primary")  # digit must exist in the catalog
            # Premium custom-emoji digit IDs exist in the catalog, but the Bot
            # API only allows custom_emoji entities from bots with a Fragment
            # username, and this channel bot has none. Emit the premium-style
            # heavy circled Unicode digit instead of the flat keycap fallback.
            digit = _PREMIUM_DIGIT_GLYPHS[section]
            blocks.append(block.model_copy(update={"text": _prepend(block.text, digit, " ")}))
        else:
            blocks.append(block)
    return article.model_copy(update={"blocks": tuple(blocks)})


def _insert_at(blocks: list[Any], slot: Any) -> int:
    ids = [getattr(block, "block_id", "") for block in blocks]
    placement = getattr(slot, "placement", {})
    before = placement.get("before") if isinstance(placement, dict) else None
    after = placement.get("after") if isinstance(placement, dict) else None
    if before:
        target = "p-lead" if before == "lead" else "h-title" if before == "title" else f"h-{before}"
        if target in ids:
            return ids.index(target)
    if after:
        if after == "lead" and "p-lead" in ids:
            return ids.index("p-lead") + 1
        if after == "title" and "h-title" in ids:
            return ids.index("h-title") + 1
        hits = [i for i, block_id in enumerate(ids) if block_id == f"h-{after}" or block_id.startswith(f"b-{after}-")]
        if hits:
            return max(hits) + 1
    footers = [i for i, block_id in enumerate(ids) if block_id in {"p-footer", "p-hashtags"}]
    return min(footers) if footers else len(blocks)


def _proof(path: Path) -> GenericTargetProof:
    return GenericTargetProof.model_validate_json(path.read_text(encoding="utf-8"))


def _require_proof(proof: GenericTargetProof, document: Any) -> None:
    if (proof.chat_id, proof.bot_id, proof.bot_username.casefold(), proof.can_post_messages, proof.profile_sha256) != (
        document.target.chat_id,
        document.target.bot_id,
        document.target.bot_username.casefold(),
        True,
        document.target.profile_sha256,
    ):
        raise ValueError("fresh target proof differs from exact rich target")


class _Archiver:
    def __init__(self, path: Path) -> None:
        self.path = path

    def archive(self, outcome_bytes: bytes, *, outcome_sha256: str) -> TelegramRichOutcomeArchiveReceipt:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(outcome_bytes)
        if "sha256:" + hashlib.sha256(outcome_bytes).hexdigest() != outcome_sha256:
            raise ValueError("provider outcome archive digest mismatch")
        return TelegramRichOutcomeArchiveReceipt(
            schema_name="video-channel-manager.telegram-rich-outcome-archive-receipt",
            schema_version=1,
            outcome_sha256=outcome_sha256,
            archive_reference=f"workflow-local:{self.path}",
            durable_before_state_mutation=True,
        )


def apply(ledger: dict[str, Any], intent: dict[str, Any], outcome: TelegramRichProviderOutcome) -> dict[str, Any]:
    entry = cast(dict[str, dict[str, Any]], ledger["entries"])[str(intent["publication_id"])]
    if (
        entry["state"] != "intent"
        or entry["document_sha256"] != intent.get("document_sha256")
        or outcome.document_sha256 != intent.get("document_sha256")
        or intent.get("release_sha256") != ledger.get("release_sha256")
        or any(
            entry.get(key) != intent.get(key)
            for key in ("publication_id", "workflow_run_id", "workflow_run_attempt", "dispatch_mode")
        )
        or outcome.publication_id != entry["publication_id"]
        or outcome.project_key != PROJECT
        or outcome.channel_username != CHANNEL
        or outcome.expected_chat_id != CHAT_ID
        or outcome.expected_bot_id != BOT_ID
        or outcome.target_proof_sha256 != intent.get("target_proof_sha256")
    ):
        raise ValueError("outcome has no exact durable intent")
    if outcome.provider_effect == "verified":
        if (
            type(outcome.message_id) is not int
            or outcome.message_id <= 0
            or outcome.message_url != f"https://t.me/{CHAT_USERNAME}/{outcome.message_id}"
            or any(row.get("message_id") == outcome.message_id for row in ledger["entries"].values())
        ):
            raise ValueError("unbound or duplicate Svodka New Year message")
        entry.update(
            {
                "state": "published",
                "provider_effect": "verified",
                "message_id": outcome.message_id,
                "message_url": outcome.message_url,
                "error": None,
            }
        )
    elif outcome.provider_effect == "may_exist":
        entry.update(
            {
                "state": "may_exist",
                "provider_effect": "may_exist",
                "error": outcome.error or "ambiguous provider effect",
            }
        )
    else:
        entry.update(
            {
                "state": "failed_no_effect",
                "provider_effect": outcome.provider_effect,
                "error": outcome.error or f"provider effect: {outcome.provider_effect}",
            }
        )
    return ledger


class SvodkaNewYearMediaProofReader(HttpClientOwner):
    """Own one bounded read-only client for exact remote media proof reads."""

    def __init__(self, http_client: httpx.Client | None = None) -> None:
        self._initialize_http_client(
            http_client,
            timeout=httpx.Timeout(connect=15, read=30, write=15, pool=15),
            follow_redirects=False,
            trust_env=False,
        )

    def fetch(self, url: str) -> tuple[int, str, bytes]:
        result = execute_http_request(
            lambda: self._http_client.get(
                url,
                headers={
                    "User-Agent": "VideoChannelManager/1.0 (+https://github.com/FedorMilovanov/video-channel-manager) svodka-new-year-media-proof"
                },
            ),
            provider="https-media",
            operation=HttpOperationClass.SAFE_READ,
            method="GET",
            resource="svodka-new-year-asset",
            retry_policy=RetryPolicy(max_attempts=2),
        )
        response = result.response
        content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        return response.status_code, content_type, response.content


def _media_override(item: dict[str, Any]) -> dict[str, Any] | None:
    raw = item.get("media_override")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("media_override must be an object")
    if (
        raw.get("kind") != "photo"
        or raw.get("expected_mime") not in {"image/jpeg", "image/png"}
        or raw.get("remote_ready") is not True
        or raw.get("provider_upload_status") != "not_uploaded"
        or not str(raw.get("asset_id") or "").strip()
        or str(raw.get("direct_media_url") or "").startswith("https://") is not True
        or not str(raw.get("canonical_source_page_url") or "").strip()
        or not str(raw.get("caption") or "").strip()
        or not str(raw.get("depicts") or "").strip()
        or not str(raw.get("licence") or "").strip()
    ):
        raise ValueError(f"invalid media_override identity for {item.get('publication_id')}")
    return raw


def load_release(path: Path, root: Path) -> dict[str, Any]:
    release = _read(path)
    predecessor = release.get("verified_predecessor_canary")
    if (
        release.get("schema_name") != RELEASE_SCHEMA
        or release.get("schema_version") != 1
        or release.get("release_id") != RELEASE_ID
        or release.get("project_key") != PROJECT
        or release.get("channel_username") != CHANNEL
        or release.get("chat_id") != CHAT_ID
        or release.get("bot_id") != BOT_ID
        or release.get("bot_username") != BOT_USERNAME
        or release.get("approved") is not True
        or release.get("publication_window_minutes") != WINDOW_MINUTES
        or release.get("max_verified_per_day_moscow") != DAILY_LIMIT
        or not isinstance(predecessor, dict)
        or predecessor.get("release_id") != PREDECESSOR_RELEASE_ID
        or predecessor.get("publication_id") != PREDECESSOR_PUBLICATION_ID
        or predecessor.get("message_id") != PREDECESSOR_MESSAGE_ID
        or predecessor.get("required_state") != "published"
        or predecessor.get("required_provider_effect") != "verified"
    ):
        raise ValueError("invalid Svodka New Year release header")
    items = release.get("items")
    if not isinstance(items, list) or len(items) != EXPECTED_ITEM_COUNT:
        raise ValueError(f"Svodka New Year release must contain exactly {EXPECTED_ITEM_COUNT} items")
    if [item.get("sequence") for item in items] != list(range(1, EXPECTED_ITEM_COUNT + 1)):
        raise ValueError("Svodka New Year sequence must be exactly 1..12")
    ids = [str(item.get("publication_id")) for item in items]
    if len(set(ids)) != EXPECTED_ITEM_COUNT:
        raise ValueError("Svodka New Year publication ids must be unique")
    schedules = [datetime.fromisoformat(str(item["scheduled_at"])) for item in items]
    if schedules != sorted(schedules) or any(dt.utcoffset() != timedelta(hours=3) for dt in schedules):
        raise ValueError("Svodka New Year schedule is invalid")
    per_day: dict[str, int] = {}
    for dt in schedules:
        key = dt.date().isoformat()
        per_day[key] = per_day.get(key, 0) + 1
    if any(count > DAILY_LIMIT for count in per_day.values()):
        raise ValueError("Svodka New Year release exceeds two verified posts/day")
    for key in ("profile", "target_binding", "custom_emoji_catalog"):
        _verify(root, cast(dict[str, Any], release[key]))
    for item in items:
        if item.get("publication_id") != item.get("article_id"):
            raise ValueError("publication/article id mismatch")
        _media_override(item)
        _verify(root, cast(dict[str, Any], item["article"]))
    return release


def release_digest(release: dict[str, Any]) -> str:
    return _sha(release)


def _bind_item_media(article: RichArticleDocument, override: dict[str, Any] | None) -> RichArticleDocument:
    if override is None:
        return article
    slot_id = str(override["media_slot_id"])
    slot = next((candidate for candidate in article.media_slots if candidate.slot_id == slot_id), None)
    if slot is None:
        raise ValueError(f"media override slot {slot_id} missing from article")
    caption = str(override["caption"])
    attribution = str(override.get("attribution_text") or "").strip()
    credit = None if not attribution or attribution in caption else attribution
    media = RichMediaItem(
        media_id=str(override["asset_id"]),
        kind="photo",
        uri=str(override["direct_media_url"]),
        alt_text=str(override["depicts"])[:300],
    )
    block = RichBlockMedia(
        block_id=f"m-ny-{slot_id}",
        media_id=str(override["asset_id"]),
        caption=RichBlockCaption(text=caption, credit=credit),
    )
    blocks = list(article.blocks)
    blocks.insert(_insert_at(blocks, slot), block)
    updated = article.model_copy(update={"blocks": tuple(blocks), "media": (media,)})
    return RichArticleDocument.model_validate(updated.model_dump(mode="json"))


def build_document(root: Path, release: dict[str, Any], item: dict[str, Any]) -> tuple[Any, Any, RichArticleDocument]:
    article = load_svodka_rich_article(_verify(root, cast(dict[str, Any], item["article"])))
    article = _decorate(
        article,
        _verify(root, cast(dict[str, Any], release["custom_emoji_catalog"])),
        str(item["emoji_role"]),
    )
    article = _bind_item_media(article, _media_override(item))
    document, render = render_rich_document(
        article,
        _target(root, release),
        publication_id=str(item["publication_id"]),
        provider_assigned_media_ids=tuple(media.media_id for media in article.media),
        skip_entity_detection=False,
    )
    return document, render, article


def new_ledger(release: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_name": LEDGER_SCHEMA,
        "schema_version": 1,
        "release_id": RELEASE_ID,
        "release_sha256": release_digest(release),
        "project_key": PROJECT,
        "channel_username": CHANNEL,
        "entries": {
            str(item["publication_id"]): {
                "publication_id": item["publication_id"],
                "scheduled_at": item["scheduled_at"],
                "state": "pending",
                "provider_effect": "impossible",
                "dispatch_mode": None,
                "workflow_run_id": None,
                "workflow_run_attempt": None,
                "document_sha256": None,
                "message_id": None,
                "message_url": None,
                "published_at_utc": None,
                "error": None,
            }
            for item in cast(list[dict[str, Any]], release["items"])
        },
    }


def load_ledger(path: Path, release: dict[str, Any], *, create: bool = False) -> dict[str, Any]:
    ledger = new_ledger(release) if create and not path.exists() else _read(path)
    _validate_inventory(release, ledger)
    return ledger


def _validate_inventory(release: dict[str, Any], ledger: dict[str, Any]) -> None:
    if ledger.get("release_id") != RELEASE_ID or ledger.get("release_sha256") != release_digest(release):
        raise ValueError("Svodka New Year ledger is bound to another release")
    expected = [str(item["publication_id"]) for item in cast(list[dict[str, Any]], release["items"])]
    entries = ledger.get("entries")
    if not isinstance(entries, dict) or list(entries) != expected:
        raise ValueError("Svodka New Year ledger entries differ from release")
    if (
        ledger.get("schema_name") != LEDGER_SCHEMA
        or type(ledger.get("schema_version")) is not int
        or ledger["schema_version"] != 1
        or ledger.get("project_key") != PROJECT
        or ledger.get("channel_username") != CHANNEL
    ):
        raise ValueError("Svodka New Year ledger has the wrong channel or schema")
    for item in release["items"]:
        entry = entries[item["publication_id"]]
        if not isinstance(entry, dict) or any(entry.get(k) != item[k] for k in ("publication_id", "scheduled_at")):
            raise ValueError("ledger row differs from the release identity or schedule")


def _expired_row(template: dict[str, Any]) -> dict[str, Any]:
    deadline = datetime.fromisoformat(template["scheduled_at"]) + timedelta(minutes=WINDOW_MINUTES)
    return dict(
        template,
        state="skipped",
        error=f"publication window expired at {deadline.astimezone(UTC).isoformat()} before dispatch",
    )


def _strict_next(
    release: dict[str, Any], ledger: dict[str, Any], current: datetime, skip_expired: tuple[str, ...]
) -> dict[str, Any] | None:
    """Preview an exact expired prefix. No implicit skip and no mutation during selection."""
    _validate_inventory(release, ledger)
    entries = cast(dict[str, dict[str, Any]], ledger["entries"])
    templates = new_ledger(release)["entries"]
    seen: set[int] = set()
    index = 0
    candidate = None
    for item in cast(list[dict[str, Any]], release["items"]):
        pid = str(item["publication_id"])
        entry = entries[pid]
        template = templates[pid]
        if (candidate is not None or index) and entry != template:
            raise ValueError(f"non-contiguous queue history at {pid}")
        if entry == template:
            if index < len(skip_expired):
                if skip_expired[index] != pid:
                    raise ValueError("skip-expired must name the exact oldest pending prefix in order")
                if current < datetime.fromisoformat(item["scheduled_at"]) + timedelta(minutes=WINDOW_MINUTES):
                    raise ValueError(f"cannot skip unexpired slot {pid}")
                index += 1
                continue
            if candidate is None:
                candidate = item
            continue
        if entry == _expired_row(template):
            if current < datetime.fromisoformat(item["scheduled_at"]) + timedelta(minutes=WINDOW_MINUTES):
                raise ValueError("skip evidence predates expiry")
            continue
        if entry.get("state") == "published":
            mid = entry.get("message_id")
            stamp = datetime.fromisoformat(str(entry.get("published_at_utc")))
            if (
                entry.get("provider_effect") != "verified"
                or type(mid) is not int
                or mid <= 0
                or mid in seen
                or entry.get("message_url") != f"https://t.me/{CHAT_USERNAME}/{mid}"
                or stamp.utcoffset() is None
                or stamp > current
                or entry.get("dispatch_mode") != "manual"
                or not re.fullmatch(r"[1-9][0-9]*", str(entry.get("workflow_run_id")))
                or entry.get("workflow_run_attempt") != "1"
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", str(entry.get("document_sha256")))
                or entry.get("error") is not None
            ):
                raise ValueError("invalid or duplicate Svodka New Year receipt")
            seen.add(mid)
            continue
        raise ValueError(f"durable blocker: {pid}/{entry.get('state')}")
    if index != len(skip_expired) or (index and candidate is None):
        raise ValueError("skips require an exact remaining live slot")
    return candidate


def select(
    release: dict[str, Any],
    ledger: dict[str, Any],
    publication_id: str,
    now: datetime | None = None,
    *,
    skip_expired: tuple[str, ...] = (),
) -> dict[str, Any] | None:
    observed = now or datetime.now(tz=UTC)
    if observed.utcoffset() is None:
        raise ValueError("publication timestamp must be timezone aware")
    item = _strict_next(release, ledger, observed, skip_expired)
    if item is None:
        return None
    if publication_id != item["publication_id"]:
        raise ValueError(
            f"manual publication_id mismatch: requested {publication_id}, strict next is {item['publication_id']}"
        )
    scheduled = datetime.fromisoformat(str(item["scheduled_at"]))
    current = observed.astimezone(scheduled.tzinfo)
    if current < scheduled:
        raise ValueError(f"publication window does not open until {item['scheduled_at']}")
    if current >= scheduled + timedelta(minutes=WINDOW_MINUTES):
        raise ValueError(f"strict-next window expired: {item['publication_id']}")
    today = current.date().isoformat()
    verified_today = sum(
        1
        for entry in cast(dict[str, dict[str, Any]], ledger["entries"]).values()
        if entry.get("state") == "published"
        and entry.get("published_at_utc")
        and datetime.fromisoformat(str(entry["published_at_utc"])).astimezone(scheduled.tzinfo).date().isoformat()
        == today
    )
    if verified_today >= DAILY_LIMIT:
        raise ValueError(f"daily verified limit already used for {today}")
    return item


def _item(release: dict[str, Any], publication_id: str) -> dict[str, Any]:
    for item in cast(list[dict[str, Any]], release["items"]):
        if item.get("publication_id") == publication_id:
            return item
    raise ValueError(f"unknown Svodka New Year publication id: {publication_id}")


def media_proof(
    root: Path, release: dict[str, Any], item: dict[str, Any], expected: dict[str, Any] | None = None
) -> dict[str, Any]:
    _document, _render, article = build_document(root, release, item)
    override = _media_override(item)
    evidence: list[dict[str, Any]] = []
    if article.media:
        if override is None:
            raise ValueError("article media without reviewed media_override")
        expected_content_type = str(override["expected_mime"])
        reader = SvodkaNewYearMediaProofReader()
        try:
            for media in article.media:
                status, content_type, content = reader.fetch(media.uri)
                if status != 200 or content_type != expected_content_type or not content or len(content) > 10_000_000:
                    raise ValueError(
                        f"media proof failed: {media.media_id} "
                        f"(status={status}, content_type={content_type!r}, "
                        f"expected_content_type={expected_content_type!r}, content_length={len(content)})"
                    )
                signature_ok = (
                    content.startswith(b"\xff\xd8\xff")
                    if expected_content_type == "image/jpeg"
                    else content.startswith(b"\x89PNG\r\n\x1a\n")
                )
                if not signature_ok:
                    raise ValueError(f"media signature failed: {media.media_id}")
                evidence.append(
                    {
                        "media_id": media.media_id,
                        "url": media.uri,
                        "content_type": content_type,
                        "content_length": len(content),
                        "content_sha256": "sha256:" + hashlib.sha256(content).hexdigest(),
                    }
                )
        finally:
            reader.close()
    proof = {
        "schema_name": "video-channel-manager.svodka-new-year-media-proof",
        "schema_version": 1,
        "release_sha256": release_digest(release),
        "publication_id": item["publication_id"],
        "checked_at_utc": datetime.now(tz=UTC).isoformat(),
        "items": evidence,
        "provider_write_performed": False,
    }
    if expected is not None and expected.get("items") != proof["items"]:
        raise ValueError("media bytes changed after durable intent")
    return proof


def prepare(
    root: Path,
    release: dict[str, Any],
    ledger: dict[str, Any],
    publication_id: str,
    target_path: Path,
    proof_media: dict[str, Any],
    repository: str,
    sha: str,
    run_id: str,
    attempt: str,
    *,
    skip_expired: tuple[str, ...] = (),
) -> tuple[dict[str, Any], dict[str, Any]]:
    if attempt != "1" or not re.fullmatch(r"[1-9][0-9]*", run_id) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Svodka New Year dispatch requires a fresh run")
    item = select(release, ledger, publication_id, skip_expired=skip_expired)
    if item is None:
        raise ValueError("no eligible Svodka New Year publication")
    document, render, _article = build_document(root, release, item)
    target = _proof(target_path)
    _require_proof(target, document)
    if (
        repository != REPOSITORY
        or proof_media.get("release_sha256") != release_digest(release)
        or proof_media.get("publication_id") != item["publication_id"]
    ):
        raise ValueError("Svodka New Year intent inputs differ from exact release")
    intent = {
        "schema_name": "video-channel-manager.svodka-new-year-intent",
        "schema_version": 1,
        "release_sha256": release_digest(release),
        "publication_id": item["publication_id"],
        "dispatch_mode": "manual",
        "github_repository": repository,
        "github_sha": sha,
        "workflow_run_id": run_id,
        "workflow_run_attempt": attempt,
        "document_sha256": document.document_sha256,
        "render_sha256": render.render_sha256,
        "target_proof_sha256": _sha(target.model_dump(mode="json")),
        "media_proof": proof_media,
        "created_at_utc": datetime.now(tz=UTC).isoformat(),
        "expired_without_dispatch": list(skip_expired),
        "mutation_request_limit": 1,
        "automatic_retry_allowed": False,
        "blind_retry_allowed": False,
    }
    # Persist expiry and one new intent in the same serialized state commit.
    select(release, ledger, publication_id, skip_expired=skip_expired)
    for pid in skip_expired:
        ledger["entries"][pid] = _expired_row(ledger["entries"][pid])
    entry = cast(dict[str, dict[str, Any]], ledger["entries"])[str(item["publication_id"])]
    entry.update(
        {
            "state": "intent",
            "provider_effect": "impossible",
            "dispatch_mode": "manual",
            "workflow_run_id": run_id,
            "workflow_run_attempt": attempt,
            "document_sha256": document.document_sha256,
            "error": None,
        }
    )
    return intent, ledger


def send(
    root: Path,
    release: dict[str, Any],
    intent: dict[str, Any],
    target_path: Path,
    recheck: dict[str, Any],
    outcome_path: Path,
    token: str,
) -> TelegramRichProviderOutcome:
    if (
        intent.get("release_sha256") != release_digest(release)
        or intent.get("github_repository") != REPOSITORY
        or recheck.get("items") != cast(dict[str, Any], intent["media_proof"]).get("items")
    ):
        raise ValueError("Svodka New Year durable intent/media recheck mismatch")
    item = _item(release, str(intent["publication_id"]))
    document, render, _article = build_document(root, release, item)
    if document.document_sha256 != intent.get("document_sha256") or render.render_sha256 != intent.get("render_sha256"):
        raise ValueError("Svodka New Year document changed after durable intent")
    proof = _proof(target_path)
    _require_proof(proof, document)
    if _sha(proof.model_dump(mode="json")) != intent.get("target_proof_sha256"):
        raise ValueError("Svodka New Year target proof changed after durable intent")
    profile = load_channel_profile(_verify(root, cast(dict[str, Any], release["profile"])))
    scheduled = datetime.fromisoformat(item["scheduled_at"])
    current = datetime.now(tz=UTC)
    if not scheduled <= current < scheduled + timedelta(minutes=WINDOW_MINUTES):
        # The clock may cross a boundary during the final proof/media recheck.
        outcome = _base_outcome(
            document,
            proof,
            provider_effect="not_dispatched",
            provider_call_count=0,
            mutation_request_count=0,
            dispatch_phase="before_request",
            bot_identity_verification="not_checked",
            credential_bot_id=None,
            credential_bot_username=None,
            exact_target_binding_verified=True,
            error="outside publication window after durable intent",
            proves=("the approved publication window is closed", "no provider request was attempted"),
        )
        _write(outcome_path, outcome.model_dump(mode="json"))
        return outcome
    provider = HttpxTelegramRichMutationProvider(token=token)
    try:
        archived = publish_rich_once(
            document,
            proof,
            provider,
            _Archiver(outcome_path),
            profile=profile,
            state_mutation=None,
        )
    finally:
        provider.close()
    return archived.outcome


def apply_outcome(
    ledger: dict[str, Any], intent: dict[str, Any], outcome: TelegramRichProviderOutcome
) -> dict[str, Any]:
    updated = apply(ledger, intent, outcome)
    entry = cast(dict[str, dict[str, Any]], updated["entries"])[str(intent["publication_id"])]
    if entry.get("state") == "published":
        entry["published_at_utc"] = datetime.now(tz=UTC).isoformat()
    return updated


def _git_run(repo_root: Path, args: Sequence[str]) -> str:
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo_root), *args],
            text=True,
            capture_output=True,
            check=False,
            timeout=60,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"git command timed out ({' '.join(args)})") from exc
    if completed.returncode != 0:
        raise ValueError(f"git command failed ({' '.join(args)}): {completed.stderr.strip()}")
    return completed.stdout.strip()


def resolve_pre_send_absent(
    root: Path,
    release: dict[str, Any],
    ledger: dict[str, Any],
    intent: dict[str, Any],
    target_path: Path,
    *,
    expected_intent_sha: str,
    evidence_dir: Path,
    error: str,
    git_runner: Callable[[Path, Sequence[str]], str] = _git_run,
) -> tuple[TelegramRichProviderOutcome, dict[str, Any]]:
    if intent.get("release_sha256") != release_digest(release) or intent.get("github_repository") != REPOSITORY:
        raise ValueError("Svodka New Year pre-send intent differs from exact release")
    resolved_evidence = evidence_dir.resolve()
    state_root = Path(git_runner(resolved_evidence, ("rev-parse", "--show-toplevel"))).resolve()
    try:
        rel_evidence = resolved_evidence.relative_to(state_root).as_posix()
    except ValueError as exc:
        raise ValueError(f"evidence directory {resolved_evidence} is outside protected state {state_root}") from exc
    for forbidden in ("outcome.json", "media-recheck.json"):
        candidate = resolved_evidence / forbidden
        if candidate.exists() or candidate.is_symlink():
            raise ValueError(f"pre-send resolution refused: {forbidden} already exists at {resolved_evidence}")
    if git_runner(state_root, ("status", "--porcelain=v1", "--untracked-files=all")):
        raise ValueError("dirty protected state checkout; pre-send not_dispatched resolution refused")
    if git_runner(state_root, ("rev-parse", "HEAD")) != expected_intent_sha:
        raise ValueError("protected state HEAD differs from expected_intent_sha")
    committed_files = {
        line.strip()
        for line in git_runner(
            state_root, ("ls-tree", "-r", "--name-only", expected_intent_sha, "--", rel_evidence)
        ).splitlines()
        if line.strip()
    }
    expected_files = {
        f"{rel_evidence}/intent.json",
        f"{rel_evidence}/target-proof.json",
        f"{rel_evidence}/media-proof.json",
    }
    if committed_files != expected_files:
        raise ValueError(f"unexpected evidence files committed at {expected_intent_sha}: {sorted(committed_files)}")

    item = _item(release, str(intent["publication_id"]))
    document, render, _article = build_document(root, release, item)
    if document.document_sha256 != intent.get("document_sha256") or render.render_sha256 != intent.get("render_sha256"):
        raise ValueError("Svodka New Year document changed after durable intent")
    proof = _proof(target_path)
    _require_proof(proof, document)
    if _sha(proof.model_dump(mode="json")) != intent.get("target_proof_sha256"):
        raise ValueError("Svodka New Year target proof changed after durable intent")

    outcome = _base_outcome(
        document,
        proof,
        provider_effect="not_dispatched",
        provider_call_count=0,
        mutation_request_count=0,
        dispatch_phase="before_request",
        bot_identity_verification="not_checked",
        credential_bot_id=None,
        credential_bot_username=None,
        exact_target_binding_verified=True,
        error=error,
        proves=(
            "the exact immutable request document and expected response digests",
            "pre-send quality or media-recheck gate aborted before any Telegram request",
        ),
    )
    updated_ledger = apply_outcome(ledger, intent, outcome)
    return outcome, updated_ledger


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser()
    sub = root.add_subparsers(dest="cmd", required=True)
    for name in (
        "preview",
        "ensure-ledger",
        "select",
        "media-proof",
        "prepare",
        "send",
        "apply",
        "resolve-pre-send-absent",
        "status",
    ):
        p = sub.add_parser(name)
        p.add_argument("--release", type=Path, required=True)
        p.add_argument("--root", type=Path, default=Path("."))
        if name in {"ensure-ledger", "select", "prepare", "apply", "resolve-pre-send-absent", "status"}:
            p.add_argument("--ledger", type=Path, required=True)
        if name in {"select", "media-proof", "prepare"}:
            p.add_argument("--publication-id", required=True)
        if name in {"select", "prepare"}:
            p.add_argument("--skip-expired", default="", help="Exact ordered comma-separated expired publication IDs")
        if name == "media-proof":
            p.add_argument("--expected", type=Path)
            p.add_argument("--output", type=Path, required=True)
        if name == "prepare":
            p.add_argument("--target-proof", type=Path, required=True)
            p.add_argument("--media-proof", type=Path, required=True)
            p.add_argument("--github-repository", required=True)
            p.add_argument("--github-sha", required=True)
            p.add_argument("--run-id", required=True)
            p.add_argument("--run-attempt", required=True)
            p.add_argument("--intent-output", type=Path, required=True)
        if name == "send":
            p.add_argument("--intent", type=Path, required=True)
            p.add_argument("--target-proof", type=Path, required=True)
            p.add_argument("--media-recheck", type=Path, required=True)
            p.add_argument("--outcome", type=Path, required=True)
        if name == "apply":
            p.add_argument("--intent", type=Path, required=True)
            p.add_argument("--outcome", type=Path, required=True)
        if name == "resolve-pre-send-absent":
            p.add_argument("--intent", type=Path, required=True)
            p.add_argument("--target-proof", type=Path, required=True)
            p.add_argument("--outcome", type=Path, required=True)
            p.add_argument("--expected-intent-sha", required=True)
            p.add_argument("--evidence-dir", type=Path, required=True)
            p.add_argument(
                "--error",
                default="Pre-send reproof or media-recheck failed before Telegram mutation; no sendRichMessage request was dispatched.",
            )
    return root


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    release = load_release(args.release, args.root)
    if args.cmd == "preview":
        rendered = []
        for item in cast(list[dict[str, Any]], release["items"]):
            document, render, article = build_document(args.root, release, item)
            rendered.append(
                {
                    "sequence": item["sequence"],
                    "publication_id": item["publication_id"],
                    "scheduled_at": item["scheduled_at"],
                    "document_sha256": document.document_sha256,
                    "render_sha256": render.render_sha256,
                    "media_count": len(article.media),
                }
            )
        print(
            json.dumps(
                {
                    "release_id": RELEASE_ID,
                    "release_sha256": release_digest(release),
                    "items": rendered,
                    "provider_write_performed": False,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if args.cmd == "ensure-ledger":
        ledger = load_ledger(args.ledger, release, create=True)
        _write(args.ledger, ledger)
        print(
            json.dumps(
                {
                    "release_id": RELEASE_ID,
                    "release_sha256": release_digest(release),
                    "entries": len(cast(dict[str, Any], ledger["entries"])),
                }
            )
        )
        return 0
    # media-proof and send carry no --ledger argument; only load the ledger
    # for commands that bind one (regression: publish lane died here).
    ledger = {}
    if args.cmd not in {"media-proof", "send"}:
        ledger = load_ledger(args.ledger, release)
    if args.cmd == "status":
        counts: dict[str, int] = {}
        for entry in cast(dict[str, dict[str, Any]], ledger["entries"]).values():
            counts[str(entry["state"])] = counts.get(str(entry["state"]), 0) + 1
        print(json.dumps({"release_id": RELEASE_ID, "release_sha256": release_digest(release), "states": counts}))
        return 0
    skip_ids = tuple(args.skip_expired.split(",")) if getattr(args, "skip_expired", "") else ()
    if args.cmd == "select":
        selected_item = select(release, ledger, str(args.publication_id), skip_expired=skip_ids)
        print(
            json.dumps(
                {
                    "eligible": selected_item is not None,
                    "expired_without_dispatch": list(skip_ids),
                    "publication_id": args.publication_id if selected_item else None,
                    "dispatch_mode": "manual" if selected_item else None,
                }
            )
        )
        return 0
    if args.cmd == "media-proof":
        item = _item(release, str(args.publication_id))
        expected = _read(args.expected) if args.expected else None
        proof = media_proof(args.root, release, item, expected)
        _write(args.output, proof)
        print(
            json.dumps(
                {
                    "publication_id": item["publication_id"],
                    "media_items": len(proof["items"]),
                    "provider_write_performed": False,
                }
            )
        )
        return 0
    if args.cmd == "prepare":
        proof_media = _read(args.media_proof)
        intent, ledger = prepare(
            args.root,
            release,
            ledger,
            str(args.publication_id),
            args.target_proof,
            proof_media,
            str(args.github_repository),
            str(args.github_sha),
            str(args.run_id),
            str(args.run_attempt),
            skip_expired=skip_ids,
        )
        _write(args.intent_output, intent)
        _write(args.ledger, ledger)
        print(json.dumps({"publication_id": intent["publication_id"], "release_sha256": release_digest(release)}))
        return 0
    if args.cmd == "send":
        intent = _read(args.intent)
        recheck = _read(args.media_recheck)
        outcome = send(
            args.root,
            release,
            intent,
            args.target_proof,
            recheck,
            args.outcome,
            os.environ.get("SVODKA_TELEGRAM_BOT_TOKEN") or "",
        )
        print(json.dumps({"provider_effect": outcome.provider_effect, "message_id": outcome.message_id}))
        return 0 if outcome.provider_effect == "verified" else 4
    if args.cmd == "apply":
        intent = _read(args.intent)
        outcome = TelegramRichProviderOutcome.model_validate(_read(args.outcome))
        ledger = apply_outcome(ledger, intent, outcome)
        _write(args.ledger, ledger)
        print(
            json.dumps(
                {
                    "publication_id": intent["publication_id"],
                    "state": cast(dict[str, dict[str, Any]], ledger["entries"])[str(intent["publication_id"])]["state"],
                }
            )
        )
        return 0
    if args.cmd == "resolve-pre-send-absent":
        intent = _read(args.intent)
        outcome, updated_ledger = resolve_pre_send_absent(
            args.root,
            release,
            ledger,
            intent,
            args.target_proof,
            expected_intent_sha=str(args.expected_intent_sha),
            evidence_dir=args.evidence_dir,
            error=str(args.error),
        )
        args.outcome.parent.mkdir(parents=True, exist_ok=True)
        args.outcome.write_bytes(outcome.archive_bytes)
        _write(args.ledger, updated_ledger)
        print(
            json.dumps(
                {
                    "publication_id": intent["publication_id"],
                    "state": cast(dict[str, dict[str, Any]], updated_ledger["entries"])[str(intent["publication_id"])][
                        "state"
                    ],
                    "provider_effect": outcome.provider_effect,
                }
            )
        )
        return 0
    raise ValueError(f"unknown command: {args.cmd}")


if __name__ == "__main__":
    raise SystemExit(main())
