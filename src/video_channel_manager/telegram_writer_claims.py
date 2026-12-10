"""Provider-inert shared writer admission; no scheduling or provider calls."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .telegram_state_ref import GitStateRef, StateRefError, StateSnapshot


class WriterBusy(StateRefError):
    """Another attempt owns this channel. No wait or enqueue."""


class AlreadyAttempted(StateRefError):
    """The publication identity or exact content was already claimed."""


class WriterClaim(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1] = 1
    project_key: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,63}$")
    chat_id: int = Field(lt=0)
    bot_id: int = Field(gt=0)
    publication_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
    content_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    payload_sha256: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    runtime_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    attempt_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    claimed_at: datetime

    @model_validator(mode="after")
    def require_aware_clock(self) -> WriterClaim:
        if self.claimed_at.tzinfo is None:
            raise ValueError("Claim clock must be timezone aware")
        return self


class WriterRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    claim: WriterClaim
    state: Literal["dispatching", "verified", "unknown", "not_dispatched"]
    message_id: int | None = Field(default=None, gt=0)
    evidence_sha256: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")
    finished_at: datetime | None = None

    @model_validator(mode="after")
    def require_consistent_evidence(self) -> WriterRecord:
        if self.state == "dispatching":
            if any(value is not None for value in (self.message_id, self.evidence_sha256, self.finished_at)):
                raise ValueError("Unfinished attempt cannot contain terminal evidence")
        else:
            if self.finished_at is None or self.finished_at.tzinfo is None:
                raise ValueError("Terminal attempt requires an aware finish timestamp")
            if self.finished_at < self.claim.claimed_at or self.evidence_sha256 is None:
                raise ValueError("Terminal attempt requires ordered time and evidence")
            if (self.state == "verified") != (self.message_id is not None):
                raise ValueError("Only verified sends have a message ID")
        return self


def _bytes(record: WriterRecord) -> bytes:
    return record.model_dump_json().encode("utf-8") + b"\n"


class TelegramWriterClaims:
    """One active claim per exact chat and durable terminal attempt records.

    All writers must use this protocol before enabling a second execution path.
    Callers must compute the canonical content hash independently of publication
    ID and verify authorization, provider identity, payload and outcome.
    This component does not grant authorization or validate provider evidence.
    No clock-based takeover or automatic retry/recovery is supported.
    """

    def __init__(self, store: GitStateRef, chat_id: int) -> None:
        if type(chat_id) is not int or chat_id >= 0:
            raise ValueError("Exact negative Telegram chat ID required")
        self.store = store
        self.chat_id = chat_id
        self.root = f"telegram-writer/v1/{abs(chat_id)}"

    @property
    def _active(self) -> str:
        return f"{self.root}/active.json"

    def _identity(self, claim: WriterClaim) -> str:
        key = hashlib.sha256(claim.publication_id.encode("utf-8")).hexdigest()
        return f"{self.root}/identity/{key}.json"

    def _content(self, claim: WriterClaim) -> str:
        return f"{self.root}/content/{claim.content_sha256.removeprefix('sha256:')}.json"

    def _read(self, snapshot: StateSnapshot, path: str) -> WriterRecord | None:
        raw = self.store.read_file(snapshot, path)
        if raw is None:
            return None
        record = WriterRecord.model_validate_json(raw)
        if record.claim.chat_id != self.chat_id:
            raise StateRefError("Writer record has incorrect chat identity")
        return record

    def begin(
        self,
        *,
        project_key: str,
        bot_id: int,
        publication_id: str,
        content_sha256: str,
        payload_sha256: str,
        runtime_sha: str,
    ) -> WriterClaim:
        claim = WriterClaim(
            project_key=project_key,
            chat_id=self.chat_id,
            bot_id=bot_id,
            publication_id=publication_id,
            content_sha256=content_sha256,
            payload_sha256=payload_sha256,
            runtime_sha=runtime_sha,
            attempt_id=uuid4().hex,
            claimed_at=datetime.now(UTC),
        )
        snapshot = self.store.snapshot()
        if self._read(snapshot, self._identity(claim)) is not None:
            raise AlreadyAttempted("Publication identity already has an attempt")
        if self._read(snapshot, self._content(claim)) is not None:
            raise AlreadyAttempted("Exact content already has an attempt")
        active = self._read(snapshot, self._active)
        if active is not None and active.state == "dispatching":
            raise WriterBusy("Channel already has an active attempt")
        if active is not None:
            for path in (self._identity(active.claim), self._content(active.claim)):
                if self._read(snapshot, path) != active:
                    raise StateRefError("Terminal active record differs from history")
        record = _bytes(WriterRecord(claim=claim, state="dispatching"))
        self.store.compare_and_swap(
            snapshot,
            {self._active: record, self._identity(claim): record, self._content(claim): record},
        )
        return claim

    def finish(
        self,
        claim: WriterClaim,
        *,
        state: Literal["verified", "unknown", "not_dispatched"],
        evidence_sha256: str,
        message_id: int | None = None,
    ) -> WriterRecord:
        """Persist the exact terminal outcome and release the active slot.

        Unknown applies only after the trusted caller's provider invocation
        returned without definitive effect evidence. It blocks same identity
        and content. A crashed owner remains active pending reconciliation.
        """
        if claim.chat_id != self.chat_id:
            raise ValueError("Claim target mismatch")
        if state not in {"verified", "unknown", "not_dispatched"}:
            raise ValueError("Only terminal outcomes are accepted")
        snapshot = self.store.snapshot()
        paths = (self._active, self._identity(claim), self._content(claim))
        for path in paths:
            record = self._read(snapshot, path)
            if record is None or record.claim != claim or record.state != "dispatching":
                raise StateRefError("No matching active ownership at all three records")
        result = WriterRecord(
            claim=claim,
            state=state,
            message_id=message_id,
            evidence_sha256=evidence_sha256,
            finished_at=datetime.now(UTC),
        )
        self.store.compare_and_swap(snapshot, dict.fromkeys(paths, _bytes(result)))
        return result
