"""Provider-inert shared writer admission; no scheduling or provider calls."""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .telegram_state_ref import GitStateRef, StateRefConflict, StateRefError, StateSnapshot


class WriterBusy(StateRefError):
    """Another attempt owns this channel. No wait or enqueue."""


class AlreadyAttempted(StateRefError):
    """The publication identity or exact content was already claimed."""


class WriterClaim(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[2] = 2
    project_key: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,63}$")
    chat_id: int = Field(lt=0)
    bot_id: int = Field(gt=0)
    dispatch_mode: Literal["manual", "scheduled"]
    publication_date: date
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


class ChannelAdmissionRecord(BaseModel):
    """Serialization only; never authorization to publish or recover a send."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1] = 1
    chat_id: int = Field(lt=0)
    owner: str = Field(pattern=r"^(publication:[0-9a-f]{32}|workflow:[0-9]+:[0-9]+:[A-Za-z0-9_-]{1,64})$")
    runtime_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    acquired_at: datetime
    released_at: datetime | None = None

    @model_validator(mode="after")
    def require_ordered_times(self) -> ChannelAdmissionRecord:
        if self.acquired_at.tzinfo is None:
            raise ValueError("Admission requires an aware acquisition time")
        if self.released_at is not None and (self.released_at.tzinfo is None or self.released_at < self.acquired_at):
            raise ValueError("Admission release time must be aware and ordered")
        return self


class TelegramChannelAdmission:
    """One shared non-expiring channel owner across legacy jobs and direct sends.

    Legacy jobs acquire before their first writable state checkout and release
    after their synchronous steps end. Their durable provider-effect records
    remain authoritative and are never cleared by releasing serialization. Direct claims include acquisition and
    terminal release in their existing atomic transactions. A crashed or
    uncertain owner is never taken over by time, job status, or a new caller.
    """

    def __init__(self, store: GitStateRef, chat_id: int) -> None:
        if type(chat_id) is not int or chat_id >= 0:
            raise ValueError("Exact negative Telegram chat ID required")
        self.store = store
        self.chat_id = chat_id
        self.path = f"telegram-writer/v1/{abs(chat_id)}/admission.json"

    def _read(self, snapshot: StateSnapshot) -> ChannelAdmissionRecord | None:
        raw = self.store.read_file(snapshot, self.path)
        if raw is None:
            return None
        record = ChannelAdmissionRecord.model_validate_json(raw)
        if record.chat_id != self.chat_id:
            raise StateRefError("Admission record target mismatch")
        return record

    @staticmethod
    def _bytes(record: ChannelAdmissionRecord) -> bytes:
        return record.model_dump_json().encode("utf-8") + b"\n"

    def _prepare_acquire(self, snapshot: StateSnapshot, owner: str, runtime_sha: str) -> ChannelAdmissionRecord:
        previous = self._read(snapshot)
        if previous is not None and previous.released_at is None:
            raise WriterBusy("Channel already has a shared writer owner")
        return ChannelAdmissionRecord(
            chat_id=self.chat_id, owner=owner, runtime_sha=runtime_sha, acquired_at=datetime.now(UTC)
        )

    def _held(self, snapshot: StateSnapshot, owner: str, runtime_sha: str) -> ChannelAdmissionRecord:
        record = self._read(snapshot)
        if (
            record is None
            or record.released_at is not None
            or record.owner != owner
            or record.runtime_sha != runtime_sha
        ):
            raise StateRefError("Exact shared writer ownership is not proven")
        return record

    def _prepare_release(self, snapshot: StateSnapshot, owner: str, runtime_sha: str) -> ChannelAdmissionRecord:
        record = self._held(snapshot, owner, runtime_sha)
        return ChannelAdmissionRecord.model_validate({**record.model_dump(), "released_at": datetime.now(UTC)})

    def acquire_workflow(self, owner: str, runtime_sha: str) -> ChannelAdmissionRecord:
        if not owner.startswith("workflow:"):
            raise ValueError("Only a workflow owner may use standalone admission")
        snapshot = self.store.snapshot()
        record = self._prepare_acquire(snapshot, owner, runtime_sha)
        self.store.compare_and_swap(snapshot, {self.path: self._bytes(record)})
        return record

    def release_workflow(self, owner: str, runtime_sha: str) -> ChannelAdmissionRecord:
        if not owner.startswith("workflow:"):
            raise ValueError("Direct publication ownership must be resolved with its receipt")
        snapshot = self.store.snapshot()
        record = self._prepare_release(snapshot, owner, runtime_sha)
        self.store.compare_and_swap(snapshot, {self.path: self._bytes(record)})
        return record

    def require_held(self, owner: str, runtime_sha: str) -> None:
        self._held(self.store.snapshot(), owner, runtime_sha)

    def require_idle(self) -> None:
        record = self._read(self.store.snapshot())
        if record is not None and record.released_at is None:
            raise WriterBusy("Channel already has a shared writer owner")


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
        self.admission = TelegramChannelAdmission(store, chat_id)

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

    def _checked_additions(
        self,
        claim: WriterClaim,
        expected_files: Mapping[str, bytes | None] | None,
        extra_files: Mapping[str, bytes] | None,
    ) -> dict[str, bytes]:
        additions = dict(extra_files or {})
        if not additions.keys() <= (expected_files or {}).keys():
            raise ValueError("Every extra state write requires an exact prior-value expectation")
        # No caller may overwrite the protocol's indexes, even for another
        # channel or earlier attempt. The only internal attachments are the
        # exact attempt and receipt belonging to this claim.
        allowed = {
            f"{self.root}/attempts/{claim.attempt_id}.json",
            f"{self.root}/receipts/{claim.attempt_id}.json",
        }
        for path in additions:
            lower = path.casefold()
            if (lower == "telegram-writer" or lower.startswith("telegram-writer/")) and path not in allowed:
                raise ValueError("Extra state write intersects reserved writer history")
        return additions

    def begin(
        self,
        *,
        project_key: str,
        bot_id: int,
        publication_id: str,
        content_sha256: str,
        payload_sha256: str,
        runtime_sha: str,
        dispatch_mode: Literal["manual", "scheduled"],
        publication_date: date,
        attempt_id: str | None = None,
        expected_files: Mapping[str, bytes | None] | None = None,
        extra_files: Mapping[str, bytes] | None = None,
    ) -> WriterClaim:
        claim = WriterClaim(
            project_key=project_key,
            chat_id=self.chat_id,
            bot_id=bot_id,
            dispatch_mode=dispatch_mode,
            publication_date=publication_date,
            publication_id=publication_id,
            content_sha256=content_sha256,
            payload_sha256=payload_sha256,
            runtime_sha=runtime_sha,
            attempt_id=uuid4().hex if attempt_id is None else attempt_id,
            claimed_at=datetime.now(UTC),
        )
        snapshot = self.store.snapshot()
        for path, expected in (expected_files or {}).items():
            if self.store.read_file(snapshot, path) != expected:
                raise StateRefConflict(f"Expected state file changed before writer claim: {path}")
        if self._read(snapshot, self._identity(claim)) is not None:
            raise AlreadyAttempted("Publication identity already has an attempt")
        if self._read(snapshot, self._content(claim)) is not None:
            raise AlreadyAttempted("Exact content already has an attempt")
        active = self._read(snapshot, self._active)
        if active is not None and active.state in {"dispatching", "unknown"}:
            raise WriterBusy("Channel has an active or unresolved provider attempt")
        if active is not None:
            for path in (self._identity(active.claim), self._content(active.claim)):
                if self._read(snapshot, path) != active:
                    raise StateRefError("Terminal active record differs from history")
        if (
            active is not None
            and active.state == "verified"
            and active.claim.publication_date == publication_date
            and (active.claim.dispatch_mode == "manual" or dispatch_mode == "manual")
        ):
            raise WriterBusy("A verified publication already occupies the manual channel slot for this date")
        admission = self.admission._prepare_acquire(snapshot, f"publication:{claim.attempt_id}", claim.runtime_sha)
        record = _bytes(WriterRecord(claim=claim, state="dispatching"))
        files = {
            self._active: record,
            self._identity(claim): record,
            self._content(claim): record,
            self.admission.path: self.admission._bytes(admission),
        }
        files.update(self._checked_additions(claim, expected_files, extra_files))
        self.store.compare_and_swap(snapshot, files)
        return claim

    def read_record(self, claim: WriterClaim) -> WriterRecord:
        """Read the exact immutable identity/content records for one attempt."""
        if claim.chat_id != self.chat_id:
            raise ValueError("Claim target mismatch")
        snapshot = self.store.snapshot()
        identity = self._read(snapshot, self._identity(claim))
        content = self._read(snapshot, self._content(claim))
        if identity is None or content is None or identity != content or identity.claim != claim:
            raise StateRefError("Writer identity and content records do not prove this exact attempt")
        return identity

    def active_record(self) -> WriterRecord | None:
        """Return the channel's exact current record; corrupt state fails closed."""
        snapshot = self.store.snapshot()
        active = self._read(snapshot, self._active)
        if active is not None:
            for path in (self._identity(active.claim), self._content(active.claim)):
                if self._read(snapshot, path) != active:
                    raise StateRefError("Active record differs from history")
        return active

    def require_idle(self) -> None:
        """Reject overlapping execution or unresolved channel provider effects."""
        active = self.active_record()
        if active is not None and active.state in {"dispatching", "unknown"}:
            raise WriterBusy("Channel has an active or unresolved provider attempt")
        self.admission.require_idle()

    def finish(
        self,
        claim: WriterClaim,
        *,
        state: Literal["verified", "unknown", "not_dispatched"],
        evidence_sha256: str,
        message_id: int | None = None,
        expected_files: Mapping[str, bytes | None] | None = None,
        extra_files: Mapping[str, bytes] | None = None,
    ) -> WriterRecord:
        """Persist the exact terminal outcome and release the active slot.

        Unknown applies only after the trusted caller's provider invocation
        returned without definitive effect evidence. It blocks same identity, content and new channel claims pending
        reconciliation. A crashed owner remains active pending reconciliation.
        """
        if claim.chat_id != self.chat_id:
            raise ValueError("Claim target mismatch")
        if state not in {"verified", "unknown", "not_dispatched"}:
            raise ValueError("Only terminal outcomes are accepted")
        snapshot = self.store.snapshot()
        for path, expected in (expected_files or {}).items():
            if self.store.read_file(snapshot, path) != expected:
                raise StateRefConflict(f"Expected state file changed before writer completion: {path}")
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
        files = dict.fromkeys(paths, _bytes(result))
        owner = f"publication:{claim.attempt_id}"
        if state == "unknown":
            self.admission._held(snapshot, owner, claim.runtime_sha)
        else:
            released = self.admission._prepare_release(snapshot, owner, claim.runtime_sha)
            files[self.admission.path] = self.admission._bytes(released)
        files.update(self._checked_additions(claim, expected_files, extra_files))
        self.store.compare_and_swap(snapshot, files)
        return result


# Only the existing serialized LordChrist jobs may use the workflow adapter.
# Scheduled read-only admission and preview-only workflows are not writers.
LORDCHRIST_WORKFLOW_JOBS: dict[str, frozenset[str]] = {
    "lordchrist-charnock-corrections.yml": frozenset({"correction"}),
    "lordchrist-charnock-editorial-correction.yml": frozenset({"correction"}),
    "lordchrist-charnock-scheduled-reissue.yml": frozenset({"schedule-only"}),
    "lordchrist-historical-editorial-approval.yml": frozenset({"approve-canary"}),
    "lordchrist-quiz-series-04-poster.yml": frozenset({"exact-control-plane"}),
    "lordchrist-quote-v6-publisher.yml": frozenset({"quote-v6"}),
    "lordchrist-reconcile-provider-outcome.yml": frozenset({"reconcile"}),
    "lordchrist-shorts4-publisher.yml": frozenset({"four-video-single-writer"}),
    "lordchrist-telegram-poster.yml": frozenset({"publish-next", "historical-rich", "charnock-rich"}),
    "lordchrist-telegraph-poster.yml": frozenset({"telegraph-publish"}),
}
LORDCHRIST_REPOSITORY = "FedorMilovanov/video-channel-manager"


def workflow_channel_admission(
    *,
    action: Literal["acquire", "release"],
    chat_id: int,
    state_branch: str,
    repo: Path,
    environ: Mapping[str, str] | None = None,
) -> ChannelAdmissionRecord:
    """Bind the existing Actions job to the same protected state as direct sends.

    This serializes jobs, not their provider effects. Releasing a finished
    legacy job cannot remove or reconcile any pre-existing intent or outcome.
    A cancelled or lost runner leaves its admission held for reconciliation.
    No publication command is reachable through this adapter.
    """
    env = os.environ if environ is None else environ
    if (
        env.get("GITHUB_ACTIONS") != "true"
        or env.get("GITHUB_REPOSITORY") != LORDCHRIST_REPOSITORY
        or env.get("GITHUB_REF") != "refs/heads/main"
        or chat_id != -1001295216957
        or state_branch != "state/lordchrist-telegram"
        or not env.get("GH_TOKEN", "").strip()
    ):
        raise ValueError("Shared workflow admission requires the canonical LordChrist Actions writer")
    job = env.get("GITHUB_JOB", "")
    workflow_ref = env.get("GITHUB_WORKFLOW_REF", "")
    allowed = any(
        job in jobs and workflow_ref == f"{LORDCHRIST_REPOSITORY}/.github/workflows/{name}@refs/heads/main"
        for name, jobs in LORDCHRIST_WORKFLOW_JOBS.items()
    )
    if not allowed:
        raise ValueError("Workflow/job is not registered for LordChrist admission")
    runtime_sha = env.get("GITHUB_SHA", "")
    run_id = env.get("GITHUB_RUN_ID", "")
    attempt = env.get("GITHUB_RUN_ATTEMPT", "")
    if (
        re.fullmatch(r"[0-9a-f]{40}", runtime_sha) is None
        or re.fullmatch(r"[1-9][0-9]*", run_id) is None
        or re.fullmatch(r"[1-9][0-9]*", attempt) is None
        or repo.resolve() != Path(env.get("GITHUB_WORKSPACE", "")).resolve()
    ):
        raise ValueError("Workflow admission requires exact run, attempt, runtime and workspace")
    store = GitStateRef(repo, state_branch, workflow_auth=True)
    remote_urls = {
        f"https://github.com/{LORDCHRIST_REPOSITORY}",
        f"https://github.com/{LORDCHRIST_REPOSITORY}.git",
    }
    if (
        store._git("remote", "get-url", "origin").decode("ascii").strip() not in remote_urls
        or store._git("remote", "get-url", "--push", "origin").decode("ascii").strip() not in remote_urls
        or store._git("rev-parse", "HEAD").decode("ascii").strip() != runtime_sha
    ):
        raise StateRefError("Workflow admission repository or runtime differs from canonical checkout")
    owner = f"workflow:{run_id}:{attempt}:{job}"
    admission = TelegramChannelAdmission(store, chat_id)
    if action == "acquire":
        fields = store._git("ls-remote", "--exit-code", "--refs", "origin", "refs/heads/main").split()
        if fields != [runtime_sha.encode("ascii"), b"refs/heads/main"]:
            raise StateRefError("Workflow admission requires the exact current main")
        return admission.acquire_workflow(owner, runtime_sha)
    # The same executing checkout may finish even if main advances. It can
    # release only its exact owner record, not another job or a direct claim.
    if action == "release":
        return admission.release_workflow(owner, runtime_sha)
    raise ValueError("Unknown workflow admission action")
