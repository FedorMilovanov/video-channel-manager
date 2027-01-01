"""Fail-closed successor primitives for the @lordchrist short quote lane.

This module implements the versioned building blocks required after the frozen
30-card ``quote-v6`` release reaches terminal completion (30/30 verified):

* Variable-size Format-A quote batches (1..100 items) without mutating the
  immutable 30-card ``TelegramQueue`` schema.
* Three non-overlapping Moscow quote slot windows (10:00, 15:00, 20:00 MSK) and
  a quote-specific daily cap of 3 across combined predecessor and successor
  ledgers, leaving the generic ``telegram_state.daily_slot_closed_reason``
  cap (2/day for rich articles) untouched.
* Predecessor terminality verification (zero pending/dispatching/unknown/failed
  entries) before a successor ledger can be authorized.
* Strict Format-A HTML/plain-text/UTF-16 validation and byte-bound W27 intake
  verification.
* Versioned admission: V1 checks independent GitHub review and rejects the
  legacy PR #1148 grant; V2 validates recorded upstream acceptance without a
  repeated in-sender vote, relying on the caller to establish provenance.

Nothing in this module performs provider writes or authorizes publication.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import html
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, model_validator

from video_channel_manager.telegram_evidence import unique_json_object
from video_channel_manager.telegram_models import (
    CHANNEL_USERNAME,
    MAX_TELEGRAM_TEXT_LENGTH,
    PUBLICATION_TIMEZONE,
    SHA256_PATTERN,
    DispatchMode,
    LedgerEntry,
    ScheduledSlot,
    TelegramLedger,
    TelegramQueue,
)
from video_channel_manager.telegram_state import publication_local_date, utc_now

LEGACY_QUOTE_V6_RELEASE_ID = "lordchrist-quote-v6-20261106"
LEGACY_PUBLISH_FIRST_PR_NUMBER = 1148
LEGACY_PUBLISH_FIRST_COMMENT_ID = 7287596085
MAX_DAILY_QUOTES = 3
MAX_PREPARE_AGE_MINUTES = 15
FORMAT_A_TAG = "А"
# Numeric successor versions start at 7; v10 and later must not be rejected.
QUOTE_BATCH_RELEASE_ID_PATTERN = r"^lordchrist-quote-v(?:[7-9]|[1-9][0-9]+)-[a-z0-9-]+$"

# Batch-only Moscow windows are deliberately short: a delayed scheduled run
# cannot turn a 20:00 quote into a late-night post. Boundaries are half-open.
QUOTE_SLOT_WINDOWS: dict[ScheduledSlot, tuple[time, time]] = {
    "morning": (time(10, 0), time(11, 0)),
    "midday": (time(15, 0), time(16, 0)),
    "evening": (time(20, 0), time(21, 0)),
}
# Both attempts are bound to the SAME slot, calendar, writer lock and durable
# no-replay state. A fallback is not permission to send a missed earlier slot.
QUOTE_SLOT_CRONS: dict[ScheduledSlot, frozenset[str]] = {
    "morning": frozenset({"0 7 * * *", "23 7 * * *"}),
    "midday": frozenset({"0 12 * * *", "23 12 * * *"}),
    "evening": frozenset({"0 17 * * *", "23 17 * * *"}),
}
# Delayed regular ticks evaluate the currently open, reviewed card. Additional
# probes for long scheduler lag are narrower and cannot cross into another slot.
BATCH_WINDOW_PROBES: dict[str, ScheduledSlot] = {
    "31 23 * * *": "morning",
    "19 0 * * *": "morning",
    "31 9 * * *": "evening",
    "47 10 * * *": "evening",
}
CANONICAL_BATCH_SCHEDULE_CRONS: frozenset[str] = frozenset().union(
    *QUOTE_SLOT_CRONS.values(),
    {"7 1 * * *", "37 3 * * *", "13 5 * * *", "0 10 * * *"},
    BATCH_WINDOW_PROBES,
)


def batch_trigger_matches(trigger: str | None, slot: ScheduledSlot) -> bool:
    """Check provenance and scope only. The live calendar and state still decide eligibility."""
    return (
        trigger is not None
        and trigger in CANONICAL_BATCH_SCHEDULE_CRONS
        and BATCH_WINDOW_PROBES.get(trigger, slot) == slot
    )


_SLOT_ORDER: tuple[ScheduledSlot, ...] = ("morning", "midday", "evening")
_HEX40 = re.compile(r"^[0-9a-f]{40}$")
_TAG_LINE_RE = re.compile(r"^#[А-Яа-яЁёA-Za-z][А-Яа-яЁёA-Za-z0-9_]*(?: +#[А-Яа-яЁёA-Za-z][А-Яа-яЁёA-Za-z0-9_]*)*$")
_INLINE_TAG_SPLIT_RE = re.compile(r"(</?(?:b|i)>)")
_GITHUB_API_PREFIX = "https://api.github.com/repos/FedorMilovanov/video-channel-manager/"

GitHubGet = Callable[[str, str], Any]


class QuoteBatchAdmissionError(ValueError):
    """Raised when a quote-batch candidate fails an admission or rights gate."""


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_prefixed(raw: str | bytes) -> str:
    data = raw.encode("utf-8") if isinstance(raw, str) else raw
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _normalize_text(value: str) -> str:
    return " ".join(value.casefold().split())


def _zone(timezone_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"unknown publication timezone: {timezone_name}") from exc


def _require_aware(value: datetime, label: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{label} must be timezone-aware")
    return value


def quote_slot_window(
    day: date,
    slot: ScheduledSlot,
    *,
    publication_timezone: str = PUBLICATION_TIMEZONE,
) -> tuple[datetime, datetime]:
    """Return the exact half-open ``[start, end)`` window for one Moscow quote slot."""
    start_time, end_time = QUOTE_SLOT_WINDOWS[slot]
    zone = _zone(publication_timezone)
    return (
        datetime.combine(day, start_time, tzinfo=zone),
        datetime.combine(day, end_time, tzinfo=zone),
    )


def resolve_quote_slot(
    now: datetime,
    *,
    publication_timezone: str = PUBLICATION_TIMEZONE,
) -> ScheduledSlot | None:
    """Map an aware timestamp to its unique non-overlapping Moscow quote slot."""
    local = _require_aware(now, "timestamp").astimezone(_zone(publication_timezone))
    for slot in _SLOT_ORDER:
        start, end = quote_slot_window(local.date(), slot, publication_timezone=publication_timezone)
        if start <= local < end:
            return slot
    return None


@dataclass(frozen=True)
class FormatARenderResult:
    plain_text: str
    utf16_length: int
    body_text: str
    attribution_line: str
    hashtags: str
    uses_blockquote: bool


def validate_format_a_html(html_text: str) -> FormatARenderResult:
    """Validate Format-A short-quote HTML under QUOTE_SHORT_LANE_STANDARD.

    One-paragraph quotes must be plain text (optional ``<b>``/``<i>``);
    multi-paragraph quotes must use exactly one outer ``<blockquote>...</blockquote>``.
    Attribution must be italic, start with ``— ``, and sit outside the quote
    with exactly one blank line before it and one before the hashtag footer.
    """
    if not isinstance(html_text, str) or not html_text.strip():
        raise ValueError("Format-A HTML must be a non-empty string")
    if "\r" in html_text or "\u2060" in html_text or "\u200b" in html_text:
        raise ValueError("Format-A HTML must use LF newlines without invisible spacer characters")

    body_html, sep, after_attr = html_text.rpartition("\n\n<i>")
    if not sep or not body_html:
        raise ValueError("Format-A HTML must separate body and italic attribution with '\\n\\n<i>'")

    attr_html, footer_sep, hashtags = after_attr.partition("</i>\n\n")
    if not footer_sep:
        raise ValueError("Format-A HTML must separate italic attribution and hashtags with '</i>\\n\\n'")
    if "<" in attr_html or ">" in attr_html:
        raise ValueError("Format-A attribution must not contain nested tags or raw angle brackets")
    attribution_line = html.unescape(attr_html)
    if "\n" in attribution_line or not attribution_line.startswith("— ") or len(attribution_line) < 5:
        raise ValueError("Format-A attribution must be a single line beginning with '— '")

    if not hashtags or "\n" in hashtags or "<" in hashtags or ">" in hashtags or not _TAG_LINE_RE.fullmatch(hashtags):
        raise ValueError("Format-A hashtags must be one clean line of CamelCase '#Tag' entries with no afterword")

    uses_blockquote = False
    inner_body = body_html
    if body_html.startswith("<blockquote>") and body_html.endswith("</blockquote>"):
        uses_blockquote = True
        inner_body = body_html[len("<blockquote>") : -len("</blockquote>")]
        if "blockquote" in inner_body:
            raise ValueError("Format-A HTML must contain at most one outer blockquote")
    elif "blockquote" in body_html:
        raise ValueError("Format-A blockquote must wrap the entire author body and nothing outside it")

    if ("\n\n" in inner_body) and not uses_blockquote:
        raise ValueError("multi-paragraph Format-A quotes must use one outer <blockquote>")
    if ("\n\n" not in inner_body) and uses_blockquote:
        raise ValueError("single-paragraph Format-A quotes must not wrap text in <blockquote>")

    plain_parts: list[str] = []
    stack: list[str] = []
    for token in _INLINE_TAG_SPLIT_RE.split(inner_body):
        if not token:
            continue
        if token in {"<b>", "<i>"}:
            stack.append(token[1])
        elif token in {"</b>", "</i>"}:
            tag = token[2]
            if not stack or stack[-1] != tag:
                raise ValueError(f"unbalanced closing tag in Format-A body: {token}")
            stack.pop()
        else:
            if "<" in token or ">" in token:
                raise ValueError("unsupported tag or unescaped angle bracket in Format-A body")
            plain_parts.append(html.unescape(token))
    if stack:
        raise ValueError(f"unclosed tag in Format-A body: <{stack[-1]}>")

    body_text = "".join(plain_parts)
    if not body_text.strip():
        raise ValueError("Format-A quote body must not be empty")

    plain_text = f"{body_text}\n\n{attribution_line}\n\n{hashtags}"
    utf16_len = len(plain_text.encode("utf-16-le")) // 2
    if utf16_len > MAX_TELEGRAM_TEXT_LENGTH:
        raise ValueError(f"Format-A rendered text exceeds Telegram limit ({utf16_len} > {MAX_TELEGRAM_TEXT_LENGTH})")

    return FormatARenderResult(
        plain_text=plain_text,
        utf16_length=utf16_len,
        body_text=body_text,
        attribution_line=attribution_line,
        hashtags=hashtags,
        uses_blockquote=uses_blockquote,
    )


class QuoteBatchPost(BaseModel):
    """One Format-A short-quote item in a variable-size successor batch."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    publication_id: str = Field(pattern=r"^lordchrist-[a-z0-9][a-z0-9-]{4,100}$")
    research_id: str = Field(pattern=r"^A[0-9]{2,3}$")
    sequence: int = Field(ge=1, le=100, strict=True)
    author: str = Field(min_length=2, max_length=120)
    work: str = Field(min_length=2, max_length=240)
    source_url: str = Field(pattern=r"^https://")
    source_span_sha256: str = Field(pattern=SHA256_PATTERN)
    translation_sha256: str = Field(pattern=SHA256_PATTERN)
    html_text: str = Field(min_length=20, max_length=MAX_TELEGRAM_TEXT_LENGTH * 2)
    preview_html_sha256: str = Field(pattern=SHA256_PATTERN)
    format_code: Literal["А"] = "А"

    @model_validator(mode="after")
    def validate_payload(self) -> QuoteBatchPost:
        if sha256_prefixed(self.html_text) != self.preview_html_sha256:
            raise ValueError(f"preview_html_sha256 mismatch for {self.publication_id}")
        rendered = validate_format_a_html(self.html_text)
        if sha256_prefixed(rendered.body_text) != self.translation_sha256:
            raise ValueError(f"rendered quote does not match translation for {self.publication_id}")
        if not rendered.attribution_line.startswith(f"— {self.author},") or self.work not in rendered.attribution_line:
            raise ValueError(f"rendered attribution does not match source for {self.publication_id}")
        return self

    @property
    def payload_sha256(self) -> str:
        rendered = validate_format_a_html(self.html_text)
        return sha256_prefixed(
            _canonical_json(
                {
                    "format": self.format_code,
                    "research_id": self.research_id,
                    "author": self.author,
                    "work": self.work,
                    "source_url": self.source_url,
                    "html_text": self.html_text,
                    "plain_text": rendered.plain_text,
                    "preview_html_sha256": self.preview_html_sha256,
                    "publication_id": self.publication_id,
                    "source_span_sha256": self.source_span_sha256,
                    "translation_sha256": self.translation_sha256,
                }
            )
        )


class QuoteBatchQueue(BaseModel):
    """Variable-size (1..100) provider-inert successor batch for @lordchrist quotes."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.lordchrist-quote-batch-queue"]
    schema_version: Literal[1]
    release_id: str = Field(pattern=QUOTE_BATCH_RELEASE_ID_PATTERN)
    project_key: Literal["lord-god-strength"] = "lord-god-strength"
    channel_username: Literal["@lordchrist"] = "@lordchrist"
    predecessor_queue_digest: str = Field(pattern=SHA256_PATTERN)
    predecessor_ledger_sha256: str = Field(pattern=SHA256_PATTERN)
    release_state: Literal["provider_inert_candidate"] = "provider_inert_candidate"
    provider_writes_authorized: Literal[False] = False
    posts: tuple[QuoteBatchPost, ...]

    @model_validator(mode="after")
    def validate_batch(self) -> QuoteBatchQueue:
        if not 1 <= len(self.posts) <= 100:
            raise ValueError("quote batch must contain between 1 and 100 posts")
        sequences = [post.sequence for post in self.posts]
        if sequences != list(range(1, len(self.posts) + 1)):
            raise ValueError("quote batch sequences must be contiguous starting at 1")
        if len({post.publication_id for post in self.posts}) != len(self.posts):
            raise ValueError("duplicate publication_id in quote batch")
        if len({post.research_id for post in self.posts}) != len(self.posts):
            raise ValueError("duplicate research_id in quote batch")
        if len({post.source_span_sha256 for post in self.posts}) != len(self.posts):
            raise ValueError("duplicate source_span_sha256 in quote batch")
        if len({post.translation_sha256 for post in self.posts}) != len(self.posts):
            raise ValueError("duplicate translation_sha256 in quote batch")
        return self

    @property
    def digest(self) -> str:
        payload = {
            "channel_username": self.channel_username,
            "posts": [
                {
                    "payload_sha256": post.payload_sha256,
                    "publication_id": post.publication_id,
                    "research_id": post.research_id,
                    "sequence": post.sequence,
                    "source_span_sha256": post.source_span_sha256,
                    "translation_sha256": post.translation_sha256,
                }
                for post in self.posts
            ],
            "predecessor_ledger_sha256": self.predecessor_ledger_sha256,
            "predecessor_queue_digest": self.predecessor_queue_digest,
            "project_key": self.project_key,
            "release_id": self.release_id,
            "schema_name": self.schema_name,
            "schema_version": self.schema_version,
        }
        return sha256_prefixed(_canonical_json(payload))


class QuoteBatchLedger(BaseModel):
    """Durable ledger structure for a variable-size quote successor release."""

    model_config = ConfigDict(extra="forbid")

    schema_name: Literal["video-channel-manager.telegram-quote-batch-ledger"]
    schema_version: Literal[1]
    release_id: str = Field(pattern=QUOTE_BATCH_RELEASE_ID_PATTERN)
    project_key: Literal["lord-god-strength"] = "lord-god-strength"
    channel_username: Literal["@lordchrist"] = "@lordchrist"
    predecessor_queue_digest: str = Field(pattern=SHA256_PATTERN)
    predecessor_ledger_sha256: str = Field(pattern=SHA256_PATTERN)
    queue_digest: str = Field(pattern=SHA256_PATTERN)
    entries: dict[str, LedgerEntry]

    @model_validator(mode="after")
    def validate_entries(self) -> QuoteBatchLedger:
        if not 1 <= len(self.entries) <= 100:
            raise ValueError("quote batch ledger must cover 1..100 entries")
        intent_ids: set[str] = set()
        message_ids: set[int] = set()
        for key, entry in self.entries.items():
            if key != entry.publication_id:
                raise ValueError(f"quote batch ledger key {key} mismatches entry id {entry.publication_id}")
            if entry.intent_id is not None:
                if entry.intent_id in intent_ids:
                    raise ValueError("duplicate quote batch intent_id")
                intent_ids.add(entry.intent_id)
            if entry.message_id is not None:
                if entry.message_id in message_ids:
                    raise ValueError("duplicate quote batch message_id")
                message_ids.add(entry.message_id)
        return self


@dataclass(frozen=True)
class PredecessorTerminalProof:
    predecessor_queue_digest: str
    predecessor_ledger_sha256: str
    published_count: int
    skipped_count: int


def verify_predecessor_terminal(
    predecessor_queue: TelegramQueue | QuoteBatchQueue | Any,
    predecessor_ledger: TelegramLedger | QuoteBatchLedger,
    *,
    raw_ledger_bytes: bytes | None = None,
) -> PredecessorTerminalProof:
    """Prove every predecessor item is durably terminal with zero unresolved effects."""
    expected_digest = predecessor_queue.digest
    if isinstance(predecessor_queue, QuoteBatchQueue):
        if not isinstance(predecessor_ledger, QuoteBatchLedger):
            raise ValueError("batch predecessor requires a batch ledger")
        if (
            predecessor_ledger.release_id != predecessor_queue.release_id
            or predecessor_ledger.predecessor_queue_digest != predecessor_queue.predecessor_queue_digest
            or predecessor_ledger.predecessor_ledger_sha256 != predecessor_queue.predecessor_ledger_sha256
        ):
            raise ValueError("batch predecessor ledger identity or upstream binding differs from queue")
    elif isinstance(predecessor_ledger, QuoteBatchLedger):
        raise ValueError("legacy predecessor requires a legacy ledger")
    if predecessor_ledger.queue_digest != expected_digest:
        raise ValueError("predecessor ledger queue_digest differs from predecessor queue")
    if raw_ledger_bytes is not None:
        try:
            raw_data = json.loads(raw_ledger_bytes, object_pairs_hook=unique_json_object)
            parsed = type(predecessor_ledger).model_validate(raw_data)
        except (ValueError, TypeError) as exc:
            raise ValueError("invalid predecessor ledger bytes") from exc
        if parsed != predecessor_ledger:
            raise ValueError("predecessor ledger bytes do not match validated ledger")
    queue_ids = {post.publication_id for post in predecessor_queue.posts}
    ledger_ids = set(predecessor_ledger.entries)
    if queue_ids != ledger_ids:
        raise ValueError("predecessor ledger publication coverage differs from predecessor queue")

    published_count = 0
    skipped_count = 0
    posts_by_id = {post.publication_id: post for post in predecessor_queue.posts}
    for publication_id in sorted(queue_ids):
        entry = predecessor_ledger.entries[publication_id]
        if entry.payload_sha256 != posts_by_id[publication_id].payload_sha256:
            raise ValueError(f"predecessor payload differs from queue: {publication_id}")
        if entry.state == "published":
            if (
                entry.provider_effect != "verified"
                or entry.message_id is None
                or entry.message_id <= 0
                or entry.published_at_utc is None
            ):
                raise ValueError(f"predecessor published entry is not fully verified: {publication_id}")
            _require_aware(entry.published_at_utc, f"published_at_utc for {publication_id}")
            published_count += 1
        elif entry.state == "skipped":
            if entry.provider_effect != "impossible" or entry.message_id is not None:
                raise ValueError(f"predecessor skipped entry is not proven impossible: {publication_id}")
            skipped_count += 1
        else:
            raise ValueError(
                f"predecessor is not terminal: {publication_id} in state {entry.state}/{entry.provider_effect}"
            )

    digest_bytes = (
        raw_ledger_bytes
        if raw_ledger_bytes is not None
        else predecessor_ledger.model_dump_json(indent=2).encode("utf-8")
    )
    return PredecessorTerminalProof(
        predecessor_queue_digest=expected_digest,
        predecessor_ledger_sha256=sha256_prefixed(digest_bytes),
        published_count=published_count,
        skipped_count=skipped_count,
    )


def _extract_quote_source_fingerprints(queue: Any) -> tuple[set[str], set[str]]:
    """Collect exact source-span and Russian-translation SHA-256 digests from a quote queue."""
    source_hashes: set[str] = set()
    translation_hashes: set[str] = set()
    for post in queue.posts:
        source_hash: Any
        translation_hash: Any
        if isinstance(post, QuoteBatchPost):
            source_hash = post.source_span_sha256
            translation_hash = post.translation_sha256
        else:
            source = getattr(post, "source", None)
            source_hash = getattr(source, "original_english_span_sha256", None)
            translation_hash = getattr(source, "original_ru_quote_sha256", None)
        if not isinstance(source_hash, str) or not isinstance(translation_hash, str):
            raise ValueError("predecessor source fingerprints are unavailable")
        source_hashes.add(source_hash)
        translation_hashes.add(translation_hash)
    return source_hashes, translation_hashes


@dataclass(frozen=True)
class QuoteChainNoReplayProof:
    """Transitive no-replay proof across all upstream quote releases."""

    ancestor_proofs: tuple[PredecessorTerminalProof, ...]
    checked_publications: int
    checked_source_hashes: int
    checked_translation_hashes: int
    checked_message_ids: int
    checked_intent_ids: int


def verify_quote_chain_no_replay(
    queue: QuoteBatchQueue,
    ledger: QuoteBatchLedger,
    *,
    ancestors: Sequence[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]],
    require_verified_publications: Sequence[str] = (),
) -> QuoteChainNoReplayProof:
    """Verify transitive chain linkage and no-replay across every upstream release.

    Unlike ``preview_batch_next`` (which inspects only the immediate predecessor),
    this guard validates the full ordered chain (e.g. ``v6 -> v7 -> v8``), catches
    older duplicates even when given a fresh ``publication_id``, and can require
    specific upstream publications to hold verified ``published`` receipts rather
    than terminal ``skipped`` placeholders.
    """
    queue = QuoteBatchQueue.model_validate(queue.model_dump(mode="json"))
    ledger = QuoteBatchLedger.model_validate(ledger.model_dump(mode="json"))
    if not ancestors:
        raise ValueError("at least one upstream ancestor is required")
    if isinstance(ancestors[0][0], QuoteBatchQueue) or isinstance(ancestors[0][1], QuoteBatchLedger):
        raise ValueError("upstream quote chain must start at the root legacy release")
    if ledger.release_id != queue.release_id or ledger.queue_digest != queue.digest:
        raise ValueError("batch ledger does not match the exact release and queue")
    if set(ledger.entries) != {post.publication_id for post in queue.posts}:
        raise ValueError("batch ledger does not cover the exact queue")

    ancestor_proofs: list[PredecessorTerminalProof] = []
    seen_ids: set[str] = set()
    seen_research_ids: set[str] = set()
    seen_source_hashes: set[str] = set()
    seen_translation_hashes: set[str] = set()
    seen_message_ids: set[int] = set()
    seen_intent_ids: set[str] = set()
    verified_publications: set[str] = set()

    for ancestor_queue, ancestor_ledger, ancestor_bytes in ancestors:
        proof = verify_predecessor_terminal(ancestor_queue, ancestor_ledger, raw_ledger_bytes=ancestor_bytes)
        if ancestor_proofs and isinstance(ancestor_queue, QuoteBatchQueue):
            prior = ancestor_proofs[-1]
            if (
                ancestor_queue.predecessor_queue_digest != prior.predecessor_queue_digest
                or ancestor_queue.predecessor_ledger_sha256 != prior.predecessor_ledger_sha256
            ):
                raise ValueError("upstream quote chain linkage is broken")
        if ancestor_proofs and isinstance(ancestor_ledger, QuoteBatchLedger):
            prior = ancestor_proofs[-1]
            if (
                ancestor_ledger.predecessor_queue_digest != prior.predecessor_queue_digest
                or ancestor_ledger.predecessor_ledger_sha256 != prior.predecessor_ledger_sha256
            ):
                raise ValueError("upstream quote ledger linkage is broken")
        src_hashes, ru_hashes = _extract_quote_source_fingerprints(ancestor_queue)
        if src_hashes & seen_source_hashes or ru_hashes & seen_translation_hashes:
            raise ValueError("upstream quote chain contains duplicate content fingerprints")
        if isinstance(ancestor_queue, QuoteBatchQueue):
            batch_rids = {post.research_id for post in ancestor_queue.posts}
            if batch_rids & seen_research_ids:
                raise ValueError("upstream quote chain repeats a research id")
            seen_research_ids.update(batch_rids)
        if set(ancestor_ledger.entries) & seen_ids:
            raise ValueError("upstream quote chain repeats a publication id")
        for pub_id, entry in ancestor_ledger.entries.items():
            if entry.state == "published" and entry.provider_effect == "verified" and entry.message_id is not None:
                verified_publications.add(pub_id)
            if entry.message_id is not None:
                if entry.message_id in seen_message_ids:
                    raise ValueError("upstream quote chain repeats a message id")
                seen_message_ids.add(entry.message_id)
            if entry.intent_id is not None:
                if entry.intent_id in seen_intent_ids:
                    raise ValueError("upstream quote chain repeats an intent id")
                seen_intent_ids.add(entry.intent_id)
        seen_ids.update(ancestor_ledger.entries)
        seen_source_hashes.update(src_hashes)
        seen_translation_hashes.update(ru_hashes)
        ancestor_proofs.append(proof)

    immediate = ancestor_proofs[-1]
    if (
        queue.predecessor_queue_digest != immediate.predecessor_queue_digest
        or queue.predecessor_ledger_sha256 != immediate.predecessor_ledger_sha256
        or ledger.predecessor_queue_digest != immediate.predecessor_queue_digest
        or ledger.predecessor_ledger_sha256 != immediate.predecessor_ledger_sha256
    ):
        raise ValueError("batch predecessor binding is stale or inconsistent")

    for required_id in require_verified_publications:
        if required_id not in verified_publications:
            raise ValueError(f"required upstream publication lacks a verified receipt: {required_id}")

    for post in queue.posts:
        entry = ledger.entries[post.publication_id]
        if entry.payload_sha256 != post.payload_sha256:
            raise ValueError(f"batch ledger payload differs for {post.publication_id}")
        if (
            post.publication_id in seen_ids
            or post.research_id in seen_research_ids
            or post.source_span_sha256 in seen_source_hashes
            or post.translation_sha256 in seen_translation_hashes
        ):
            raise ValueError(f"batch candidate duplicates upstream archive: {post.publication_id}")
        if entry.message_id is not None and entry.message_id in seen_message_ids:
            raise ValueError("batch receipt repeats an upstream message id")
        if entry.intent_id is not None and entry.intent_id in seen_intent_ids:
            raise ValueError("batch receipt repeats an upstream intent id")

    return QuoteChainNoReplayProof(
        ancestor_proofs=tuple(ancestor_proofs),
        checked_publications=len(seen_ids),
        checked_source_hashes=len(seen_source_hashes),
        checked_translation_hashes=len(seen_translation_hashes),
        checked_message_ids=len(seen_message_ids),
        checked_intent_ids=len(seen_intent_ids),
    )


def quote_daily_slot_closed_reason(
    ledgers: Sequence[TelegramLedger | QuoteBatchLedger],
    *,
    mode: DispatchMode,
    scheduled_slot: ScheduledSlot | None = None,
    publication_timezone: str = PUBLICATION_TIMEZONE,
    now: datetime | None = None,
    max_daily_quotes: int = MAX_DAILY_QUOTES,
    predecessor_queue: Any = None,
    predecessor_ledger_bytes: bytes | None = None,
) -> str | None:
    """Enforce the quote-specific 3/day budget across combined legacy+successor ledgers.

    This is a budget diagnostic, not publication or content authorization.
    Unlike ``telegram_state.daily_slot_closed_reason`` (which stays capped at 2/day
    for generic/rich-article callers), this guard aggregates verified quote receipts
    across both the terminal predecessor ledger and any active successor ledger so
    transition days never exceed the owner's 2–3/day quote cap.
    """
    if not ledgers:
        raise ValueError("at least one quote ledger is required for daily budget enforcement")
    if predecessor_queue is None or predecessor_ledger_bytes is None:
        raise ValueError("exact predecessor queue and ledger bytes required")
    predecessor_obj: TelegramLedger | QuoteBatchLedger
    if isinstance(predecessor_queue, QuoteBatchQueue):
        predecessors = [
            ledger
            for ledger in ledgers
            if isinstance(ledger, QuoteBatchLedger) and ledger.queue_digest == predecessor_queue.digest
        ]
        if len(predecessors) != 1:
            raise ValueError("exactly one predecessor ledger is required")
        predecessor_obj = predecessors[0]
        successors = [ledger for ledger in ledgers if ledger is not predecessor_obj]
    else:
        legacy_predecessors = [ledger for ledger in ledgers if isinstance(ledger, TelegramLedger)]
        if len(legacy_predecessors) != 1:
            raise ValueError("exactly one predecessor ledger is required")
        predecessor_obj = legacy_predecessors[0]
        successors = [ledger for ledger in ledgers if ledger is not predecessor_obj]
    seen_digests: set[str] = set()
    for daily_ledger in ledgers:
        if daily_ledger.queue_digest in seen_digests:
            raise ValueError("duplicate ledger in daily budget calculation")
        seen_digests.add(daily_ledger.queue_digest)
    if (
        isinstance(predecessor_queue, QuoteBatchQueue)
        and sum(isinstance(ledger, TelegramLedger) for ledger in ledgers) > 1
    ):
        raise ValueError("at most one root legacy ledger is permitted in chained daily budget calculation")
    proof = verify_predecessor_terminal(predecessor_queue, predecessor_obj, raw_ledger_bytes=predecessor_ledger_bytes)
    for ledger in successors:
        if isinstance(ledger, QuoteBatchLedger) and (
            ledger.predecessor_queue_digest != proof.predecessor_queue_digest
            or ledger.predecessor_ledger_sha256 != proof.predecessor_ledger_sha256
        ):
            raise ValueError("successor ledger is not bound to exact predecessor snapshot")
    return _quote_budget_after_validation(
        ledgers,
        mode=mode,
        scheduled_slot=scheduled_slot,
        publication_timezone=publication_timezone,
        now=now,
        max_daily_quotes=max_daily_quotes,
    )


def _quote_budget_after_validation(
    ledgers: Sequence[TelegramLedger | QuoteBatchLedger],
    *,
    mode: DispatchMode,
    scheduled_slot: ScheduledSlot | None,
    publication_timezone: str,
    now: datetime | None,
    max_daily_quotes: int,
) -> str | None:
    """Calculate budget only after caller has proved the exact ledger chain."""
    if type(max_daily_quotes) is not int or not 1 <= max_daily_quotes <= MAX_DAILY_QUOTES:
        raise ValueError(f"max_daily_quotes must be an integer between 1 and {MAX_DAILY_QUOTES}")
    current = _require_aware(now or utc_now(), "now")
    if mode == "manual" and scheduled_slot is not None:
        raise ValueError("manual quote execution cannot carry a scheduled slot")
    if mode == "scheduled" and scheduled_slot is None:
        raise ValueError("scheduled quote execution requires an explicit slot")

    # Any unresolved provider effect across ANY quote ledger blocks the entire lane.
    for ledger in ledgers:
        for entry in ledger.entries.values():
            if entry.state in {"dispatching", "unknown"} or entry.provider_effect == "may_exist":
                return f"unresolved provider effect blocks quote lane: {entry.publication_id} ({entry.state}/{entry.provider_effect})"

    today = publication_local_date(current, publication_timezone)
    published_today: list[LedgerEntry] = []
    for ledger in ledgers:
        for entry in ledger.entries.values():
            if (
                entry.state == "published"
                and entry.provider_effect == "verified"
                and entry.published_at_utc is not None
                and publication_local_date(entry.published_at_utc, publication_timezone) == today
            ):
                published_today.append(entry)

    if mode == "manual":
        if published_today:
            return f"one quote publication is already verified for {today.isoformat()}"
        return None

    manual_today = [entry for entry in published_today if entry.dispatch_mode == "manual"]
    if manual_today:
        return (
            f"manual quote publication already verified for {today.isoformat()}; scheduled slots are closed for the day"
        )
    legacy_scheduled_today = [
        entry for entry in published_today if entry.dispatch_mode == "scheduled" and entry.scheduled_slot is None
    ]
    if legacy_scheduled_today:
        return f"legacy scheduled quote publication already verified for {today.isoformat()}; transition day is closed"
    if len(published_today) >= max_daily_quotes:
        return f"{max_daily_quotes} quote publications are already verified for {today.isoformat()}"
    same_slot = [
        entry
        for entry in published_today
        if entry.dispatch_mode == "scheduled" and entry.scheduled_slot == scheduled_slot
    ]
    if same_slot:
        return f"scheduled quote slot {scheduled_slot} is already verified for {today.isoformat()}"
    return None


class QuoteBatchCalendarSlot(BaseModel):
    """One exact planned post; this record does not authorize a provider write."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    scheduled_on: date
    slot: ScheduledSlot
    publication_id: str


class QuoteBatchCalendar(BaseModel):
    """Structural plan: 2–3/day; unproved partial midday boundaries are draft-only."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.lordchrist-quote-batch-calendar"]
    schema_version: Literal[1]
    release_id: str
    queue_digest: str = Field(pattern=SHA256_PATTERN)
    slots: tuple[QuoteBatchCalendarSlot, ...]

    @model_validator(mode="after")
    def validate_slots(self) -> QuoteBatchCalendar:
        if not 1 <= len(self.slots) <= 100:
            raise ValueError("calendar must contain 1..100 slots")
        if len({slot.publication_id for slot in self.slots}) != len(self.slots):
            raise ValueError("calendar repeats a publication")
        keys = [(slot.scheduled_on, _SLOT_ORDER.index(slot.slot)) for slot in self.slots]
        if keys != sorted(set(keys)):
            raise ValueError("calendar slots must be unique and in chronological order")
        days = {slot.scheduled_on for slot in self.slots}
        first_day, last_day = min(days), max(days)
        for day in days:
            slots = {slot.slot for slot in self.slots if slot.scheduled_on == day}
            full_day = slots in ({"morning", "evening"}, {"morning", "midday", "evening"})
            partial_start = day == first_day and slots in ({"morning"}, {"evening"}, {"midday", "evening"})
            partial_end = day == last_day and slots in ({"morning"}, {"evening"}, {"morning", "midday"})
            if not (full_day or partial_start or partial_end):
                raise ValueError(
                    "planned days require morning and evening, optional midday, or a structurally valid boundary shape"
                )
        return self


def validate_batch_calendar(calendar: QuoteBatchCalendar, queue: QuoteBatchQueue) -> None:
    """Bind all planned slots in chronological order to the exact queue."""
    calendar = QuoteBatchCalendar.model_validate(calendar.model_dump(mode="json"))
    queue = QuoteBatchQueue.model_validate(queue.model_dump(mode="json"))
    if calendar.release_id != queue.release_id or calendar.queue_digest != queue.digest:
        raise ValueError("calendar differs from exact batch release or queue")
    if [slot.publication_id for slot in calendar.slots] != [post.publication_id for post in queue.posts]:
        raise ValueError("calendar must cover the exact batch in queue order")


def preview_quote_batch_append(
    old_queue: QuoteBatchQueue,
    old_calendar: QuoteBatchCalendar,
    old_ledger: QuoteBatchLedger,
    new_queue: QuoteBatchQueue,
    new_calendar: QuoteBatchCalendar,
) -> QuoteBatchLedger:
    """Build an inert append-only ledger preview; never write state or authorize a send.

    The caller must independently verify content admission and all ancestor and
    cross-track no-replay checks. A production transition additionally requires
    the writer lock, a fresh exact protected-state comparison, and atomic durable
    replacement of the pinned queue, review and ledger; this preview alone is
    deliberately not wired to any writer.
    """
    old_queue = QuoteBatchQueue.model_validate(old_queue.model_dump(mode="json"))
    new_queue = QuoteBatchQueue.model_validate(new_queue.model_dump(mode="json"))
    old_calendar = QuoteBatchCalendar.model_validate(old_calendar.model_dump(mode="json"))
    new_calendar = QuoteBatchCalendar.model_validate(new_calendar.model_dump(mode="json"))
    old_ledger = QuoteBatchLedger.model_validate(old_ledger.model_dump(mode="json"))
    validate_batch_calendar(old_calendar, old_queue)
    validate_batch_calendar(new_calendar, new_queue)

    if old_queue.model_dump(exclude={"posts"}) != new_queue.model_dump(exclude={"posts"}):
        raise ValueError("append cannot change release or predecessor identity")
    size = len(old_queue.posts)
    if len(new_queue.posts) <= size or new_queue.posts[:size] != old_queue.posts:
        raise ValueError("append must preserve every existing post and add at least one")
    if new_calendar.slots[:size] != old_calendar.slots:
        raise ValueError("append cannot change an existing scheduled slot")
    if (
        old_ledger.release_id != old_queue.release_id
        or old_ledger.project_key != old_queue.project_key
        or old_ledger.channel_username != old_queue.channel_username
        or old_ledger.predecessor_queue_digest != old_queue.predecessor_queue_digest
        or old_ledger.predecessor_ledger_sha256 != old_queue.predecessor_ledger_sha256
        or old_ledger.queue_digest != old_queue.digest
        or set(old_ledger.entries) != {post.publication_id for post in old_queue.posts}
    ):
        raise ValueError("append requires the exact existing ledger and queue")

    pending_seen = False
    for post in old_queue.posts:
        entry = old_ledger.entries[post.publication_id]
        if entry.payload_sha256 != post.payload_sha256:
            raise ValueError("append cannot change an existing payload or receipt")
        if entry.state == "pending" and entry.provider_effect == "impossible":
            pending_seen = True
        elif entry.state in {"published", "skipped"} and not pending_seen:
            continue
        else:
            raise ValueError("append blocked by unresolved or out-of-order ledger entry")

    entries = {key: entry.model_copy(deep=True) for key, entry in old_ledger.entries.items()}
    for post in new_queue.posts[size:]:
        entries[post.publication_id] = LedgerEntry(
            publication_id=post.publication_id, payload_sha256=post.payload_sha256
        )
    return QuoteBatchLedger.model_validate(
        {**old_ledger.model_dump(mode="json"), "queue_digest": new_queue.digest, "entries": entries}
    )


def quote_calendar_boundary_block_reason(calendar_slots: Any) -> str | None:
    """Keep unproved cross-release midday boundaries non-authorizing.

    A first-day ``midday + evening`` continuation requires the exact adjacent
    release calendar and its verified morning receipt. A final-day
    ``morning + midday`` continuation requires the exact adjacent evening plan.
    The current release contract does not carry either proof, so these shapes
    may be inspected as drafts but cannot be selected or dispatched.
    """
    if not isinstance(calendar_slots, (list, tuple)) or not calendar_slots:
        return "invalid_quote_calendar_slots"

    by_day: dict[date, set[str]] = {}
    seen: set[tuple[date, str]] = set()
    for item in calendar_slots:
        day: date
        slot: str
        if isinstance(item, QuoteBatchCalendarSlot):
            day, slot = item.scheduled_on, item.slot
        elif isinstance(item, Mapping):
            raw_day = item.get("scheduled_on")
            if isinstance(raw_day, date) and not isinstance(raw_day, datetime):
                day = raw_day
            elif isinstance(raw_day, str):
                try:
                    day = date.fromisoformat(raw_day)
                except ValueError:
                    return "invalid_quote_calendar_slots"
                if day.isoformat() != raw_day:
                    return "invalid_quote_calendar_slots"
            else:
                return "invalid_quote_calendar_slots"
            candidate_slot = item.get("slot")
            if not isinstance(candidate_slot, str):
                return "invalid_quote_calendar_slots"
            slot = candidate_slot
        else:
            return "invalid_quote_calendar_slots"

        if not isinstance(day, date) or slot not in _SLOT_ORDER:
            return "invalid_quote_calendar_slots"
        key = (day, slot)
        if key in seen:
            return "invalid_quote_calendar_slots"
        seen.add(key)
        by_day.setdefault(day, set()).add(slot)

    first_day, last_day = min(by_day), max(by_day)
    if by_day[first_day] == {"midday", "evening"}:
        return "partial_start_requires_adjacent_calendar_and_verified_morning_receipt"
    if by_day[last_day] == {"morning", "midday"}:
        return "partial_end_requires_adjacent_calendar_and_evening_plan"
    return None


class QuoteBatchApprovalPointer(BaseModel):
    """Reference to an independently approved review, not approval by itself."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    state: Literal["APPROVED"]
    release_id: str = Field(pattern=QUOTE_BATCH_RELEASE_ID_PATTERN)
    pr_number: int = Field(gt=0, strict=True)
    approved_pr_head_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    reviewer_login: str = Field(min_length=1, max_length=100)
    author_login: str = Field(min_length=1, max_length=100)
    github_approval_review_id: int = Field(gt=0, strict=True)
    source_span_sha256: str = Field(pattern=SHA256_PATTERN)
    translation_sha256: str = Field(pattern=SHA256_PATTERN)
    html_preview_sha256: str = Field(pattern=SHA256_PATTERN)


class QuoteBatchActivation(BaseModel):
    """Exact-release selector; v1 verifies PR approval, v2 binds upstream acceptance."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.lordchrist-quote-batch-activation"]
    schema_version: Literal[1, 2]
    release_id: str = Field(pattern=QUOTE_BATCH_RELEASE_ID_PATTERN)
    channel_username: Literal["@lordchrist"]
    queue_digest: str = Field(pattern=SHA256_PATTERN)
    review_sha256: str = Field(pattern=SHA256_PATTERN)
    automatic_execution: Literal[True]
    approvals: dict[str, QuoteBatchApprovalPointer] | None = None
    intake_schema: Literal["preaccepted-v1"] | None = None

    @model_validator(mode="before")
    @classmethod
    def require_exact_activation_types(cls, data: Any) -> Any:
        if (
            not isinstance(data, dict)
            or type(data.get("schema_version")) is not int
            or data.get("schema_version") not in (1, 2)
            or data.get("automatic_execution") is not True
        ):
            raise ValueError("batch activation requires explicit true and exact schema version")
        if data["schema_version"] == 1:
            if not isinstance(data.get("approvals"), dict) or "intake_schema" in data:
                raise ValueError("version 1 requires only approval pointers")
        elif data.get("intake_schema") != "preaccepted-v1" or "approvals" in data:
            raise ValueError("version 2 requires only preaccepted intake")
        return data


def require_reviewed_calendar_binding(
    calendar: QuoteBatchCalendar, queue: QuoteBatchQueue, review_bytes: bytes
) -> None:
    """Bind a calendar to register bytes; callers must establish the selected admission provenance."""
    calendar = QuoteBatchCalendar.model_validate(calendar.model_dump(mode="json"))
    validate_batch_calendar(calendar, queue)
    try:
        review = json.loads(review_bytes, object_pairs_hook=unique_json_object)
        if not isinstance(review, dict) or review.get("release_id") != queue.release_id:
            raise ValueError("wrong release")
        reviewed_calendar = QuoteBatchCalendar.model_validate(review.get("calendar"))
    except (TypeError, ValueError) as exc:
        raise ValueError("review register lacks an exact batch calendar") from exc
    if reviewed_calendar != calendar:
        raise ValueError("calendar differs from exact reviewed register")


@dataclass(frozen=True)
class QuoteBatchNextPreview:
    """A provider-inert selection hint, never release or execution authority."""

    publication_id: str | None
    reason: str
    advisory_only: Literal[True] = True


def preview_batch_next(
    queue: QuoteBatchQueue,
    ledger: QuoteBatchLedger,
    *,
    predecessor_queue: Any,
    predecessor_ledger: TelegramLedger | QuoteBatchLedger,
    predecessor_ledger_bytes: bytes,
    now: datetime,
    mode: DispatchMode,
    scheduled_slot: ScheduledSlot | None = None,
    max_daily_quotes: int = 1,
    additional_ledgers: Sequence[TelegramLedger | QuoteBatchLedger] = (),
) -> QuoteBatchNextPreview:
    """Select a strict-next candidate from one exact snapshot, without mutation.

    This deliberately does not check live main, cross-track/manual history, target,
    rights, approval, durable intent, remote claim, or provider result. Callers must
    never treat the output as permission to send. A real writer must repeat all
    checks after obtaining the shared lock and use its protected-state transaction.
    """
    queue = QuoteBatchQueue.model_validate(queue.model_dump(mode="json"))
    ledger = QuoteBatchLedger.model_validate(ledger.model_dump(mode="json"))
    validated_predecessor: TelegramLedger | QuoteBatchLedger = (
        QuoteBatchLedger.model_validate(predecessor_ledger.model_dump(mode="json"))
        if isinstance(predecessor_ledger, QuoteBatchLedger)
        else TelegramLedger.model_validate(predecessor_ledger.model_dump(mode="json"))
    )
    predecessor_ledger = validated_predecessor
    proof = verify_predecessor_terminal(
        predecessor_queue, predecessor_ledger, raw_ledger_bytes=predecessor_ledger_bytes
    )
    if (
        queue.predecessor_queue_digest != proof.predecessor_queue_digest
        or queue.predecessor_ledger_sha256 != proof.predecessor_ledger_sha256
        or ledger.predecessor_queue_digest != proof.predecessor_queue_digest
        or ledger.predecessor_ledger_sha256 != proof.predecessor_ledger_sha256
    ):
        raise ValueError("batch predecessor binding is stale or inconsistent")
    if ledger.release_id != queue.release_id or ledger.queue_digest != queue.digest:
        raise ValueError("batch ledger does not match the exact release and queue")
    if set(ledger.entries) != {post.publication_id for post in queue.posts}:
        raise ValueError("batch ledger does not cover the exact queue")

    old_ids = set(predecessor_ledger.entries)
    old_message_ids = {
        entry.message_id for entry in predecessor_ledger.entries.values() if entry.message_id is not None
    }
    old_intents = {entry.intent_id for entry in predecessor_ledger.entries.values() if entry.intent_id is not None}
    old_source_hashes, old_translation_hashes = _extract_quote_source_fingerprints(predecessor_queue)

    candidate: QuoteBatchPost | None = None
    for post in queue.posts:
        entry = ledger.entries[post.publication_id]
        if entry.payload_sha256 != post.payload_sha256:
            raise ValueError(f"batch ledger payload differs for {post.publication_id}")
        if (
            post.publication_id in old_ids
            or post.source_span_sha256 in old_source_hashes
            or post.translation_sha256 in old_translation_hashes
        ):
            raise ValueError(f"batch candidate duplicates predecessor: {post.publication_id}")
        if entry.message_id is not None and entry.message_id in old_message_ids:
            raise ValueError("batch receipt repeats a predecessor message id")
        if entry.intent_id is not None and entry.intent_id in old_intents:
            raise ValueError("batch receipt repeats a predecessor intent id")
        if entry.state in {"published", "skipped"}:
            if candidate is not None:
                raise ValueError("terminal batch entry occurs after a pending entry")
        elif entry.state == "pending" and entry.provider_effect == "impossible":
            if candidate is None:
                candidate = post
        else:
            return QuoteBatchNextPreview(
                None, f"batch blocked: {post.publication_id} in {entry.state}/{entry.provider_effect}"
            )

    if candidate is None:
        return QuoteBatchNextPreview(None, "queue complete")
    if mode not in {"manual", "scheduled"}:
        raise ValueError("invalid dispatch mode")
    current = _require_aware(now, "now")
    if mode == "scheduled" and resolve_quote_slot(current) != scheduled_slot:
        return QuoteBatchNextPreview(None, "scheduled slot is not open; no catch-up")
    validated_additional = tuple(
        QuoteBatchLedger.model_validate(item.model_dump(mode="json"))
        if isinstance(item, QuoteBatchLedger)
        else TelegramLedger.model_validate(item.model_dump(mode="json"))
        for item in additional_ledgers
    )
    all_daily_ledgers = [predecessor_ledger, *validated_additional, ledger]
    seen_digests: set[str] = set()
    for daily_ledger in all_daily_ledgers:
        if daily_ledger.queue_digest in seen_digests:
            raise ValueError("duplicate ledger in daily budget calculation")
        seen_digests.add(daily_ledger.queue_digest)
    reason = quote_daily_slot_closed_reason(
        all_daily_ledgers,
        mode=mode,
        scheduled_slot=scheduled_slot,
        now=current,
        max_daily_quotes=max_daily_quotes,
        predecessor_queue=predecessor_queue,
        predecessor_ledger_bytes=predecessor_ledger_bytes,
    )
    if reason is not None:
        return QuoteBatchNextPreview(None, reason)
    return QuoteBatchNextPreview(
        candidate.publication_id, "candidate only; independent admission and writer checks required"
    )


def preview_planned_batch_next(
    calendar: QuoteBatchCalendar,
    queue: QuoteBatchQueue,
    ledger: QuoteBatchLedger,
    *,
    predecessor_queue: Any,
    predecessor_ledger: TelegramLedger | QuoteBatchLedger,
    predecessor_ledger_bytes: bytes,
    now: datetime,
    additional_ledgers: Sequence[TelegramLedger | QuoteBatchLedger] = (),
) -> QuoteBatchNextPreview:
    """Advisory selection for the current calendar slot, never a dispatch authorization.

    No missed slot is carried forward. This function does not integrate the live
    writer, approval, lock, claim, durable state, cross-track history or scheduler.
    """
    calendar = QuoteBatchCalendar.model_validate(calendar.model_dump(mode="json"))
    queue = QuoteBatchQueue.model_validate(queue.model_dump(mode="json"))
    validate_batch_calendar(calendar, queue)
    boundary_reason = quote_calendar_boundary_block_reason(calendar.slots)
    if boundary_reason is not None:
        return QuoteBatchNextPreview(None, boundary_reason)
    current = _require_aware(now, "now").astimezone(_zone(PUBLICATION_TIMEZONE))
    slot = resolve_quote_slot(current)
    planned = next((item for item in calendar.slots if item.scheduled_on == current.date() and item.slot == slot), None)
    if planned is None:
        return QuoteBatchNextPreview(None, "no quote planned for this date and slot")
    result = preview_batch_next(
        queue,
        ledger,
        predecessor_queue=predecessor_queue,
        predecessor_ledger=predecessor_ledger,
        predecessor_ledger_bytes=predecessor_ledger_bytes,
        now=current,
        mode="scheduled",
        scheduled_slot=slot,
        max_daily_quotes=3,
        additional_ledgers=additional_ledgers,
    )
    if result.publication_id is not None and result.publication_id != planned.publication_id:
        return QuoteBatchNextPreview(None, "planned quote is not strict-next; reconcile missed slot without catch-up")
    return result


def preview_chained_batch_next(
    calendar: QuoteBatchCalendar,
    queue: QuoteBatchQueue,
    ledger: QuoteBatchLedger,
    *,
    ancestors: Sequence[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]],
    required_verified_publications: Sequence[str],
    now: datetime,
) -> QuoteBatchNextPreview:
    """Read-only strict-next preview with a verified, complete multi-release budget.

    Ancestors must start at legacy V6 and include every release through the
    immediate predecessor in order. This is not send authority: a writer must
    prove fresh protected provenance under lock and repeat all other gates.
    """
    if len(ancestors) < 2:
        raise ValueError("chained preview requires root and intermediate predecessors")
    queue = QuoteBatchQueue.model_validate(queue.model_dump(mode="json"))
    ledger = QuoteBatchLedger.model_validate(ledger.model_dump(mode="json"))
    verify_quote_chain_no_replay(
        queue, ledger, ancestors=ancestors, require_verified_publications=required_verified_publications
    )
    calendar = QuoteBatchCalendar.model_validate(calendar.model_dump(mode="json"))
    validate_batch_calendar(calendar, queue)
    boundary_reason = quote_calendar_boundary_block_reason(calendar.slots)
    if boundary_reason is not None:
        return QuoteBatchNextPreview(None, boundary_reason)
    current = _require_aware(now, "now").astimezone(_zone(PUBLICATION_TIMEZONE))
    slot = resolve_quote_slot(current)
    planned = next((item for item in calendar.slots if item.scheduled_on == current.date() and item.slot == slot), None)
    if planned is None:
        return QuoteBatchNextPreview(None, "no quote planned for this date and slot")
    predecessor_queue, predecessor_ledger, predecessor_bytes = ancestors[-1]
    result = preview_batch_next(
        queue,
        ledger,
        predecessor_queue=predecessor_queue,
        predecessor_ledger=predecessor_ledger,
        predecessor_ledger_bytes=predecessor_bytes,
        now=current,
        mode="scheduled",
        scheduled_slot=slot,
        max_daily_quotes=MAX_DAILY_QUOTES,
    )
    if result.publication_id is None:
        return result
    if result.publication_id != planned.publication_id:
        return QuoteBatchNextPreview(None, "planned quote is not strict-next; reconcile missed slot without catch-up")
    daily_ledgers = [*(item[1] for item in ancestors), ledger]
    if len({item.queue_digest for item in daily_ledgers}) != len(daily_ledgers):
        raise ValueError("duplicate ledger in daily budget calculation")
    reason = _quote_budget_after_validation(
        daily_ledgers,
        mode="scheduled",
        scheduled_slot=slot,
        publication_timezone=PUBLICATION_TIMEZONE,
        now=current,
        max_daily_quotes=MAX_DAILY_QUOTES,
    )
    if reason is not None:
        return QuoteBatchNextPreview(None, reason)
    return result


def require_quote_send_window(
    *,
    prepared_at_utc: datetime,
    dispatch_mode: DispatchMode,
    scheduled_slot: ScheduledSlot | None,
    now: datetime,
    run_attempt: str,
    max_prepare_age_minutes: int = MAX_PREPARE_AGE_MINUTES,
    publication_timezone: str = PUBLICATION_TIMEZONE,
) -> None:
    """Enforce bounded prepare-to-send lease and non-overlapping Moscow slot boundaries."""
    prepared = _require_aware(prepared_at_utc, "prepared_at_utc")
    current = _require_aware(now, "now")
    age = current - prepared
    if age < timedelta(0) or age > timedelta(minutes=max_prepare_age_minutes):
        raise ValueError("prepared quote dispatch expired before provider call; reconcile without replay")

    zone = _zone(publication_timezone)
    if prepared.astimezone(zone).date() != current.astimezone(zone).date():
        raise ValueError("prepared quote dispatch crossed Moscow midnight; no overnight send")

    if dispatch_mode == "manual":
        if scheduled_slot is not None:
            raise ValueError("manual quote dispatch cannot carry a scheduled slot")
        return

    if run_attempt != "1":
        raise ValueError("scheduled quote re-run forbidden")
    if scheduled_slot is None:
        raise ValueError("scheduled quote dispatch requires an explicit slot")

    prepared_slot = resolve_quote_slot(prepared, publication_timezone=publication_timezone)
    current_slot = resolve_quote_slot(current, publication_timezone=publication_timezone)
    if prepared_slot != scheduled_slot or current_slot != scheduled_slot:
        raise ValueError(
            f"scheduled quote slot {scheduled_slot} is not open or changed between prepare and send; no catch-up"
        )


@dataclass(frozen=True)
class IntakeItemReport:
    research_id: str
    admitted: bool
    formal_rights_clearance: bool
    independent_approved: bool
    blockers: tuple[str, ...]


@dataclass(frozen=True)
class IntakeValidationReport:
    schema: str
    wave: str
    advisory_only: bool
    source_provenance_verified: bool
    total_items: int
    hash_verified_count: int
    admitted_count: int
    formal_rights_cleared_count: int
    independent_approval_count: int
    items: tuple[IntakeItemReport, ...]


def validate_w27_intake_manifest(document: Mapping[str, Any]) -> IntakeValidationReport:
    """Validate an inert W27 successor intake manifest byte-for-byte without admitting items."""
    if document.get("schema") != "lordchrist-golden-quotes.successor-intake-inert":
        raise ValueError("unexpected intake manifest schema")
    if type(document.get("version")) is not int or document.get("version") != 1:
        raise ValueError("unsupported intake manifest version")
    if document.get("target") != CHANNEL_USERNAME or document.get("timezone") != PUBLICATION_TIMEZONE:
        raise ValueError("intake manifest target or timezone mismatch")
    raw_items = document.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise ValueError("intake manifest items must be a non-empty list")

    seen_ids: set[str] = set()
    seen_spans: set[str] = set()
    reports: list[IntakeItemReport] = []
    admitted_count = 0
    rights_count = 0
    approval_count = 0

    for idx, item in enumerate(raw_items):
        if not isinstance(item, Mapping):
            raise ValueError(f"intake item {idx} must be a mapping")
        rid = item.get("research_id")
        if not isinstance(rid, str) or not re.fullmatch(r"A[0-9]{2,3}", rid):
            raise ValueError(f"invalid research_id at index {idx}: {rid!r}")
        if rid in seen_ids:
            raise ValueError(f"duplicate research_id in intake manifest: {rid}")
        seen_ids.add(rid)

        source_span = item.get("source_span")
        russian_translation = item.get("russian_translation")
        html_preview = item.get("html_preview")
        if not all(isinstance(v, str) and v.strip() for v in (source_span, russian_translation, html_preview)):
            raise ValueError(f"missing source_span/russian_translation/html_preview for {rid}")
        assert isinstance(source_span, str) and isinstance(russian_translation, str) and isinstance(html_preview, str)

        norm_span = _normalize_text(source_span)
        if norm_span in seen_spans:
            raise ValueError(f"duplicate normalized source_span in intake manifest: {rid}")
        seen_spans.add(norm_span)

        if sha256_prefixed(source_span) != item.get("source_span_sha256"):
            raise ValueError(f"source_span_sha256 mismatch for {rid}")
        if sha256_prefixed(russian_translation) != item.get("translation_sha256"):
            raise ValueError(f"translation_sha256 mismatch for {rid}")
        if sha256_prefixed(html_preview) != item.get("html_preview_sha256"):
            raise ValueError(f"html_preview_sha256 mismatch for {rid}")

        if item.get("format") != FORMAT_A_TAG:
            raise ValueError(f"unsupported quote format for {rid}: {item.get('format')!r} (only Format-A supported)")
        rendered = validate_format_a_html(html_preview)
        if rendered.body_text != russian_translation:
            raise ValueError(f"rendered quote differs from translation for {rid}")
        author, work = item.get("author"), item.get("work")
        if (
            not isinstance(author, str)
            or not isinstance(work, str)
            or not rendered.attribution_line.startswith(f"— {author},")
            or work not in rendered.attribution_line
        ):
            raise ValueError(f"rendered attribution differs from source for {rid}")

        blockers: list[str] = []
        admitted = item.get("admitted") is True
        rights_ok = item.get("formal_rights_clearance") is True
        # A local claim is not an independent GitHub approval readback.
        review_ok = False
        if item.get("editorial_verdict") != "PASS_MEANING":
            blockers.append(f"editorial_verdict={item.get('editorial_verdict')!r}")
        if not rights_ok:
            blockers.append("formal_rights_clearance_open")
        if not review_ok:
            blockers.append("independent_review_unverified")
        if not admitted:
            blockers.append("not_admitted")
        if item.get("provider_writes_authorized") is not True:
            blockers.append("provider_writes_not_authorized")

        admitted_count += int(admitted)
        rights_count += int(rights_ok)
        approval_count += int(review_ok)
        reports.append(
            IntakeItemReport(
                research_id=rid,
                admitted=admitted,
                formal_rights_clearance=rights_ok,
                independent_approved=review_ok,
                blockers=tuple(blockers),
            )
        )

    return IntakeValidationReport(
        schema=str(document["schema"]),
        wave=str(document.get("wave") or ""),
        advisory_only=True,
        source_provenance_verified=False,
        total_items=len(reports),
        hash_verified_count=len(reports),
        admitted_count=admitted_count,
        formal_rights_cleared_count=rights_count,
        independent_approval_count=approval_count,
        items=tuple(reports),
    )


def validate_preaccepted_item_offline(
    item: Mapping[str, Any],
    *,
    expected_release_id: str,
    register_bytes: bytes,
    expected_post: QuoteBatchPost,
    now: datetime,
) -> None:
    """Validate a candidate upstream record, without authorizing publication.

    This isolated validator does not establish that recorded claims are true,
    that an acceptor had authority, or that bytes are from trusted main. It is
    intentionally not connected to an activation, writer, or provider path.
    """
    rid = str(item.get("research_id") or "<unknown>")
    if not re.fullmatch(QUOTE_BATCH_RELEASE_ID_PATTERN, expected_release_id):
        raise QuoteBatchAdmissionError(f"{rid}: invalid successor release")
    try:
        document = json.loads(register_bytes, object_pairs_hook=unique_json_object)
    except (ValueError, TypeError) as exc:
        raise QuoteBatchAdmissionError(f"{rid}: invalid acceptance register") from exc
    if not isinstance(document, dict) or document.get("release_id") != expected_release_id:
        raise QuoteBatchAdmissionError(f"{rid}: acceptance register release mismatch")
    rows = document.get("items")
    matches = (
        [row for row in rows if isinstance(row, dict) and row.get("research_id") == rid]
        if isinstance(rows, list)
        else []
    )
    if len(matches) != 1 or matches[0] != item:
        raise QuoteBatchAdmissionError(f"{rid}: acceptance register differs from exact item")
    if any(
        item.get(field) is not True for field in ("admitted", "formal_rights_clearance", "provider_writes_authorized")
    ):
        raise QuoteBatchAdmissionError(f"{rid}: content, rights or publication admission is open")
    if (
        item.get("editorial_verdict") != "PASS_MEANING"
        or item.get("original_collation") != "verified_before_intake"
        or item.get("russian_translation_review") != "verified_before_intake"
        or item.get("contiguous_source_span_verified") is not True
        or item.get("independent_review") is not None
    ):
        raise QuoteBatchAdmissionError(f"{rid}: pre-intake checks incomplete or mixed with legacy approval")
    acceptance = item.get("intake_acceptance")
    fields = {
        "schema_name",
        "release_id",
        "accepted_by",
        "accepted_at_utc",
        "source_evidence",
        "translation_evidence",
        "meaning_evidence",
        "rights_evidence",
    }
    if not isinstance(acceptance, dict) or set(acceptance) != fields:
        raise QuoteBatchAdmissionError(f"{rid}: incomplete acceptance record")
    if (
        acceptance.get("schema_name") != "lordchrist.quote-preaccepted-v1"
        or acceptance.get("release_id") != expected_release_id
    ):
        raise QuoteBatchAdmissionError(f"{rid}: acceptance identity mismatch")
    for field in ("accepted_by", "source_evidence", "translation_evidence", "meaning_evidence", "rights_evidence"):
        value = acceptance.get(field)
        if not isinstance(value, str) or not value.strip():
            raise QuoteBatchAdmissionError(f"{rid}: missing {field}")
    stamp = acceptance.get("accepted_at_utc")
    try:
        if not isinstance(stamp, str) or not stamp.endswith("Z"):
            raise ValueError("UTC Z timestamp required")
        accepted_at = datetime.fromisoformat(stamp[:-1] + "+00:00")
        _require_aware(now, "now")
        if accepted_at > now:
            raise ValueError("future acceptance")
    except (TypeError, ValueError) as exc:
        raise QuoteBatchAdmissionError(f"{rid}: invalid acceptance time") from exc
    for text_field, digest_field in (
        ("source_span", "source_span_sha256"),
        ("russian_translation", "translation_sha256"),
        ("html_preview", "html_preview_sha256"),
    ):
        text = item.get(text_field)
        if not isinstance(text, str) or not text.strip() or sha256_prefixed(text) != item.get(digest_field):
            raise QuoteBatchAdmissionError(f"{rid}: {digest_field} does not bind exact text")
    try:
        post = QuoteBatchPost.model_validate(expected_post.model_dump(mode="json"))
    except (AttributeError, ValueError) as exc:
        raise QuoteBatchAdmissionError(f"{rid}: invalid successor post") from exc
    bound = {
        "research_id": post.research_id,
        "runtime_publication_id": post.publication_id,
        "author": post.author,
        "work": post.work,
        "source_url": post.source_url,
        "source_span_sha256": post.source_span_sha256,
        "translation_sha256": post.translation_sha256,
        "html_preview": post.html_text,
        "html_preview_sha256": post.preview_html_sha256,
        "format": post.format_code,
    }
    if any(item.get(field) != value for field, value in bound.items()):
        raise QuoteBatchAdmissionError(f"{rid}: acceptance differs from exact successor post")
    if validate_format_a_html(post.html_text).body_text != item.get("russian_translation"):
        raise QuoteBatchAdmissionError(f"{rid}: translation differs from rendered quote")


def preview_reviewed_quote_batch_append(
    old_queue: QuoteBatchQueue,
    old_calendar: QuoteBatchCalendar,
    old_ledger: QuoteBatchLedger,
    old_review_bytes: bytes,
    new_queue: QuoteBatchQueue,
    new_calendar: QuoteBatchCalendar,
    new_review_bytes: bytes,
    *,
    ancestors: Sequence[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]],
    now: datetime,
) -> QuoteBatchLedger:
    """Inert append preview with exact editorial coverage and full ancestor dedup.

    Only existing preaccepted records are supported. This is not a publication
    authorization: callers must establish trusted source provenance and repeat
    these checks under the existing writer lock against fresh protected state.
    """
    _require_aware(now, "now")
    require_reviewed_calendar_binding(old_calendar, old_queue, old_review_bytes)
    require_reviewed_calendar_binding(new_calendar, new_queue, new_review_bytes)
    try:
        old_review = json.loads(old_review_bytes, object_pairs_hook=unique_json_object)
        new_review = json.loads(new_review_bytes, object_pairs_hook=unique_json_object)
    except (TypeError, ValueError) as exc:
        raise ValueError("append review register is invalid") from exc
    if not isinstance(old_review, dict) or not isinstance(new_review, dict):
        raise ValueError("append review register must be an object")
    old_items, new_items = old_review.get("items"), new_review.get("items")
    if (
        not isinstance(old_items, list)
        or not isinstance(new_items, list)
        or len(old_items) != len(old_queue.posts)
        or len(new_items) != len(new_queue.posts)
        or new_items[: len(old_items)] != old_items
        or old_review.get("queue_digest") != old_queue.digest
        or new_review.get("queue_digest") != new_queue.digest
        or {k: v for k, v in old_review.items() if k not in {"calendar", "items", "queue_digest"}}
        != {k: v for k, v in new_review.items() if k not in {"calendar", "items", "queue_digest"}}
    ):
        raise ValueError("append cannot change existing editorial evidence or review identity")
    result = preview_quote_batch_append(old_queue, old_calendar, old_ledger, new_queue, new_calendar)
    if quote_calendar_boundary_block_reason(new_calendar.slots) is not None:
        raise ValueError("append calendar has an unproved boundary")
    for post, row in zip(new_queue.posts, new_items, strict=True):
        if not isinstance(row, dict) or row.get("research_id") != post.research_id:
            raise ValueError("append review does not cover the exact queue in order")
        validate_preaccepted_item_offline(
            row, expected_release_id=new_queue.release_id, register_bytes=new_review_bytes, expected_post=post, now=now
        )
    verified = tuple(post.publication_id for queue, _ledger, _raw in ancestors[1:] for post in queue.posts)
    verify_quote_chain_no_replay(new_queue, result, ancestors=ancestors, require_verified_publications=verified)
    return result


def require_successor_item_admission(
    item: Mapping[str, Any],
    *,
    expected_release_id: str,
    github_get: GitHubGet | None = None,
    github_token: str = "",
    review_path: str = "",
    review_bytes: bytes | None = None,
    expected_post: QuoteBatchPost | None = None,
    activation_version: Literal[1, 2] = 1,
) -> None:
    """Validate admission under an explicitly selected version; this is not dispatch authority.

    V1 verifies independent PR evidence; V2 checks recorded upstream acceptance.
    The caller must bind V2 to trusted activation and exact source before any write.
    """
    if type(activation_version) is not int or activation_version not in (1, 2):
        raise QuoteBatchAdmissionError("invalid activation version")
    if activation_version == 2:
        if review_bytes is None or expected_post is None:
            raise QuoteBatchAdmissionError("preaccepted intake requires exact register bytes and post")
        validate_preaccepted_item_offline(
            item,
            expected_release_id=expected_release_id,
            register_bytes=review_bytes,
            expected_post=expected_post,
            now=utc_now(),
        )
        return
    if item.get("intake_acceptance") is not None:
        raise QuoteBatchAdmissionError("version 1 cannot mix preaccepted intake and approval pointers")
    rid = str(item.get("research_id") or "<unknown>")
    if not re.fullmatch(QUOTE_BATCH_RELEASE_ID_PATTERN, expected_release_id):
        raise QuoteBatchAdmissionError("successor release_id must be explicit and distinct from quote-v6")
    if item.get("admitted") is not True:
        raise QuoteBatchAdmissionError(f"{rid}: item is not admitted")
    if item.get("formal_rights_clearance") is not True:
        raise QuoteBatchAdmissionError(f"{rid}: formal_rights_clearance is open")
    if item.get("editorial_verdict") != "PASS_MEANING":
        raise QuoteBatchAdmissionError(f"{rid}: editorial_verdict is not PASS_MEANING")
    if item.get("provider_writes_authorized") is not True:
        raise QuoteBatchAdmissionError(f"{rid}: provider_writes_authorized is not True")

    review = item.get("independent_review")
    if not isinstance(review, Mapping):
        raise QuoteBatchAdmissionError(f"{rid}: independent_review is missing")

    pr_number = review.get("pr_number")
    comment_id = review.get("owner_policy_comment_id")
    if (
        review.get("release_id") == LEGACY_QUOTE_V6_RELEASE_ID
        or pr_number == LEGACY_PUBLISH_FIRST_PR_NUMBER
        or comment_id == LEGACY_PUBLISH_FIRST_COMMENT_ID
    ):
        raise QuoteBatchAdmissionError(f"{rid}: legacy PR #1148 / quote-v6 grant cannot authorize a successor release")

    if review.get("release_id") != expected_release_id:
        raise QuoteBatchAdmissionError(f"{rid}: independent_review release_id mismatch")
    for field_name in ("source_span_sha256", "translation_sha256", "html_preview_sha256"):
        if review.get(field_name) != item.get(field_name):
            raise QuoteBatchAdmissionError(f"{rid}: independent_review {field_name} mismatch")

    head_sha = review.get("approved_pr_head_sha")
    reviewer = review.get("reviewer_login")
    author = review.get("author_login")
    review_id = review.get("github_approval_review_id")
    if (
        review.get("state") != "APPROVED"
        or type(pr_number) is not int
        or pr_number <= 0
        or type(review_id) is not int
        or review_id <= 0
        or not isinstance(head_sha, str)
        or not _HEX40.fullmatch(head_sha)
        or not isinstance(reviewer, str)
        or not reviewer.strip()
        or not isinstance(author, str)
        or not author.strip()
    ):
        raise QuoteBatchAdmissionError(f"{rid}: incomplete independent_review receipt")
    if reviewer.casefold() == author.casefold():
        raise QuoteBatchAdmissionError(f"{rid}: reviewer cannot be the PR author")

    if github_get is None:
        raise QuoteBatchAdmissionError(f"{rid}: GitHub approval readback required")
    if not github_token.strip():
        raise QuoteBatchAdmissionError(f"{rid}: GitHub read-only token required for live approval verification")

    if not re.fullmatch(r"content/telegram/lordchrist/[a-zA-Z0-9_/-]+\.json", review_path) or ".." in review_path:
        raise QuoteBatchAdmissionError(f"{rid}: exact review register path required")
    if review_bytes is None:
        raise QuoteBatchAdmissionError(f"{rid}: exact review register bytes required")
    try:
        document = json.loads(review_bytes, object_pairs_hook=unique_json_object)
    except (ValueError, TypeError) as exc:
        raise QuoteBatchAdmissionError(f"{rid}: invalid review register") from exc
    if not isinstance(document, dict) or document.get("release_id") != expected_release_id:
        raise QuoteBatchAdmissionError(f"{rid}: review register release mismatch")
    rows = document.get("items")
    matches = (
        [row for row in rows if isinstance(row, dict) and row.get("research_id") == rid]
        if isinstance(rows, list)
        else []
    )
    if len(matches) != 1:
        raise QuoteBatchAdmissionError(f"{rid}: missing or duplicate review record")
    row = matches[0]
    fields = (
        "research_id",
        "runtime_publication_id",
        "author",
        "work",
        "source_url",
        "source_span",
        "source_span_sha256",
        "russian_translation",
        "translation_sha256",
        "html_preview",
        "html_preview_sha256",
        "format",
        "editorial_verdict",
        "formal_rights_clearance",
        "admitted",
        "provider_writes_authorized",
        "original_collation",
        "russian_translation_review",
        "contiguous_source_span_verified",
        "edition_and_rights_note",
    )
    if any(field not in item or row.get(field) != item[field] for field in fields) or any(
        row.get(field) is not True for field in ("admitted", "formal_rights_clearance", "provider_writes_authorized")
    ):
        raise QuoteBatchAdmissionError(f"{rid}: review record differs from exact candidate")
    note = item.get("edition_and_rights_note")
    if (
        item.get("original_collation") != "independently_verified"
        or item.get("russian_translation_review") != "independently_verified"
        or item.get("contiguous_source_span_verified") is not True
        or not isinstance(note, str)
        or len(note.strip()) < 35
    ):
        raise QuoteBatchAdmissionError(f"{rid}: source/translation/edition evidence incomplete")
    for text_field, digest_field in (
        ("source_span", "source_span_sha256"),
        ("russian_translation", "translation_sha256"),
        ("html_preview", "html_preview_sha256"),
    ):
        text = item.get(text_field)
        if not isinstance(text, str) or sha256_prefixed(text) != item.get(digest_field):
            raise QuoteBatchAdmissionError(f"{rid}: {digest_field} does not bind exact text")
    if expected_post is None:
        raise QuoteBatchAdmissionError(f"{rid}: exact successor post binding required")
    try:
        post = QuoteBatchPost.model_validate(expected_post.model_dump(mode="json"))
    except ValueError as exc:
        raise QuoteBatchAdmissionError(f"{rid}: invalid successor post") from exc
    expected_fields = {
        "research_id": post.research_id,
        "runtime_publication_id": post.publication_id,
        "author": post.author,
        "work": post.work,
        "source_url": post.source_url,
        "source_span_sha256": post.source_span_sha256,
        "translation_sha256": post.translation_sha256,
        "html_preview": post.html_text,
        "html_preview_sha256": post.preview_html_sha256,
        "format": post.format_code,
    }
    if any(item.get(field) != value for field, value in expected_fields.items()):
        raise QuoteBatchAdmissionError(f"{rid}: review differs from exact successor post")
    if validate_format_a_html(post.html_text).body_text != item.get("russian_translation"):
        raise QuoteBatchAdmissionError(f"{rid}: reviewed translation differs from rendered quote")

    pr = github_get(f"{_GITHUB_API_PREFIX}pulls/{pr_number}", github_token)
    if (
        not isinstance(pr, Mapping)
        or not pr.get("merged_at")
        or not isinstance(pr.get("base"), Mapping)
        or pr["base"].get("ref") != "main"
        or not isinstance(pr.get("head"), Mapping)
        or pr["head"].get("sha") != head_sha
        or not isinstance(pr.get("user"), Mapping)
        or not isinstance(pr["user"].get("login"), str)
        or pr["user"]["login"].casefold() != author.casefold()
        or pr["user"]["login"].casefold() == reviewer.casefold()
    ):
        raise QuoteBatchAdmissionError(f"{rid}: approval PR is not merged to main at expected head or is self-authored")

    changed = github_get(f"{_GITHUB_API_PREFIX}pulls/{pr_number}/files?per_page=100", github_token)
    if (
        not isinstance(changed, list)
        or len(changed) >= 100
        or not any(
            isinstance(f, Mapping) and f.get("filename") == review_path and f.get("status") in {"added", "modified"}
            for f in changed
        )
    ):
        raise QuoteBatchAdmissionError(f"{rid}: approval PR did not change the review register")
    evidence = github_get(f"{_GITHUB_API_PREFIX}contents/{review_path}?ref={head_sha}", github_token)
    try:
        if not isinstance(evidence, Mapping) or evidence.get("encoding") != "base64":
            raise ValueError("invalid encoding")
        content = evidence.get("content")
        if not isinstance(content, str):
            raise ValueError("missing content")
        approved_bytes = base64.b64decode("".join(content.split()), validate=True)
    except (ValueError, binascii.Error) as exc:
        raise QuoteBatchAdmissionError(f"{rid}: invalid approved register readback") from exc
    if approved_bytes != review_bytes:
        raise QuoteBatchAdmissionError(f"{rid}: approved review bytes differ")

    reviews = github_get(f"{_GITHUB_API_PREFIX}pulls/{pr_number}/reviews?per_page=100", github_token)
    if not isinstance(reviews, list) or len(reviews) >= 100:
        raise QuoteBatchAdmissionError(f"{rid}: malformed or truncated GitHub review pagination")
    matching = [
        entry
        for entry in reviews
        if isinstance(entry, Mapping)
        and isinstance(entry.get("user"), Mapping)
        and str(entry["user"].get("login") or "").casefold() == reviewer.casefold()
        and entry.get("state") in {"APPROVED", "DISMISSED", "CHANGES_REQUESTED"}
    ]
    if (
        not matching
        or matching[-1].get("id") != review_id
        or matching[-1].get("state") != "APPROVED"
        or matching[-1].get("commit_id") != head_sha
        or not matching[-1].get("submitted_at")
    ):
        raise QuoteBatchAdmissionError(f"{rid}: exact-head independent APPROVED review is absent or revoked")
