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
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from video_channel_manager.lordchrist_quote_batch import (
    QuoteBatchActivation,
    QuoteBatchQueue,
    quote_calendar_boundary_block_reason,
    resolve_quote_slot,
    sha256_prefixed,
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
QUOTE_QUEUE_PATH = "content/telegram/lordchrist/quote-batch-queue.json"
QUOTE_REVIEW_PATH = "content/telegram/lordchrist/quote-batch-review.json"
QUOTE_LEDGER_PATH = "content/telegram/lordchrist/quote-batch-publication-ledger.json"
QUOTE_V8_ACTIVATION_PATH = "content/telegram/lordchrist/quote-batch-v8-activation.json"
QUOTE_V8_QUEUE_PATH = "content/telegram/lordchrist/quote-batch-v8-queue.json"
QUOTE_V8_REVIEW_PATH = "content/telegram/lordchrist/quote-batch-v8-review.json"
QUOTE_V8_LEDGER_PATH = "content/telegram/lordchrist/quote-batch-v8-publication-ledger.json"
QUOTE_V8_REQUIRED_PREDECESSORS = ("lordchrist-christmas-a01", "lordchrist-christmas-a47")
QUOTE_ACTIVATION_SCHEMA = "video-channel-manager.lordchrist-quote-batch-activation"
MAX_DAILY_QUOTES = 3
_VALID_QUOTE_SLOTS = frozenset({"morning", "midday", "evening"})
_UNTOUCHED_PENDING_EFFECTS = frozenset({"impossible", "", "none", "None"})

QUIZ_WORKFLOW = "lordchrist-quiz-series-04-poster.yml"
QUIZ_ACTIVATION_PATH = "content/telegram/lordchrist/quiz/active-series.json"
QUIZ_DIRECTORY = "content/telegram/lordchrist/quiz"
_QUIZ_SERIES_RE = re.compile(r"^lordchrist-quiz-series-(?:0[5-9]|[1-9][0-9])$")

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


def _read_repo_json_with_bytes(client: GitHubClient, path: str, *, ref: str) -> tuple[dict[str, Any], bytes]:
    response = client.get_json(f"contents/{path}?ref={ref}")
    if (
        not isinstance(response, dict)
        or response.get("encoding") != "base64"
        or not isinstance(response.get("content"), str)
    ):
        raise ValueError(f"unexpected GitHub contents response for {path}@{ref}")
    raw = base64.b64decode(response["content"], validate=False)
    parsed = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_json_object)
    if not isinstance(parsed, dict):
        raise ValueError(f"expected JSON object for {path}@{ref}")
    return parsed, raw


def _read_repo_json(client: GitHubClient, path: str, *, ref: str) -> dict[str, Any]:
    parsed, _ = _read_repo_json_with_bytes(client, path, ref=ref)
    return parsed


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


def _verify_v8_predecessor(
    v7_queue: dict[str, Any],
    v7_ledger: dict[str, Any],
) -> DispatchDecision | None:
    posts = v7_queue.get("posts")
    entries = v7_ledger.get("entries")
    if not isinstance(posts, list) or not isinstance(entries, dict):
        return DispatchDecision(
            lane="quote-batch",
            action="evidence_unknown",
            reason="invalid_v7_predecessor_schema",
        )
    required_ids: list[str] = list(QUOTE_V8_REQUIRED_PREDECESSORS)
    for post in sorted(posts, key=lambda item: int(item.get("sequence", 0))):
        pub_id = post.get("publication_id")
        if not isinstance(pub_id, str) or not _QUOTE_ID_RE.fullmatch(pub_id):
            return DispatchDecision(
                lane="quote-batch",
                action="evidence_unknown",
                reason="invalid_v7_publication_id",
            )
        if pub_id not in required_ids:
            required_ids.append(pub_id)
    for pub_id in required_ids:
        entry = entries.get(pub_id)
        if not isinstance(entry, dict):
            return DispatchDecision(
                lane="quote-batch",
                action="blocked",
                reason=f"v8_predecessor_missing:{pub_id}",
                publication_id=pub_id,
            )
        state = str(entry.get("state", ""))
        effect = str(entry.get("provider_effect", ""))
        message_id = entry.get("message_id")
        if (
            state != "published"
            or effect != "verified"
            or type(message_id) is not int
            or message_id <= 0
            or _parse_utc_timestamp(entry.get("published_at_utc")) is None
        ):
            return DispatchDecision(
                lane="quote-batch",
                action="blocked",
                reason=f"v8_predecessor_not_verified:{pub_id}:{state}:{effect}",
                publication_id=pub_id,
            )
    for pub_id, entry in entries.items():
        if not isinstance(entry, dict):
            return DispatchDecision(
                lane="quote-batch",
                action="evidence_unknown",
                reason=f"invalid_v7_entry:{pub_id}",
            )
        state = str(entry.get("state", ""))
        effect = str(entry.get("provider_effect", ""))
        if state in {"dispatching", "unknown"} or effect == "may_exist":
            return DispatchDecision(
                lane="quote-batch",
                action="blocked",
                reason=f"unresolved_v7_predecessor_entry:{pub_id}:{state}:{effect}",
                publication_id=pub_id if isinstance(pub_id, str) else None,
            )
    return None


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
    v8_activation = _read_optional_repo_json(client, QUOTE_V8_ACTIVATION_PATH, ref=main_sha)
    history_entries: list[dict[str, Any]] = []
    if v8_activation is not None:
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
        try:
            activation = QuoteBatchActivation.model_validate(v8_activation)
        except (TypeError, ValueError):
            return DispatchDecision(
                lane="quote-batch",
                action="evidence_unknown",
                reason="invalid_v8_activation_schema",
            )
        v7_queue = _read_repo_json(client, QUOTE_QUEUE_PATH, ref=main_sha)
        v7_ledger = _read_repo_json(client, QUOTE_LEDGER_PATH, ref=STATE_BRANCH)
        predecessor_block = _verify_v8_predecessor(v7_queue, v7_ledger)
        if predecessor_block is not None:
            return predecessor_block
        queue = _read_repo_json(client, QUOTE_V8_QUEUE_PATH, ref=main_sha)
        review, review_bytes = _read_repo_json_with_bytes(client, QUOTE_V8_REVIEW_PATH, ref=main_sha)
        try:
            queue_model = QuoteBatchQueue.model_validate(queue)
        except (TypeError, ValueError):
            return DispatchDecision(
                lane="quote-batch",
                action="evidence_unknown",
                reason="invalid_v8_queue_schema",
            )
        activation_release_id = activation.release_id
        queue_release_id = queue_model.release_id
        if queue_release_id != activation_release_id:
            return DispatchDecision(
                lane="quote-batch",
                action="evidence_unknown",
                reason="v8_release_id_mismatch",
            )
        if activation.queue_digest != queue_model.digest or activation.review_sha256 != sha256_prefixed(review_bytes):
            return DispatchDecision(
                lane="quote-batch",
                action="evidence_unknown",
                reason="v8_activation_digest_mismatch",
            )
        v7_digest = v7_ledger.get("queue_digest")
        if not isinstance(v7_digest, str) or re.fullmatch(r"sha256:[0-9a-f]{64}", v7_digest) is None:
            return DispatchDecision(
                lane="quote-batch",
                action="evidence_unknown",
                reason="v8_predecessor_queue_digest_invalid",
            )
        if queue.get("predecessor_queue_digest") != v7_digest:
            return DispatchDecision(
                lane="quote-batch",
                action="blocked",
                reason="v8_predecessor_queue_digest_mismatch",
            )
        optional_ledger = _read_optional_repo_json(client, QUOTE_V8_LEDGER_PATH, ref=STATE_BRANCH)
        if optional_ledger is None:
            return DispatchDecision(
                lane="quote-batch",
                action="blocked",
                reason="v8_ledger_not_initialized",
            )
        if optional_ledger.get("release_id") != activation_release_id:
            return DispatchDecision(
                lane="quote-batch",
                action="evidence_unknown",
                reason="v8_ledger_release_id_mismatch",
            )
        if "predecessor_queue_digest" in optional_ledger and optional_ledger["predecessor_queue_digest"] != v7_digest:
            return DispatchDecision(
                lane="quote-batch",
                action="blocked",
                reason="v8_ledger_predecessor_digest_mismatch",
            )
        ledger = optional_ledger
        v7_entries = v7_ledger.get("entries")
        if isinstance(v7_entries, dict):
            history_entries = [entry for entry in v7_entries.values() if isinstance(entry, dict)]
    else:
        queue = _read_repo_json(client, QUOTE_QUEUE_PATH, ref=main_sha)
        review = _read_repo_json(client, QUOTE_REVIEW_PATH, ref=main_sha)
        ledger = _read_repo_json(client, QUOTE_LEDGER_PATH, ref=STATE_BRANCH)
    posts = queue.get("posts")
    entries = ledger.get("entries")
    calendar = review.get("calendar")
    calendar_slots = calendar.get("slots") if isinstance(calendar, dict) else None
    if not isinstance(posts, list) or not isinstance(entries, dict) or not isinstance(calendar_slots, list):
        return DispatchDecision(lane="quote-batch", action="evidence_unknown", reason="invalid_queue_or_ledger_schema")

    # Every queued item needs a ledger entry. Unqueued records may remain only
    # as terminal history; unresolved orphans block the whole quote lane.
    expected_publication_ids: set[str] = set()
    for post in posts:
        if not isinstance(post, dict):
            return DispatchDecision(
                lane="quote-batch", action="evidence_unknown", reason="invalid_queue_or_ledger_schema"
            )
        pub_id = post.get("publication_id")
        if not isinstance(pub_id, str) or not _QUOTE_ID_RE.fullmatch(pub_id):
            return DispatchDecision(lane="quote-batch", action="evidence_unknown", reason="invalid_publication_id")
        if pub_id in expected_publication_ids:
            return DispatchDecision(
                lane="quote-batch", action="evidence_unknown", reason="duplicate_queue_publication_id"
            )
        expected_publication_ids.add(pub_id)
    missing_ids = expected_publication_ids - set(entries)
    if missing_ids:
        missing_id = sorted(missing_ids)[0]
        return DispatchDecision(
            lane="quote-batch", action="blocked", reason=f"missing_ledger_entry:{missing_id}", publication_id=missing_id
        )
    for publication_id, entry in entries.items():
        if not isinstance(entry, dict):
            return DispatchDecision(lane="quote-batch", action="evidence_unknown", reason="invalid_ledger_entry")
        state = str(entry.get("state", ""))
        effect = str(entry.get("provider_effect", ""))
        if state == "published":
            message_id = entry.get("message_id")
            if effect != "verified" or type(message_id) is not int or message_id <= 0:
                return DispatchDecision(
                    lane="quote-batch",
                    action="blocked",
                    reason=f"corrupt_terminal_entry:{publication_id}:{state}:{effect}",
                    publication_id=publication_id if isinstance(publication_id, str) else None,
                )
            continue  # Keep terminal history; published records still count toward the daily cap.
        if state == "skipped":
            if (
                effect != "impossible"
                or entry.get("intent_id") is not None
                or entry.get("attempted_at_utc") is not None
                or entry.get("message_id") is not None
                or entry.get("message_url") is not None
                or entry.get("published_at_utc") is not None
            ):
                return DispatchDecision(
                    lane="quote-batch",
                    action="blocked",
                    reason=f"corrupt_terminal_entry:{publication_id}:{state}:{effect}",
                    publication_id=publication_id if isinstance(publication_id, str) else None,
                )
            continue
        if publication_id not in expected_publication_ids:
            return DispatchDecision(
                lane="quote-batch",
                action="blocked",
                reason=f"unresolved_ledger_entry_not_in_queue:{publication_id}:{state}:{effect}",
                publication_id=publication_id if isinstance(publication_id, str) else None,
            )
        if (
            state != "pending"
            or effect not in _UNTOUCHED_PENDING_EFFECTS
            or entry.get("intent_id") is not None
            or entry.get("attempted_at_utc") is not None
            or entry.get("message_id") is not None
            or entry.get("message_url") is not None
            or entry.get("published_at_utc") is not None
        ):
            return DispatchDecision(
                lane="quote-batch",
                action="blocked",
                reason=f"unresolved_no_retry:{publication_id}:{state}:{effect}",
                publication_id=publication_id if isinstance(publication_id, str) else None,
            )

    boundary_reason = quote_calendar_boundary_block_reason(calendar_slots)
    if boundary_reason is not None:
        return DispatchDecision(lane="quote-batch", action="blocked", reason=boundary_reason)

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
    for entry in entries.values():
        mid = entry.get("message_id")
        if type(mid) is int and mid > 0 and mid in seen_history_mids:
            return DispatchDecision(
                lane="quote-batch",
                action="evidence_unknown",
                reason="duplicate_message_id_across_tracks",
            )

    # Preserve strict order: terminal history can only precede the pending suffix.
    target_id: str | None = None
    for post in sorted(posts, key=lambda item: int(item.get("sequence", 0))):
        pub_id = post.get("publication_id")
        if not isinstance(pub_id, str) or not _QUOTE_ID_RE.fullmatch(pub_id):
            return DispatchDecision(lane="quote-batch", action="evidence_unknown", reason="invalid_publication_id")
        post_entry = entries.get(pub_id)
        if not isinstance(post_entry, dict):
            return DispatchDecision(lane="quote-batch", action="blocked", reason=f"missing_ledger_entry:{pub_id}")
        state = str(post_entry.get("state", ""))
        if state in {"published", "skipped"}:
            if target_id is not None:
                return DispatchDecision(
                    lane="quote-batch",
                    action="blocked",
                    reason=f"terminal_entry_after_pending:{pub_id}:{state}",
                    publication_id=pub_id,
                )
            continue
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
    release = GenericReleaseQueue.model_validate(
        _read_repo_json(client, f"{QUIZ_DIRECTORY}/{series_id}-runtime.json", ref=main_sha)
    )
    ledger = GenericPublicationLedger.model_validate(
        _read_repo_json(client, f"{QUIZ_DIRECTORY}/{series_id}-ledger.json", ref=STATE_BRANCH)
    )
    if (
        not release.release_authorized
        or release.release_id != f"{series_id}-v1"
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
    pub_id = due.publication_id
    slot_key = due.scheduled_at_utc.isoformat()
    prior = _journal_gate(journal, lane="quiz", publication_id=pub_id, slot_key=slot_key)
    if prior is not None:
        return prior
    if _has_active_run(client, QUIZ_WORKFLOW):
        return DispatchDecision(
            lane="quiz", action="noop", reason="workflow_run_active", publication_id=pub_id, slot_key=slot_key
        )
    return DispatchDecision(
        lane="quiz",
        action="dispatch",
        reason="fresh_future_quiz_strict_next",
        workflow=QUIZ_WORKFLOW,
        publication_id=pub_id,
        slot_key=slot_key,
        inputs={
            "operation": "publish-exact-slot",
            "series_id": series_id,
            "publication_id": pub_id,
            "release_digest": release.digest,
            "source_main_sha": main_sha,
            "confirm": f"PUBLISH-SLOT:@lordchrist:{series_id}:{pub_id}",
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
            dispatch_inputs = decision.inputs
            if (
                execute
                and decision.action == "dispatch"
                and workflow
                and dispatch_inputs
                and decision.publication_id
                and decision.slot_key
            ):
                key = _journal_key(decision.lane, decision.publication_id, decision.slot_key)
                try:
                    # Persist the intent, including the journal-directory fsync, before POST.
                    # A later tick on this host will then block an ambiguous outcome pending reconcile.
                    journal["dispatches"][key] = {
                        "status": "intent",
                        "workflow": decision.workflow,
                        "publication_id": decision.publication_id,
                        "slot_key": decision.slot_key,
                        "intent_at_utc": now_utc.astimezone(UTC).isoformat(),
                        "main_sha": main_sha,
                    }
                    _write_unique_atomic_json(journal_path, journal)
                except Exception as exc:
                    decision = DispatchDecision(
                        lane=decision.lane,
                        action="dispatch_failed_no_retry",
                        reason=f"intent_persist_error:{type(exc).__name__}",
                        workflow=decision.workflow,
                        publication_id=decision.publication_id,
                        slot_key=decision.slot_key,
                        inputs=decision.inputs,
                        dispatched=False,
                    )
                    decisions.append(decision)
                    continue

                try:
                    status = client.dispatch_workflow(workflow, dispatch_inputs)
                    if status not in (200, 201, 204):
                        raise RuntimeError(f"unexpected HTTP {status}")
                    journal["dispatches"][key] = {
                        "status": "dispatched",
                        "workflow": decision.workflow,
                        "publication_id": decision.publication_id,
                        "slot_key": decision.slot_key,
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
                        workflow=decision.workflow,
                        publication_id=decision.publication_id,
                        slot_key=decision.slot_key,
                        inputs=decision.inputs,
                        dispatched=True,
                        http_status=status,
                    )
                except Exception as exc:
                    try:
                        journal["dispatches"][key] = {
                            "status": "uncertain",
                            "workflow": decision.workflow,
                            "publication_id": decision.publication_id,
                            "slot_key": decision.slot_key,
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
                        workflow=decision.workflow,
                        publication_id=decision.publication_id,
                        slot_key=decision.slot_key,
                        inputs=decision.inputs,
                        dispatched=False,
                    )
            decisions.append(decision)

        return {
            "observed_at": now_utc.astimezone(UTC).isoformat(),
            "main_sha": main_sha,
            "mode": "dispatch" if execute else "dry-run",
            "lanes": [item.to_dict() for item in decisions],
        }


def _report_exit_code(report: dict[str, Any]) -> int:
    """Surface safety holds and uncertain dispatch outcomes to systemd."""
    if report.get("status") in {"error", "evidence_unknown"}:
        return 1

    lanes = report.get("lanes")
    if not isinstance(lanes, list):
        return 1
    attention_actions = {"blocked", "evidence_unknown", "dispatch_blocked", "dispatch_failed_no_retry"}
    known_actions = attention_actions | {"noop", "dispatch"}
    for lane in lanes:
        if not isinstance(lane, dict) or lane.get("action") not in known_actions:
            return 1
        if report.get("mode") == "dispatch" and lane["action"] == "dispatch" and lane.get("dispatched") is not True:
            return 1
        if lane["action"] in attention_actions:
            return 1
    return 0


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
    return _report_exit_code(report)


if __name__ == "__main__":
    raise SystemExit(main())
