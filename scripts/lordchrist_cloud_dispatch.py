"""Independent Linux/cloud trigger that dispatches existing @lordchrist shared writers.

No Windows runtime dependency and no third publishing engine. The dispatcher
never writes to Telegram or Telegraph directly: it reads protected state and
GitHub Actions run status, then can request the existing guarded ``main``
workflows during a reviewed slot. A local journal suppresses repeats on one
persistent host; it is not a distributed lock or proof of downstream delivery.

Default mode is strictly read-only (``--dry-run``). Pass ``--dispatch`` to
send ``POST /repos/.../actions/workflows/.../dispatches``.
"""

from __future__ import annotations

import argparse
import base64
import fcntl
import json
import os
import re
import sys
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from video_channel_manager.lordchrist_quote_batch import (
    QuoteBatchActivation,
    QuoteBatchCalendar,
    QuoteBatchLedger,
    QuoteBatchQueue,
    quote_calendar_boundary_block_reason,
    require_reviewed_calendar_binding,
    resolve_quote_slot,
    sha256_prefixed,
    validate_batch_calendar,
    validate_preaccepted_item_offline,
)
from video_channel_manager.telegram_editorial_hold import EditorialExecutionHold, require_execution_not_held
from video_channel_manager.telegram_evidence import unique_json_object
from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue
from video_channel_manager.telegram_multichannel_state import GenericPublicationLedger, verify_ledger_against_release
from video_channel_manager.telegram_publication_freshness import next_publication_freshness

REPO = "FedorMilovanov/video-channel-manager"
API_BASE = f"https://api.github.com/repos/{REPO}"
STATE_BRANCH = "state/lordchrist-telegram"
MOSCOW = ZoneInfo("Europe/Moscow")

QUOTE_WORKFLOW = "lordchrist-quote-v6-publisher.yml"
QUOTE_ACTIVATION_PATH = "content/telegram/lordchrist/quote-batch-activation.json"
QUOTE_QUEUE_PATH = "content/telegram/lordchrist/quote-batch-queue.json"
QUOTE_REVIEW_PATH = "content/telegram/lordchrist/quote-batch-review.json"
QUOTE_LEDGER_PATH = "content/telegram/lordchrist/quote-batch-publication-ledger.json"
QUOTE_V8_CANDIDATE_PATH = "content/telegram/lordchrist/quote-batch-v8-candidate.json"
QUOTE_V8_ACTIVATION_PATH = "content/telegram/lordchrist/quote-batch-v8-activation.json"
QUOTE_V8_QUEUE_PATH = "content/telegram/lordchrist/quote-batch-v8-queue.json"
QUOTE_V8_REVIEW_PATH = "content/telegram/lordchrist/quote-batch-v8-review.json"
QUOTE_V8_LEDGER_PATH = "content/telegram/lordchrist/quote-batch-v8-publication-ledger.json"
QUOTE_V8_REQUIRED_PREDECESSORS = ("lordchrist-christmas-a01", "lordchrist-christmas-a47")
QUOTE_V9_CANDIDATE_PATH = "content/telegram/lordchrist/quote-batch-v9-candidate.json"
QUOTE_V9_ACTIVATION_PATH = "content/telegram/lordchrist/quote-batch-v9-activation.json"
QUOTE_V9_QUEUE_PATH = "content/telegram/lordchrist/quote-batch-v9-queue.json"
QUOTE_V9_REVIEW_PATH = "content/telegram/lordchrist/quote-batch-v9-review.json"
QUOTE_V9_LEDGER_PATH = "content/telegram/lordchrist/quote-batch-v9-publication-ledger.json"
QUOTE_V9_RELEASE_ID = "lordchrist-quote-v9-christmas-2026"
QUOTE_V10_CANDIDATE_PATH = "content/telegram/lordchrist/quote-batch-v10-candidate.json"
QUOTE_V10_ACTIVATION_PATH = "content/telegram/lordchrist/quote-batch-v10-activation.json"
QUOTE_V10_QUEUE_PATH = "content/telegram/lordchrist/quote-batch-v10-queue.json"
QUOTE_V10_REVIEW_PATH = "content/telegram/lordchrist/quote-batch-v10-review.json"
QUOTE_V10_LEDGER_PATH = "content/telegram/lordchrist/quote-batch-v10-publication-ledger.json"
QUOTE_V10_RELEASE_ID = "lordchrist-quote-v10-christmas-2026"
QUOTE_V11_PROPOSAL_PATH = "content/telegram/lordchrist/quote-batch-v11-proposal.json"
QUOTE_V11_ACTIVATION_PATH = "content/telegram/lordchrist/quote-batch-v11-activation.json"
QUOTE_V11_QUEUE_PATH = "content/telegram/lordchrist/quote-batch-v11-queue.json"
QUOTE_V11_REVIEW_PATH = "content/telegram/lordchrist/quote-batch-v11-review.json"
QUOTE_V11_LEDGER_PATH = "content/telegram/lordchrist/quote-batch-v11-publication-ledger.json"
QUOTE_V11_RELEASE_ID = "lordchrist-quote-v11-christmas-2026"
QUOTE_V11_PROPOSAL_RELEASE_ID = "lordchrist-quote-v11-proposal-2026"
QUOTE_V12_PROPOSAL_PATH = "content/telegram/lordchrist/quote-batch-v12-proposal.json"
QUOTE_V12_ACTIVATION_PATH = "content/telegram/lordchrist/quote-batch-v12-activation.json"
QUOTE_V12_QUEUE_PATH = "content/telegram/lordchrist/quote-batch-v12-queue.json"
QUOTE_V12_REVIEW_PATH = "content/telegram/lordchrist/quote-batch-v12-review.json"
QUOTE_V12_LEDGER_PATH = "content/telegram/lordchrist/quote-batch-v12-publication-ledger.json"
QUOTE_V12_RELEASE_ID = "lordchrist-quote-v12-christmas-2027"
QUOTE_V12_PROPOSAL_RELEASE_ID = "lordchrist-quote-v12-proposal-2027"
QUOTE_V13_PROPOSAL_PATH = "content/telegram/lordchrist/quote-batch-v13-proposal.json"
QUOTE_V13_ACTIVATION_PATH = "content/telegram/lordchrist/quote-batch-v13-activation.json"
QUOTE_V13_QUEUE_PATH = "content/telegram/lordchrist/quote-batch-v13-queue.json"
QUOTE_V13_REVIEW_PATH = "content/telegram/lordchrist/quote-batch-v13-review.json"
QUOTE_V13_LEDGER_PATH = "content/telegram/lordchrist/quote-batch-v13-publication-ledger.json"
QUOTE_V13_RELEASE_ID = "lordchrist-quote-v13-christmas-2027"
QUOTE_V13_PROPOSAL_RELEASE_ID = "lordchrist-quote-v13-proposal-2027"
QUOTE_ACTIVATION_SCHEMA = "video-channel-manager.lordchrist-quote-batch-activation"
MAX_DAILY_QUOTES = 3
_VALID_QUOTE_SLOTS = frozenset({"morning", "midday", "evening"})
_UNTOUCHED_PENDING_EFFECTS = frozenset({"impossible", "", "none", "None"})

QUIZ_WORKFLOW = "lordchrist-quiz-series-04-poster.yml"
QUIZ_ACTIVATION_PATH = "content/telegram/lordchrist/quiz/active-series.json"
QUIZ_DIRECTORY = "content/telegram/lordchrist/quiz"
_QUIZ_SERIES_RE = re.compile(r"^lordchrist-quiz-series-(?:0[5-9]|[1-9][0-9])$")
_QUIZ_PUBLICATION_ID_RE = re.compile(r"^lordchrist-quiz-s(?:0[5-9]|[1-9][0-9])-[a-z0-9][a-z0-9-]*$")

_PENDING_RETRY_BARRIER_FIELDS = (
    "intent_id",
    "dispatch_mode",
    "scheduled_slot",
    "workflow_run_id",
    "workflow_run_attempt",
    "github_sha",
    "github_workflow_sha",
    "attempted_at_utc",
    "published_at_utc",
    "resolved_at_utc",
    "resolved_by",
    "reconciliation_note",
    "message_id",
    "message_url",
    "actual_chat_id",
    "actual_chat_username",
    "bot_id",
    "bot_username",
    "last_error",
)

CHARNOCK_WORKFLOW = "lordchrist-charnock-scheduled-reissue.yml"
CHARNOCK_CALENDAR_V4_PATH = (
    "content/telegram/lordchrist/telegraph-v1/charnock/charnock-recovery-calendar-v4-20261219.json"
)
CHARNOCK_LEDGER_PATH = "content/telegram/lordchrist/telegraph-v1/publication-ledger.json"
CHARNOCK_DISPATCH_CONFIRM = "RUN_APPROVED_CHARNOCK_V4_SLOT_ONCE"
CHARNOCK_EXCLUDED_IDS = frozenset({"lordchrist-telegraph-charnock-09", "lordchrist-telegraph-charnock-13"})

ACTIVE_RUN_STATUSES = frozenset({"queued", "in_progress", "waiting", "pending", "requested"})
DEFAULT_JOURNAL_DIR = Path("/var/lib/vcm-cloud-dispatch")
_HEX40 = re.compile(r"^[0-9a-f]{40}$")
_QUOTE_ID_RE = re.compile(r"^lordchrist-[a-z0-9][a-z0-9-]{4,100}$")
_CHARNOCK_ID_RE = re.compile(r"^lordchrist-telegraph-charnock-(?:06|07|08|10|11|12)$")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Never forward Authorization headers across redirects."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        raise urllib.error.HTTPError(req.full_url, code, f"refused redirect ({msg})", headers, fp)


class GitHubClient(Protocol):
    def get_json(self, path: str) -> Any: ...
    def dispatch_workflow(self, workflow_file: str, inputs: dict[str, str]) -> int: ...


class StdlibGitHubClient:
    """Proxy-isolated, redirect-refusing GitHub REST client using only stdlib."""

    def __init__(self, token: str, *, timeout_seconds: float = 15.0) -> None:
        if not token.strip():
            raise ValueError("GitHub token must be non-empty")
        self._token = token.strip()
        self._timeout = timeout_seconds
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            _NoRedirectHandler(),
        )

    def _headers(self, *, accept: str = "application/vnd.github+json") -> dict[str, str]:
        return {
            "Accept": accept,
            "Authorization": f"Bearer {self._token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "vcm-lordchrist-cloud-dispatch/1.0",
        }

    def get_json(self, path: str) -> Any:
        url = f"{API_BASE}/{path.lstrip('/')}"
        request = urllib.request.Request(url, headers=self._headers(), method="GET")
        with self._opener.open(request, timeout=self._timeout) as response:
            return json.loads(response.read().decode("utf-8"), object_pairs_hook=unique_json_object)

    def dispatch_workflow(self, workflow_file: str, inputs: dict[str, str]) -> int:
        url = f"{API_BASE}/actions/workflows/{workflow_file}/dispatches"
        payload = json.dumps({"ref": "main", "inputs": inputs}).encode("utf-8")
        headers = self._headers()
        headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        with self._opener.open(request, timeout=self._timeout) as response:
            return int(response.status)


@dataclass(frozen=True)
class DispatchDecision:
    lane: str
    action: str
    reason: str
    workflow: str | None = None
    publication_id: str | None = None
    slot_key: str | None = None
    inputs: dict[str, str] | None = None
    dispatched: bool = False
    http_status: int | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "lane": self.lane,
            "action": self.action,
            "reason": self.reason,
            "dispatched": self.dispatched,
        }
        if self.workflow is not None:
            out["workflow"] = self.workflow
        if self.publication_id is not None:
            out["publication_id"] = self.publication_id
        if self.slot_key is not None:
            out["slot_key"] = self.slot_key
        if self.inputs is not None:
            out["inputs"] = self.inputs
        if self.http_status is not None:
            out["http_status"] = self.http_status
        return out


def _read_repo_json_with_raw(client: GitHubClient, path: str, *, ref: str) -> tuple[dict[str, Any], bytes]:
    response = client.get_json(f"contents/{path}?ref={ref}")
    if (
        not isinstance(response, dict)
        or response.get("encoding") != "base64"
        or not isinstance(response.get("content"), str)
    ):
        raise ValueError(f"unexpected GitHub contents response for {path}@{ref}")
    # GitHub's Contents API line-wraps base64 payloads; permit only CR/LF line
    # separators, then strictly reject all other non-base64 characters.
    encoded_content = response["content"].replace("\r", "").replace("\n", "")
    raw = base64.b64decode(encoded_content, validate=True)
    parsed = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_json_object)
    if not isinstance(parsed, dict):
        raise ValueError(f"expected JSON object for {path}@{ref}")
    return parsed, raw


def _read_repo_json(client: GitHubClient, path: str, *, ref: str) -> dict[str, Any]:
    return _read_repo_json_with_raw(client, path, ref=ref)[0]


def _read_optional_repo_json(client: GitHubClient, path: str, *, ref: str) -> dict[str, Any] | None:
    try:
        return _read_repo_json(client, path, ref=ref)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def _has_active_run(client: GitHubClient, workflow_file: str) -> bool:
    response = client.get_json(f"actions/workflows/{workflow_file}/runs?per_page=10")
    if not isinstance(response, dict) or not isinstance(response.get("workflow_runs"), list):
        raise ValueError(f"unexpected workflow runs payload for {workflow_file}")
    for run in response["workflow_runs"]:
        if isinstance(run, dict) and str(run.get("status", "")).lower() in ACTIVE_RUN_STATUSES:
            return True
    return False


def _load_journal(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"schema_version": 1, "dispatches": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_json_object)
    except (OSError, ValueError) as exc:
        raise ValueError("cloud dispatch journal is corrupt or unsupported; refusing dispatch") from exc
    dispatches = data.get("dispatches") if isinstance(data, dict) else None
    if (
        not isinstance(data, dict)
        or type(data.get("schema_version")) is not int
        or data["schema_version"] != 1
        or not isinstance(dispatches, dict)
        or any(not isinstance(record, dict) for record in dispatches.values())
    ):
        raise ValueError("cloud dispatch journal is corrupt or unsupported; refusing dispatch")
    return data


def _write_unique_atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
    encoded = (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    created = False
    try:
        with tmp_path.open("xb") as stream:
            created = True
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        tmp_path.replace(path)
        directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except Exception:
        if created:
            tmp_path.unlink(missing_ok=True)
        raise


def _journal_key(lane: str, publication_id: str, slot_key: str) -> str:
    return f"{lane}:{publication_id}:{slot_key}"


def _journal_gate(
    journal: dict[str, Any],
    *,
    lane: str,
    publication_id: str,
    slot_key: str,
) -> DispatchDecision | None:
    record = journal["dispatches"].get(_journal_key(lane, publication_id, slot_key))
    if not isinstance(record, dict):
        return None
    status = record.get("status")
    if status == "dispatched" or (status is None and record.get("http_status") in (200, 201, 204)):
        return DispatchDecision(
            lane=lane,
            action="noop",
            reason="already_dispatched_in_local_journal",
            publication_id=publication_id,
            slot_key=slot_key,
        )
    return DispatchDecision(
        lane=lane,
        action="blocked",
        reason="uncertain_dispatch_intent_requires_reconcile",
        publication_id=publication_id,
        slot_key=slot_key,
    )


def _parse_utc_timestamp(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def _preflight_quote_ledger_entries(
    entries: Any,
    *,
    now_utc: datetime,
    predecessor_track: bool = False,
    known_publication_ids: set[str] | None = None,
) -> tuple[list[dict[str, Any]] | None, DispatchDecision | None]:
    if not isinstance(entries, dict):
        reason = "invalid_v7_ledger_entries" if predecessor_track else "invalid_ledger_entries"
        return None, DispatchDecision(lane="quote-batch", action="evidence_unknown", reason=reason)

    checked: list[dict[str, Any]] = []
    seen_message_ids: set[int] = set()
    for publication_id, entry in entries.items():
        if not isinstance(entry, dict):
            reason = f"invalid_v7_entry:{publication_id}" if predecessor_track else "invalid_ledger_entry"
            return None, DispatchDecision(lane="quote-batch", action="evidence_unknown", reason=reason)
        if "publication_id" in entry and entry.get("publication_id") != publication_id:
            return None, DispatchDecision(
                lane="quote-batch",
                action="evidence_unknown",
                reason=f"ledger_entry_key_mismatch:{publication_id}",
                publication_id=publication_id if isinstance(publication_id, str) else None,
            )
        state = str(entry.get("state", ""))
        effect = str(entry.get("provider_effect", ""))
        is_stray = (predecessor_track and known_publication_ids is None) or (
            known_publication_ids is not None
            and (not isinstance(publication_id, str) or publication_id not in known_publication_ids)
        )
        no_provider_identity = all(
            entry.get(field) is None
            for field in ("intent_id", "attempted_at_utc", "message_id", "message_url", "published_at_utc")
        )
        safe_stray_terminal = (
            (state == "published" and effect == "verified")
            or (state == "skipped" and effect == "impossible" and no_provider_identity)
            or (state == "failed" and effect in {"not_dispatched", "confirmed_absent"} and no_provider_identity)
        )
        if is_stray and not safe_stray_terminal:
            reason_prefix = "unresolved_v7_predecessor_entry" if predecessor_track else "unresolved_out_of_queue_entry"
            return None, DispatchDecision(
                lane="quote-batch",
                action="blocked",
                reason=f"{reason_prefix}:{publication_id}:{state}:{effect}",
                publication_id=publication_id if isinstance(publication_id, str) else None,
            )
        if state in {"pending", "skipped", "failed"} and not no_provider_identity:
            return None, DispatchDecision(
                lane="quote-batch",
                action="blocked",
                reason=f"corrupt_nonpublished_entry:{publication_id}:{state}:{effect}",
                publication_id=publication_id if isinstance(publication_id, str) else None,
            )
        if state == "published":
            published_at = _parse_utc_timestamp(entry.get("published_at_utc"))
            if published_at is None:
                return None, DispatchDecision(
                    lane="quote-batch",
                    action="evidence_unknown",
                    reason="invalid_published_timestamp",
                )
            if published_at > now_utc.astimezone(UTC):
                return None, DispatchDecision(
                    lane="quote-batch",
                    action="evidence_unknown",
                    reason="future_published_timestamp",
                )
            if entry.get("dispatch_mode") not in {"manual", "scheduled"}:
                return None, DispatchDecision(
                    lane="quote-batch",
                    action="evidence_unknown",
                    reason=f"invalid_published_dispatch_mode:{publication_id}",
                    publication_id=publication_id if isinstance(publication_id, str) else None,
                )
            message_id = entry.get("message_id")
            if effect != "verified":
                return None, DispatchDecision(
                    lane="quote-batch",
                    action="blocked",
                    reason=f"corrupt_terminal_entry:{publication_id}:published:{effect}",
                    publication_id=publication_id if isinstance(publication_id, str) else None,
                )
            if type(message_id) is not int or message_id <= 0:
                return None, DispatchDecision(
                    lane="quote-batch",
                    action="evidence_unknown",
                    reason=f"invalid_published_message_id:{publication_id}",
                    publication_id=publication_id if isinstance(publication_id, str) else None,
                )
            if message_id in seen_message_ids:
                return None, DispatchDecision(
                    lane="quote-batch",
                    action="evidence_unknown",
                    reason="duplicate_message_id_in_ledger",
                )
            seen_message_ids.add(message_id)
        elif state == "skipped" and effect != "impossible":
            return None, DispatchDecision(
                lane="quote-batch",
                action="blocked",
                reason=f"corrupt_terminal_entry:{publication_id}:skipped:{effect}",
                publication_id=publication_id if isinstance(publication_id, str) else None,
            )
        checked.append(entry)
    return checked, None


def _has_exact_v1_schema_version(payload: Any) -> bool:
    return isinstance(payload, dict) and type(payload.get("schema_version")) is int and payload["schema_version"] == 1


def _quote_batch_ledger_matches(queue: QuoteBatchQueue, ledger: QuoteBatchLedger) -> bool:
    expected_ids = {post.publication_id for post in queue.posts}
    return (
        ledger.release_id == queue.release_id
        and ledger.predecessor_queue_digest == queue.predecessor_queue_digest
        and ledger.predecessor_ledger_sha256 == queue.predecessor_ledger_sha256
        and ledger.queue_digest == queue.digest
        and set(ledger.entries) == expected_ids
        and all(ledger.entries[post.publication_id].payload_sha256 == post.payload_sha256 for post in queue.posts)
    )


def _review_items_match(
    queue: QuoteBatchQueue,
    review: dict[str, Any],
    activation: QuoteBatchActivation,
    *,
    review_raw: bytes,
    now_utc: datetime,
) -> bool:
    if (
        review.get("schema_name") != "video-channel-manager.lordchrist-quote-batch-review-candidate"
        or type(review.get("schema_version")) is not int
        or review.get("schema_version") != 1
        or review.get("release_id") != queue.release_id
        or review.get("queue_digest") != queue.digest
    ):
        return False
    rows = review.get("items")
    if not isinstance(rows, list) or len(rows) != len(queue.posts):
        return False
    for post, row in zip(queue.posts, rows, strict=True):
        if (
            not isinstance(row, dict)
            or row.get("research_id") != post.research_id
            or row.get("runtime_publication_id") != post.publication_id
        ):
            return False
        if activation.schema_version == 1:
            if row.get("intake_acceptance") is not None or activation.approvals is None:
                return False
            pointer = activation.approvals.get(post.publication_id)
            if (
                pointer is None
                or pointer.release_id != queue.release_id
                or pointer.source_span_sha256 != post.source_span_sha256
                or pointer.translation_sha256 != post.translation_sha256
                or pointer.html_preview_sha256 != post.preview_html_sha256
            ):
                return False
        else:
            try:
                validate_preaccepted_item_offline(
                    row,
                    expected_release_id=queue.release_id,
                    register_bytes=review_raw,
                    expected_post=post,
                    now=now_utc,
                )
            except (TypeError, ValueError):
                return False
    return activation.schema_version != 1 or set(activation.approvals or {}) == {
        post.publication_id for post in queue.posts
    }


def _validate_active_v7_release(
    activation_payload: dict[str, Any] | None,
    queue_payload: dict[str, Any],
    review_payload: dict[str, Any],
    ledger_payload: dict[str, Any],
    *,
    review_raw: bytes,
    now_utc: datetime,
) -> DispatchDecision | None:
    versioned_queue = any(
        key in queue_payload
        for key in (
            "schema_name",
            "schema_version",
            "release_id",
            "predecessor_queue_digest",
            "predecessor_ledger_sha256",
            "provider_writes_authorized",
            "release_state",
        )
    )
    queue_posts = queue_payload.get("posts")
    versioned_queue = versioned_queue or (
        isinstance(queue_posts, list)
        and any(
            isinstance(post, dict)
            and any(
                key in post
                for key in (
                    "research_id",
                    "source_span_sha256",
                    "translation_sha256",
                    "preview_html_sha256",
                    "format_code",
                )
            )
            for post in queue_posts
        )
    )
    versioned_review = any(
        key in review_payload
        for key in (
            "schema_name",
            "schema_version",
            "release_id",
            "queue_digest",
            "provider_writes_authorized",
            "release_authorized",
            "candidate_state",
        )
    )
    review_calendar = review_payload.get("calendar")
    versioned_review = versioned_review or (
        isinstance(review_calendar, dict)
        and any(key in review_calendar for key in ("schema_name", "schema_version", "release_id", "queue_digest"))
    )
    versioned_ledger = any(
        key in ledger_payload
        for key in (
            "schema_name",
            "schema_version",
            "release_id",
            "predecessor_queue_digest",
            "predecessor_ledger_sha256",
            "queue_digest",
        )
    )
    if activation_payload is None:
        if versioned_queue or versioned_review or versioned_ledger:
            return DispatchDecision(lane="quote-batch", action="blocked", reason="v7_activation_missing")
        return None
    if not versioned_queue:
        return _v8_evidence_unknown("v7_activation_without_versioned_queue")
    if activation_payload.get("automatic_execution") is not True:
        return DispatchDecision(lane="quote-batch", action="blocked", reason="v7_automatic_execution_disabled")
    if (
        not _has_exact_v1_schema_version(queue_payload)
        or not _has_exact_v1_schema_version(review_payload.get("calendar"))
        or not _has_exact_v1_schema_version(ledger_payload)
        or queue_payload.get("provider_writes_authorized", False) is not False
    ):
        return _v8_evidence_unknown("invalid_v7_release_contract_schema")

    try:
        activation = QuoteBatchActivation.model_validate(activation_payload)
        queue = QuoteBatchQueue.model_validate(queue_payload)
        calendar = QuoteBatchCalendar.model_validate(review_payload.get("calendar"))
        ledger = QuoteBatchLedger.model_validate(ledger_payload)
        validate_batch_calendar(calendar, queue)
        require_reviewed_calendar_binding(calendar, queue, review_raw)
    except (TypeError, ValueError):
        return _v8_evidence_unknown("invalid_v7_release_contract_schema")

    if (
        activation.release_id != queue.release_id
        or activation.queue_digest != queue.digest
        or activation.review_sha256 != sha256_prefixed(review_raw)
        or not _review_items_match(
            queue,
            review_payload,
            activation,
            review_raw=review_raw,
            now_utc=now_utc,
        )
        or not _quote_batch_ledger_matches(queue, ledger)
    ):
        return _v8_evidence_unknown("invalid_v7_activation_or_ledger_binding")
    return None


def _verify_v8_predecessor(
    v7_queue: QuoteBatchQueue,
    v7_ledger: QuoteBatchLedger,
) -> DispatchDecision | None:
    posts_by_id = {post.publication_id: post for post in v7_queue.posts}
    entries = v7_ledger.entries
    if not set(QUOTE_V8_REQUIRED_PREDECESSORS).issubset(posts_by_id):
        return DispatchDecision(
            lane="quote-batch",
            action="evidence_unknown",
            reason="invalid_v7_predecessor_publication_coverage",
        )
    for post in v7_queue.posts:
        pub_id = post.publication_id
        entry = entries.get(pub_id)
        if entry is None:
            return DispatchDecision(
                lane="quote-batch",
                action="blocked",
                reason=f"v8_predecessor_missing:{pub_id}",
                publication_id=pub_id,
            )
        state = entry.state
        effect = entry.provider_effect
        if (
            state != "published"
            or effect != "verified"
            or entry.message_id is None
            or entry.message_id <= 0
            or entry.published_at_utc is None
        ):
            return DispatchDecision(
                lane="quote-batch",
                action="blocked",
                reason=f"v8_predecessor_not_verified:{pub_id}:{state}:{effect}",
                publication_id=pub_id,
            )
    return None


def _v8_evidence_unknown(reason: str) -> DispatchDecision:
    return DispatchDecision(lane="quote-batch", action="evidence_unknown", reason=reason)


def _exact_json_value_match(left: Any, right: Any) -> bool:
    """Compare parsed JSON values without Python's bool/int equality coercion."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_exact_json_value_match(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _exact_json_value_match(left_value, right_value)
            for left_value, right_value in zip(left, right, strict=True)
        )
    if left is None:
        return right is None
    if isinstance(left, (bool, int, float, str)):
        return bool(left == right)
    return False


def _v8_candidate_review_items_match(
    candidate: dict[str, Any],
    queue: QuoteBatchQueue,
    calendar: QuoteBatchCalendar,
) -> bool:
    rows = candidate.get("review_items")
    if not isinstance(rows, list) or len(rows) != len(queue.posts) or len(calendar.slots) != len(queue.posts):
        return False
    for post, row, slot in zip(queue.posts, rows, calendar.slots, strict=True):
        if not isinstance(row, dict):
            return False
        expected = {
            "research_id": post.research_id,
            "runtime_publication_id": post.publication_id,
            "sequence": post.sequence,
            "author": post.author,
            "work": post.work,
            "source_url": post.source_url,
            "source_span_sha256": post.source_span_sha256,
            "translation_sha256": post.translation_sha256,
            "preview_html_sha256": post.preview_html_sha256,
            "scheduled_on": slot.scheduled_on.isoformat(),
            "slot": slot.slot,
        }
        if any(not _exact_json_value_match(row.get(field), value) for field, value in expected.items()):
            return False
        if row.get("editorial_verdict") != "PASS_MEANING":
            return False
        if any(
            not isinstance(row.get(field), str) or not row[field].strip()
            for field in ("review_evidence_url", "rights_basis")
        ):
            return False
    return True


def _load_v8_quote_track(
    client: GitHubClient,
    *,
    main_sha: str,
    now_utc: datetime,
    activation_payload: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], list[dict[str, Any]]] | DispatchDecision:
    v7_activation_payload = _read_optional_repo_json(client, QUOTE_ACTIVATION_PATH, ref=main_sha)
    if v7_activation_payload is None:
        return _v8_evidence_unknown("v8_requires_active_v7_activation")

    v7_queue_payload = _read_repo_json(client, QUOTE_QUEUE_PATH, ref=main_sha)
    v7_review_payload, v7_review_raw = _read_repo_json_with_raw(client, QUOTE_REVIEW_PATH, ref=main_sha)
    v7_ledger_payload, v7_ledger_raw = _read_repo_json_with_raw(client, QUOTE_LEDGER_PATH, ref=STATE_BRANCH)
    raw_v7_posts = v7_queue_payload.get("posts")
    known_v7_publication_ids = (
        {
            post["publication_id"]
            for post in raw_v7_posts
            if isinstance(post, dict) and isinstance(post.get("publication_id"), str)
        }
        if isinstance(raw_v7_posts, list)
        else set()
    )
    history_entries, history_error = _preflight_quote_ledger_entries(
        v7_ledger_payload.get("entries"),
        now_utc=now_utc,
        predecessor_track=True,
        known_publication_ids=known_v7_publication_ids,
    )
    if history_error is not None:
        return history_error
    if history_entries is None:
        return _v8_evidence_unknown("invalid_v7_ledger_entries")
    raw_v7_entries = v7_ledger_payload.get("entries")
    if isinstance(raw_v7_posts, list) and isinstance(raw_v7_entries, dict):
        for post in raw_v7_posts:
            if not isinstance(post, dict):
                continue
            publication_id = post.get("publication_id")
            if not isinstance(publication_id, str):
                continue
            entry = raw_v7_entries.get(publication_id)
            if not isinstance(entry, dict):
                return DispatchDecision(
                    lane="quote-batch",
                    action="blocked",
                    reason=f"v8_predecessor_missing:{publication_id}",
                    publication_id=publication_id,
                )
            state = str(entry.get("state", ""))
            effect = str(entry.get("provider_effect", ""))
            message_id = entry.get("message_id")
            if (
                state != "published"
                or effect != "verified"
                or message_id is None
                or (type(message_id) is int and message_id <= 0)
                or entry.get("published_at_utc") is None
            ):
                return DispatchDecision(
                    lane="quote-batch",
                    action="blocked",
                    reason=f"v8_predecessor_not_verified:{publication_id}:{state}:{effect}",
                    publication_id=publication_id,
                )
    v7_digest = v7_ledger_payload.get("queue_digest")
    if not isinstance(v7_digest, str) or re.fullmatch(r"sha256:[0-9a-f]{64}", v7_digest) is None:
        return _v8_evidence_unknown("v8_predecessor_queue_digest_invalid")
    v8_queue_payload = _read_repo_json(client, QUOTE_V8_QUEUE_PATH, ref=main_sha)
    if v8_queue_payload.get("predecessor_queue_digest") != v7_digest:
        return DispatchDecision(
            lane="quote-batch",
            action="blocked",
            reason="v8_predecessor_queue_digest_mismatch",
        )
    v8_review_payload, v8_review_raw = _read_repo_json_with_raw(client, QUOTE_V8_REVIEW_PATH, ref=main_sha)
    candidate_payload = _read_repo_json(client, QUOTE_V8_CANDIDATE_PATH, ref=main_sha)
    v8_ledger_payload = _read_optional_repo_json(client, QUOTE_V8_LEDGER_PATH, ref=STATE_BRANCH)
    if v8_ledger_payload is None:
        return DispatchDecision(lane="quote-batch", action="blocked", reason="v8_ledger_not_initialized")
    if (
        not _has_exact_v1_schema_version(v7_queue_payload)
        or not _has_exact_v1_schema_version(v7_review_payload.get("calendar"))
        or not _has_exact_v1_schema_version(v7_ledger_payload)
        or not _has_exact_v1_schema_version(v8_queue_payload)
        or not _has_exact_v1_schema_version(v8_review_payload.get("calendar"))
        or not _has_exact_v1_schema_version(v8_ledger_payload)
        or v7_queue_payload.get("provider_writes_authorized", False) is not False
        or v8_queue_payload.get("provider_writes_authorized", False) is not False
    ):
        return _v8_evidence_unknown("invalid_v8_release_contract_schema")
    v8_entries, v8_entries_error = _preflight_quote_ledger_entries(
        v8_ledger_payload.get("entries"),
        now_utc=now_utc,
    )
    if v8_entries_error is not None:
        return v8_entries_error
    if v8_entries is None:
        return _v8_evidence_unknown("invalid_v8_ledger_entries")
    if v8_ledger_payload.get("predecessor_queue_digest") != v7_digest:
        return DispatchDecision(
            lane="quote-batch",
            action="blocked",
            reason="v8_ledger_predecessor_digest_mismatch",
        )

    try:
        v7_activation = QuoteBatchActivation.model_validate(v7_activation_payload)
        v7_queue = QuoteBatchQueue.model_validate(v7_queue_payload)
        v7_calendar = QuoteBatchCalendar.model_validate(v7_review_payload.get("calendar"))
        v7_ledger = QuoteBatchLedger.model_validate(v7_ledger_payload)
        v8_activation = QuoteBatchActivation.model_validate(activation_payload)
        v8_queue = QuoteBatchQueue.model_validate(v8_queue_payload)
        v8_calendar = QuoteBatchCalendar.model_validate(v8_review_payload.get("calendar"))
        v8_ledger = QuoteBatchLedger.model_validate(v8_ledger_payload)
    except (TypeError, ValueError):
        return _v8_evidence_unknown("invalid_v8_release_contract_schema")

    try:
        validate_batch_calendar(v7_calendar, v7_queue)
        require_reviewed_calendar_binding(v7_calendar, v7_queue, v7_review_raw)
        validate_batch_calendar(v8_calendar, v8_queue)
        require_reviewed_calendar_binding(v8_calendar, v8_queue, v8_review_raw)
    except (TypeError, ValueError):
        return _v8_evidence_unknown("invalid_v8_review_calendar_binding")

    v7_posts = v7_queue.posts
    if (
        {post.publication_id for post in v8_queue.posts} & {post.publication_id for post in v7_posts}
        or {post.research_id for post in v8_queue.posts} & {post.research_id for post in v7_posts}
        or {post.source_span_sha256 for post in v8_queue.posts} & {post.source_span_sha256 for post in v7_posts}
        or {post.translation_sha256 for post in v8_queue.posts} & {post.translation_sha256 for post in v7_posts}
    ):
        return _v8_evidence_unknown("v8_queue_repeats_v7_predecessor_content")
    excluded_ids = candidate_payload.get("excluded_ids")
    if (
        not isinstance(excluded_ids, dict)
        or any(not isinstance(reason, str) or not reason.strip() for reason in excluded_ids.values())
        or not {post.research_id for post in v7_posts}.issubset(excluded_ids)
        or any(post.research_id in excluded_ids for post in v8_queue.posts)
    ):
        return _v8_evidence_unknown("v8_candidate_exclusion_mismatch")
    v7_intent_ids = {entry.intent_id for entry in v7_ledger.entries.values() if entry.intent_id is not None}
    v8_intent_ids = {entry.intent_id for entry in v8_ledger.entries.values() if entry.intent_id is not None}
    if v7_intent_ids & v8_intent_ids:
        return _v8_evidence_unknown("v8_ledger_repeats_v7_predecessor_intent")

    if (
        v7_activation.release_id != v7_queue.release_id
        or v7_activation.queue_digest != v7_queue.digest
        or v7_activation.review_sha256 != sha256_prefixed(v7_review_raw)
        or not _review_items_match(
            v7_queue,
            v7_review_payload,
            v7_activation,
            review_raw=v7_review_raw,
            now_utc=now_utc,
        )
        or not _quote_batch_ledger_matches(v7_queue, v7_ledger)
    ):
        return _v8_evidence_unknown("invalid_v7_activation_or_ledger_binding")

    predecessor_block = _verify_v8_predecessor(v7_queue, v7_ledger)
    if predecessor_block is not None:
        return predecessor_block

    if (
        v8_activation.release_id != v8_queue.release_id
        or v8_activation.queue_digest != v8_queue.digest
        or v8_activation.review_sha256 != sha256_prefixed(v8_review_raw)
        or not _review_items_match(
            v8_queue,
            v8_review_payload,
            v8_activation,
            review_raw=v8_review_raw,
            now_utc=now_utc,
        )
        or not _quote_batch_ledger_matches(v8_queue, v8_ledger)
    ):
        return _v8_evidence_unknown("invalid_v8_activation_or_ledger_binding")

    if v8_queue.predecessor_queue_digest != v7_digest:
        return DispatchDecision(
            lane="quote-batch",
            action="blocked",
            reason="v8_predecessor_queue_digest_mismatch",
        )

    if (
        candidate_payload.get("schema_name") != "video-channel-manager.lordchrist-quote-batch-v8-candidate"
        or type(candidate_payload.get("schema_version")) is not int
        or candidate_payload.get("schema_version") != 1
        or candidate_payload.get("release_state") != "provider_inert_candidate"
        or candidate_payload.get("release_authorized") is not False
        or candidate_payload.get("provider_writes_authorized") is not False
        or candidate_payload.get("project_key") != v8_queue.project_key
        or candidate_payload.get("channel_username") != v8_queue.channel_username
        or not _v8_candidate_review_items_match(candidate_payload, v8_queue, v8_calendar)
        or v8_queue.release_id != candidate_payload.get("release_id")
        or candidate_payload.get("predecessor_release_id") != v7_queue.release_id
        or candidate_payload.get("predecessor_queue_digest") != v7_queue.digest
        or v8_queue.predecessor_queue_digest != v7_queue.digest
        or v8_queue.predecessor_ledger_sha256 != sha256_prefixed(v7_ledger_raw)
        or not _exact_json_value_match(
            [post.model_dump(mode="json") for post in v8_queue.posts], candidate_payload.get("posts")
        )
        or not _exact_json_value_match(
            [slot.model_dump(mode="json") for slot in v8_calendar.slots], candidate_payload.get("calendar_slots")
        )
    ):
        return _v8_evidence_unknown("v8_queue_differs_from_inert_candidate_or_predecessor")

    return v8_queue_payload, v8_review_payload, v8_ledger_payload, history_entries


def _v9_evidence_unknown(reason: str) -> DispatchDecision:
    return DispatchDecision(lane="quote-batch", action="evidence_unknown", reason=reason)


def _load_v9_quote_track(
    client: GitHubClient,
    *,
    main_sha: str,
    now_utc: datetime,
    activation_payload: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], list[dict[str, Any]]] | DispatchDecision:
    v8_activation_payload = _read_optional_repo_json(client, QUOTE_V8_ACTIVATION_PATH, ref=main_sha)
    if v8_activation_payload is None:
        return _v9_evidence_unknown("v9_requires_active_v8_activation")
    v8_inputs = _load_v8_quote_track(
        client,
        main_sha=main_sha,
        now_utc=now_utc,
        activation_payload=v8_activation_payload,
    )
    if isinstance(v8_inputs, DispatchDecision):
        return v8_inputs
    v8_queue_payload, _v8_review_payload, v8_ledger_payload, v7_history_entries = v8_inputs
    _v8_ledger_checked, v8_ledger_raw = _read_repo_json_with_raw(client, QUOTE_V8_LEDGER_PATH, ref=STATE_BRANCH)
    raw_v8_posts = v8_queue_payload.get("posts")
    known_v8_publication_ids = (
        {
            post["publication_id"]
            for post in raw_v8_posts
            if isinstance(post, dict) and isinstance(post.get("publication_id"), str)
        }
        if isinstance(raw_v8_posts, list)
        else set()
    )
    v8_history_entries, v8_history_error = _preflight_quote_ledger_entries(
        v8_ledger_payload.get("entries"),
        now_utc=now_utc,
        predecessor_track=True,
        known_publication_ids=known_v8_publication_ids,
    )
    if v8_history_error is not None:
        return v8_history_error
    if v8_history_entries is None:
        return _v9_evidence_unknown("invalid_v8_ledger_entries")
    raw_v8_entries = v8_ledger_payload.get("entries")
    if isinstance(raw_v8_posts, list) and isinstance(raw_v8_entries, dict):
        for post in raw_v8_posts:
            if not isinstance(post, dict):
                continue
            publication_id = post.get("publication_id")
            if not isinstance(publication_id, str):
                continue
            entry = raw_v8_entries.get(publication_id)
            if not isinstance(entry, dict):
                return DispatchDecision(
                    lane="quote-batch",
                    action="blocked",
                    reason=f"v9_predecessor_missing:{publication_id}",
                    publication_id=publication_id,
                )
            state = str(entry.get("state", ""))
            effect = str(entry.get("provider_effect", ""))
            message_id = entry.get("message_id")
            if (
                state != "published"
                or effect != "verified"
                or message_id is None
                or (type(message_id) is int and message_id <= 0)
                or entry.get("published_at_utc") is None
            ):
                return DispatchDecision(
                    lane="quote-batch",
                    action="blocked",
                    reason=f"v9_predecessor_not_verified:{publication_id}:{state}:{effect}",
                    publication_id=publication_id,
                )
    v8_digest = v8_ledger_payload.get("queue_digest")
    if not isinstance(v8_digest, str) or re.fullmatch(r"sha256:[0-9a-f]{64}", v8_digest) is None:
        return _v9_evidence_unknown("v9_predecessor_queue_digest_invalid")
    v9_queue_payload = _read_repo_json(client, QUOTE_V9_QUEUE_PATH, ref=main_sha)
    if v9_queue_payload.get("predecessor_queue_digest") != v8_digest:
        return DispatchDecision(
            lane="quote-batch",
            action="blocked",
            reason="v9_predecessor_queue_digest_mismatch",
        )
    v9_review_payload, v9_review_raw = _read_repo_json_with_raw(client, QUOTE_V9_REVIEW_PATH, ref=main_sha)
    candidate_payload = _read_repo_json(client, QUOTE_V9_CANDIDATE_PATH, ref=main_sha)
    v9_ledger_payload = _read_optional_repo_json(client, QUOTE_V9_LEDGER_PATH, ref=STATE_BRANCH)
    if v9_ledger_payload is None:
        return DispatchDecision(lane="quote-batch", action="blocked", reason="v9_ledger_not_initialized")
    if (
        not _has_exact_v1_schema_version(v9_queue_payload)
        or not _has_exact_v1_schema_version(v9_review_payload.get("calendar"))
        or not _has_exact_v1_schema_version(v9_ledger_payload)
        or v9_queue_payload.get("provider_writes_authorized", False) is not False
    ):
        return _v9_evidence_unknown("invalid_v9_release_contract_schema")
    v9_entries, v9_entries_error = _preflight_quote_ledger_entries(
        v9_ledger_payload.get("entries"),
        now_utc=now_utc,
    )
    if v9_entries_error is not None:
        return v9_entries_error
    if v9_entries is None:
        return _v9_evidence_unknown("invalid_v9_ledger_entries")
    if v9_ledger_payload.get("predecessor_queue_digest") != v8_digest:
        return DispatchDecision(
            lane="quote-batch",
            action="blocked",
            reason="v9_ledger_predecessor_digest_mismatch",
        )

    try:
        v8_queue = QuoteBatchQueue.model_validate(v8_queue_payload)
        v9_activation = QuoteBatchActivation.model_validate(activation_payload)
        v9_queue = QuoteBatchQueue.model_validate(v9_queue_payload)
        v9_calendar = QuoteBatchCalendar.model_validate(v9_review_payload.get("calendar"))
        v9_ledger = QuoteBatchLedger.model_validate(v9_ledger_payload)
    except (TypeError, ValueError):
        return _v9_evidence_unknown("invalid_v9_release_contract_schema")

    try:
        validate_batch_calendar(v9_calendar, v9_queue)
        require_reviewed_calendar_binding(v9_calendar, v9_queue, v9_review_raw)
    except (TypeError, ValueError):
        return _v9_evidence_unknown("invalid_v9_review_calendar_binding")

    if (
        {post.publication_id for post in v9_queue.posts} & {post.publication_id for post in v8_queue.posts}
        or {post.research_id for post in v9_queue.posts} & {post.research_id for post in v8_queue.posts}
        or {post.source_span_sha256 for post in v9_queue.posts} & {post.source_span_sha256 for post in v8_queue.posts}
        or {post.translation_sha256 for post in v9_queue.posts} & {post.translation_sha256 for post in v8_queue.posts}
    ):
        return _v9_evidence_unknown("v9_queue_repeats_v8_predecessor_content")
    v8_intent_ids = {
        entry["intent_id"]
        for entry in v8_history_entries
        if isinstance(entry, dict) and isinstance(entry.get("intent_id"), str)
    }
    v9_intent_ids = {entry.intent_id for entry in v9_ledger.entries.values() if entry.intent_id is not None}
    if v8_intent_ids & v9_intent_ids:
        return _v9_evidence_unknown("v9_ledger_repeats_v8_predecessor_intent")

    if (
        v9_activation.release_id != v9_queue.release_id
        or v9_activation.queue_digest != v9_queue.digest
        or v9_activation.review_sha256 != sha256_prefixed(v9_review_raw)
        or not _review_items_match(
            v9_queue,
            v9_review_payload,
            v9_activation,
            review_raw=v9_review_raw,
            now_utc=now_utc,
        )
        or not _quote_batch_ledger_matches(v9_queue, v9_ledger)
    ):
        return _v9_evidence_unknown("invalid_v9_activation_or_ledger_binding")

    if (
        candidate_payload.get("schema_name") != "video-channel-manager.lordchrist-quote-batch-staged-candidate"
        or type(candidate_payload.get("schema_version")) is not int
        or candidate_payload.get("schema_version") != 1
        or candidate_payload.get("release_state") != "provider_inert_candidate"
        or candidate_payload.get("release_authorized") is not False
        or candidate_payload.get("provider_writes_authorized") is not False
        or candidate_payload.get("predecessor_ledger_sha256") is not None
        # Staged candidates do not carry project/channel; the queue model
        # already pins both literals, so constraining absent fields would
        # make the real v9 track permanently unevaluable.
        or candidate_payload.get("project_key", v9_queue.project_key) != v9_queue.project_key
        or candidate_payload.get("channel_username", v9_queue.channel_username) != v9_queue.channel_username
        or v9_queue.release_id != QUOTE_V9_RELEASE_ID
        or v9_queue.release_id != candidate_payload.get("release_id")
        or candidate_payload.get("predecessor_release_id") != v8_queue.release_id
        or candidate_payload.get("predecessor_queue_digest") != v8_queue.digest
        or v9_queue.predecessor_queue_digest != v8_queue.digest
        or v9_queue.predecessor_ledger_sha256 != sha256_prefixed(v8_ledger_raw)
        or not _exact_json_value_match(
            [post.model_dump(mode="json") for post in v9_queue.posts], candidate_payload.get("posts")
        )
        or not _exact_json_value_match(
            [slot.model_dump(mode="json") for slot in v9_calendar.slots], candidate_payload.get("calendar_slots")
        )
    ):
        return _v9_evidence_unknown("v9_queue_differs_from_inert_candidate_or_predecessor")

    return v9_queue_payload, v9_review_payload, v9_ledger_payload, [*v7_history_entries, *v8_history_entries]


_CHAINED_QUOTE_TRACKS: dict[str, dict[str, Any]] = {
    "v10": {
        "release_id": QUOTE_V10_RELEASE_ID,
        "activation_path": QUOTE_V10_ACTIVATION_PATH,
        "queue_path": QUOTE_V10_QUEUE_PATH,
        "review_path": QUOTE_V10_REVIEW_PATH,
        "ledger_path": QUOTE_V10_LEDGER_PATH,
        "candidate_path": QUOTE_V10_CANDIDATE_PATH,
        "predecessor": "v9",
        "predecessor_activation_path": QUOTE_V9_ACTIVATION_PATH,
        "predecessor_ledger_path": QUOTE_V9_LEDGER_PATH,
        "expected_research_ids": ("A18", "A33"),
    },
    "v11": {
        "release_id": QUOTE_V11_RELEASE_ID,
        "activation_path": QUOTE_V11_ACTIVATION_PATH,
        "queue_path": QUOTE_V11_QUEUE_PATH,
        "review_path": QUOTE_V11_REVIEW_PATH,
        "ledger_path": QUOTE_V11_LEDGER_PATH,
        "proposal_path": QUOTE_V11_PROPOSAL_PATH,
        "proposal_release_id": QUOTE_V11_PROPOSAL_RELEASE_ID,
        "predecessor": "v10",
        "predecessor_activation_path": QUOTE_V10_ACTIVATION_PATH,
        "predecessor_ledger_path": QUOTE_V10_LEDGER_PATH,
        "predecessor_release_ids": (QUOTE_V10_RELEASE_ID,),
        "expected_research_ids": ("A04", "A08", "A05", "A10", "A06", "A11"),
    },
    "v12": {
        "release_id": QUOTE_V12_RELEASE_ID,
        "activation_path": QUOTE_V12_ACTIVATION_PATH,
        "queue_path": QUOTE_V12_QUEUE_PATH,
        "review_path": QUOTE_V12_REVIEW_PATH,
        "ledger_path": QUOTE_V12_LEDGER_PATH,
        "proposal_path": QUOTE_V12_PROPOSAL_PATH,
        "proposal_release_id": QUOTE_V12_PROPOSAL_RELEASE_ID,
        "predecessor": "v11",
        "predecessor_activation_path": QUOTE_V11_ACTIVATION_PATH,
        "predecessor_ledger_path": QUOTE_V11_LEDGER_PATH,
        # The v12 proposal names its predecessor by the inert v11 proposal id.
        "predecessor_release_ids": (QUOTE_V11_RELEASE_ID, QUOTE_V11_PROPOSAL_RELEASE_ID),
        "expected_research_ids": ("A07", "A14", "A19", "A15", "A20", "A16"),
    },
    "v13": {
        "release_id": QUOTE_V13_RELEASE_ID,
        "activation_path": QUOTE_V13_ACTIVATION_PATH,
        "queue_path": QUOTE_V13_QUEUE_PATH,
        "review_path": QUOTE_V13_REVIEW_PATH,
        "ledger_path": QUOTE_V13_LEDGER_PATH,
        "proposal_path": QUOTE_V13_PROPOSAL_PATH,
        "proposal_release_id": QUOTE_V13_PROPOSAL_RELEASE_ID,
        "predecessor": "v12",
        "predecessor_activation_path": QUOTE_V12_ACTIVATION_PATH,
        "predecessor_ledger_path": QUOTE_V12_LEDGER_PATH,
        # The v13 proposal names its predecessor by the inert v12 proposal id.
        "predecessor_release_ids": (QUOTE_V12_RELEASE_ID, QUOTE_V12_PROPOSAL_RELEASE_ID),
        "expected_research_ids": (
            "A21",
            "A24",
            "A22",
            "A26",
            "A27",
            "A28",
            "A31",
            "A30",
            "A32",
            "A34",
            "A36",
            "A35",
            "A37",
            "A38",
            "A39",
            "A40",
            "A42",
            "A41",
            "A43",
            "A45",
            "A44",
            "A46",
            "A53",
            "A48",
            "A60",
            "A49",
            "A62",
            "A51",
            "A64",
            "A54",
            "A65",
            "A55",
            "A57",
            "A59",
            "A61",
            "A63",
            "A03",
        ),
    },
}


def _chained_evidence_unknown(reason: str) -> DispatchDecision:
    return DispatchDecision(lane="quote-batch", action="evidence_unknown", reason=reason)


def _proposal_derived_queue_posts(
    client: GitHubClient, proposal: dict[str, Any], *, main_sha: str
) -> list[dict[str, Any]] | None:
    """Mirror the publisher derivation: proposal fields plus intake format_code."""
    fields = (
        "publication_id",
        "research_id",
        "sequence",
        "author",
        "work",
        "source_url",
        "source_span_sha256",
        "translation_sha256",
        "html_text",
        "preview_html_sha256",
    )
    intake_cache: dict[str, dict[str, Any]] = {}
    derived: list[dict[str, Any]] = []
    for post in proposal.get("posts", []):
        if not isinstance(post, dict):
            return None
        intake_path = post.get("intake_path")
        if not isinstance(intake_path, str):
            return None
        if intake_path not in intake_cache:
            intake_cache[intake_path] = _read_repo_json(client, intake_path, ref=main_sha)
        item = next(
            (
                row
                for row in intake_cache[intake_path].get("items", [])
                if isinstance(row, dict) and row.get("research_id") == post.get("research_id")
            ),
            None,
        )
        if (
            item is None
            or item.get("publication_id") != post.get("publication_id")
            or item.get("source_span_sha256") != post.get("source_span_sha256")
            or item.get("translation_sha256") != post.get("translation_sha256")
            or item.get("preview_html_sha256") != post.get("preview_html_sha256")
            or item.get("html_text") != post.get("html_text")
        ):
            return None
        queue_post = {field: post.get(field) for field in fields}
        queue_post["format_code"] = item.get("format_code")
        derived.append(queue_post)
    return derived


def _load_chained_quote_track(
    client: GitHubClient,
    *,
    main_sha: str,
    now_utc: datetime,
    activation_payload: dict[str, Any],
    track: str,
    triple_ref: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], list[dict[str, Any]]] | DispatchDecision:
    """Mirror the publisher chained-track inspection for v10/v11/v12/v13 (read-only).

    The track's own queue/review bytes are read from ``triple_ref`` (main by
    default; the protected state branch when the scheduled writer prepared
    the triple there), while the candidate/proposal derivation roots always
    come from main, exactly like the publisher inspector.
    """
    config = _CHAINED_QUOTE_TRACKS[track]
    predecessor_name = config["predecessor"]
    pred_activation = _read_optional_repo_json(client, config["predecessor_activation_path"], ref=main_sha)
    pred_ref = main_sha
    if pred_activation is None:
        pred_activation = _read_optional_repo_json(client, config["predecessor_activation_path"], ref=STATE_BRANCH)
        pred_ref = STATE_BRANCH
    if pred_activation is None:
        return _chained_evidence_unknown(f"{track}_requires_active_{predecessor_name}_activation")
    if predecessor_name == "v9":
        pred_inputs = _load_v9_quote_track(
            client, main_sha=main_sha, now_utc=now_utc, activation_payload=pred_activation
        )
    else:
        pred_inputs = _load_chained_quote_track(
            client,
            main_sha=main_sha,
            now_utc=now_utc,
            activation_payload=pred_activation,
            track=predecessor_name,
            triple_ref=pred_ref,
        )
    if isinstance(pred_inputs, DispatchDecision):
        return pred_inputs
    pred_queue_payload, _pred_review_payload, pred_ledger_payload, pred_history = pred_inputs
    _pred_ledger_checked, pred_ledger_raw = _read_repo_json_with_raw(
        client, config["predecessor_ledger_path"], ref=STATE_BRANCH
    )
    raw_pred_posts = pred_queue_payload.get("posts")
    known_pred_ids = (
        {
            post["publication_id"]
            for post in raw_pred_posts
            if isinstance(post, dict) and isinstance(post.get("publication_id"), str)
        }
        if isinstance(raw_pred_posts, list)
        else set()
    )
    pred_entries, pred_entries_error = _preflight_quote_ledger_entries(
        pred_ledger_payload.get("entries"),
        now_utc=now_utc,
        predecessor_track=True,
        known_publication_ids=known_pred_ids,
    )
    if pred_entries_error is not None:
        return pred_entries_error
    if pred_entries is None:
        return _chained_evidence_unknown(f"invalid_{predecessor_name}_ledger_entries")
    raw_pred_entries = pred_ledger_payload.get("entries")
    if isinstance(raw_pred_posts, list) and isinstance(raw_pred_entries, dict):
        for post in raw_pred_posts:
            if not isinstance(post, dict):
                continue
            publication_id = post.get("publication_id")
            if not isinstance(publication_id, str):
                continue
            entry = raw_pred_entries.get(publication_id)
            if not isinstance(entry, dict):
                return DispatchDecision(
                    lane="quote-batch",
                    action="blocked",
                    reason=f"{track}_predecessor_missing:{publication_id}",
                    publication_id=publication_id,
                )
            state = str(entry.get("state", ""))
            effect = str(entry.get("provider_effect", ""))
            message_id = entry.get("message_id")
            if (
                state != "published"
                or effect != "verified"
                or message_id is None
                or (type(message_id) is int and message_id <= 0)
                or entry.get("published_at_utc") is None
            ):
                return DispatchDecision(
                    lane="quote-batch",
                    action="blocked",
                    reason=f"{track}_predecessor_not_verified:{publication_id}:{state}:{effect}",
                    publication_id=publication_id,
                )
    pred_digest = pred_ledger_payload.get("queue_digest")
    if not isinstance(pred_digest, str) or re.fullmatch(r"sha256:[0-9a-f]{64}", pred_digest) is None:
        return _chained_evidence_unknown(f"{track}_predecessor_queue_digest_invalid")
    queue_payload = _read_repo_json(client, config["queue_path"], ref=triple_ref or main_sha)
    if queue_payload.get("predecessor_queue_digest") != pred_digest:
        return DispatchDecision(
            lane="quote-batch",
            action="blocked",
            reason=f"{track}_predecessor_queue_digest_mismatch",
        )
    review_payload, review_raw = _read_repo_json_with_raw(client, config["review_path"], ref=triple_ref or main_sha)
    ledger_payload = _read_optional_repo_json(client, config["ledger_path"], ref=STATE_BRANCH)
    if ledger_payload is None:
        return DispatchDecision(lane="quote-batch", action="blocked", reason=f"{track}_ledger_not_initialized")
    if (
        not _has_exact_v1_schema_version(queue_payload)
        or not _has_exact_v1_schema_version(review_payload.get("calendar"))
        or not _has_exact_v1_schema_version(ledger_payload)
        or queue_payload.get("provider_writes_authorized", False) is not False
    ):
        return _chained_evidence_unknown(f"invalid_{track}_release_contract_schema")
    track_entries, track_entries_error = _preflight_quote_ledger_entries(ledger_payload.get("entries"), now_utc=now_utc)
    if track_entries_error is not None:
        return track_entries_error
    if track_entries is None:
        return _chained_evidence_unknown(f"invalid_{track}_ledger_entries")
    if ledger_payload.get("predecessor_queue_digest") != pred_digest:
        return DispatchDecision(
            lane="quote-batch",
            action="blocked",
            reason=f"{track}_ledger_predecessor_digest_mismatch",
        )
    try:
        pred_queue = QuoteBatchQueue.model_validate(pred_queue_payload)
        activation = QuoteBatchActivation.model_validate(activation_payload)
        queue = QuoteBatchQueue.model_validate(queue_payload)
        calendar = QuoteBatchCalendar.model_validate(review_payload.get("calendar"))
        ledger = QuoteBatchLedger.model_validate(ledger_payload)
    except (TypeError, ValueError):
        return _chained_evidence_unknown(f"invalid_{track}_release_contract_schema")
    try:
        validate_batch_calendar(calendar, queue)
        require_reviewed_calendar_binding(calendar, queue, review_raw)
    except (TypeError, ValueError):
        return _chained_evidence_unknown(f"invalid_{track}_review_calendar_binding")
    if (
        {post.publication_id for post in queue.posts} & {post.publication_id for post in pred_queue.posts}
        or {post.research_id for post in queue.posts} & {post.research_id for post in pred_queue.posts}
        or {post.source_span_sha256 for post in queue.posts} & {post.source_span_sha256 for post in pred_queue.posts}
        or {post.translation_sha256 for post in queue.posts} & {post.translation_sha256 for post in pred_queue.posts}
    ):
        return _chained_evidence_unknown(f"{track}_queue_repeats_{predecessor_name}_predecessor_content")
    history_intent_ids = {
        entry["intent_id"]
        for entry in (*pred_history, *pred_entries)
        if isinstance(entry, dict) and isinstance(entry.get("intent_id"), str)
    }
    track_intent_ids = {entry.intent_id for entry in ledger.entries.values() if entry.intent_id is not None}
    if track_intent_ids & history_intent_ids:
        return _chained_evidence_unknown(f"{track}_ledger_repeats_{predecessor_name}_predecessor_intent")
    if (
        activation.release_id != queue.release_id
        or activation.queue_digest != queue.digest
        or activation.review_sha256 != sha256_prefixed(review_raw)
        or not _review_items_match(queue, review_payload, activation, review_raw=review_raw, now_utc=now_utc)
        or not _quote_batch_ledger_matches(queue, ledger)
    ):
        return _chained_evidence_unknown(f"invalid_{track}_activation_or_ledger_binding")
    if tuple(post.research_id for post in queue.posts) != config["expected_research_ids"]:
        return _chained_evidence_unknown(f"invalid_{track}_queue_research_ids")
    if "candidate_path" in config:
        candidate_payload = _read_repo_json(client, config["candidate_path"], ref=main_sha)
        staged_ok = (
            candidate_payload.get("schema_name") == "video-channel-manager.lordchrist-quote-batch-staged-candidate"
            and type(candidate_payload.get("schema_version")) is int
            and candidate_payload.get("schema_version") == 1
            and candidate_payload.get("release_state") == "provider_inert_candidate"
            and candidate_payload.get("release_authorized") is False
            and candidate_payload.get("provider_writes_authorized") is False
            and candidate_payload.get("predecessor_ledger_sha256") is None
            # Staged candidates omit project/channel; queue model pins both.
            and candidate_payload.get("project_key", queue.project_key) == queue.project_key
            and candidate_payload.get("channel_username", queue.channel_username) == queue.channel_username
            and queue.release_id == config["release_id"]
            and queue.release_id == candidate_payload.get("release_id")
            and candidate_payload.get("predecessor_release_id") == pred_queue.release_id
            and candidate_payload.get("predecessor_queue_digest") == pred_queue.digest
            and queue.predecessor_queue_digest == pred_queue.digest
            and queue.predecessor_ledger_sha256 == sha256_prefixed(pred_ledger_raw)
            and _exact_json_value_match(
                [post.model_dump(mode="json") for post in queue.posts], candidate_payload.get("posts")
            )
            and _exact_json_value_match(
                [slot.model_dump(mode="json") for slot in calendar.slots], candidate_payload.get("calendar_slots")
            )
        )
        if not staged_ok:
            return _chained_evidence_unknown(f"{track}_queue_differs_from_inert_candidate_or_predecessor")
    else:
        proposal_payload = _read_repo_json(client, config["proposal_path"], ref=main_sha)
        derived_posts = _proposal_derived_queue_posts(client, proposal_payload, main_sha=main_sha)
        derived_slots = [
            {
                "scheduled_on": post.get("scheduled_on"),
                "slot": post.get("slot"),
                "publication_id": post.get("publication_id"),
            }
            for post in proposal_payload.get("posts", [])
            if isinstance(post, dict)
        ]
        staged_ok = (
            proposal_payload.get("schema_name") == "video-channel-manager.lordchrist-quote-continuation-proposal"
            and type(proposal_payload.get("schema_version")) is int
            and proposal_payload.get("schema_version") == 1
            and proposal_payload.get("release_state") == "provider_inert_proposal_not_a_queue"
            and proposal_payload.get("release_authorized") is False
            and proposal_payload.get("provider_writes_authorized") is False
            and proposal_payload.get("predecessor_ledger_sha256") is None
            and proposal_payload.get("release_id") == config["proposal_release_id"]
            and proposal_payload.get("predecessor_release_id") in config["predecessor_release_ids"]
            and proposal_payload.get("predecessor_queue_digest") in (None, pred_queue.digest)
            and queue.release_id == config["release_id"]
            and queue.predecessor_queue_digest == pred_queue.digest
            and queue.predecessor_ledger_sha256 == sha256_prefixed(pred_ledger_raw)
            and derived_posts is not None
            and _exact_json_value_match([post.model_dump(mode="json") for post in queue.posts], derived_posts)
            and _exact_json_value_match([slot.model_dump(mode="json") for slot in calendar.slots], derived_slots)
        )
        if not staged_ok:
            return _chained_evidence_unknown(f"{track}_queue_differs_from_inert_proposal_or_predecessor")
    return queue_payload, review_payload, ledger_payload, [*pred_history, *pred_entries]


def _evaluate_quote_batch(
    client: GitHubClient,
    *,
    main_sha: str,
    now_utc: datetime,
    journal: dict[str, Any],
) -> DispatchDecision:
    slot = resolve_quote_slot(now_utc)
    if slot is None:
        return DispatchDecision(lane="quote-batch", action="noop", reason="outside_open_quote_slot")
    chained_track: str | None = None
    chained_activation: dict[str, Any] | None = None
    chained_ref = main_sha
    for candidate_track in ("v13", "v12", "v11", "v10"):
        candidate_activation = _read_optional_repo_json(
            client, _CHAINED_QUOTE_TRACKS[candidate_track]["activation_path"], ref=main_sha
        )
        candidate_ref = main_sha
        if candidate_activation is None:
            # The scheduled writer may have prepared this triple into
            # protected state after proving the predecessor terminal; the
            # loader re-derives it from the main proposal/intakes.
            candidate_activation = _read_optional_repo_json(
                client, _CHAINED_QUOTE_TRACKS[candidate_track]["activation_path"], ref=STATE_BRANCH
            )
            candidate_ref = STATE_BRANCH
        if candidate_activation is not None:
            chained_track, chained_activation = candidate_track, candidate_activation
            chained_ref = candidate_ref
            break
    v9_activation = _read_optional_repo_json(client, QUOTE_V9_ACTIVATION_PATH, ref=main_sha)
    v8_activation = _read_optional_repo_json(client, QUOTE_V8_ACTIVATION_PATH, ref=main_sha)
    history_entries: list[dict[str, Any]] = []
    if chained_activation is not None:
        assert chained_track is not None
        if chained_activation.get("schema_name") != QUOTE_ACTIVATION_SCHEMA:
            return DispatchDecision(
                lane="quote-batch",
                action="evidence_unknown",
                reason=f"invalid_{chained_track}_activation_schema",
            )
        if chained_activation.get("automatic_execution") is not True:
            return DispatchDecision(
                lane="quote-batch",
                action="blocked",
                reason=f"{chained_track}_automatic_execution_disabled",
            )
        chained_inputs = _load_chained_quote_track(
            client,
            main_sha=main_sha,
            now_utc=now_utc,
            activation_payload=chained_activation,
            track=chained_track,
            triple_ref=chained_ref,
        )
        if isinstance(chained_inputs, DispatchDecision):
            return chained_inputs
        queue, review, ledger, history_entries = chained_inputs
    elif v9_activation is not None:
        if v9_activation.get("schema_name") != QUOTE_ACTIVATION_SCHEMA:
            return DispatchDecision(
                lane="quote-batch",
                action="evidence_unknown",
                reason="invalid_v9_activation_schema",
            )
        if v9_activation.get("automatic_execution") is not True:
            return DispatchDecision(
                lane="quote-batch",
                action="blocked",
                reason="v9_automatic_execution_disabled",
            )
        v9_inputs = _load_v9_quote_track(
            client,
            main_sha=main_sha,
            now_utc=now_utc,
            activation_payload=v9_activation,
        )
        if isinstance(v9_inputs, DispatchDecision):
            return v9_inputs
        queue, review, ledger, history_entries = v9_inputs
    elif v8_activation is not None:
        if v8_activation.get("schema_name") != QUOTE_ACTIVATION_SCHEMA:
            return DispatchDecision(
                lane="quote-batch",
                action="evidence_unknown",
                reason="invalid_v8_activation_schema",
            )
        if v8_activation.get("automatic_execution") is not True:
            return DispatchDecision(
                lane="quote-batch",
                action="blocked",
                reason="v8_automatic_execution_disabled",
            )
        v8_inputs = _load_v8_quote_track(
            client,
            main_sha=main_sha,
            now_utc=now_utc,
            activation_payload=v8_activation,
        )
        if isinstance(v8_inputs, DispatchDecision):
            return v8_inputs
        queue, review, ledger, history_entries = v8_inputs
    else:
        queue = _read_repo_json(client, QUOTE_QUEUE_PATH, ref=main_sha)
        review, review_raw = _read_repo_json_with_raw(client, QUOTE_REVIEW_PATH, ref=main_sha)
        ledger = _read_repo_json(client, QUOTE_LEDGER_PATH, ref=STATE_BRANCH)
        v7_activation = _read_optional_repo_json(client, QUOTE_ACTIVATION_PATH, ref=main_sha)
        activation_decision = _validate_active_v7_release(
            v7_activation,
            queue,
            review,
            ledger,
            review_raw=review_raw,
            now_utc=now_utc,
        )
        if activation_decision is not None:
            return activation_decision
    posts = queue.get("posts")
    entries = ledger.get("entries")
    calendar = review.get("calendar")
    calendar_slots = calendar.get("slots") if isinstance(calendar, dict) else None
    if not isinstance(posts, list) or not isinstance(entries, dict) or not isinstance(calendar_slots, list):
        return DispatchDecision(lane="quote-batch", action="evidence_unknown", reason="invalid_queue_or_ledger_schema")
    if not posts or any(not isinstance(post, dict) for post in posts):
        return DispatchDecision(lane="quote-batch", action="evidence_unknown", reason="invalid_queue_posts")
    sequences = [post.get("sequence") for post in posts]
    if any(type(sequence) is not int or sequence <= 0 for sequence in sequences) or sorted(sequences) != list(
        range(1, len(posts) + 1)
    ):
        return DispatchDecision(lane="quote-batch", action="evidence_unknown", reason="invalid_queue_sequences")
    publication_ids = [post.get("publication_id") for post in posts]
    if any(
        not isinstance(publication_id, str) or not _QUOTE_ID_RE.fullmatch(publication_id)
        for publication_id in publication_ids
    ):
        return DispatchDecision(lane="quote-batch", action="evidence_unknown", reason="invalid_publication_id")
    if len(set(publication_ids)) != len(publication_ids):
        return DispatchDecision(lane="quote-batch", action="evidence_unknown", reason="duplicate_publication_id")
    boundary_reason = quote_calendar_boundary_block_reason(calendar_slots)
    if boundary_reason is not None:
        return DispatchDecision(lane="quote-batch", action="blocked", reason=boundary_reason)
    if chained_activation is None and v9_activation is None and v8_activation is None:
        _, ledger_error = _preflight_quote_ledger_entries(
            entries,
            now_utc=now_utc,
            known_publication_ids=set(publication_ids),
        )
        if ledger_error is not None:
            return ledger_error

    # Reject future/invalid timestamps, duplicate message IDs, and unresolved
    # entries before inspecting slot eligibility or queue completion.
    seen_history_mids: set[int] = set()
    for entry in history_entries:
        mid = entry.get("message_id")
        if type(mid) is int and mid > 0:
            seen_history_mids.add(mid)
    for entry in (*history_entries, *entries.values()):
        if not isinstance(entry, dict):
            return DispatchDecision(lane="quote-batch", action="evidence_unknown", reason="invalid_ledger_entry")
        if entry.get("state") == "published":
            pub_dt = _parse_utc_timestamp(entry.get("published_at_utc"))
            if pub_dt is None:
                return DispatchDecision(
                    lane="quote-batch",
                    action="evidence_unknown",
                    reason="invalid_published_timestamp",
                )
            if pub_dt > now_utc.astimezone(UTC):
                return DispatchDecision(
                    lane="quote-batch",
                    action="evidence_unknown",
                    reason="future_published_timestamp",
                )
    current_track_mids: set[int] = set()
    for entry in entries.values():
        mid = entry.get("message_id")
        if type(mid) is not int or mid <= 0:
            continue
        if mid in seen_history_mids:
            return DispatchDecision(
                lane="quote-batch",
                action="evidence_unknown",
                reason="duplicate_message_id_across_tracks",
            )
        if mid in current_track_mids:
            return DispatchDecision(
                lane="quote-batch",
                action="evidence_unknown",
                reason="duplicate_message_id_in_ledger",
            )
        current_track_mids.add(mid)

    # Preserve strict-next ordering; do not skip an unresolved or uncertain item.
    target_id: str | None = None
    for post in sorted(posts, key=lambda item: item["sequence"]):
        pub_id = post.get("publication_id")
        if not isinstance(pub_id, str) or not _QUOTE_ID_RE.fullmatch(pub_id):
            return DispatchDecision(lane="quote-batch", action="evidence_unknown", reason="invalid_publication_id")
        post_entry = entries.get(pub_id)
        if not isinstance(post_entry, dict):
            return DispatchDecision(lane="quote-batch", action="blocked", reason=f"missing_ledger_entry:{pub_id}")
        state = str(post_entry.get("state", ""))
        effect = str(post_entry.get("provider_effect", ""))
        if state == "published":
            message_id = post_entry.get("message_id")
            if effect != "verified" or type(message_id) is not int or message_id <= 0:
                return DispatchDecision(
                    lane="quote-batch",
                    action="blocked",
                    reason=f"corrupt_terminal_entry:{pub_id}:{state}:{effect}",
                    publication_id=pub_id,
                )
            if target_id is not None:
                return DispatchDecision(
                    lane="quote-batch",
                    action="blocked",
                    reason=f"terminal_entry_after_pending:{pub_id}:{state}",
                    publication_id=pub_id,
                )
            continue
        if state == "skipped":
            if effect != "impossible":
                return DispatchDecision(
                    lane="quote-batch",
                    action="blocked",
                    reason=f"corrupt_terminal_entry:{pub_id}:{state}:{effect}",
                    publication_id=pub_id,
                )
            if target_id is not None:
                return DispatchDecision(
                    lane="quote-batch",
                    action="blocked",
                    reason=f"terminal_entry_after_pending:{pub_id}:{state}",
                    publication_id=pub_id,
                )
            continue
        if (
            state != "pending"
            or effect not in _UNTOUCHED_PENDING_EFFECTS
            or any(post_entry.get(field) is not None for field in _PENDING_RETRY_BARRIER_FIELDS)
        ):
            return DispatchDecision(
                lane="quote-batch",
                action="blocked",
                reason=f"unresolved_no_retry:{pub_id}:{state}:{effect}",
                publication_id=pub_id,
            )
        if target_id is None:
            target_id = pub_id

    if target_id is None:
        return DispatchDecision(lane="quote-batch", action="noop", reason="queue_complete")

    local_date = now_utc.astimezone(MOSCOW).date().isoformat()
    slot_key = f"{local_date}:{slot}"

    planned_matches = [
        item
        for item in calendar_slots
        if isinstance(item, dict) and item.get("scheduled_on") == local_date and item.get("slot") == slot
    ]
    if not planned_matches:
        return DispatchDecision(
            lane="quote-batch",
            action="noop",
            reason="no_quote_planned_for_slot",
            slot_key=slot_key,
        )
    if len(planned_matches) != 1:
        return DispatchDecision(
            lane="quote-batch",
            action="blocked",
            reason="ambiguous_quote_calendar_slot",
            slot_key=slot_key,
        )
    planned_id = planned_matches[0].get("publication_id")
    if planned_id != target_id:
        return DispatchDecision(
            lane="quote-batch",
            action="blocked",
            reason="planned_quote_not_strict_next",
            publication_id=planned_id if isinstance(planned_id, str) else None,
            slot_key=slot_key,
        )

    published_today_count = 0
    for entry in (*history_entries, *entries.values()):
        if not isinstance(entry, dict) or entry.get("state") != "published":
            continue
        pub_dt = _parse_utc_timestamp(entry.get("published_at_utc"))
        assert pub_dt is not None
        if pub_dt.astimezone(MOSCOW).date().isoformat() != local_date:
            continue
        if entry.get("dispatch_mode") == "manual":
            return DispatchDecision(
                lane="quote-batch",
                action="noop",
                reason="manual_quote_already_published_today",
                publication_id=target_id,
                slot_key=slot_key,
            )
        published_today_count += 1
        entry_slot = entry.get("scheduled_slot")
        resolved_slot = entry_slot if entry_slot in _VALID_QUOTE_SLOTS else resolve_quote_slot(pub_dt)
        if resolved_slot == slot:
            return DispatchDecision(
                lane="quote-batch",
                action="noop",
                reason="slot_already_published",
                publication_id=target_id,
                slot_key=slot_key,
            )
    if published_today_count >= MAX_DAILY_QUOTES:
        return DispatchDecision(
            lane="quote-batch",
            action="noop",
            reason="daily_quote_cap_reached",
            publication_id=target_id,
            slot_key=slot_key,
        )

    journal_decision = _journal_gate(journal, lane="quote-batch", publication_id=target_id, slot_key=slot_key)
    if journal_decision is not None:
        return journal_decision

    if _has_active_run(client, QUOTE_WORKFLOW):
        return DispatchDecision(
            lane="quote-batch",
            action="noop",
            reason="workflow_run_active",
            workflow=QUOTE_WORKFLOW,
            publication_id=target_id,
            slot_key=slot_key,
        )

    return DispatchDecision(
        lane="quote-batch",
        action="dispatch",
        reason="open_slot_pending_strict_next",
        workflow=QUOTE_WORKFLOW,
        publication_id=target_id,
        slot_key=slot_key,
        inputs={
            "action": "publish-batch",
            "publication_id": target_id,
            "confirm": f"PUBLISH-BATCH:{target_id}",
        },
    )


def _quiz_ledger_terminal(ledger: GenericPublicationLedger) -> bool:
    return bool(ledger.entries) and all(
        entry.state in {"published", "skipped"} and entry.provider_effect != "may_exist"
        for entry in ledger.entries.values()
    )


def _quiz_successor_activation(client: GitHubClient) -> dict[str, Any] | None:
    candidate = _read_optional_repo_json(client, QUIZ_ACTIVATION_PATH, ref=STATE_BRANCH)
    if candidate is None:
        return None
    if (
        set(candidate) != {"schema_name", "schema_version", "series_id", "release_digest", "automatic_execution"}
        or candidate.get("schema_name") != "video-channel-manager.lordchrist-quiz-activation"
        or type(candidate.get("schema_version")) is not int
        or candidate["schema_version"] != 1
        or candidate.get("automatic_execution") is not True
        or not isinstance(candidate.get("series_id"), str)
        or _QUIZ_SERIES_RE.fullmatch(candidate["series_id"]) is None
        or not isinstance(candidate.get("release_digest"), str)
    ):
        return None
    return candidate


def _evaluate_quiz(
    client: GitHubClient,
    *,
    main_sha: str,
    now_utc: datetime,
    journal: dict[str, Any],
) -> DispatchDecision:
    """Select one due active future quiz; this does not authorize provider access.

    The target workflow must recheck approval, target, history and durable state
    under the existing writer lock. A missing activation means no future series.
    """
    try:
        activation = _read_repo_json(client, QUIZ_ACTIVATION_PATH, ref=main_sha)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return DispatchDecision(lane="quiz", action="noop", reason="no_future_series_activation")
        raise
    if (
        set(activation) != {"schema_name", "schema_version", "series_id", "release_digest", "automatic_execution"}
        or activation.get("schema_name") != "video-channel-manager.lordchrist-quiz-activation"
        or type(activation.get("schema_version")) is not int
        or activation["schema_version"] != 1
        or activation.get("automatic_execution") is not True
    ):
        return DispatchDecision(lane="quiz", action="blocked", reason="invalid_future_series_activation")
    series_id = activation.get("series_id")
    if not isinstance(series_id, str) or _QUIZ_SERIES_RE.fullmatch(series_id) is None:
        return DispatchDecision(lane="quiz", action="blocked", reason="invalid_future_series_id")
    ledger = GenericPublicationLedger.model_validate(
        _read_repo_json(client, f"{QUIZ_DIRECTORY}/{series_id}-ledger.json", ref=STATE_BRANCH)
    )
    if _quiz_ledger_terminal(ledger):
        # The scheduled writer may have prepared the successor pointer into
        # protected state after this series went terminal; its digest is
        # still re-derived against the main runtime below.
        successor = _quiz_successor_activation(client)
        if successor is not None and successor.get("series_id") != series_id:
            activation = successor
            series_id = successor["series_id"]
            try:
                ledger = GenericPublicationLedger.model_validate(
                    _read_repo_json(client, f"{QUIZ_DIRECTORY}/{series_id}-ledger.json", ref=STATE_BRANCH)
                )
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    return DispatchDecision(
                        lane="quiz", action="noop", reason="future_successor_not_registered", publication_id=None
                    )
                raise
    if ledger.release_id == f"{series_id}-v1":
        runtime_rel = f"{QUIZ_DIRECTORY}/{series_id}-runtime.json"
    elif ledger.release_id == f"{series_id}-v2":
        runtime_rel = f"{QUIZ_DIRECTORY}/{series_id}-v2-runtime.json"
    else:
        return DispatchDecision(lane="quiz", action="blocked", reason="future_series_release_mismatch")
    release = GenericReleaseQueue.model_validate(_read_repo_json(client, runtime_rel, ref=main_sha))
    if (
        not release.release_authorized
        or release.release_id != ledger.release_id
        or release.digest != activation.get("release_digest")
        or release.project_key != "lord-god-strength"
        or release.channel_username.casefold() != "@lordchrist"
        or release.chat_id != -1001295216957
        or release.target_binding_sha256 is None
        or any(getattr(item.payload, "poll_type", None) != "quiz" for item in release.items)
    ):
        return DispatchDecision(lane="quiz", action="blocked", reason="future_series_release_mismatch")
    try:
        require_execution_not_held(release)
    except EditorialExecutionHold:
        return DispatchDecision(lane="quiz", action="blocked", reason="quiz_execution_held")
    verify_ledger_against_release(ledger, release)
    if any(
        entry.state in {"unknown", "dispatching"} or entry.provider_effect == "may_exist"
        for entry in ledger.entries.values()
    ):
        return DispatchDecision(lane="quiz", action="blocked", reason="unresolved_quiz_effect_requires_reconcile")
    due = next_publication_freshness(release, ledger, now=now_utc, max_lag_minutes=360)
    if not due.eligible or due.publication_id is None or due.scheduled_at_utc is None:
        return DispatchDecision(lane="quiz", action="noop", reason=due.reason, publication_id=due.publication_id)
    publication_id = due.publication_id
    slot_key = due.scheduled_at_utc.isoformat()
    prior = _journal_gate(journal, lane="quiz", publication_id=publication_id, slot_key=slot_key)
    if prior is not None:
        return prior
    if _has_active_run(client, QUIZ_WORKFLOW):
        return DispatchDecision(
            lane="quiz",
            action="noop",
            reason="workflow_run_active",
            publication_id=publication_id,
            slot_key=slot_key,
        )
    return DispatchDecision(
        lane="quiz",
        action="dispatch",
        reason="fresh_future_quiz_strict_next",
        workflow=QUIZ_WORKFLOW,
        publication_id=publication_id,
        slot_key=slot_key,
        inputs={
            "operation": "publish-exact-slot",
            "series_id": series_id,
            "publication_id": publication_id,
            "release_digest": release.digest,
            "source_main_sha": main_sha,
            "confirm": f"PUBLISH-SLOT:@lordchrist:{series_id}:{publication_id}",
        },
    )


def _evaluate_charnock_v4(
    client: GitHubClient,
    *,
    main_sha: str,
    now_utc: datetime,
    journal: dict[str, Any],
) -> DispatchDecision:
    now_msk = now_utc.astimezone(MOSCOW)
    today_msk = now_msk.date().isoformat()
    calendar = _read_repo_json(client, CHARNOCK_CALENDAR_V4_PATH, ref=main_sha)
    if calendar.get("schema_version") != 4 or calendar.get("calendar_status") != "scheduled":
        return DispatchDecision(lane="charnock-v4", action="noop", reason="calendar_not_scheduled")
    slots = calendar.get("slots")
    if not isinstance(slots, list):
        return DispatchDecision(lane="charnock-v4", action="evidence_unknown", reason="invalid_v4_calendar_slots")
    matches = [slot for slot in slots if isinstance(slot, dict) and slot.get("scheduled_on_moscow") == today_msk]
    if not matches:
        return DispatchDecision(lane="charnock-v4", action="noop", reason="no_charnock_slot_today")
    if len(matches) != 1:
        return DispatchDecision(lane="charnock-v4", action="blocked", reason="ambiguous_charnock_date")

    pub_id = matches[0].get("publication_id")
    if not isinstance(pub_id, str) or pub_id in CHARNOCK_EXCLUDED_IDS or not _CHARNOCK_ID_RE.fullmatch(pub_id):
        return DispatchDecision(lane="charnock-v4", action="blocked", reason="disallowed_charnock_publication_id")

    if now_msk.hour not in (12, 13) or (now_msk.hour == 12 and now_msk.minute < 5):
        return DispatchDecision(
            lane="charnock-v4",
            action="noop",
            reason="outside_v4_window",
            publication_id=pub_id,
            slot_key=today_msk,
        )

    ledger = _read_repo_json(client, CHARNOCK_LEDGER_PATH, ref=STATE_BRANCH)
    entries = ledger.get("entries")
    if not isinstance(entries, dict):
        return DispatchDecision(lane="charnock-v4", action="evidence_unknown", reason="invalid_charnock_ledger")
    entry = entries.get(pub_id)
    if isinstance(entry, dict):
        reissue = entry.get("scheduled_reissue")
        if isinstance(reissue, dict) and reissue:
            rstate = str(reissue.get("state", "unknown"))
            return DispatchDecision(
                lane="charnock-v4",
                action="noop" if rstate in {"verified", "published"} else "blocked",
                reason=f"existing_reissue_no_retry:{rstate}",
                publication_id=pub_id,
                slot_key=today_msk,
            )

    journal_decision = _journal_gate(journal, lane="charnock-v4", publication_id=pub_id, slot_key=today_msk)
    if journal_decision is not None:
        return journal_decision

    if _has_active_run(client, CHARNOCK_WORKFLOW):
        return DispatchDecision(
            lane="charnock-v4",
            action="noop",
            reason="workflow_run_active",
            workflow=CHARNOCK_WORKFLOW,
            publication_id=pub_id,
            slot_key=today_msk,
        )

    return DispatchDecision(
        lane="charnock-v4",
        action="dispatch",
        reason="open_v4_slot_due",
        workflow=CHARNOCK_WORKFLOW,
        publication_id=pub_id,
        slot_key=today_msk,
        inputs={
            "publication_id": pub_id,
            "confirm": CHARNOCK_DISPATCH_CONFIRM,
        },
    )


def evaluate_and_dispatch(
    client: GitHubClient,
    *,
    now_utc: datetime,
    state_dir: Path,
    execute: bool = False,
) -> dict[str, Any]:
    """Evaluate all three P0 lanes and optionally dispatch eligible shared writers."""
    if now_utc.tzinfo is None or now_utc.utcoffset() is None:
        raise ValueError("now_utc must be timezone-aware")
    state_dir.mkdir(parents=True, exist_ok=True)
    lock_path = state_dir / "cloud-dispatch.lock"
    journal_path = state_dir / "cloud-dispatch-journal.json"

    with lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        journal = _load_journal(journal_path)

        try:
            ref_obj = client.get_json("git/ref/heads/main")
            main_sha = str(ref_obj["object"]["sha"])
            if ref_obj.get("ref") != "refs/heads/main" or not _HEX40.fullmatch(main_sha):
                raise ValueError("invalid main ref SHA")
        except Exception as exc:
            return {
                "observed_at": now_utc.astimezone(UTC).isoformat(),
                "mode": "dispatch" if execute else "dry-run",
                "status": "evidence_unknown",
                "error": f"main_ref_unavailable:{type(exc).__name__}",
                "lanes": [],
            }

        decisions: list[DispatchDecision] = []
        for lane_name, evaluator in (
            ("quote-batch", _evaluate_quote_batch),
            ("charnock-v4", _evaluate_charnock_v4),
            ("quiz", _evaluate_quiz),
        ):
            try:
                decision = evaluator(client, main_sha=main_sha, now_utc=now_utc, journal=journal)
            except Exception as exc:
                decision = DispatchDecision(
                    lane=lane_name,
                    action="evidence_unknown",
                    reason=f"evaluation_error:{type(exc).__name__}",
                )

            workflow = decision.workflow
            inputs = decision.inputs
            publication_id = decision.publication_id
            slot_key = decision.slot_key
            if execute and decision.action == "dispatch" and workflow and inputs and publication_id and slot_key:
                key = _journal_key(decision.lane, publication_id, slot_key)
                try:
                    # Persist the intent, including the journal-directory fsync, before POST.
                    # A later tick on this host will then block an ambiguous outcome pending reconcile.
                    journal["dispatches"][key] = {
                        "status": "intent",
                        "workflow": workflow,
                        "publication_id": publication_id,
                        "slot_key": slot_key,
                        "intent_at_utc": now_utc.astimezone(UTC).isoformat(),
                        "main_sha": main_sha,
                    }
                    _write_unique_atomic_json(journal_path, journal)
                except Exception as exc:
                    decision = DispatchDecision(
                        lane=decision.lane,
                        action="dispatch_failed_no_retry",
                        reason=f"intent_persist_error:{type(exc).__name__}",
                        workflow=workflow,
                        publication_id=publication_id,
                        slot_key=slot_key,
                        inputs=inputs,
                        dispatched=False,
                    )
                    decisions.append(decision)
                    continue

                try:
                    status = client.dispatch_workflow(workflow, inputs)
                    if status not in (200, 201, 204):
                        raise RuntimeError(f"unexpected HTTP {status}")
                    journal["dispatches"][key] = {
                        "status": "dispatched",
                        "workflow": workflow,
                        "publication_id": publication_id,
                        "slot_key": slot_key,
                        "intent_at_utc": journal["dispatches"][key]["intent_at_utc"],
                        "dispatched_at_utc": now_utc.astimezone(UTC).isoformat(),
                        "main_sha": main_sha,
                        "http_status": status,
                    }
                    _write_unique_atomic_json(journal_path, journal)
                    decision = DispatchDecision(
                        lane=decision.lane,
                        action=decision.action,
                        reason=decision.reason,
                        workflow=workflow,
                        publication_id=publication_id,
                        slot_key=slot_key,
                        inputs=inputs,
                        dispatched=True,
                        http_status=status,
                    )
                except Exception as exc:
                    try:
                        journal["dispatches"][key] = {
                            "status": "uncertain",
                            "workflow": workflow,
                            "publication_id": publication_id,
                            "slot_key": slot_key,
                            "intent_at_utc": journal["dispatches"][key]["intent_at_utc"],
                            "uncertain_at_utc": now_utc.astimezone(UTC).isoformat(),
                            "main_sha": main_sha,
                            "error": type(exc).__name__,
                        }
                        _write_unique_atomic_json(journal_path, journal)
                    except Exception:
                        pass
                    decision = DispatchDecision(
                        lane=decision.lane,
                        action="dispatch_failed_no_retry",
                        reason=f"dispatch_error:{type(exc).__name__}",
                        workflow=workflow,
                        publication_id=publication_id,
                        slot_key=slot_key,
                        inputs=inputs,
                        dispatched=False,
                    )
            decisions.append(decision)

        return {
            "observed_at": now_utc.astimezone(UTC).isoformat(),
            "main_sha": main_sha,
            "mode": "dispatch" if execute else "dry-run",
            "lanes": [item.to_dict() for item in decisions],
        }


def _report_exit_code(report: Any, *, expected_mode: str | None = None) -> int:
    """Accept only a complete, internally consistent successful dispatcher report."""
    if not isinstance(report, dict):
        return 1
    if set(report) - {"observed_at", "main_sha", "mode", "lanes", "status"}:
        return 1
    if "status" in report and report["status"] != "success":
        return 1

    valid_modes = {"dispatch", "dry-run"}
    mode = report.get("mode")
    if not isinstance(mode, str) or mode not in valid_modes:
        return 1
    if expected_mode is not None and (
        not isinstance(expected_mode, str) or expected_mode not in valid_modes or mode != expected_mode
    ):
        return 1

    observed_at = report.get("observed_at")
    if not isinstance(observed_at, str) or not observed_at.strip():
        return 1
    try:
        observed = datetime.fromisoformat(observed_at.strip().replace("Z", "+00:00"))
    except ValueError:
        return 1
    if observed.tzinfo is None or observed.utcoffset() is None:
        return 1

    main_sha = report.get("main_sha")
    if not isinstance(main_sha, str) or not _HEX40.fullmatch(main_sha):
        return 1

    lanes = report.get("lanes")
    expected_lanes = {"quote-batch", "charnock-v4", "quiz"}
    if not isinstance(lanes, list) or len(lanes) != len(expected_lanes):
        return 1

    attention_actions = {"blocked", "evidence_unknown", "dispatch_blocked", "dispatch_failed_no_retry"}
    known_actions = attention_actions | {"noop", "dispatch"}
    allowed_lane_keys = {
        "lane",
        "action",
        "reason",
        "dispatched",
        "workflow",
        "publication_id",
        "slot_key",
        "inputs",
        "http_status",
    }
    seen_lanes: set[str] = set()
    for lane in lanes:
        if not isinstance(lane, dict) or set(lane) - allowed_lane_keys:
            return 1
        lane_name = lane.get("lane")
        action = lane.get("action")
        reason = lane.get("reason")
        if (
            not isinstance(lane_name, str)
            or lane_name not in expected_lanes
            or lane_name in seen_lanes
            or not isinstance(action, str)
            or action not in known_actions
            or not isinstance(reason, str)
            or not reason.strip()
            or type(lane.get("dispatched")) is not bool
        ):
            return 1
        seen_lanes.add(lane_name)

        workflow = lane.get("workflow")
        publication_id = lane.get("publication_id")
        slot_key = lane.get("slot_key")
        inputs = lane.get("inputs")
        expected_workflow = {
            "quote-batch": QUOTE_WORKFLOW,
            "charnock-v4": CHARNOCK_WORKFLOW,
            "quiz": QUIZ_WORKFLOW,
        }[lane_name]
        if workflow is not None and workflow != expected_workflow:
            return 1
        if publication_id is not None:
            id_pattern = {
                "quote-batch": _QUOTE_ID_RE,
                "charnock-v4": _CHARNOCK_ID_RE,
                "quiz": _QUIZ_PUBLICATION_ID_RE,
            }[lane_name]
            if not isinstance(publication_id, str) or not id_pattern.fullmatch(publication_id):
                return 1
        if slot_key is not None:
            if not isinstance(slot_key, str):
                return 1
            if lane_name == "quiz":
                try:
                    quiz_slot = datetime.fromisoformat(slot_key.replace("Z", "+00:00"))
                except ValueError:
                    return 1
                if quiz_slot.tzinfo is None or quiz_slot.utcoffset() is None:
                    return 1
            else:
                date_part = slot_key.partition(":")[0]
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_part):
                    return 1
                try:
                    if date.fromisoformat(date_part).isoformat() != date_part:
                        return 1
                except ValueError:
                    return 1
                if lane_name == "quote-batch":
                    if slot_key.partition(":")[2] not in _VALID_QUOTE_SLOTS:
                        return 1
                elif slot_key != date_part:
                    return 1
        if inputs is not None and (
            not isinstance(inputs, dict)
            or not inputs
            or any(not isinstance(key, str) or not isinstance(value, str) for key, value in inputs.items())
        ):
            return 1

        if action == "dispatch":
            if (
                workflow != expected_workflow
                or publication_id is None
                or slot_key is None
                or not isinstance(inputs, dict)
            ):
                return 1
            if lane_name == "quote-batch":
                expected_inputs = {
                    "action": "publish-batch",
                    "publication_id": publication_id,
                    "confirm": f"PUBLISH-BATCH:{publication_id}",
                }
            elif lane_name == "charnock-v4":
                expected_inputs = {"publication_id": publication_id, "confirm": CHARNOCK_DISPATCH_CONFIRM}
            else:
                series_id = inputs.get("series_id")
                release_digest = inputs.get("release_digest")
                if (
                    not isinstance(series_id, str)
                    or _QUIZ_SERIES_RE.fullmatch(series_id) is None
                    or not isinstance(publication_id, str)
                    or _QUIZ_PUBLICATION_ID_RE.fullmatch(publication_id) is None
                    or not publication_id.startswith(f"lordchrist-quiz-s{series_id.rsplit('-', 1)[1]}-")
                    or not isinstance(release_digest, str)
                    or re.fullmatch(r"sha256:[0-9a-f]{64}", release_digest) is None
                    or inputs.get("source_main_sha") != main_sha
                ):
                    return 1
                expected_inputs = {
                    "operation": "publish-exact-slot",
                    "series_id": series_id,
                    "publication_id": publication_id,
                    "release_digest": release_digest,
                    "source_main_sha": main_sha,
                    "confirm": f"PUBLISH-SLOT:@lordchrist:{series_id}:{publication_id}",
                }
            if inputs != expected_inputs:
                return 1
            if mode == "dispatch":
                status = lane.get("http_status")
                if lane["dispatched"] is not True or type(status) is not int or status not in {200, 201, 204}:
                    return 1
            elif lane["dispatched"] is not False or "http_status" in lane:
                return 1
        else:
            if lane["dispatched"] or "http_status" in lane or action in attention_actions:
                return 1
            if action == "noop" and inputs is not None:
                return 1
            if lane_name == "quiz" and action != "noop":
                return 1

    return 0 if seen_lanes == expected_lanes else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Independent cloud dispatcher for @lordchrist shared writers.")
    parser.add_argument("--dispatch", action="store_true", help="Send workflow_dispatch requests (default is dry-run).")
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_JOURNAL_DIR, help="Local lock/journal directory.")
    args = parser.parse_args(argv)

    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    if not token.strip():
        print(json.dumps({"status": "error", "reason": "missing_github_token"}), file=sys.stderr)
        return 2
    client = StdlibGitHubClient(token)
    report = evaluate_and_dispatch(
        client,
        now_utc=datetime.now(UTC),
        state_dir=args.state_dir,
        execute=bool(args.dispatch),
    )
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    expected_mode = "dispatch" if args.dispatch else "dry-run"
    return _report_exit_code(report, expected_mode=expected_mode)


if __name__ == "__main__":
    raise SystemExit(main())
