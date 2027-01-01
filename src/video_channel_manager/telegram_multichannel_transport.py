from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from video_channel_manager.lordchrist_quiz_trainer import (
    quiz_trainer_receipt_matches,
    render_quiz_trainer_explanation,
    require_quiz_trainer_payload,
)
from video_channel_manager.telegram_channel_profile import TelegramChannelProfile
from video_channel_manager.telegram_editorial_hold import (
    EditorialExecutionHold,
    QuizRolloutExecution,
    require_quiz_target_not_held,
)
from video_channel_manager.telegram_dispatch_claim import (
    _DispatchClaimCreation,
    _consume_dispatch_claim_creation,
)
from video_channel_manager.telegram_html_entities import (
    GenericMessageEntity,
    message_entities_match,
    parse_telegram_html,
)
from video_channel_manager.telegram_models import DEFAULT_API_BASE, ProviderEffect
from video_channel_manager.telegram_transport import TelegramApiError, _api_call, _result_dict

if TYPE_CHECKING:
    from video_channel_manager.telegram_multichannel_state import GenericDispatchEnvelope

READ_ONLY_TRANSPORT_RETRIES = 2
MUTATION_TRANSPORT_RETRIES = 0
_PREVIEWABLE_URL_RE = re.compile(r"(?i)(?:https?://|www\.)\S+")


@dataclass(frozen=True)
class _QuizDispatchAdmission:
    """Process-local, single-use send capability for one protected claim."""

    series_id: str
    release_digest: str
    envelope_sha256: str
    claim_commit: str


_QUIZ_DISPATCH_ADMISSIONS: dict[str, _QuizDispatchAdmission] = {}
_QUIZ_DISPATCH_ADMISSION_LOCK = threading.Lock()


def _issue_quiz_dispatch_admission(
    *,
    quiz_execution: QuizRolloutExecution,
    envelope: GenericDispatchEnvelope,
    claim_creation: _DispatchClaimCreation | None = None,
    claim_commit: str | None = None,
) -> str:
    """Private issuer owned by the canonical persisted-claim send transaction.

    A commit returned by ``require_dispatch`` is durable evidence, not a
    capability.  Only the private claim-creation transaction can authenticate the
    opaque object accepted here, and consuming it atomically revokes that
    object.  The envelope, release digest, series, and claim commit are bound
    before a single-use admission is created.
    """
    if claim_commit is not None or not isinstance(claim_creation, _DispatchClaimCreation):
        raise EditorialExecutionHold("sequential QUIZ dispatch requires a claim-creation capability")
    envelope_sha256 = hashlib.sha256(envelope.model_dump_json().encode("utf-8")).hexdigest()
    try:
        committed = _consume_dispatch_claim_creation(claim_creation, envelope_sha256)
    except ValueError as exc:
        raise EditorialExecutionHold("sequential QUIZ dispatch claim-creation capability does not match") from exc
    if (
        quiz_execution.release_digest != envelope.release_digest
        or envelope.release_id != f"{quiz_execution.series_id}-v1"
    ):
        raise EditorialExecutionHold("sequential QUIZ dispatch claim-creation capability does not match")
    token = secrets.token_urlsafe(32)
    admission = _QuizDispatchAdmission(
        series_id=quiz_execution.series_id,
        release_digest=quiz_execution.release_digest,
        envelope_sha256=envelope_sha256,
        claim_commit=committed,
    )
    with _QUIZ_DISPATCH_ADMISSION_LOCK:
        _QUIZ_DISPATCH_ADMISSIONS[token] = admission
    return token


def issue_quiz_dispatch_admission(
    *,
    quiz_execution: QuizRolloutExecution,
    envelope: GenericDispatchEnvelope,
    claim_creation: object | None = None,
    claim_commit: str | None = None,
) -> str:
    """Keep the old public entry point fail-closed; minting is private.

    General callers must not be able to obtain a fresh send capability from a
    durable claim witness.  The canonical transaction uses the private issuer
    above; this compatibility entry point never mints or consumes a capability.
    """
    raise EditorialExecutionHold(
        "sequential QUIZ dispatch requires a private claim-creation capability; public admission issuance is disabled"
    )


def discard_quiz_dispatch_admission(token: str) -> None:
    """Revoke an admission that did not reach the provider boundary."""
    with _QUIZ_DISPATCH_ADMISSION_LOCK:
        _QUIZ_DISPATCH_ADMISSIONS.pop(token, None)


def _consume_quiz_dispatch_admission(
    *,
    token: str | None,
    quiz_execution: QuizRolloutExecution,
    envelope: GenericDispatchEnvelope,
    claim_commit: str,
) -> None:
    """Atomically consume a capability bound to the verified protected claim."""
    if token is None:
        raise EditorialExecutionHold("sequential QUIZ transport requires a single-use dispatch admission")
    envelope_sha256 = hashlib.sha256(envelope.model_dump_json().encode("utf-8")).hexdigest()
    with _QUIZ_DISPATCH_ADMISSION_LOCK:
        admission = _QUIZ_DISPATCH_ADMISSIONS.pop(token, None)
    if (
        admission is None
        or admission.series_id != quiz_execution.series_id
        or admission.release_digest != quiz_execution.release_digest
        or admission.envelope_sha256 != envelope_sha256
        or admission.claim_commit != claim_commit
    ):
        raise EditorialExecutionHold("sequential QUIZ dispatch admission does not match the verified claim")


class LocalMediaUnavailable(ValueError):
    """Exact local bytes could not be loaded before any HTTP request."""


class GenericTargetProof(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.telegram-generic-target-proof"]
    schema_version: int = Field(strict=True, ge=1, le=1)
    project_key: str
    channel_username: str
    profile_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    bot_id: int = Field(gt=0, strict=True)
    bot_username: str = Field(min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_]+$")
    chat_id: int = Field(lt=0, strict=True)
    chat_username: str = Field(min_length=5, max_length=32, pattern=r"^[A-Za-z0-9_]+$")
    chat_title: str = Field(min_length=1, max_length=255)
    chat_type: Literal["channel"]
    member_status: Literal["administrator", "creator"]
    can_post_messages: Literal[True]
    checked_at_utc: datetime

    @model_validator(mode="after")
    def timestamp_is_aware(self) -> "GenericTargetProof":
        if self.checked_at_utc.tzinfo is None:
            raise ValueError("target proof timestamp must be timezone-aware")
        return self


class GenericMessagePayload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: str
    schema_version: int
    project_key: str
    channel_username: str
    publication_id: str
    profile_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    provider_payload_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    html_text: str = Field(min_length=1, max_length=8192)
    expected_plain_text: str = Field(min_length=1, max_length=4096)
    expected_entities: tuple[GenericMessageEntity, ...]
    parse_mode: Literal["HTML"] = "HTML"
    link_preview_disabled: Literal[True] = True

    @model_validator(mode="after")
    def validate_standard_schema(self) -> "GenericMessagePayload":
        if type(self) is GenericMessagePayload and (
            self.schema_name != "video-channel-manager.telegram-generic-message-payload" or self.schema_version != 2
        ):
            raise ValueError("standard message payload must use the v2 generic-message schema")
        return self


class GenericRichMessagePayload(GenericMessagePayload):
    """V3 rich message sent via Bot API ``sendRichMessage`` (InputRichMessage html).

    Reserved for texts whose plain length exceeds the standard 4096-character
    ``sendMessage`` ceiling. The official rich-message ceiling is 32768
    characters; bots may send rich messages without Telegram Premium.
    """

    schema_name: Literal["video-channel-manager.telegram-generic-rich-message-payload"] = (
        "video-channel-manager.telegram-generic-rich-message-payload"
    )
    schema_version: Literal[3] = 3
    html_text: str = Field(min_length=1, max_length=70000)
    expected_plain_text: str = Field(min_length=1, max_length=32768)
    rich_input_kind: Literal["html"] = "html"

    @model_validator(mode="after")
    def validate_rich_html(self) -> "GenericRichMessagePayload":
        plain, entities = parse_telegram_html(self.html_text)
        if plain != self.expected_plain_text or entities != self.expected_entities:
            raise ValueError("rich message HTML differs from its exact plain text/entities")
        if len(plain) <= 4096:
            raise ValueError("rich message payload requires plain text over 4096 characters")
        return self


class GenericRichMediaRef(BaseModel):
    """One exact JPEG bound into a rich media message by Telegram media id."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    media_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    media_path: str = Field(min_length=1, max_length=500)
    media_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    media_byte_size: int = Field(gt=0, le=10_000_000)
    media_filename: str = Field(min_length=5, max_length=128, pattern=r"^[A-Za-z0-9._-]+$")
    media_mime_type: Literal["image/jpeg"] = "image/jpeg"

    @model_validator(mode="after")
    def validate_media_path(self) -> "GenericRichMediaRef":
        path = Path(self.media_path)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("rich media path must be repository-relative without parent traversal")
        return self


_RICH_MEDIA_REFERENCE_RE = re.compile(r"tg://photo\?id=(?P<id>[A-Za-z0-9_-]{1,64})")
_RICH_MEDIA_IMG_RE = re.compile(r"<img\b[^>]*tg://photo\?id=[A-Za-z0-9_-]+[^>]*>", re.IGNORECASE)


def _strip_rich_media_tags(html_text: str) -> str:
    return _RICH_MEDIA_IMG_RE.sub("", html_text)


def _paragraphize_rich_html(html_text: str) -> str:
    """Structure bare-newline HTML into Telegram rich paragraphs.

    Release HTML authored for plain-text style uses blank lines between
    paragraphs and single newlines between lines. Telegram's rich HTML
    renderer collapses bare newlines into spaces, producing a wall of text,
    so blank-line chunks become ``<p>`` paragraphs and single newlines become
    ``<br>``. HTML that already uses ``<p>``/``<br>`` is returned unchanged,
    as is a chunk consisting of exactly one rich-media ``<img>`` reference.
    """
    folded = html_text.casefold()
    if "<p" in folded or "<br" in folded:
        return html_text
    chunks = [chunk.strip("\n") for chunk in re.split(r"\n[ \t]*\n", html_text.replace("\r\n", "\n").strip())]
    rendered: list[str] = []
    for chunk in chunks:
        if not chunk.strip():
            continue
        stripped = chunk.strip()
        if _RICH_MEDIA_IMG_RE.fullmatch(stripped):
            rendered.append(stripped)
        else:
            rendered.append("<p>" + chunk.replace("\n", "<br>") + "</p>")
    return "\n".join(rendered)


class GenericRichMediaMessagePayload(BaseModel):
    """Rich message (InputRichMessage html) with inline tg://photo media blocks.

    The html references each bound JPEG exactly once as
    ``<img src="tg://photo?id=<media_id>">``; the media tuple carries the exact
    repository bytes (path, SHA-256, size) verified before the single POST.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.telegram-generic-rich-media-message-payload"]
    schema_version: Literal[4]
    project_key: str
    channel_username: str
    publication_id: str
    profile_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    provider_payload_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    html_text: str = Field(min_length=1, max_length=70000)
    expected_plain_text: str = Field(min_length=1, max_length=32768)
    expected_entities: tuple[GenericMessageEntity, ...]
    rich_input_kind: Literal["html"] = "html"
    media: tuple[GenericRichMediaRef, ...] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def validate_rich_media_html(self) -> "GenericRichMediaMessagePayload":
        references = [match.group("id") for match in _RICH_MEDIA_REFERENCE_RE.finditer(self.html_text)]
        media_ids = [ref.media_id for ref in self.media]
        if len(set(media_ids)) != len(media_ids) or sorted(references) != sorted(media_ids):
            raise ValueError("rich media references must exactly match the bound media ids")
        plain, entities = parse_telegram_html(_strip_rich_media_tags(self.html_text))
        if plain != self.expected_plain_text or entities != self.expected_entities:
            raise ValueError("rich media HTML differs from its exact plain text/entities")
        return self


class GenericPollPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.telegram-generic-poll-payload"]
    schema_version: Literal[4, 5, 6]
    project_key: str
    channel_username: str
    publication_id: str
    profile_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    provider_payload_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    question: str = Field(min_length=1, max_length=300)
    options: tuple[str, ...] = Field(min_length=2, max_length=12)
    poll_type: Literal["regular", "quiz"]
    correct_option_ids: tuple[int, ...] | None = None
    explanation: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=1024)
    is_anonymous: bool = True
    allows_multiple_answers: bool = False
    allows_revoting: bool
    members_only: bool

    @model_validator(mode="after")
    def validate_quiz_fields(self) -> "GenericPollPayload":
        if type(self) is GenericPollPayload and self.schema_version != 4:
            raise ValueError("plain poll cannot masquerade as a specialized quiz schema")
        if any(not option.strip() or len(option) > 100 for option in self.options):
            raise ValueError("poll options must contain 1..100 visible characters")
        if self.poll_type == "quiz":
            if not self.correct_option_ids:
                raise ValueError("quiz requires at least one correct option id")
            if tuple(sorted(set(self.correct_option_ids))) != self.correct_option_ids:
                raise ValueError("quiz correct_option_ids must be unique and monotonically increasing")
            if any(index < 0 or index >= len(self.options) for index in self.correct_option_ids):
                raise ValueError("quiz correct option id is outside the options list")
            if len(self.correct_option_ids) > 1 and not self.allows_multiple_answers:
                raise ValueError("quiz with multiple correct answers must allow multiple answers")
        elif self.correct_option_ids is not None or self.explanation is not None:
            raise ValueError("regular poll must not include quiz-only fields")
        return self


class GenericIllustratedQuizPayload(GenericPollPayload):
    """V5 quiz with a reviewed JPEG revealed in the answer, not the question."""

    schema_version: Literal[5] = 5
    media_path: str = Field(min_length=1, max_length=500)
    media_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    media_byte_size: int = Field(gt=0, le=10_000_000)
    media_filename: str = Field(min_length=5, max_length=128, pattern=r"^[A-Za-z0-9._-]+$")
    media_mime_type: Literal["image/jpeg"] = "image/jpeg"

    @model_validator(mode="after")
    def validate_explanation_media(self) -> "GenericIllustratedQuizPayload":
        if self.poll_type != "quiz" or not self.explanation:
            raise ValueError("illustrated quiz requires quiz mode and explanation")
        path = Path(self.media_path)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("quiz media_path must be repository-relative without parent traversal")
        return self


class GenericTrainerQuizPayload(GenericPollPayload):
    """V6 exact LordChrist Bible trainer CTA; v4/v5 remain byte-compatible."""

    schema_version: Literal[6] = 6
    explanation_entities: tuple[GenericMessageEntity, ...]

    @model_validator(mode="after")
    def validate_trainer_explanation(self) -> "GenericTrainerQuizPayload":
        if self.project_key != "lord-god-strength" or self.channel_username.casefold() != "@lordchrist":
            raise ValueError("trainer quiz is restricted to the LordChrist channel")
        if self.poll_type != "quiz" or not self.explanation:
            raise ValueError("trainer quiz requires quiz mode and explanation")
        require_quiz_trainer_payload(self.explanation, self.explanation_entities)
        fields = self.model_dump(mode="json", exclude={"provider_payload_sha256"})
        if _sha256_payload({"kind": "trainer-quiz", **fields}) != self.provider_payload_sha256:
            raise ValueError("trainer quiz digest differs from reviewed fields")
        return self


class GenericPhotoPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.telegram-generic-photo-payload"]
    schema_version: Literal[1, 2]
    project_key: str
    channel_username: str
    publication_id: str
    profile_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    provider_payload_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    caption: str = Field(min_length=1, max_length=1024)
    media_path: str = Field(min_length=1, max_length=500)
    media_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    media_byte_size: int = Field(gt=0, le=10_000_000)
    media_filename: str = Field(min_length=5, max_length=128, pattern=r"^[A-Za-z0-9._-]+$")
    media_mime_type: Literal["image/jpeg"] = "image/jpeg"

    @model_validator(mode="after")
    def validate_media_path(self) -> "GenericPhotoPayload":
        # The legacy v1 class never accepts a v2 payload without typed HTML proof.
        # The rich-photo subclass supplies the exact v2 schema and entity checks.
        if type(self) is GenericPhotoPayload and self.schema_version != 1:
            raise ValueError("legacy photo cannot masquerade as rich-photo schema v2")
        path = Path(self.media_path)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("photo media_path must be repository-relative without parent traversal")
        return self


class GenericRichPhotoPayload(GenericPhotoPayload):
    """V2 photo caption with exact Telegram HTML and UTF-16 entity receipt proof.

    Legacy v1 photo serialization, payload digest and provider behaviour are unchanged.
    """

    schema_version: Literal[2] = 2
    expected_plain_caption: str = Field(min_length=1, max_length=1024)
    expected_caption_entities: tuple[GenericMessageEntity, ...] = ()
    parse_mode: Literal["HTML"] = "HTML"

    @model_validator(mode="after")
    def validate_rich_caption(self) -> "GenericRichPhotoPayload":
        plain, entities = parse_telegram_html(self.caption)
        if plain != self.expected_plain_caption or entities != self.expected_caption_entities:
            raise ValueError("rich photo caption HTML differs from its exact plain text/entities")
        if not entities or not any(e.type == "text_link" for e in entities):
            raise ValueError("rich photo must bind at least one clickable source link")
        return self


class GenericSendReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.telegram-generic-send-receipt"]
    schema_version: int = Field(strict=True, ge=1, le=1)
    project_key: str
    publication_id: str
    provider_payload_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    chat_id: int = Field(lt=0, strict=True)
    chat_username: str
    message_id: int = Field(gt=0, strict=True)
    message_url: str
    verified_at_utc: datetime
    provider_effect: Literal["verified"] = "verified"


def _sha256_payload(value: dict[str, Any]) -> str:
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _validate_publication_id(profile: TelegramChannelProfile, publication_id: str) -> None:
    if not publication_id.startswith(profile.publication_id_prefix):
        raise ValueError(f"publication_id must start with {profile.publication_id_prefix!r}")
    if len(publication_id) > 96:
        raise ValueError("publication_id is too long")


def _require_provider_write_authorized(profile: TelegramChannelProfile) -> None:
    if not profile.provider_writes_authorized:
        raise ValueError("provider writes are not authorized by the selected Telegram channel profile")


def render_message_payload(
    profile: TelegramChannelProfile,
    *,
    publication_id: str,
    html_text: str,
) -> GenericMessagePayload:
    _validate_publication_id(profile, publication_id)
    expected_plain_text, expected_entities = parse_telegram_html(html_text)
    if len(expected_plain_text) > 4096:
        raise ValueError("Telegram message exceeds 4096 plain-text characters")
    digest_input: dict[str, Any] = {
        "kind": "message",
        "project_key": profile.project_key,
        "channel_username": profile.channel_username,
        "publication_id": publication_id,
        "profile_sha256": profile.digest,
        "html_text": html_text,
        "expected_plain_text": expected_plain_text,
        "expected_entities": [entity.model_dump(mode="json") for entity in expected_entities],
        "parse_mode": "HTML",
        "link_preview_disabled": True,
    }
    return GenericMessagePayload(
        schema_name="video-channel-manager.telegram-generic-message-payload",
        schema_version=2,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        publication_id=publication_id,
        profile_sha256=profile.digest,
        provider_payload_sha256=_sha256_payload(digest_input),
        html_text=html_text,
        expected_plain_text=expected_plain_text,
        expected_entities=expected_entities,
    )


def render_rich_message_payload(
    profile: TelegramChannelProfile,
    *,
    publication_id: str,
    html_text: str,
) -> GenericRichMessagePayload:
    _validate_publication_id(profile, publication_id)
    html_text = _paragraphize_rich_html(html_text)
    expected_plain_text, expected_entities = parse_telegram_html(html_text)
    if len(expected_plain_text) > 32768:
        raise ValueError("Telegram rich message exceeds 32768 plain-text characters")
    if len(expected_plain_text) <= 4096:
        raise ValueError("rich message payload requires plain text over 4096 characters")
    digest_input: dict[str, Any] = {
        "kind": "rich-message",
        "project_key": profile.project_key,
        "channel_username": profile.channel_username,
        "publication_id": publication_id,
        "profile_sha256": profile.digest,
        "html_text": html_text,
        "expected_plain_text": expected_plain_text,
        "expected_entities": [entity.model_dump(mode="json") for entity in expected_entities],
        "rich_input_kind": "html",
    }
    return GenericRichMessagePayload(
        schema_name="video-channel-manager.telegram-generic-rich-message-payload",
        schema_version=3,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        publication_id=publication_id,
        profile_sha256=profile.digest,
        provider_payload_sha256=_sha256_payload(digest_input),
        html_text=html_text,
        expected_plain_text=expected_plain_text,
        expected_entities=expected_entities,
        rich_input_kind="html",
    )


def rich_media_ref_from_path(media_id: str, media_path: str | Path, *, root: Path | None = None) -> GenericRichMediaRef:
    """Bind one local JPEG file into a rich media reference (exact bytes -> SHA-256/size)."""

    path = Path(media_path)
    try:
        data = ((root / path) if root is not None else path).read_bytes()
    except OSError as exc:
        raise LocalMediaUnavailable(f"unable to read exact rich media file: {media_path}") from exc
    return GenericRichMediaRef(
        media_id=media_id,
        media_path=str(path),
        media_sha256="sha256:" + hashlib.sha256(data).hexdigest(),
        media_byte_size=len(data),
        media_filename=path.name,
    )


def render_rich_media_message_payload(
    profile: TelegramChannelProfile,
    *,
    publication_id: str,
    html_text: str,
    media: tuple[GenericRichMediaRef, ...],
) -> GenericRichMediaMessagePayload:
    _validate_publication_id(profile, publication_id)
    html_text = _paragraphize_rich_html(html_text)
    references = [match.group("id") for match in _RICH_MEDIA_REFERENCE_RE.finditer(html_text)]
    media_ids = [ref.media_id for ref in media]
    if len(set(media_ids)) != len(media_ids) or sorted(references) != sorted(media_ids):
        raise ValueError("rich media references must exactly match the bound media ids")
    expected_plain_text, expected_entities = parse_telegram_html(_strip_rich_media_tags(html_text))
    if len(expected_plain_text) > 32768:
        raise ValueError("Telegram rich media message exceeds 32768 plain-text characters")
    digest_input: dict[str, Any] = {
        "kind": "rich-media-message",
        "project_key": profile.project_key,
        "channel_username": profile.channel_username,
        "publication_id": publication_id,
        "profile_sha256": profile.digest,
        "html_text": html_text,
        "expected_plain_text": expected_plain_text,
        "expected_entities": [entity.model_dump(mode="json") for entity in expected_entities],
        "rich_input_kind": "html",
        "media": [ref.model_dump(mode="json") for ref in media],
    }
    return GenericRichMediaMessagePayload(
        schema_name="video-channel-manager.telegram-generic-rich-media-message-payload",
        schema_version=4,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        publication_id=publication_id,
        profile_sha256=profile.digest,
        provider_payload_sha256=_sha256_payload(digest_input),
        html_text=html_text,
        expected_plain_text=expected_plain_text,
        expected_entities=expected_entities,
        rich_input_kind="html",
        media=media,
    )


def render_poll_payload(
    profile: TelegramChannelProfile,
    *,
    publication_id: str,
    question: str,
    options: tuple[str, ...],
    poll_type: Literal["regular", "quiz"],
    correct_option_ids: tuple[int, ...] | None = None,
    explanation: str | None = None,
    description: str | None = None,
    is_anonymous: bool = True,
    allows_multiple_answers: bool = False,
    allows_revoting: bool | None = None,
    members_only: bool = False,
) -> GenericPollPayload:
    _validate_publication_id(profile, publication_id)
    effective_allows_revoting = poll_type == "regular" if allows_revoting is None else allows_revoting
    digest_input: dict[str, Any] = {
        "kind": "poll",
        "project_key": profile.project_key,
        "channel_username": profile.channel_username,
        "publication_id": publication_id,
        "profile_sha256": profile.digest,
        "question": question,
        "options": list(options),
        "poll_type": poll_type,
        "correct_option_ids": list(correct_option_ids) if correct_option_ids is not None else None,
        "explanation": explanation,
        "description": description,
        "is_anonymous": is_anonymous,
        "allows_multiple_answers": allows_multiple_answers,
        "allows_revoting": effective_allows_revoting,
        "members_only": members_only,
    }
    return GenericPollPayload(
        schema_name="video-channel-manager.telegram-generic-poll-payload",
        schema_version=4,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        publication_id=publication_id,
        profile_sha256=profile.digest,
        provider_payload_sha256=_sha256_payload(digest_input),
        question=question,
        options=options,
        poll_type=poll_type,
        correct_option_ids=correct_option_ids,
        explanation=explanation,
        description=description,
        is_anonymous=is_anonymous,
        allows_multiple_answers=allows_multiple_answers,
        allows_revoting=effective_allows_revoting,
        members_only=members_only,
    )


def render_illustrated_quiz_payload(
    profile: TelegramChannelProfile,
    *,
    publication_id: str,
    question: str,
    options: tuple[str, ...],
    correct_option_ids: tuple[int, ...],
    explanation: str,
    media_path: str,
    media_sha256: str,
    media_byte_size: int,
    media_filename: str,
    description: str | None = None,
    allows_multiple_answers: bool = False,
) -> GenericIllustratedQuizPayload:
    base = render_poll_payload(
        profile,
        publication_id=publication_id,
        question=question,
        options=options,
        poll_type="quiz",
        correct_option_ids=correct_option_ids,
        explanation=explanation,
        description=description,
        allows_multiple_answers=allows_multiple_answers,
    )
    fields = base.model_dump(mode="json")
    fields.update(
        schema_version=5,
        media_path=media_path,
        media_sha256=media_sha256,
        media_byte_size=media_byte_size,
        media_filename=media_filename,
        media_mime_type="image/jpeg",
    )
    fields.pop("provider_payload_sha256")
    fields["provider_payload_sha256"] = _sha256_payload({"kind": "illustrated-quiz", **fields})
    return GenericIllustratedQuizPayload.model_validate(fields)


def render_trainer_quiz_payload(
    profile: TelegramChannelProfile,
    *,
    publication_id: str,
    question: str,
    options: tuple[str, ...],
    correct_option_ids: tuple[int, ...],
    explanation: str,
    description: str | None = None,
) -> GenericTrainerQuizPayload:
    rendered, entities = render_quiz_trainer_explanation(explanation)
    base = render_poll_payload(
        profile,
        publication_id=publication_id,
        question=question,
        options=options,
        poll_type="quiz",
        correct_option_ids=correct_option_ids,
        explanation=rendered,
        description=description,
    )
    fields = base.model_dump(mode="json", exclude={"provider_payload_sha256"})
    fields.update(schema_version=6, explanation_entities=[entity.model_dump(mode="json") for entity in entities])
    fields["provider_payload_sha256"] = _sha256_payload({"kind": "trainer-quiz", **fields})
    return GenericTrainerQuizPayload.model_validate(fields)


def render_photo_payload(
    profile: TelegramChannelProfile,
    *,
    publication_id: str,
    caption: str,
    media_path: str,
    media_sha256: str,
    media_byte_size: int,
    media_filename: str,
) -> GenericPhotoPayload:
    _validate_publication_id(profile, publication_id)
    digest_input: dict[str, Any] = {
        "kind": "photo",
        "project_key": profile.project_key,
        "channel_username": profile.channel_username,
        "publication_id": publication_id,
        "profile_sha256": profile.digest,
        "caption": caption,
        "media_path": media_path,
        "media_sha256": media_sha256,
        "media_byte_size": media_byte_size,
        "media_filename": media_filename,
        "media_mime_type": "image/jpeg",
    }
    return GenericPhotoPayload(
        schema_name="video-channel-manager.telegram-generic-photo-payload",
        schema_version=1,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        publication_id=publication_id,
        profile_sha256=profile.digest,
        provider_payload_sha256=_sha256_payload(digest_input),
        caption=caption,
        media_path=media_path,
        media_sha256=media_sha256,
        media_byte_size=media_byte_size,
        media_filename=media_filename,
    )


def render_rich_photo_payload(
    profile: TelegramChannelProfile,
    *,
    publication_id: str,
    html_caption: str,
    media_path: str,
    media_sha256: str,
    media_byte_size: int,
    media_filename: str,
) -> GenericRichPhotoPayload:
    _validate_publication_id(profile, publication_id)
    plain, entities = parse_telegram_html(html_caption)
    if len(plain) > 1024:
        raise ValueError("Telegram photo caption exceeds 1024 visible characters")
    canonical_entities = [entity.model_dump(mode="json") for entity in entities]
    digest_input: dict[str, Any] = {
        "kind": "photo-rich-html",
        "project_key": profile.project_key,
        "channel_username": profile.channel_username,
        "publication_id": publication_id,
        "profile_sha256": profile.digest,
        "caption": html_caption,
        "expected_plain_caption": plain,
        "expected_caption_entities": canonical_entities,
        "parse_mode": "HTML",
        "media_path": media_path,
        "media_sha256": media_sha256,
        "media_byte_size": media_byte_size,
        "media_filename": media_filename,
        "media_mime_type": "image/jpeg",
    }
    return GenericRichPhotoPayload(
        schema_name="video-channel-manager.telegram-generic-photo-payload",
        schema_version=2,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        publication_id=publication_id,
        profile_sha256=profile.digest,
        provider_payload_sha256=_sha256_payload(digest_input),
        caption=html_caption,
        expected_plain_caption=plain,
        expected_caption_entities=entities,
        media_path=media_path,
        media_sha256=media_sha256,
        media_byte_size=media_byte_size,
        media_filename=media_filename,
    )


def _validate_channel_record(
    chat: dict[str, Any],
    *,
    profile: TelegramChannelProfile,
    expected_chat_id: int,
) -> tuple[int, str, Literal["channel"]]:
    actual_chat_id = chat.get("id")
    if type(actual_chat_id) is not int:
        raise TelegramApiError("Telegram channel has no valid numeric id", provider_effect="not_dispatched")
    actual_username = str(chat.get("username") or "")
    actual_type = str(chat.get("type") or "")
    if actual_chat_id != expected_chat_id:
        raise TelegramApiError(
            "resolved Telegram channel id does not match configured target", provider_effect="not_dispatched"
        )
    if actual_username.casefold() != profile.bare_username.casefold():
        raise TelegramApiError(
            "resolved Telegram channel username does not match configured target", provider_effect="not_dispatched"
        )
    if actual_type != "channel":
        raise TelegramApiError("resolved Telegram target is not a channel", provider_effect="not_dispatched")
    return actual_chat_id, actual_username, "channel"


def preflight_channel(
    profile: TelegramChannelProfile,
    *,
    token: str,
    expected_chat_id: int,
    expected_bot_id: int,
    expected_bot_username: str,
    api_base: str = DEFAULT_API_BASE,
    client: httpx.Client | None = None,
    now: datetime | None = None,
) -> GenericTargetProof:
    own_client = client is None
    http_client = client or httpx.Client(
        timeout=httpx.Timeout(connect=15, read=30, write=30, pool=15),
        transport=httpx.HTTPTransport(retries=READ_ONLY_TRANSPORT_RETRIES),
        follow_redirects=False,
        trust_env=False,
    )
    try:
        me = _result_dict(
            _api_call(http_client, api_base=api_base, token=token, method="getMe", payload={}, mutation=False),
            method="getMe",
            provider_effect="not_dispatched",
        )
        bot_id = me.get("id")
        if type(bot_id) is not int:
            raise TelegramApiError("resolved bot has no valid numeric id", provider_effect="not_dispatched")
        bot_username = str(me.get("username") or "")
        if me.get("is_bot") is not True:
            raise TelegramApiError("configured credential did not resolve to a bot", provider_effect="not_dispatched")
        if bot_id != expected_bot_id:
            raise TelegramApiError("resolved bot id does not match configured bot", provider_effect="not_dispatched")
        if bot_username.casefold() != expected_bot_username.removeprefix("@").casefold():
            raise TelegramApiError(
                "resolved bot username does not match configured bot", provider_effect="not_dispatched"
            )

        numeric_chat = _result_dict(
            _api_call(
                http_client,
                api_base=api_base,
                token=token,
                method="getChat",
                payload={"chat_id": expected_chat_id},
                mutation=False,
            ),
            method="getChat",
            provider_effect="not_dispatched",
        )
        actual_chat_id, actual_username, actual_type = _validate_channel_record(
            numeric_chat,
            profile=profile,
            expected_chat_id=expected_chat_id,
        )
        alias_chat = _result_dict(
            _api_call(
                http_client,
                api_base=api_base,
                token=token,
                method="getChat",
                payload={"chat_id": profile.channel_username},
                mutation=False,
            ),
            method="getChat",
            provider_effect="not_dispatched",
        )
        _validate_channel_record(alias_chat, profile=profile, expected_chat_id=expected_chat_id)

        membership = _result_dict(
            _api_call(
                http_client,
                api_base=api_base,
                token=token,
                method="getChatMember",
                payload={"chat_id": actual_chat_id, "user_id": bot_id},
                mutation=False,
            ),
            method="getChatMember",
            provider_effect="not_dispatched",
        )
        member_user = membership.get("user")
        if not isinstance(member_user, dict):
            raise TelegramApiError("posting membership proof has no bot identity", provider_effect="not_dispatched")
        member_user_id = member_user.get("id")
        if type(member_user_id) is not int:
            raise TelegramApiError("posting membership proof has invalid bot id", provider_effect="not_dispatched")
        member_username = str(member_user.get("username") or "")
        if member_user_id != bot_id or member_user.get("is_bot") is not True:
            raise TelegramApiError(
                "posting membership proof resolved a different bot", provider_effect="not_dispatched"
            )
        if member_username.casefold() != bot_username.casefold():
            raise TelegramApiError("posting membership proof bot username mismatch", provider_effect="not_dispatched")
        status = str(membership.get("status") or "")
        if status not in {"administrator", "creator"}:
            raise TelegramApiError("posting bot is not a channel administrator", provider_effect="not_dispatched")
        can_post = status == "creator" or membership.get("can_post_messages") is True
        if not can_post:
            raise TelegramApiError("posting bot lacks can_post_messages", provider_effect="not_dispatched")
        member_status = cast(Literal["administrator", "creator"], status)

        return GenericTargetProof(
            schema_name="video-channel-manager.telegram-generic-target-proof",
            schema_version=1,
            project_key=profile.project_key,
            channel_username=profile.channel_username,
            profile_sha256=profile.digest,
            bot_id=bot_id,
            bot_username=bot_username,
            chat_id=actual_chat_id,
            chat_username=actual_username,
            chat_title=str(numeric_chat.get("title") or profile.channel_title),
            chat_type=actual_type,
            member_status=member_status,
            can_post_messages=True,
            checked_at_utc=now or datetime.now(tz=UTC),
        )
    finally:
        if own_client:
            http_client.close()


def _verified_target(profile: TelegramChannelProfile, target: GenericTargetProof, now: datetime) -> None:
    if target.project_key != profile.project_key or target.profile_sha256 != profile.digest:
        raise ValueError("target proof is not bound to the selected channel profile")
    if target.channel_username.casefold() != profile.channel_username.casefold():
        raise ValueError("target proof channel username differs from the selected profile")
    age = now - target.checked_at_utc.astimezone(UTC)
    if age < -timedelta(minutes=1) or age > timedelta(minutes=15):
        raise ValueError("target proof is stale or has an invalid future timestamp")


def _receipt(
    profile: TelegramChannelProfile,
    *,
    publication_id: str,
    payload_sha256: str,
    target: GenericTargetProof,
    message_id: int,
    now: datetime,
) -> GenericSendReceipt:
    return GenericSendReceipt(
        schema_name="video-channel-manager.telegram-generic-send-receipt",
        schema_version=1,
        project_key=profile.project_key,
        publication_id=publication_id,
        provider_payload_sha256=payload_sha256,
        chat_id=target.chat_id,
        chat_username=target.chat_username,
        message_id=message_id,
        message_url=f"https://t.me/{target.chat_username}/{message_id}",
        verified_at_utc=now,
    )


def _verify_returned_chat(message: dict[str, Any], target: GenericTargetProof) -> None:
    returned_chat = message.get("chat")
    if not isinstance(returned_chat, dict):
        raise TelegramApiError("Telegram returned a message without chat identity", provider_effect="may_exist")
    returned_chat_id = returned_chat.get("id")
    if type(returned_chat_id) is not int:
        raise TelegramApiError("Telegram returned an invalid message chat id", provider_effect="may_exist")
    returned_username = str(returned_chat.get("username") or "")
    returned_type = str(returned_chat.get("type") or "")
    if (
        returned_chat_id != target.chat_id
        or returned_username.casefold() != target.chat_username.casefold()
        or returned_type != "channel"
    ):
        raise TelegramApiError("Telegram returned a message for an unexpected chat", provider_effect="may_exist")


def _message_id(message: dict[str, Any]) -> int:
    message_id = message.get("message_id")
    if type(message_id) is not int or message_id <= 0:
        raise TelegramApiError("Telegram returned an invalid message_id", provider_effect="may_exist")
    return message_id


def _payload_has_previewable_url(payload: GenericMessagePayload) -> bool:
    if any(entity.type == "text_link" for entity in payload.expected_entities):
        return True
    return _PREVIEWABLE_URL_RE.search(payload.expected_plain_text) is not None


def _verify_returned_link_preview(message: dict[str, Any], payload: GenericMessagePayload) -> None:
    returned_preview = message.get("link_preview_options")
    if returned_preview is None:
        if _payload_has_previewable_url(payload):
            raise TelegramApiError(
                "Telegram omitted link-preview semantics for a URL-bearing provider payload",
                provider_effect="may_exist",
            )
        return
    if not isinstance(returned_preview, dict) or returned_preview.get("is_disabled") is not True:
        raise TelegramApiError(
            "Telegram returned link-preview semantics that differ from the exact provider payload",
            provider_effect="may_exist",
        )


class _PhotoMultipartClient:
    def __init__(self, client: httpx.Client, payload: GenericPhotoPayload, media: bytes) -> None:
        self._client = client
        self._payload = payload
        self._media = media

    def post(self, url: str, *, json: dict[str, Any]) -> httpx.Response:
        if int(json.get("chat_id", 0)) == 0 or str(json.get("caption") or "") != self._payload.caption:
            raise ValueError("photo adapter received a provider payload that differs from the exact photo payload")
        is_rich = isinstance(self._payload, GenericRichPhotoPayload)
        if is_rich and json.get("parse_mode") != "HTML":
            raise ValueError("rich photo adapter requires exact HTML parse mode")
        if not is_rich and "parse_mode" in json:
            raise ValueError("legacy photo adapter cannot silently introduce HTML formatting")
        provider_data = {"chat_id": str(json["chat_id"]), "caption": self._payload.caption}
        if is_rich:
            provider_data["parse_mode"] = "HTML"
        return self._client.post(
            url,
            data=provider_data,
            files={"photo": (self._payload.media_filename, self._media, self._payload.media_mime_type)},
        )


def _read_exact_photo_media(payload: GenericPhotoPayload | GenericIllustratedQuizPayload) -> bytes:
    try:
        media = Path(payload.media_path).read_bytes()
    except OSError as exc:
        raise LocalMediaUnavailable(f"unable to read exact Telegram photo media: {payload.media_path}") from exc
    if len(media) != payload.media_byte_size:
        raise LocalMediaUnavailable("Telegram photo media byte-size differs from reviewed payload")
    actual_sha256 = "sha256:" + hashlib.sha256(media).hexdigest()
    if actual_sha256 != payload.media_sha256:
        raise LocalMediaUnavailable("Telegram photo media SHA-256 differs from reviewed payload")
    return media


def _multipart_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


class _QuizMultipartClient:
    def __init__(self, client: httpx.Client, payload: GenericIllustratedQuizPayload, media: bytes) -> None:
        self._client = client
        self._payload = payload
        self._media = media

    def post(self, url: str, *, json: dict[str, Any]) -> httpx.Response:
        if json.get("explanation_media") != {"type": "photo", "media": "attach://explanation_photo"}:
            raise ValueError("quiz adapter requires exact explanation attachment")
        # Telegram multipart requires JSON serialization of arrays, booleans and objects.
        data = {key: value if isinstance(value, str) else _multipart_json(value) for key, value in json.items()}
        return self._client.post(
            url,
            data=data,
            files={"explanation_photo": (self._payload.media_filename, self._media, self._payload.media_mime_type)},
        )


def send_message_once(
    profile: TelegramChannelProfile,
    target: GenericTargetProof,
    payload: GenericMessagePayload,
    *,
    token: str,
    api_base: str = DEFAULT_API_BASE,
    client: httpx.Client | None = None,
    now: datetime | None = None,
) -> GenericSendReceipt:
    _require_provider_write_authorized(profile)
    target_check_now = now or datetime.now(tz=UTC)
    _verified_target(profile, target, target_check_now)
    if payload.project_key != profile.project_key or payload.profile_sha256 != profile.digest:
        raise ValueError("message payload is not bound to the selected channel profile")
    if payload.channel_username.casefold() != profile.channel_username.casefold():
        raise ValueError("message payload target differs from selected channel profile")

    own_client = client is None
    http_client = client or httpx.Client(
        timeout=httpx.Timeout(connect=15, read=45, write=30, pool=15),
        transport=httpx.HTTPTransport(retries=MUTATION_TRANSPORT_RETRIES),
        follow_redirects=False,
        trust_env=False,
    )
    try:
        message = _result_dict(
            _api_call(
                http_client,
                api_base=api_base,
                token=token,
                method="sendMessage",
                payload={
                    "chat_id": target.chat_id,
                    "text": payload.html_text,
                    "parse_mode": payload.parse_mode,
                    "link_preview_options": {"is_disabled": payload.link_preview_disabled},
                },
                mutation=True,
            ),
            method="sendMessage",
            provider_effect="may_exist",
        )
        _verify_returned_chat(message, target)
        if str(message.get("text") or "") != payload.expected_plain_text:
            raise TelegramApiError(
                "Telegram returned plain text that differs from the exact provider payload",
                provider_effect="may_exist",
            )
        if not message_entities_match(payload.expected_entities, message.get("entities")):
            raise TelegramApiError(
                "Telegram returned formatting or source-link entities that differ from the exact provider payload",
                provider_effect="may_exist",
            )
        _verify_returned_link_preview(message, payload)
        message_id = _message_id(message)
        return _receipt(
            profile,
            publication_id=payload.publication_id,
            payload_sha256=payload.provider_payload_sha256,
            target=target,
            message_id=message_id,
            now=now or datetime.now(tz=UTC),
        )
    finally:
        if own_client:
            http_client.close()


def _rich_text_fragments(value: Any) -> list[str]:
    fragments: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "text" and isinstance(item, str):
                fragments.append(item)
            else:
                fragments.extend(_rich_text_fragments(item))
    elif isinstance(value, list):
        for item in value:
            fragments.extend(_rich_text_fragments(item))
    return fragments


def _rich_visible_text(value: Any) -> str:
    """Visible text of a returned RichMessage, blocks joined as paragraphs."""
    if isinstance(value, dict) and isinstance(value.get("blocks"), list):
        return "\n\n".join("".join(_rich_text_fragments(block)) for block in value["blocks"])
    return "".join(_rich_text_fragments(value))


def _normalize_visible_text(text: str) -> str:
    """Canonical visible text for rich-return verification.

    Telegram may normalize emoji/symbol glyphs (custom-emoji entities,
    divider runs) and line-break representation in the returned rich text,
    so comparison drops So-category symbols, variation selectors and
    joiners, then drops all whitespace. Content characters and their order
    are still compared exactly: lost or substituted words fail verification.
    """
    kept = "".join(ch for ch in text if unicodedata.category(ch) != "So" and ch not in "\ufe0f\u200d\u200c\u00ad")
    return "".join(kept.split())


def send_rich_message_once(
    profile: TelegramChannelProfile,
    target: GenericTargetProof,
    payload: GenericRichMessagePayload,
    *,
    token: str,
    api_base: str = DEFAULT_API_BASE,
    client: httpx.Client | None = None,
    now: datetime | None = None,
) -> GenericSendReceipt:
    _require_provider_write_authorized(profile)
    target_check_now = now or datetime.now(tz=UTC)
    _verified_target(profile, target, target_check_now)
    if payload.project_key != profile.project_key or payload.profile_sha256 != profile.digest:
        raise ValueError("rich message payload is not bound to the selected channel profile")
    if payload.channel_username.casefold() != profile.channel_username.casefold():
        raise ValueError("rich message payload target differs from selected channel profile")

    own_client = client is None
    http_client = client or httpx.Client(
        timeout=httpx.Timeout(connect=15, read=45, write=30, pool=15),
        transport=httpx.HTTPTransport(retries=MUTATION_TRANSPORT_RETRIES),
        follow_redirects=False,
        trust_env=False,
    )
    try:
        message = _result_dict(
            _api_call(
                http_client,
                api_base=api_base,
                token=token,
                method="sendRichMessage",
                payload={
                    "chat_id": target.chat_id,
                    "rich_message": {"html": payload.html_text},
                },
                mutation=True,
            ),
            method="sendRichMessage",
            provider_effect="may_exist",
        )
        _verify_returned_chat(message, target)
        returned_rich = message.get("rich_message")
        if not isinstance(returned_rich, dict):
            raise TelegramApiError(
                "Telegram returned no rich_message for the rich payload",
                provider_effect="may_exist",
            )
        returned_text = _rich_visible_text(returned_rich)
        if _normalize_visible_text(returned_text) != _normalize_visible_text(payload.expected_plain_text):
            raise TelegramApiError(
                "Telegram returned rich text that differs from the exact provider payload",
                provider_effect="may_exist",
            )
        message_id = _message_id(message)
        return _receipt(
            profile,
            publication_id=payload.publication_id,
            payload_sha256=payload.provider_payload_sha256,
            target=target,
            message_id=message_id,
            now=now or datetime.now(tz=UTC),
        )
    finally:
        if own_client:
            http_client.close()


def _read_exact_rich_media(payload: GenericRichMediaMessagePayload) -> dict[str, bytes]:
    media_by_id: dict[str, bytes] = {}
    for ref in payload.media:
        try:
            data = Path(ref.media_path).read_bytes()
        except OSError as exc:
            raise LocalMediaUnavailable(f"unable to read exact rich media file: {ref.media_path}") from exc
        if len(data) != ref.media_byte_size:
            raise LocalMediaUnavailable("rich media byte-size differs from reviewed payload")
        if "sha256:" + hashlib.sha256(data).hexdigest() != ref.media_sha256:
            raise LocalMediaUnavailable("rich media SHA-256 differs from reviewed payload")
        media_by_id[ref.media_id] = data
    return media_by_id


def _expected_rich_media_message(payload: GenericRichMediaMessagePayload) -> dict[str, Any]:
    return {
        "html": payload.html_text,
        "media": [
            {"id": ref.media_id, "media": {"type": "photo", "media": f"attach://{ref.media_id}"}}
            for ref in payload.media
        ],
    }


class _RichMediaMultipartClient:
    def __init__(
        self,
        client: httpx.Client,
        payload: GenericRichMediaMessagePayload,
        media_by_id: dict[str, bytes],
    ) -> None:
        self._client = client
        self._payload = payload
        self._media_by_id = media_by_id

    def post(self, url: str, *, json: dict[str, Any]) -> httpx.Response:
        if int(json.get("chat_id", 0)) == 0 or json.get("rich_message") != _expected_rich_media_message(self._payload):
            raise ValueError("rich media adapter received a provider payload that differs from the exact payload")
        files = {
            ref.media_id: (ref.media_filename, self._media_by_id[ref.media_id], ref.media_mime_type)
            for ref in self._payload.media
        }
        return self._client.post(
            url,
            data={"chat_id": str(json["chat_id"]), "rich_message": _multipart_json(json["rich_message"])},
            files=files,
        )


def send_rich_media_message_once(
    profile: TelegramChannelProfile,
    target: GenericTargetProof,
    payload: GenericRichMediaMessagePayload,
    *,
    token: str,
    api_base: str = DEFAULT_API_BASE,
    client: httpx.Client | None = None,
    now: datetime | None = None,
) -> GenericSendReceipt:
    _require_provider_write_authorized(profile)
    target_check_now = now or datetime.now(tz=UTC)
    _verified_target(profile, target, target_check_now)
    if payload.project_key != profile.project_key or payload.profile_sha256 != profile.digest:
        raise ValueError("rich media message payload is not bound to the selected channel profile")
    if payload.channel_username.casefold() != profile.channel_username.casefold():
        raise ValueError("rich media message payload target differs from selected channel profile")
    media_by_id = _read_exact_rich_media(payload)

    own_client = client is None
    http_client = client or httpx.Client(
        timeout=httpx.Timeout(connect=15, read=45, write=45, pool=15),
        transport=httpx.HTTPTransport(retries=MUTATION_TRANSPORT_RETRIES),
        follow_redirects=False,
        trust_env=False,
    )
    adapter = _RichMediaMultipartClient(http_client, payload, media_by_id)
    try:
        message = _result_dict(
            _api_call(
                cast(httpx.Client, adapter),
                api_base=api_base,
                token=token,
                method="sendRichMessage",
                payload={"chat_id": target.chat_id, "rich_message": _expected_rich_media_message(payload)},
                mutation=True,
            ),
            method="sendRichMessage",
            provider_effect="may_exist",
        )
        _verify_returned_chat(message, target)
        returned_rich = message.get("rich_message")
        if not isinstance(returned_rich, dict):
            raise TelegramApiError(
                "Telegram returned no rich_message for the rich media payload",
                provider_effect="may_exist",
            )
        returned_text = _rich_visible_text(returned_rich)
        if _normalize_visible_text(returned_text) != _normalize_visible_text(payload.expected_plain_text):
            raise TelegramApiError(
                "Telegram returned rich text that differs from the exact provider payload",
                provider_effect="may_exist",
            )
        message_id = _message_id(message)
        return _receipt(
            profile,
            publication_id=payload.publication_id,
            payload_sha256=payload.provider_payload_sha256,
            target=target,
            message_id=message_id,
            now=now or datetime.now(tz=UTC),
        )
    finally:
        if own_client:
            http_client.close()


def send_poll_once(
    profile: TelegramChannelProfile,
    target: GenericTargetProof,
    payload: GenericPollPayload,
    *,
    token: str,
    api_base: str = DEFAULT_API_BASE,
    client: httpx.Client | None = None,
    now: datetime | None = None,
    quiz_execution: QuizRolloutExecution | None = None,
    dispatch_envelope: GenericDispatchEnvelope | None = None,
    dispatch_admission: str | None = None,
) -> GenericSendReceipt:
    # This transport can be called directly, without the release CLI.  Sequential
    # QUIZ releases additionally require the exact durable attempt and a
    # process-local capability issued by the persisted-claim transaction.  A
    # context or an existing claim alone is not permission to replay a payload.
    if quiz_execution is None:
        if dispatch_envelope is not None or dispatch_admission is not None:
            raise EditorialExecutionHold("sequential QUIZ dispatch evidence requires its exact execution context")
        require_quiz_target_not_held(
            channel_username=target.channel_username,
            chat_id=target.chat_id,
            poll_type=payload.poll_type,
            payload=payload,
        )
    else:
        claim_commit = quiz_execution.require_dispatch(envelope=dispatch_envelope, payload=payload, target=target)
        _consume_quiz_dispatch_admission(
            token=dispatch_admission,
            quiz_execution=quiz_execution,
            envelope=cast("GenericDispatchEnvelope", dispatch_envelope),
            claim_commit=claim_commit,
        )
    _require_provider_write_authorized(profile)
    target_check_now = now or datetime.now(tz=UTC)
    _verified_target(profile, target, target_check_now)
    if payload.project_key != profile.project_key or payload.profile_sha256 != profile.digest:
        raise ValueError("poll payload is not bound to the selected channel profile")
    if payload.channel_username.casefold() != profile.channel_username.casefold():
        raise ValueError("poll payload target differs from selected channel profile")

    provider_payload: dict[str, Any] = {
        "chat_id": target.chat_id,
        "question": payload.question,
        "options": [{"text": option} for option in payload.options],
        "type": payload.poll_type,
        "is_anonymous": payload.is_anonymous,
        "allows_multiple_answers": payload.allows_multiple_answers,
        "allows_revoting": payload.allows_revoting,
        "members_only": payload.members_only,
    }
    if payload.description:
        provider_payload["description"] = payload.description
    if payload.poll_type == "quiz":
        provider_payload["correct_option_ids"] = list(payload.correct_option_ids or ())
        if payload.explanation:
            provider_payload["explanation"] = payload.explanation

    if isinstance(payload, GenericTrainerQuizPayload):
        # Revalidate even model_copy/construct callers before any provider request.
        payload = GenericTrainerQuizPayload.model_validate(payload.model_dump(mode="json"))
        if target.chat_id != -1001295216957 or target.chat_username.casefold() != "lordchrist":
            raise ValueError("trainer quiz requires the exact LordChrist chat")
        provider_payload["explanation_entities"] = [
            entity.model_dump(mode="json") for entity in payload.explanation_entities
        ]

    media = None
    if isinstance(payload, GenericIllustratedQuizPayload):
        fields = payload.model_dump(mode="json", exclude={"provider_payload_sha256"})
        if _sha256_payload({"kind": "illustrated-quiz", **fields}) != payload.provider_payload_sha256:
            raise ValueError("illustrated quiz digest differs from reviewed fields")
        media = _read_exact_photo_media(payload)
        provider_payload["explanation_media"] = {"type": "photo", "media": "attach://explanation_photo"}

    own_client = client is None
    http_client = client or httpx.Client(
        timeout=httpx.Timeout(connect=15, read=45, write=30, pool=15),
        transport=httpx.HTTPTransport(retries=MUTATION_TRANSPORT_RETRIES),
        follow_redirects=False,
        trust_env=False,
    )
    try:
        request_client = http_client
        if isinstance(payload, GenericIllustratedQuizPayload) and media is not None:
            request_client = cast(httpx.Client, _QuizMultipartClient(http_client, payload, media))
        message = _result_dict(
            _api_call(
                request_client,
                api_base=api_base,
                token=token,
                method="sendPoll",
                payload=provider_payload,
                mutation=True,
            ),
            method="sendPoll",
            provider_effect="may_exist",
        )
        _verify_returned_chat(message, target)
        poll = message.get("poll")
        if not isinstance(poll, dict):
            raise TelegramApiError("Telegram returned a message without poll data", provider_effect="may_exist")
        if str(poll.get("question") or "") != payload.question or str(poll.get("type") or "") != payload.poll_type:
            raise TelegramApiError(
                "Telegram returned poll metadata that differs from payload", provider_effect="may_exist"
            )
        raw_options = poll.get("options")
        if not isinstance(raw_options, list):
            raise TelegramApiError("Telegram returned invalid poll options", provider_effect="may_exist")
        returned_options = tuple(str(option.get("text") or "") for option in raw_options if isinstance(option, dict))
        if returned_options != payload.options:
            raise TelegramApiError(
                "Telegram returned poll options that differ from payload", provider_effect="may_exist"
            )
        if poll.get("is_anonymous") is not payload.is_anonymous:
            raise TelegramApiError(
                "Telegram returned poll anonymity that differs from payload", provider_effect="may_exist"
            )
        if poll.get("allows_multiple_answers") is not payload.allows_multiple_answers:
            raise TelegramApiError(
                "Telegram returned poll multiple-answer semantics that differ from payload", provider_effect="may_exist"
            )
        if poll.get("allows_revoting") is not payload.allows_revoting:
            raise TelegramApiError(
                "Telegram returned poll revoting semantics that differ from payload", provider_effect="may_exist"
            )
        if poll.get("members_only") is not payload.members_only:
            raise TelegramApiError(
                "Telegram returned poll membership semantics that differ from payload", provider_effect="may_exist"
            )
        if str(poll.get("description") or "") != (payload.description or ""):
            raise TelegramApiError(
                "Telegram returned poll description that differs from payload", provider_effect="may_exist"
            )
        if payload.poll_type == "quiz":
            raw_correct = poll.get("correct_option_ids")
            if not isinstance(raw_correct, list):
                raise TelegramApiError("Telegram returned quiz without correct_option_ids", provider_effect="may_exist")
            try:
                returned_correct = tuple(int(index) for index in raw_correct)
            except (TypeError, ValueError) as exc:
                raise TelegramApiError(
                    "Telegram returned invalid quiz correct_option_ids", provider_effect="may_exist"
                ) from exc
            if returned_correct != payload.correct_option_ids:
                raise TelegramApiError(
                    "Telegram returned quiz answer ids that differ from payload", provider_effect="may_exist"
                )
            if str(poll.get("explanation") or "") != (payload.explanation or ""):
                raise TelegramApiError(
                    "Telegram returned quiz explanation that differs from payload", provider_effect="may_exist"
                )
            if isinstance(payload, GenericTrainerQuizPayload) and not quiz_trainer_receipt_matches(
                payload.explanation or "", payload.explanation_entities, poll
            ):
                raise TelegramApiError(
                    "Telegram returned quiz without exact trainer explanation entities",
                    provider_effect="may_exist",
                )
            if isinstance(payload, GenericIllustratedQuizPayload):
                attachment = poll.get("explanation_media")
                # Bot API PollMedia is an untagged object, unlike InputMediaPhoto.
                photos = attachment.get("photo") if isinstance(attachment, dict) else None
                if not isinstance(photos, list) or not any(
                    isinstance(photo, dict) and photo.get("file_id") and photo.get("file_unique_id") for photo in photos
                ):
                    raise TelegramApiError(
                        "Telegram returned quiz without verified explanation photo", provider_effect="may_exist"
                    )
        message_id = _message_id(message)
        return _receipt(
            profile,
            publication_id=payload.publication_id,
            payload_sha256=payload.provider_payload_sha256,
            target=target,
            message_id=message_id,
            now=now or datetime.now(tz=UTC),
        )
    finally:
        if own_client:
            http_client.close()


def send_photo_once(
    profile: TelegramChannelProfile,
    target: GenericTargetProof,
    payload: GenericPhotoPayload,
    *,
    token: str,
    api_base: str = DEFAULT_API_BASE,
    client: httpx.Client | None = None,
    now: datetime | None = None,
) -> GenericSendReceipt:
    _require_provider_write_authorized(profile)
    target_check_now = now or datetime.now(tz=UTC)
    _verified_target(profile, target, target_check_now)
    if payload.project_key != profile.project_key or payload.profile_sha256 != profile.digest:
        raise ValueError("photo payload is not bound to the selected channel profile")
    if payload.channel_username.casefold() != profile.channel_username.casefold():
        raise ValueError("photo payload target differs from selected channel profile")
    media = _read_exact_photo_media(payload)

    own_client = client is None
    http_client = client or httpx.Client(
        timeout=httpx.Timeout(connect=15, read=45, write=45, pool=15),
        transport=httpx.HTTPTransport(retries=MUTATION_TRANSPORT_RETRIES),
        follow_redirects=False,
        trust_env=False,
    )
    adapter = _PhotoMultipartClient(http_client, payload, media)
    try:
        message = _result_dict(
            _api_call(
                cast(httpx.Client, adapter),
                api_base=api_base,
                token=token,
                method="sendPhoto",
                payload={
                    "chat_id": target.chat_id,
                    "caption": payload.caption,
                    **({"parse_mode": "HTML"} if isinstance(payload, GenericRichPhotoPayload) else {}),
                },
                mutation=True,
            ),
            method="sendPhoto",
            provider_effect="may_exist",
        )
        _verify_returned_chat(message, target)
        expected_caption = (
            payload.expected_plain_caption if isinstance(payload, GenericRichPhotoPayload) else payload.caption
        )
        actual_caption = message.get("caption")
        # Telegram may omit a single terminal LF after parsing a rich HTML caption.
        # Accept only that one-byte echo difference, not changed body text, links,
        # embedded whitespace, or legacy plaintext photo captions.
        caption_matches = isinstance(actual_caption, str) and (
            actual_caption == expected_caption
            or (
                isinstance(payload, GenericRichPhotoPayload)
                and expected_caption.endswith("\n")
                and not expected_caption.endswith("\n\n")
                and actual_caption == expected_caption[:-1]
            )
        )
        if not caption_matches:
            raise TelegramApiError(
                "Telegram returned a caption that differs from the exact photo payload",
                provider_effect="may_exist",
            )
        if isinstance(payload, GenericRichPhotoPayload) and not message_entities_match(
            payload.expected_caption_entities, message.get("caption_entities")
        ):
            raise TelegramApiError(
                "Telegram returned photo caption formatting/source link entities that differ from the exact payload",
                provider_effect="may_exist",
            )
        photos = message.get("photo")
        if not isinstance(photos, list) or not photos:
            raise TelegramApiError("Telegram returned a photo message without photo data", provider_effect="may_exist")
        message_id = _message_id(message)
        return _receipt(
            profile,
            publication_id=payload.publication_id,
            payload_sha256=payload.provider_payload_sha256,
            target=target,
            message_id=message_id,
            now=now or datetime.now(tz=UTC),
        )
    finally:
        if own_client:
            http_client.close()


__all__ = [
    "GenericMessagePayload",
    "GenericRichMediaMessagePayload",
    "GenericRichMediaRef",
    "render_rich_media_message_payload",
    "rich_media_ref_from_path",
    "send_rich_media_message_once",
    "GenericPhotoPayload",
    "GenericRichPhotoPayload",
    "GenericPollPayload",
    "GenericIllustratedQuizPayload",
    "GenericTrainerQuizPayload",
    "GenericSendReceipt",
    "GenericTargetProof",
    "ProviderEffect",
    "TelegramApiError",
    "preflight_channel",
    "render_message_payload",
    "render_photo_payload",
    "render_poll_payload",
    "render_illustrated_quiz_payload",
    "render_trainer_quiz_payload",
    "send_message_once",
    "send_photo_once",
    "send_poll_once",
]
