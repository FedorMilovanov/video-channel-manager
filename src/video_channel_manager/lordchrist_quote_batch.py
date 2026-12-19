"""Fail-closed successor primitives for the @lordchrist short quote lane.

This module implements the versioned building blocks required after the frozen
30-card ``quote-v6`` release reaches terminal completion (30/30 verified):

* Variable-size Format-A quote batches (1..60 items) without mutating the
  immutable 30-card ``TelegramQueue`` schema.
* Three non-overlapping Moscow quote slot windows (10:00, 15:00, 20:00 MSK) and
  a quote-specific daily cap of 3 across combined predecessor and successor
  ledgers, leaving the generic ``telegram_state.daily_slot_closed_reason``
  cap (2/day for rich articles) untouched.
* Predecessor terminality verification (zero pending/dispatching/unknown/failed
  entries) before a successor ledger can be authorized.
* Strict Format-A HTML/plain-text/UTF-16 validation and byte-bound W27 intake
  verification.
* Fail-closed admission checks that reject unadmitted items, missing formal
  rights clearance, self-review, missing GitHub approval readback, and reuse of
  the legacy PR #1148 publish-first decision.

Nothing in this module performs provider writes or authorizes publication.
"""

from __future__ import annotations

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

# Non-overlapping daily quote windows in Europe/Moscow. Evening ends at 23:59
# so no dispatch lease can silently roll past Moscow midnight.
QUOTE_SLOT_WINDOWS: dict[ScheduledSlot, tuple[time, time]] = {
    "morning": (time(10, 0), time(15, 0)),
    "midday": (time(15, 0), time(20, 0)),
    "evening": (time(20, 0), time(23, 59)),
}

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
    sequence: int = Field(ge=1, le=60, strict=True)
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
        validate_format_a_html(self.html_text)
        return self

    @property
    def payload_sha256(self) -> str:
        rendered = validate_format_a_html(self.html_text)
        return sha256_prefixed(
            _canonical_json(
                {
                    "format": self.format_code,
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
    """Variable-size (1..60) provider-inert successor batch for @lordchrist quotes."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.lordchrist-quote-batch-queue"]
    schema_version: Literal[1]
    release_id: str = Field(pattern=r"^lordchrist-quote-v[7-9][0-9]*-[a-z0-9-]+$")
    project_key: Literal["lord-god-strength"] = "lord-god-strength"
    channel_username: Literal["@lordchrist"] = "@lordchrist"
    predecessor_queue_digest: str = Field(pattern=SHA256_PATTERN)
    predecessor_ledger_sha256: str = Field(pattern=SHA256_PATTERN)
    release_state: Literal["provider_inert_candidate"] = "provider_inert_candidate"
    provider_writes_authorized: Literal[False] = False
    posts: tuple[QuoteBatchPost, ...]

    @model_validator(mode="after")
    def validate_batch(self) -> QuoteBatchQueue:
        if not 1 <= len(self.posts) <= 60:
            raise ValueError("quote batch must contain between 1 and 60 posts")
        sequences = [post.sequence for post in self.posts]
        if sequences != list(range(1, len(self.posts) + 1)):
            raise ValueError("quote batch sequences must be contiguous starting at 1")
        if len({post.publication_id for post in self.posts}) != len(self.posts):
            raise ValueError("duplicate publication_id in quote batch")
        if len({post.research_id for post in self.posts}) != len(self.posts):
            raise ValueError("duplicate research_id in quote batch")
        if len({post.source_span_sha256 for post in self.posts}) != len(self.posts):
            raise ValueError("duplicate source_span_sha256 in quote batch")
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
    release_id: str = Field(pattern=r"^lordchrist-quote-v[7-9][0-9]*-[a-z0-9-]+$")
    project_key: Literal["lord-god-strength"] = "lord-god-strength"
    channel_username: Literal["@lordchrist"] = "@lordchrist"
    predecessor_queue_digest: str = Field(pattern=SHA256_PATTERN)
    predecessor_ledger_sha256: str = Field(pattern=SHA256_PATTERN)
    queue_digest: str = Field(pattern=SHA256_PATTERN)
    entries: dict[str, LedgerEntry]

    @model_validator(mode="after")
    def validate_entries(self) -> QuoteBatchLedger:
        if not 1 <= len(self.entries) <= 60:
            raise ValueError("quote batch ledger must cover 1..60 entries")
        for key, entry in self.entries.items():
            if key != entry.publication_id:
                raise ValueError(f"quote batch ledger key {key} mismatches entry id {entry.publication_id}")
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
    if predecessor_ledger.queue_digest != expected_digest:
        raise ValueError("predecessor ledger queue_digest differs from predecessor queue")
    queue_ids = {post.publication_id for post in predecessor_queue.posts}
    ledger_ids = set(predecessor_ledger.entries)
    if queue_ids != ledger_ids:
        raise ValueError("predecessor ledger publication coverage differs from predecessor queue")

    published_count = 0
    skipped_count = 0
    for publication_id in sorted(queue_ids):
        entry = predecessor_ledger.entries[publication_id]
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


def quote_daily_slot_closed_reason(
    ledgers: Sequence[TelegramLedger | QuoteBatchLedger],
    *,
    mode: DispatchMode,
    scheduled_slot: ScheduledSlot | None = None,
    publication_timezone: str = PUBLICATION_TIMEZONE,
    now: datetime | None = None,
    max_daily_quotes: int = MAX_DAILY_QUOTES,
) -> str | None:
    """Enforce the quote-specific 3/day budget across combined legacy+successor ledgers.

    Unlike ``telegram_state.daily_slot_closed_reason`` (which stays capped at 2/day
    for generic/rich-article callers), this guard aggregates verified quote receipts
    across both the terminal predecessor ledger and any active successor ledger so
    transition days never exceed the owner's 2–3/day quote cap.
    """
    if not ledgers:
        raise ValueError("at least one quote ledger is required for daily budget enforcement")
    if isinstance(max_daily_quotes, bool) or not 1 <= max_daily_quotes <= MAX_DAILY_QUOTES:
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
        validate_format_a_html(html_preview)

        blockers: list[str] = []
        admitted = item.get("admitted") is True
        rights_ok = item.get("formal_rights_clearance") is True
        review_ok = isinstance(item.get("independent_review"), Mapping) and (
            item["independent_review"].get("state") == "APPROVED"
        )
        if item.get("editorial_verdict") != "PASS_MEANING":
            blockers.append(f"editorial_verdict={item.get('editorial_verdict')!r}")
        if not rights_ok:
            blockers.append("formal_rights_clearance_open")
        if not review_ok:
            blockers.append("independent_review_missing")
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
        total_items=len(reports),
        hash_verified_count=len(reports),
        admitted_count=admitted_count,
        formal_rights_cleared_count=rights_count,
        independent_approval_count=approval_count,
        items=tuple(reports),
    )


def require_successor_item_admission(
    item: Mapping[str, Any],
    *,
    expected_release_id: str,
    github_get: GitHubGet | None = None,
    github_token: str = "",
) -> None:
    """Fail closed unless a successor card has item-specific rights and independent approval.

    Explicitly rejects reuse of the retired PR #1148 / quote-v6 publish-first grant.
    """
    rid = str(item.get("research_id") or "<unknown>")
    if not expected_release_id or expected_release_id == LEGACY_QUOTE_V6_RELEASE_ID:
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
        return
    if not github_token.strip():
        raise QuoteBatchAdmissionError(f"{rid}: GitHub read-only token required for live approval verification")

    pr = github_get(f"{_GITHUB_API_PREFIX}pulls/{pr_number}", github_token)
    if (
        not isinstance(pr, Mapping)
        or not pr.get("merged_at")
        or not isinstance(pr.get("base"), Mapping)
        or pr["base"].get("ref") != "main"
        or not isinstance(pr.get("head"), Mapping)
        or pr["head"].get("sha") != head_sha
        or not isinstance(pr.get("user"), Mapping)
        or str(pr["user"].get("login") or "").casefold() == reviewer.casefold()
    ):
        raise QuoteBatchAdmissionError(f"{rid}: approval PR is not merged to main at expected head or is self-authored")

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
