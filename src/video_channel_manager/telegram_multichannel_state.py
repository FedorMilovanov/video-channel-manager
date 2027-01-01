from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import secrets
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
    model_serializer,
    SerializerFunctionWrapHandler,
)

from video_channel_manager.telegram_retry_policy import RetryAttempt
from video_channel_manager.telegram_evidence import unique_json_object
from video_channel_manager.telegram_channel_profile import TelegramChannelProfile
from video_channel_manager.telegram_editorial_hold import QuizRolloutExecution, require_execution_not_held
from video_channel_manager.telegram_dispatch_claim import REMOTE_CLAIM_INTENT_PREFIX
from video_channel_manager.telegram_multichannel_release import GenericReleaseItem, GenericReleaseQueue, load_release
from video_channel_manager.telegram_multichannel_audio import GenericAudioPayload
from video_channel_manager.telegram_multichannel_video import GenericVideoPayload
from video_channel_manager.telegram_multichannel_transport import GenericSendReceipt, GenericTargetProof

GenericStateName = Literal["pending", "dispatching", "published", "unknown", "failed", "skipped"]
GenericProviderEffect = Literal["impossible", "not_dispatched", "confirmed_absent", "may_exist", "verified"]
GenericDispatchMode = Literal["manual", "scheduled"]


_LEDGER_THREAD_LOCKS: dict[str, threading.Lock] = {}
_LEDGER_THREAD_LOCKS_GUARD = threading.Lock()


@contextmanager
def _ledger_replace_lock(path: Path) -> Iterator[None]:
    """Serialize replacement of one ledger across threads and processes.

    Windows can reject concurrent os.replace calls targeting the same existing
    file with WinError 5, even when every writer has a unique temporary file.
    The stable guard in the system temp directory is intentionally never
    unlinked: removing a locked file could let another process lock a new inode.
    """

    key = os.path.normcase(str(path.resolve()))
    with _LEDGER_THREAD_LOCKS_GUARD:
        thread_lock = _LEDGER_THREAD_LOCKS.setdefault(key, threading.Lock())

    with thread_lock:
        guard_root = Path(tempfile.gettempdir()) / "video-channel-manager" / "ledger-replace-locks"
        guard_root.mkdir(parents=True, exist_ok=True)
        guard_name = hashlib.sha256(os.fsencode(key)).hexdigest() + ".lock"
        guard_path = guard_root / guard_name
        fd = os.open(guard_path, os.O_CREAT | os.O_RDWR, 0o600)
        locked = False
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt_api = cast(Any, msvcrt)
                if os.fstat(fd).st_size == 0:
                    os.write(fd, bytes([0]))
                while not locked:
                    os.lseek(fd, 0, os.SEEK_SET)
                    try:
                        msvcrt_api.locking(fd, msvcrt_api.LK_NBLCK, 1)
                    except OSError as exc:
                        if exc.errno not in (errno.EACCES, errno.EDEADLK):
                            raise
                        time.sleep(0.01)
                    else:
                        locked = True
            else:
                import fcntl

                fcntl_api = cast(Any, fcntl)
                fcntl_api.flock(fd, fcntl_api.LOCK_EX)
                locked = True
            yield
        finally:
            if locked:
                if os.name == "nt":
                    import msvcrt

                    msvcrt_api = cast(Any, msvcrt)
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt_api.locking(fd, msvcrt_api.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl_api = cast(Any, fcntl)
                    fcntl_api.flock(fd, fcntl_api.LOCK_UN)
            os.close(fd)


class GenericLedgerEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    publication_id: str = Field(min_length=5, max_length=96)
    provider_payload_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    state: GenericStateName = "pending"
    provider_effect: GenericProviderEffect = "impossible"
    intent_id: str | None = None
    dispatch_mode: GenericDispatchMode | None = None
    workflow_run_id: str | None = None
    workflow_run_attempt: str | None = None
    github_sha: str | None = None
    github_workflow_sha: str | None = None
    attempted_at_utc: datetime | None = None
    published_at_utc: datetime | None = None
    message_id: int | None = Field(default=None, strict=True)
    message_url: str | None = None
    actual_chat_id: int | None = Field(default=None, strict=True)
    actual_chat_username: str | None = None
    bot_id: int | None = Field(default=None, strict=True)
    bot_username: str | None = None
    last_error: str | None = None

    # One consumed attempt, not an active intent. No retry writer exists.
    retry_evidence: RetryAttempt | None = None

    @model_serializer(mode="wrap")
    def serialize_entry(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        if self.retry_evidence is None:
            data.pop("retry_evidence", None)
        return data

    def pending_blocker(self) -> str | None:
        if self.state != "pending":
            return f"strict queue blocked by {self.publication_id} in state {self.state}"
        # Only an untouched row can enter the first-dispatch or expiry path.
        pristine = GenericLedgerEntry(
            publication_id=self.publication_id, provider_payload_sha256=self.provider_payload_sha256
        )
        if self != pristine:
            return f"strict queue blocked by {self.publication_id}: prior attempt requires reconciliation"
        return None

    def _require_dispatch_provenance(self) -> None:
        if not self.intent_id or len(self.intent_id) < 16:
            raise ValueError(f"{self.state} entries require a durable intent_id")
        if not self.workflow_run_id or not self.workflow_run_attempt:
            raise ValueError(f"{self.state} entries require exact workflow run provenance")
        if re.fullmatch(r"[1-9][0-9]*", self.workflow_run_attempt) is None:
            raise ValueError(f"{self.state} entries require a valid workflow run attempt")
        if self.github_sha is None or re.fullmatch(r"[0-9a-f]{40}", self.github_sha) is None:
            raise ValueError(f"{self.state} entries require an exact GitHub SHA")
        if self.github_workflow_sha is None or re.fullmatch(r"[0-9a-f]{40}", self.github_workflow_sha) is None:
            raise ValueError(f"{self.state} entries require an exact workflow SHA")
        if self.dispatch_mode is None or self.attempted_at_utc is None or self.attempted_at_utc.tzinfo is None:
            raise ValueError(f"{self.state} entries require dispatch mode and attempted timestamp")
        if self.actual_chat_id is None or self.actual_chat_id >= 0 or not self.actual_chat_username:
            raise ValueError(f"{self.state} entries require exact channel identity")
        if self.bot_id is None or self.bot_id <= 0 or not self.bot_username:
            raise ValueError(f"{self.state} entries require exact bot identity")

    @model_validator(mode="after")
    def validate_state_evidence(self) -> "GenericLedgerEntry":
        if self.state == "published":
            if self.provider_effect != "verified":
                raise ValueError("published entries require provider_effect=verified")
            self._require_dispatch_provenance()
            if self.message_id is None or self.message_id <= 0 or not self.message_url:
                raise ValueError("published entries require a verified message identity")
            if self.published_at_utc is None or self.published_at_utc.tzinfo is None:
                raise ValueError("published entries require a timezone-aware published timestamp")
            if self.published_at_utc < self.attempted_at_utc:  # type: ignore[operator]
                raise ValueError("published timestamp cannot precede dispatch attempt")
        elif self.state in {"dispatching", "unknown"}:
            if self.provider_effect != "may_exist":
                raise ValueError(f"{self.state} entries require provider_effect=may_exist")
            self._require_dispatch_provenance()
            if self.message_id is not None or self.message_url is not None or self.published_at_utc is not None:
                raise ValueError(f"{self.state} entries cannot claim a verified message identity")
        elif self.state == "failed":
            if self.provider_effect not in {"not_dispatched", "confirmed_absent"}:
                raise ValueError("failed entries require proof that no provider message was created")
            if self.intent_id is not None or self.message_id is not None or self.message_url is not None:
                raise ValueError("failed entries cannot retain live dispatch or message identity")
        elif self.state == "skipped":
            if self.provider_effect != "impossible":
                raise ValueError("skipped entries require provider_effect=impossible")
            if self.intent_id is not None or self.message_id is not None or self.message_url is not None:
                raise ValueError("skipped entries cannot retain dispatch or message identity")
        elif self.state == "pending":
            if self.provider_effect not in {"impossible", "not_dispatched", "confirmed_absent"}:
                raise ValueError("pending entries cannot retain a possible or verified provider effect")
            if self.intent_id is not None or self.message_id is not None or self.message_url is not None:
                raise ValueError("pending entries cannot retain dispatch or message identity")
        return self


class GenericPublicationLedger(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_name: Literal["video-channel-manager.telegram-generic-publication-ledger"]
    schema_version: Literal[1]
    release_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    release_id: str
    project_key: str
    channel_username: str
    profile_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    entries: dict[str, GenericLedgerEntry]

    @model_validator(mode="after")
    def validate_entry_identity(self) -> "GenericPublicationLedger":
        intents: list[str] = []
        message_ids: set[int] = set()
        for key, entry in self.entries.items():
            if key != entry.publication_id:
                raise ValueError(f"ledger key does not match publication_id: {key}")
            if entry.message_id is not None:
                if entry.message_id in message_ids:
                    raise ValueError("receipt identity differs: duplicate Telegram message within the channel")
                message_ids.add(entry.message_id)
            evidence = entry.retry_evidence
            if evidence is not None:
                if (
                    entry.state != "pending"
                    or not evidence.retryable
                    or evidence.provider_effect != entry.provider_effect
                    or evidence.payload_digest != entry.provider_payload_sha256
                    or evidence.release_digest != self.release_digest
                    or evidence.observed_at_utc is None
                ):
                    raise ValueError("retry evidence differs from pending no-effect entry")
                intents.append(evidence.intent_id)
            if entry.intent_id is not None:
                intents.append(entry.intent_id)
        if len(intents) != len(set(intents)):
            raise ValueError("ledger intent_id values must be unique")
        return self


class OwnerScheduledCanaryApproval(BaseModel):
    """Exact owner-reviewed exception for one explicitly scheduled first video.

    All other Telegram releases still require the original verified manual canary.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.telegram-owner-scheduled-canary-approval"]
    schema_version: Literal[1]
    release_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    first_publication_id: str = Field(min_length=5, max_length=96)
    project_key: str
    channel_username: str
    profile_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    target_binding_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    chat_id: int = Field(lt=0)
    bot_id: int = Field(gt=0)
    bot_username: str
    source_manifest_path: str
    source_manifest_git_blob_sha1: str = Field(pattern=r"^[0-9a-f]{40}$")
    approved_by: str = Field(min_length=10, max_length=200)
    approval_reference: str = Field(min_length=20, max_length=600)
    approved_at: datetime
    scheduled_at: datetime
    owner_authorized: Literal[True]
    only_first_scheduled_video: Literal[True]
    maximum_first_send_attempts: Literal[1]
    require_verified_first_receipt_for_followons: Literal[True]

    @model_validator(mode="after")
    def validate_owner_approval(self) -> "OwnerScheduledCanaryApproval":
        if self.approved_at.tzinfo is None or self.scheduled_at.tzinfo is None:
            raise ValueError("owner-scheduled video approval timestamps must be timezone-aware")
        if self.approved_at >= self.scheduled_at:
            raise ValueError("owner-scheduled approval must predate the exact first slot")
        return self

    def require_exact_binding(
        self,
        profile: TelegramChannelProfile,
        release: GenericReleaseQueue,
        target: GenericTargetProof,
    ) -> None:
        if not release.release_authorized or not release.items:
            raise ValueError("owner-scheduled video requires an authorized immutable release")
        if (
            self.release_digest != release.digest
            or self.first_publication_id != release.items[0].publication_id
            or self.project_key != profile.project_key
            or self.project_key != release.project_key
            or self.channel_username.casefold() != profile.channel_username.casefold()
            or self.channel_username.casefold() != release.channel_username.casefold()
            or self.profile_sha256 != profile.digest
            or self.target_binding_sha256 != release.target_binding_sha256
            or self.chat_id != release.chat_id
            or self.bot_id != release.bot_id
            or self.bot_username.casefold() != str(release.bot_username).casefold()
            or self.chat_id != target.chat_id
            or self.bot_id != target.bot_id
            or self.bot_username.casefold() != target.bot_username.casefold()
            or self.scheduled_at != release.items[0].scheduled_at
            or not isinstance(release.items[0].payload, GenericVideoPayload)
        ):
            raise ValueError("owner-scheduled canary differs from exact video release or Telegram target")


class GenericDispatchEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.telegram-generic-dispatch"]
    schema_version: int = Field(strict=True, ge=1, le=1)
    release_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    release_id: str
    project_key: str
    channel_username: str
    profile_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    publication_id: str
    sequence: int = Field(ge=1)
    provider_payload_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    intent_id: str = Field(min_length=16, max_length=128)
    dispatch_mode: GenericDispatchMode
    workflow_run_id: str = Field(min_length=1, max_length=128)
    workflow_run_attempt: str = Field(pattern=r"^[1-9][0-9]*$")
    github_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    github_workflow_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    target: GenericTargetProof
    prepared_at_utc: datetime

    @model_validator(mode="after")
    def timestamp_is_aware(self) -> "GenericDispatchEnvelope":
        if self.prepared_at_utc.tzinfo is None:
            raise ValueError("dispatch prepared_at_utc must be timezone-aware")
        return self


class PreparedGenericDispatch(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    envelope: GenericDispatchEnvelope | None
    reason: str
    item: GenericReleaseItem | None = None


def utc_now() -> datetime:
    return datetime.now(tz=UTC)


def publication_local_date(value: datetime, timezone_name: str) -> date:
    if value.tzinfo is None:
        raise ValueError("publication timestamps must be timezone-aware")
    try:
        zone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"unknown publication timezone: {timezone_name}") from exc
    return value.astimezone(zone).date()


def publication_window(release: GenericReleaseQueue, publication_id: str) -> tuple[datetime, datetime]:
    index = next((offset for offset, item in enumerate(release.items) if item.publication_id == publication_id), None)
    if index is None:
        raise ValueError(f"publication is absent from immutable release: {publication_id}")

    item = release.items[index]
    start = item.scheduled_at.astimezone(UTC)
    if index + 1 < len(release.items):
        end = release.items[index + 1].scheduled_at.astimezone(UTC)
    else:
        zone = ZoneInfo(release.timezone)
        local_start = item.scheduled_at.astimezone(zone)
        end = (local_start.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).astimezone(UTC)
    if end <= start:
        raise ValueError(f"invalid publication window for {publication_id}")
    return start, end


def skip_expired_pending(
    release: GenericReleaseQueue,
    ledger: GenericPublicationLedger,
    *,
    now: datetime | None = None,
    quiz_execution: QuizRolloutExecution | None = None,
) -> tuple[str, ...]:
    if quiz_execution is None:
        require_execution_not_held(release)
    else:
        require_execution_not_held(release, quiz_execution=quiz_execution)
    effective_now = now or utc_now()
    if effective_now.tzinfo is None:
        raise ValueError("stale-publication check timestamp must be timezone-aware")
    effective_now = effective_now.astimezone(UTC)
    verify_ledger_against_release(ledger, release)

    skipped: list[str] = []
    for item in release.items:
        entry = ledger.entries[item.publication_id]
        if entry.state in {"published", "skipped"}:
            continue
        if entry.pending_blocker():
            break
        _, end = publication_window(release, item.publication_id)
        if effective_now < end:
            break
        entry.state = "skipped"
        entry.provider_effect = "impossible"
        entry.last_error = f"publication window expired at {end.isoformat()} before dispatch"
        skipped.append(item.publication_id)
    return tuple(skipped)


def initialize_ledger(
    release: GenericReleaseQueue, *, quiz_execution: QuizRolloutExecution | None = None
) -> GenericPublicationLedger:
    if quiz_execution is None:
        require_execution_not_held(release)
    else:
        require_execution_not_held(release, quiz_execution=quiz_execution)
    if not release.release_authorized:
        raise ValueError("publication ledger initialization requires an authorized immutable release")
    if release.release_id == "lordchrist-quiz-series-04-v2":
        raise ValueError("Series 04 successor requires serialized cutover; fresh ledger initialization forbidden")
    return GenericPublicationLedger(
        schema_name="video-channel-manager.telegram-generic-publication-ledger",
        schema_version=1,
        release_digest=release.digest,
        release_id=release.release_id,
        project_key=release.project_key,
        channel_username=release.channel_username,
        profile_sha256=release.profile_sha256,
        entries={
            item.publication_id: GenericLedgerEntry(
                publication_id=item.publication_id,
                provider_payload_sha256=item.payload.provider_payload_sha256,
            )
            for item in release.items
        },
    )


def _parse_ledger_bytes(raw: bytes, path: Path, release: GenericReleaseQueue) -> GenericPublicationLedger:
    try:
        payload = json.loads(raw, object_pairs_hook=unique_json_object)
        ledger = GenericPublicationLedger.model_validate(payload)
    except (UnicodeDecodeError, json.JSONDecodeError, ValidationError) as exc:
        raise ValueError(f"invalid Telegram generic ledger {path}: {exc}") from exc
    verify_ledger_against_release(ledger, release)
    return ledger


def load_ledger(path: Path, release: GenericReleaseQueue) -> GenericPublicationLedger:
    if not path.is_file():
        raise ValueError(f"Telegram generic ledger is missing: {path}; state must never be auto-initialized")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ValueError(f"invalid Telegram generic ledger {path}: {exc}") from exc
    return _parse_ledger_bytes(raw, path, release)


def load_ledger_snapshot(path: Path, release: GenericReleaseQueue) -> tuple[GenericPublicationLedger, str]:
    """Read a ledger and its exact byte revision under the per-ledger lock."""
    if not path.is_file():
        raise ValueError(f"Telegram generic ledger is missing: {path}; state must never be auto-initialized")
    with _ledger_replace_lock(path):
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise ValueError(f"invalid Telegram generic ledger {path}: {exc}") from exc
        return _parse_ledger_bytes(raw, path, release), hashlib.sha256(raw).hexdigest()


def save_ledger(
    path: Path,
    ledger: GenericPublicationLedger,
    *,
    expected_revision: str | None = None,
    require_absent: bool = False,
) -> None:
    """Atomically persist a ledger with optional stale-revision or create-only guards."""
    validated = GenericPublicationLedger.model_validate(ledger.model_dump(mode="json"))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(validated.model_dump_json(indent=2))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        with _ledger_replace_lock(path):
            if require_absent and (path.exists() or path.is_symlink()):
                raise ValueError(f"refusing to overwrite existing Telegram ledger: {path}")
            if expected_revision is not None:
                try:
                    current_revision = hashlib.sha256(path.read_bytes()).hexdigest()
                except OSError as exc:
                    raise ValueError(f"cannot verify current Telegram ledger revision {path}: {exc}") from exc
                if current_revision != expected_revision:
                    raise ValueError("stale Telegram ledger snapshot; reload and reconcile before saving")
            for attempt in range(5):
                try:
                    os.replace(tmp_path, path)
                except PermissionError as exc:
                    if os.name != "nt" or getattr(exc, "winerror", None) != 5 or attempt == 4:
                        raise
                    time.sleep(0.01 * (attempt + 1))
                else:
                    break
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    if hasattr(os, "O_DIRECTORY"):
        dir_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        except OSError:
            pass
        finally:
            os.close(dir_fd)


def verify_ledger_against_release(ledger: GenericPublicationLedger, release: GenericReleaseQueue) -> None:
    if (
        ledger.release_digest != release.digest
        or ledger.release_id != release.release_id
        or ledger.project_key != release.project_key
        or ledger.channel_username.casefold() != release.channel_username.casefold()
        or ledger.profile_sha256 != release.profile_sha256
    ):
        raise ValueError("ledger identity differs from immutable release")
    release_by_id = {item.publication_id: item for item in release.items}
    if set(ledger.entries) != set(release_by_id):
        raise ValueError("ledger publication coverage differs from immutable release")
    channel = release.channel_username.removeprefix("@")
    for publication_id, item in release_by_id.items():
        entry = ledger.entries[publication_id]
        if entry.provider_effect in {"verified", "may_exist"} and (
            entry.actual_chat_id != release.chat_id or entry.bot_id != release.bot_id
        ):
            raise ValueError(
                f"ledger effect differs from the exact channel or bot in the canonical channel binding: {publication_id}"
            )
        if entry.provider_effect in {"verified", "may_exist"} and (
            (entry.actual_chat_username or "").casefold() != channel.casefold()
            or (entry.bot_username or "").casefold() != (release.bot_username or "").casefold()
            or (
                entry.provider_effect == "verified"
                and (entry.message_url or "").casefold() != f"https://t.me/{channel}/{entry.message_id}".casefold()
            )
        ):
            raise ValueError(f"receipt identity differs from release username or message URL: {publication_id}")
        if entry.provider_payload_sha256 != item.payload.provider_payload_sha256:
            raise ValueError(f"provider payload changed after ledger initialization: {publication_id}")


class GenericAudioHistoryMatch(BaseModel):
    """Evidence from a supplied immutable release and its matching ledger."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    release_id: str
    publication_id: str
    media_sha256: str
    state: GenericStateName
    provider_effect: GenericProviderEffect
    message_url: str | None = None


def audit_audio_history(
    candidate: GenericReleaseQueue,
    publication_id: str,
    history: tuple[tuple[GenericReleaseQueue, GenericPublicationLedger], ...],
) -> tuple[GenericAudioHistoryMatch, ...]:
    """Match exact audio bytes across known releases, never assert complete provider history."""
    item = next((item for item in candidate.items if item.publication_id == publication_id), None)
    if item is None or not isinstance(item.payload, GenericAudioPayload):
        raise ValueError("audio history requires an exact audio publication in the candidate release")
    if candidate.chat_id is None or candidate.target_binding_sha256 is None:
        raise ValueError("audio history requires an exact bound Telegram channel")

    matches: list[GenericAudioHistoryMatch] = []
    seen: set[str] = set()
    for release, ledger in history:
        if not release.release_authorized:
            raise ValueError("audio history must use authorized immutable releases")
        if (
            release.project_key != candidate.project_key
            or release.channel_username.casefold() != candidate.channel_username.casefold()
            or release.chat_id != candidate.chat_id
        ):
            raise ValueError("audio history differs from the exact candidate channel")
        if release.release_id in seen:
            raise ValueError("audio history contains repeated release identity")
        seen.add(release.release_id)
        verify_ledger_against_release(ledger, release)
        for historical in release.items:
            if not isinstance(historical.payload, GenericAudioPayload):
                continue
            if historical.payload.media_sha256 != item.payload.media_sha256:
                continue
            entry = ledger.entries[historical.publication_id]
            if entry.provider_effect not in {"verified", "may_exist"}:
                continue
            if entry.actual_chat_id != candidate.chat_id:
                raise ValueError("audio history ledger effect differs from the exact channel")
            matches.append(
                GenericAudioHistoryMatch(
                    release_id=release.release_id,
                    publication_id=historical.publication_id,
                    media_sha256=historical.payload.media_sha256,
                    state=entry.state,
                    provider_effect=entry.provider_effect,
                    message_url=entry.message_url,
                )
            )
    return tuple(matches)


class HistoricalAudioPost(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    message_id: int = Field(gt=0)
    media_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    published_at_utc: datetime


class AudioHistoryBaseline(BaseModel):
    """Reviewed pre-cutover inventory, not a provider history discovery tool."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.telegram-audio-history-baseline"]
    schema_version: Literal[1]
    project_key: str
    channel_username: str
    profile_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    chat_id: int = Field(lt=0)
    cutover_utc: datetime
    reviewed_at_utc: datetime
    reviewed_by: str = Field(min_length=1, max_length=200)
    source_evidence_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    posts: tuple[HistoricalAudioPost, ...]
    # Legacy v1 baselines claimed complete history. New incomplete inventories
    # must state the gap and bind evidence to each exact assessed media digest.
    coverage: Literal["complete", "candidate_specific"] = "complete"
    coverage_note: str | None = Field(default=None, min_length=1, max_length=2000)
    assessed_media_sha256: tuple[str, ...] = ()
    complete_since_utc: datetime | None = None

    @model_validator(mode="after")
    def validate_inventory(self) -> "AudioHistoryBaseline":
        if self.cutover_utc.utcoffset() is None or self.reviewed_at_utc.utcoffset() is None:
            raise ValueError("audio history baseline requires timezone-aware timestamps")
        if self.reviewed_at_utc < self.cutover_utc or not self.reviewed_by.strip():
            raise ValueError("audio history baseline requires review after cutover")
        ids = {post.message_id for post in self.posts}
        if len(ids) != len(self.posts):
            raise ValueError("audio history baseline contains repeated message identities")
        if any(
            post.published_at_utc.utcoffset() is None or post.published_at_utc > self.cutover_utc for post in self.posts
        ):
            raise ValueError("historical audio must be dated at or before cutover")
        if self.coverage == "candidate_specific":
            if not self.coverage_note or not self.coverage_note.strip():
                raise ValueError("partial audio history requires a coverage explanation")
        elif self.assessed_media_sha256 or self.complete_since_utc is not None:
            raise ValueError("complete audio history must not include partial-coverage fields")
        if len(set(self.assessed_media_sha256)) != len(self.assessed_media_sha256) or any(
            re.fullmatch(r"sha256:[0-9a-f]{64}", digest) is None for digest in self.assessed_media_sha256
        ):
            raise ValueError("candidate history assessment requires unique exact media digests")
        if self.complete_since_utc is not None and (
            self.complete_since_utc.utcoffset() is None or self.complete_since_utc > self.cutover_utc
        ):
            raise ValueError("recent audio history coverage must begin at or before cutover")
        return self


def audio_history_baseline_path(ledger_path: Path) -> Path:
    return ledger_path.resolve().parent.parent.parent / "audio-history-baseline.json"


def load_audio_history_baseline(
    release: GenericReleaseQueue, ledger_path: Path, *, now: datetime
) -> AudioHistoryBaseline:
    path = audio_history_baseline_path(ledger_path)
    if path.is_symlink():
        raise ValueError("audio history baseline must not be a symlink")
    try:
        baseline = AudioHistoryBaseline.model_validate(
            json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_json_object)
        )
    except (OSError, ValidationError) as exc:
        raise ValueError("reviewed audio history baseline missing or invalid") from exc
    if (
        baseline.project_key != release.project_key
        or baseline.channel_username.casefold() != release.channel_username.casefold()
        or baseline.profile_sha256 != release.profile_sha256
        or baseline.chat_id != release.chat_id
        or baseline.reviewed_at_utc > now
    ):
        raise ValueError("audio history baseline differs from exact channel or review time")
    return baseline


def require_audio_channel_admission(
    release: GenericReleaseQueue,
    ledger_path: Path,
    publication_id: str,
    *,
    current_intent_id: str | None = None,
    now: datetime | None = None,
) -> None:
    """Check all canonical audio release ledgers in one serialized state checkout.

    The caller must own the channel writer and persist the prepared intent to
    the protected remote state before sending. A local checkout alone cannot
    prove remote history completeness or cross-machine exclusivity.
    """
    item = next((item for item in release.items if item.publication_id == publication_id), None)
    if item is None or not isinstance(item.payload, GenericAudioPayload):
        raise ValueError("audio admission requires an exact audio publication")
    ledger_path = ledger_path.resolve()
    release_dir = ledger_path.parent
    channel_dir = release_dir.parent
    if (
        ledger_path.name != "ledger.json"
        or release_dir.name != release.release_id
        or channel_dir.name != "audio-releases"
        or channel_dir.parent.name != release.project_key
    ):
        raise ValueError("audio admission requires the canonical channel audio-releases state layout")

    current = now or utc_now()
    baseline = load_audio_history_baseline(release, ledger_path, now=current)
    if any(post.media_sha256 == item.payload.media_sha256 for post in baseline.posts):
        raise ValueError("audio already published in pre-cutover channel history")
    if baseline.coverage == "candidate_specific":
        if item.payload.media_sha256 not in baseline.assessed_media_sha256:
            raise ValueError("exact audio candidate is not covered by the reviewed history assessment")
        # Once the managed writer owns the channel, older inaccessible posts
        # cannot affect today's publication cap. On the cutover day, however,
        # the pre-cutover part of that day still needs reliable coverage.
        day_start = current.astimezone(ZoneInfo(release.timezone)).replace(hour=0, minute=0, second=0, microsecond=0)
        if baseline.cutover_utc >= day_start and (
            baseline.complete_since_utc is None or baseline.complete_since_utc > day_start
        ):
            raise ValueError("pre-cutover history does not cover today's audio publication limit")

    history: list[tuple[GenericReleaseQueue, GenericPublicationLedger]] = []
    for directory in sorted(channel_dir.iterdir()):
        if not directory.is_dir() or directory.is_symlink():
            raise ValueError("unexpected entry in canonical audio-releases state")
        historical = load_release(directory / "release.json")
        if directory.name != historical.release_id:
            raise ValueError("audio release directory differs from immutable release identity")
        if not all(isinstance(entry.payload, GenericAudioPayload) for entry in historical.items):
            raise ValueError("canonical audio history cannot contain a non-audio release")
        ledger = load_ledger(directory / "ledger.json", historical)
        history.append((historical, ledger))

    if not any(historical.digest == release.digest for historical, _ in history):
        raise ValueError("canonical audio state does not contain the exact current release")

    def own_attempt(historical: GenericReleaseQueue, entry: GenericLedgerEntry) -> bool:
        return (
            current_intent_id is not None
            and historical.digest == release.digest
            and entry.publication_id == publication_id
            and entry.intent_id == current_intent_id
            and entry.state == "dispatching"
        )

    matches = audit_audio_history(release, publication_id, tuple(history))
    for match in matches:
        historical, ledger = next(pair for pair in history if pair[0].release_id == match.release_id)
        if not own_attempt(historical, ledger.entries[match.publication_id]):
            raise ValueError(f"audio already published or possibly dispatched: {match.publication_id}")

    today = publication_local_date(current, release.timezone)
    historical_ids = {post.message_id for post in baseline.posts}
    verified_today = sum(
        publication_local_date(post.published_at_utc, release.timezone) == today for post in baseline.posts
    )
    for historical, ledger in history:
        for entry in ledger.entries.values():
            if entry.provider_effect in {"verified", "may_exist"} and entry.actual_chat_id != release.chat_id:
                raise ValueError("historical audio effect differs from canonical channel")
            if own_attempt(historical, entry):
                continue
            if entry.provider_effect == "may_exist":
                raise ValueError(f"unresolved channel audio dispatch: {entry.publication_id}")
            if entry.provider_effect == "verified":
                if entry.publication_id == publication_id:
                    raise ValueError(f"publication ID already verified in audio history: {publication_id}")
                if entry.message_id in historical_ids:
                    raise ValueError("audio baseline and release ledgers overlap")
                if entry.published_at_utc is not None:
                    if entry.published_at_utc <= baseline.cutover_utc:
                        raise ValueError("managed audio receipt predates history cutover")
                    verified_today += publication_local_date(entry.published_at_utc, release.timezone) == today
    if verified_today >= release.daily_verified_limit:
        raise ValueError("channel-wide audio daily verified limit already used")


def strict_next_item(
    release: GenericReleaseQueue,
    ledger: GenericPublicationLedger,
) -> tuple[GenericReleaseItem | None, str]:
    for item in release.items:
        entry = ledger.entries[item.publication_id]
        if entry.state in {"published", "skipped"}:
            continue
        if blocker := entry.pending_blocker():
            return None, blocker
        return item, "next pending publication"
    return None, "release complete"


def _require_release_and_profile(profile: TelegramChannelProfile, release: GenericReleaseQueue) -> None:
    if not profile.provider_writes_authorized:
        raise ValueError("selected Telegram channel profile does not authorize provider writes")
    if not release.release_authorized:
        raise ValueError("selected Telegram release is not authorized")
    if (
        release.project_key != profile.project_key
        or release.channel_username.casefold() != profile.channel_username.casefold()
        or release.profile_sha256 != profile.digest
        or release.timezone != profile.timezone
        or release.daily_verified_limit != profile.daily_verified_limit
    ):
        raise ValueError("release contract differs from selected Telegram channel profile")


def _require_target(
    profile: TelegramChannelProfile,
    release: GenericReleaseQueue,
    target: GenericTargetProof,
    now: datetime,
) -> None:
    if target.project_key != profile.project_key or target.profile_sha256 != profile.digest:
        raise ValueError("target proof differs from selected Telegram channel profile")
    if target.channel_username.casefold() != profile.channel_username.casefold():
        raise ValueError("target proof channel differs from selected Telegram channel profile")
    if target.chat_username.casefold() != profile.bare_username.casefold() or target.chat_type != "channel":
        raise ValueError("target proof does not resolve the selected Telegram channel")
    if release.chat_id is None or release.bot_id is None or release.bot_username is None:
        raise ValueError("authorized release is missing exact Telegram target identity")
    if (
        target.chat_id != release.chat_id
        or target.bot_id != release.bot_id
        or target.bot_username.casefold() != release.bot_username.casefold()
    ):
        raise ValueError("target proof differs from release-bound Telegram target")
    age = now - target.checked_at_utc.astimezone(UTC)
    if age < -timedelta(minutes=1) or age > timedelta(minutes=15):
        raise ValueError("target proof is stale or has an invalid future timestamp")


def _require_provenance(*, run_id: str, run_attempt: str, github_sha: str, github_workflow_sha: str) -> None:
    if not run_id or re.fullmatch(r"[1-9][0-9]*", run_attempt) is None:
        raise ValueError("dispatch requires exact workflow run provenance")
    if re.fullmatch(r"[0-9a-f]{40}", github_sha) is None or re.fullmatch(r"[0-9a-f]{40}", github_workflow_sha) is None:
        raise ValueError("dispatch requires exact GitHub SHA provenance")


def _has_verified_manual_canary(ledger: GenericPublicationLedger, target: GenericTargetProof, now: datetime) -> bool:
    """Require a durable, provider-verified manual receipt for the exact bot and channel."""
    return any(
        entry.state == "published"
        and entry.provider_effect == "verified"
        and entry.dispatch_mode == "manual"
        and entry.actual_chat_id == target.chat_id
        and entry.actual_chat_username is not None
        and entry.actual_chat_username.casefold() == target.chat_username.casefold()
        and entry.bot_id == target.bot_id
        and entry.bot_username is not None
        and entry.bot_username.casefold() == target.bot_username.casefold()
        and entry.message_id is not None
        and entry.message_url == f"https://t.me/{target.chat_username}/{entry.message_id}"
        and entry.published_at_utc is not None
        and entry.published_at_utc <= now
        for entry in ledger.entries.values()
    )


def prepare_next(
    profile: TelegramChannelProfile,
    release: GenericReleaseQueue,
    ledger: GenericPublicationLedger,
    *,
    run_id: str,
    run_attempt: str,
    github_sha: str,
    github_workflow_sha: str,
    mode: GenericDispatchMode,
    target: GenericTargetProof,
    expected_publication_id: str | None = None,
    now: datetime | None = None,
    scheduled_canary_approval: OwnerScheduledCanaryApproval | None = None,
    verified_canary: tuple[GenericReleaseQueue, GenericPublicationLedger] | None = None,
    quiz_execution: QuizRolloutExecution | None = None,
) -> PreparedGenericDispatch:
    if quiz_execution is None:
        require_execution_not_held(release)
    else:
        require_execution_not_held(release, quiz_execution=quiz_execution)
    prepared_at = now or utc_now()
    if prepared_at.tzinfo is None:
        raise ValueError("prepare timestamp must be timezone-aware")
    prepared_at = prepared_at.astimezone(UTC)
    _require_release_and_profile(profile, release)
    verify_ledger_against_release(ledger, release)
    _require_target(profile, release, target, prepared_at)
    _require_provenance(
        run_id=run_id,
        run_attempt=run_attempt,
        github_sha=github_sha,
        github_workflow_sha=github_workflow_sha,
    )
    if scheduled_canary_approval is not None:
        if mode != "scheduled":
            raise ValueError("owner-scheduled canary is invalid for manual dispatch")
        scheduled_canary_approval.require_exact_binding(profile, release, target)
    if mode == "scheduled" and run_attempt != "1":
        return PreparedGenericDispatch(envelope=None, reason="scheduled workflow re-runs are forbidden")

    today = publication_local_date(prepared_at, release.timezone)
    verified_today = sum(
        1
        for entry in ledger.entries.values()
        if entry.state == "published"
        and entry.provider_effect == "verified"
        and entry.published_at_utc is not None
        and publication_local_date(entry.published_at_utc, release.timezone) == today
    )
    if verified_today >= release.daily_verified_limit:
        return PreparedGenericDispatch(
            envelope=None, reason=f"daily verified limit already used for {today.isoformat()}"
        )

    if mode == "scheduled":
        manual_canary = _has_verified_manual_canary(ledger, target, prepared_at)
        if not manual_canary and verified_canary is not None:
            canary_release, canary_ledger = verified_canary
            # The read-only source must be a separately reviewed, immutable release
            # with its own durable state. Never accept a bare receipt or a foreign bot.
            if not canary_release.release_authorized:
                raise ValueError("external manual canary release is not authorized")
            verify_ledger_against_release(canary_ledger, canary_release)
            if (
                canary_release.release_id == release.release_id
                or canary_release.project_key != release.project_key
                or canary_release.channel_username.casefold() != release.channel_username.casefold()
                or canary_release.profile_sha256 != release.profile_sha256
                or canary_release.target_binding_sha256 != release.target_binding_sha256
                or canary_release.chat_id != target.chat_id
                or canary_release.bot_id != target.bot_id
                or (canary_release.bot_username or "").casefold() != target.bot_username.casefold()
            ):
                raise ValueError("external manual canary release differs from the exact channel/bot binding")
            manual_canary = _has_verified_manual_canary(canary_ledger, target, prepared_at)
        if not manual_canary:
            if scheduled_canary_approval is None:
                return PreparedGenericDispatch(
                    envelope=None, reason="scheduled execution requires a verified manual canary"
                )
            first = release.items[0]
            first_state = ledger.entries[first.publication_id]
            first_is_pending = first_state.state == "pending" and first_state.provider_effect in {
                "impossible",
                "not_dispatched",
                "confirmed_absent",
            }
            first_is_verified = (
                first_state.state == "published"
                and first_state.provider_effect == "verified"
                and first_state.dispatch_mode == "scheduled"
                and first_state.actual_chat_id == target.chat_id
                and first_state.bot_id == target.bot_id
                and first_state.message_id is not None
                and first_state.message_id > 0
            )
            if not (first_is_pending or first_is_verified):
                return PreparedGenericDispatch(
                    envelope=None, reason="owner-scheduled first video canary has no verified receipt"
                )

    item, reason = strict_next_item(release, ledger)
    if item is None:
        return PreparedGenericDispatch(envelope=None, reason=reason)

    if mode == "manual":
        if expected_publication_id is None:
            return PreparedGenericDispatch(
                envelope=None, reason="manual execution requires an exact publication_id", item=item
            )
        if expected_publication_id != item.publication_id:
            return PreparedGenericDispatch(
                envelope=None,
                reason=f"manual publication_id mismatch: requested {expected_publication_id}, strict next is {item.publication_id}",
                item=item,
            )
    elif expected_publication_id is not None:
        return PreparedGenericDispatch(
            envelope=None,
            reason="scheduled execution must not carry a manual publication_id",
            item=item,
        )

    window_start, window_end = publication_window(release, item.publication_id)
    if prepared_at < window_start:
        return PreparedGenericDispatch(
            envelope=None,
            reason=f"publication window does not open until {item.scheduled_at.isoformat()}",
            item=item,
        )
    if prepared_at >= window_end:
        return PreparedGenericDispatch(
            envelope=None,
            reason=f"publication window expired at {window_end.isoformat()}",
            item=item,
        )

    entry = ledger.entries[item.publication_id]
    intent_id = secrets.token_hex(16)
    if not isinstance(item.payload, GenericAudioPayload):
        intent_id = REMOTE_CLAIM_INTENT_PREFIX + intent_id
    entry.state = "dispatching"
    entry.provider_effect = "may_exist"
    entry.intent_id = intent_id
    entry.dispatch_mode = mode
    entry.workflow_run_id = run_id
    entry.workflow_run_attempt = run_attempt
    entry.github_sha = github_sha
    entry.github_workflow_sha = github_workflow_sha
    entry.attempted_at_utc = prepared_at
    entry.actual_chat_id = target.chat_id
    entry.actual_chat_username = target.chat_username
    entry.bot_id = target.bot_id
    entry.bot_username = target.bot_username
    entry.last_error = None

    envelope = GenericDispatchEnvelope(
        schema_name="video-channel-manager.telegram-generic-dispatch",
        schema_version=1,
        release_digest=release.digest,
        release_id=release.release_id,
        project_key=release.project_key,
        channel_username=release.channel_username,
        profile_sha256=release.profile_sha256,
        publication_id=item.publication_id,
        sequence=item.sequence,
        provider_payload_sha256=item.payload.provider_payload_sha256,
        intent_id=intent_id,
        dispatch_mode=mode,
        workflow_run_id=run_id,
        workflow_run_attempt=run_attempt,
        github_sha=github_sha,
        github_workflow_sha=github_workflow_sha,
        target=target,
        prepared_at_utc=prepared_at,
    )
    return PreparedGenericDispatch(envelope=envelope, reason="prepared", item=item)


def verify_dispatch_against_release(
    release: GenericReleaseQueue,
    envelope: GenericDispatchEnvelope,
) -> GenericReleaseItem:
    if envelope.release_digest != release.digest or envelope.release_id != release.release_id:
        raise ValueError("dispatch release identity differs from immutable release")
    item = next((candidate for candidate in release.items if candidate.publication_id == envelope.publication_id), None)
    if item is None:
        raise ValueError("dispatch publication is absent from immutable release")
    if item.sequence != envelope.sequence or item.payload.provider_payload_sha256 != envelope.provider_payload_sha256:
        raise ValueError("dispatch provider payload differs from immutable release")
    return item


def verify_persisted_intent(
    release: GenericReleaseQueue,
    ledger: GenericPublicationLedger,
    envelope: GenericDispatchEnvelope,
) -> GenericLedgerEntry:
    verify_dispatch_against_release(release, envelope)
    verify_ledger_against_release(ledger, release)
    entry = ledger.entries[envelope.publication_id]
    if entry.state != "dispatching" or entry.provider_effect != "may_exist":
        raise ValueError("persisted ledger is not in conservative dispatching state")
    expected = (
        envelope.intent_id,
        envelope.workflow_run_id,
        envelope.workflow_run_attempt,
        envelope.github_sha,
        envelope.github_workflow_sha,
        envelope.provider_payload_sha256,
        envelope.dispatch_mode,
        envelope.target.chat_id,
        envelope.target.chat_username.casefold(),
        envelope.target.bot_id,
        envelope.target.bot_username.casefold(),
    )
    actual = (
        entry.intent_id,
        entry.workflow_run_id,
        entry.workflow_run_attempt,
        entry.github_sha,
        entry.github_workflow_sha,
        entry.provider_payload_sha256,
        entry.dispatch_mode,
        entry.actual_chat_id,
        (entry.actual_chat_username or "").casefold(),
        entry.bot_id,
        (entry.bot_username or "").casefold(),
    )
    if actual != expected:
        raise ValueError("persisted ledger intent differs from prepared dispatch")
    return entry


def mark_published(
    ledger: GenericPublicationLedger,
    envelope: GenericDispatchEnvelope,
    receipt: GenericSendReceipt,
) -> GenericLedgerEntry:
    entry = ledger.entries.get(envelope.publication_id)
    if entry is None:
        raise ValueError("ledger does not contain dispatched publication")
    if entry.state != "dispatching" or entry.provider_effect != "may_exist" or entry.intent_id != envelope.intent_id:
        raise ValueError("ledger is not bound to the dispatch being completed")
    if (
        receipt.project_key != envelope.project_key
        or receipt.publication_id != envelope.publication_id
        or receipt.provider_payload_sha256 != envelope.provider_payload_sha256
        or receipt.chat_id != envelope.target.chat_id
        or receipt.chat_username.casefold() != envelope.target.chat_username.casefold()
    ):
        raise ValueError("Telegram receipt differs from prepared dispatch")
    expected_url = f"https://t.me/{receipt.chat_username}/{receipt.message_id}"
    if receipt.message_url != expected_url:
        raise ValueError("Telegram receipt does not contain canonical message URL")

    entry.state = "published"
    entry.provider_effect = "verified"
    entry.message_id = receipt.message_id
    entry.message_url = receipt.message_url
    entry.published_at_utc = receipt.verified_at_utc
    entry.last_error = None
    return entry


def mark_unknown(
    ledger: GenericPublicationLedger,
    envelope: GenericDispatchEnvelope,
    *,
    error: str,
) -> GenericLedgerEntry:
    entry = ledger.entries.get(envelope.publication_id)
    if entry is None or entry.intent_id != envelope.intent_id:
        raise ValueError("ledger does not contain the unresolved dispatch intent")
    if entry.state != "dispatching" or entry.provider_effect != "may_exist":
        raise ValueError("only a live dispatching intent can become unknown")
    entry.state = "unknown"
    entry.provider_effect = "may_exist"
    entry.last_error = " ".join(error.split())[:1000]
    return entry
