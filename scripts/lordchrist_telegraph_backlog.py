"""Read-only @lordchrist article backlog; proposed dates are never release authority.

The original Charnock Telegram messages were deleted. Only a matching terminal
scheduled_reissue receipt proves a replacement; missing or ambiguous state must
never be turned into a resend recommendation. This report does not write the
queue, protected state, or any provider. It does not prove fresh public readback
or approve a source migration.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import tempfile
import unicodedata
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from video_channel_manager.lordchrist_queue_snapshot import (
    BATCH_VERSIONS,
    DIRECTORY,
    batch_path,
    batch_release_id,
    quote_snapshots,
)
from video_channel_manager.lordchrist_quiz import QUIZ_DIGEST, QUIZ_LAG_MINUTES, QUIZ_V2_DIGEST, series04_recovery
from video_channel_manager.queue_lifecycle import (
    REGISTRY_PATH,
    QueueLifecycleError,
    drain_state,
    evaluate_registry,
    load_registry,
    render as render_lifecycle,
)
from video_channel_manager.telegram_evidence import unique_json_object as _unique_json_object

ROOT = Path(__file__).resolve().parents[1]
QUEUE_PATH = Path("content/telegram/lordchrist/telegraph-v1/article-queue.json")
LEDGER_PATH = Path("content/telegram/lordchrist/telegraph-v1/publication-ledger.json")
MANIFEST_PATH = Path("content/telegram/lordchrist/telegraph-v1/charnock/charnock-reschedule-2026.json")
MOSCOW = ZoneInfo("Europe/Moscow")
LORDCHRIST_CHAT_ID = -1001295216957
EDITORIAL_HOLDS = frozenset({"lordchrist-telegraph-charnock-13"})
# Report-only hold for the old Jude run's unknown inputs. A missing ledger
# entry does not resolve its target.
PROPOSAL_ONLY_HOLDS = {
    "lordchrist-telegraph-jude-1-5-20261105": "queued_run_43098273140_target_unknown",
}
# Exact historical Reformation queue alias, not a second release identity.
REFORMATION_QUEUE_ID = "lordchrist-telegraph-charnock-history-02"
REFORMATION_RECEIPT_ID = "lordchrist-telegraph-history-reformation-1517-01"
REFORMATION_QUEUE_BLOB = "b3f4f310157488f716bf38990f7b7da77589f5c8"
REFORMATION_MESSAGE_ID = 1593
REFORMATION_PAGE_URL = "https://telegra.ph/REFORMACIYA-EVANGELIE-PISANIE-I-SPORY-XVI-VEKA-04-11-02"
QUOTE_V6_LEDGER_PATH = Path("content/telegram/lordchrist/quote-v6-publication-ledger.json")
QUIZ_S03_LEDGER_PATH = Path("content/telegram/lordchrist/quiz/lordchrist-quiz-series-03-ledger.json")
QUIZ_S04_LEDGER_PATH = Path("content/telegram/lordchrist/quiz/lordchrist-quiz-series-04-ledger.json")
HISTORICAL_LEDGER_PATH = Path("content/telegram/lordchrist/historical-editorial/publication-ledger.json")
SHORTS_V1_LEDGER_PATH = Path("content/telegram/lordchrist/shorts-v1-publication-ledger.json")
SHORTS_V2_LEDGER_PATH = Path("content/telegram/lordchrist/shorts-v2-publication-ledger.json")
SUCCESSOR_DEPTH_V3_LEDGER_PATH = Path("content/telegram/lordchrist/successor-depth-v3-publication-ledger.json")
SUCCESSOR_DEPTH_V3_ACTIVATION_PATH = Path("content/telegram/lordchrist/successor-depth-runtime-activation-v5.json")
LORDCHRIST_TELEGRAM_POSTER_WORKFLOW_PATH = Path(".github/workflows/lordchrist-telegram-poster.yml")
RETIREMENT_REGISTRY_PATH = Path("docs/operations/retirement-registry-v1.json")
RESEARCH_V2_LEDGER_PATH = Path("content/telegram/lordchrist/research-v2/publication-ledger.json")
RESEARCH_V2_RETIREMENT_PATH = Path("content/telegram/lordchrist/research-v2/retirement.json")
MILOVI_FEED_INDEX_PATH = Path("content/telegram/milovi-cake/feed/index.json")
SVODKA_PILOT_LEDGER_PATH = Path("content/telegram/svodka/publication-ledger-pilot-2026-08-archive.json")
SVODKA_TAIL_LEDGER_PATH = Path("content/telegram/svodka/publication-ledger.json")
SVODKA_NY_LEDGER_PATH = Path("content/telegram/svodka/rich-new-year-ledger.json")
HYMNS_LEDGER_PATH = Path("content/telegram/hymnsforgod/cycle-2027-01-redated-v3/ledger.json")
HYMNS_RELEASE_PATH = Path("content/telegram/hymnsforgod/cycle-2027-01-redated/release-2027.json")
QUIZ_FUTURE_PATHS = {v: DIRECTORY / f"quiz/lordchrist-quiz-series-{v:02}-ledger.json" for v in (5, 6, 7)}
SVODKA_RICH_PRODUCTION_LEDGER_PATH = Path("content/telegram/svodka/rich-production-ledger.json")
SVODKA_RICH_SUCCESSOR_LEDGER_PATH = Path("content/telegram/svodka/rich-successor-ledger.json")
SVODKA_RICH_SUCCESSOR_V3_LEDGER_PATH = Path("content/telegram/svodka/rich-successor-v3-ledger.json")
SVODKA_RICH_SUCCESSOR_V4_LEDGER_PATH = Path("content/telegram/svodka/rich-successor-v4-ledger.json")
INSTAGRAM_REELS_QUEUE_PATH = Path("content/instagram/legendary-poet-daily-reels-queue-20260913.json")
DEFAULT_STATE_REF = "state/lordchrist-telegram"
DEFAULT_STATE_REMOTE_REF = f"refs/remotes/origin/{DEFAULT_STATE_REF}"


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_json_object)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"cannot read valid JSON {path}: {exc}") from None


def _iso_date(value: Any, *, field: str) -> date:
    if not isinstance(value, str):
        raise SystemExit(f"{field}: expected ISO date")
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise SystemExit(f"{field}: invalid ISO date {value!r}") from None
    if parsed.isoformat() != value:
        raise SystemExit(f"{field}: expected YYYY-MM-DD")
    return parsed


def load_queue(path: Path) -> list[dict[str, Any]]:
    document = _read_json(path)
    items = document.get("items") if isinstance(document, dict) else None
    if not isinstance(items, list) or not items:
        raise SystemExit(f"{path}: no queue items")
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("publication_id"), str) or not item["publication_id"]:
            raise SystemExit(f"{path}: invalid queue publication identity")
        pid = item["publication_id"]
        if pid in seen:
            raise SystemExit(f"{path}: duplicate queue publication identity {pid}")
        seen.add(pid)
        if item.get("scheduled_on_moscow") is not None:
            _iso_date(item["scheduled_on_moscow"], field=f"{pid} queue date")
    return items


def _ledger_entries(document: Any, *, source: str) -> dict[str, Any]:
    if (
        not isinstance(document, dict)
        or document.get("schema_name") != "video-channel-manager.lordchrist-telegraph-ledger"
        or type(document.get("schema_version")) is not int
        or document.get("schema_version") != 1
        or document.get("project_key") != "lord-god-strength"
        or document.get("channel_username", "@lordchrist") != "@lordchrist"
        or not isinstance(document.get("entries"), dict)
    ):
        raise SystemExit(f"{source}: invalid or unbound LordChrist ledger; no safe proposal")
    return document["entries"]


def load_ledger_from_ref(root: Path, ref: str, path: Path) -> dict[str, Any]:
    """Read a named Git ref, without checking out or fetching it."""
    try:
        raw = subprocess.check_output(
            ["git", "-C", str(root), "show", f"{ref}:{path.as_posix()}"], stderr=subprocess.PIPE
        )
        document = json.loads(raw, object_pairs_hook=_unique_json_object)
    except (subprocess.CalledProcessError, OSError, ValueError) as exc:
        raise SystemExit(f"cannot read valid ledger from {ref}: {exc}") from None
    return _ledger_entries(document, source=ref)


def load_ledger(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    return _ledger_entries(_read_json(path), source=str(path))


def _read_optional_json_from_ref(root: Path, ref: str, path: Path) -> dict[str, Any] | None:
    try:
        raw = subprocess.check_output(
            ["git", "-C", str(root), "show", f"{ref}:{path.as_posix()}"], stderr=subprocess.PIPE
        )
    except (subprocess.CalledProcessError, OSError):
        return None
    try:
        parsed = json.loads(raw, object_pairs_hook=_unique_json_object)
    except (ValueError, UnicodeError) as exc:
        raise ValueError("invalid ledger JSON") from exc
    if not isinstance(parsed, dict):
        raise ValueError("ledger is not an object")
    return parsed


def _read_optional_text_from_ref(root: Path, ref: str, path: Path) -> str | None:
    try:
        raw = subprocess.check_output(
            ["git", "-C", str(root), "show", f"{ref}:{path.as_posix()}"], stderr=subprocess.PIPE
        )
    except (subprocess.CalledProcessError, OSError):
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeError as exc:
        raise ValueError("invalid UTF-8 source") from exc


def _successor_depth_retirement_registered(root: Path) -> bool:
    try:
        registry = _read_optional_json_from_ref(root, "HEAD", RETIREMENT_REGISTRY_PATH)
    except ValueError:
        return False
    if (
        registry is None
        or registry.get("schema_name") != "video-manager.retirement-registry"
        or type(registry.get("schema_version")) is not int
        or registry["schema_version"] != 1
        or registry.get("execution_authority") is not False
        or registry.get("provider_writes_authorized") is not False
    ):
        return False
    families = registry.get("retired_families")
    if not isinstance(families, list):
        return False
    matches = [
        item for item in families if isinstance(item, dict) and item.get("id") == "lordchrist-successor-depth-v2-v3"
    ]
    return (
        len(matches) == 1
        and matches[0].get("status") == "retired_non_executable"
        and matches[0].get("execution_prohibited") is True
        and matches[0].get("replacement") == ".github/workflows/lordchrist-quote-v6-publisher.yml"
    )


def _successor_depth_v3_lifecycle(root: Path) -> dict[str, str]:
    """Report the current publisher gate separately from historical ledger counts."""
    try:
        workflow = _read_optional_text_from_ref(root, "HEAD", LORDCHRIST_TELEGRAM_POSTER_WORKFLOW_PATH)
    except ValueError:
        workflow = None
        workflow_status = "invalid_text"
    else:
        workflow_status = "complete" if workflow is not None else "unavailable"

    execution_status = "unknown"
    if workflow is not None:
        job_match = re.search(
            r"(?ms)^  publish-next:\n(?P<body>.*?)(?=^  [A-Za-z0-9_-]+:\s*$|\Z)",
            workflow,
        )
        if job_match:
            # A present job without an explicit condition is enabled by default.
            execution_status = "enabled"
            lines = job_match.group("body").splitlines()
            for index, line in enumerate(lines):
                condition_match = re.match(r"^    if:\s*(.*)$", line)
                if not condition_match:
                    continue
                condition = condition_match.group(1).strip()
                # YAML folds indented continuation lines in both plain and
                # folded scalars. Inspect them before accepting a false gate.
                condition_lines = [] if condition in {">-", ">", "|"} else [condition]
                for continuation in lines[index + 1 :]:
                    if continuation.strip() and len(continuation) - len(continuation.lstrip()) <= 4:
                        break
                    if continuation.strip():
                        condition_lines.append(continuation.strip())
                condition = " ".join(condition_lines)
                # A false operand followed by OR is not proof of a disabled job.
                disabled = condition == "false" or (condition.startswith("false &&") and "||" not in condition)
                execution_status = "retired" if disabled else "enabled"
                break

    try:
        activation = _read_optional_json_from_ref(root, "HEAD", SUCCESSOR_DEPTH_V3_ACTIVATION_PATH)
    except ValueError:
        activation = None
        activation_status = "invalid_json"
    else:
        if activation is None:
            activation_status = "unavailable"
        elif (
            activation.get("release_id") != "lordchrist-successor-depth-v3"
            or type(activation.get("provider_writes_authorized")) is not bool
        ):
            activation_status = "invalid_schema_or_binding"
        else:
            activation_status = "authorized" if activation["provider_writes_authorized"] else "not_authorized"

    retirement_registered = _successor_depth_retirement_registered(root)
    if retirement_registered and activation_status == "authorized":
        activation_status = "historical_authorization"
    consistency = (
        "mismatch"
        if (execution_status == "retired" and activation_status == "authorized")
        or (execution_status == "enabled" and retirement_registered)
        else "consistent"
        if execution_status == "retired" and activation_status in {"not_authorized", "historical_authorization"}
        else "unknown"
    )
    return {
        "execution_status": execution_status,
        "execution_source_status": workflow_status,
        "activation_status": activation_status,
        "authority_consistency": consistency,
    }


def _unavailable_lane(reason: str) -> dict[str, Any]:
    return {"source_status": reason}


def _historical_expiry_note(row: dict[str, Any], today: date) -> bool:
    """An elapsed date with an operator note stays blocked, never a skip or authority to replay."""
    stamp = row.get("scheduled_date_moscow")
    note = row.get("error")
    if not isinstance(stamp, str) or not isinstance(note, str):
        return False
    try:
        day = date.fromisoformat(stamp)
    except ValueError:
        return False
    if day >= today or stamp != day.isoformat() or not note.startswith(f"slot_expired_no_backfill: {stamp} 19:17 MSK "):
        return False
    identity = {"publication_id", "sequence", "scheduled_date_moscow", "state", "provider_effect", "error"}
    evidence = {
        "dispatch_mode",
        "workflow_run_id",
        "workflow_run_attempt",
        "github_sha",
        "document_sha256",
        "intent_created_at_utc",
        "published_at_utc",
        "message_id",
        "message_url",
    }
    # Neither a partial row nor a new field implying an attempt may be hidden by the note.
    return (
        _positive_int(row.get("sequence"))
        and row.keys() == identity | evidence
        and all(row[name] is None for name in evidence)
    )


def _summarize_entries_dict(
    entries: dict[str, Any],
    *,
    channel: str,
    retired_publication_ids: frozenset[str] = frozenset(),
    archival_day: date | None = None,
) -> dict[str, Any]:
    counts = dict.fromkeys(("published", "pending", "skipped", "blocked", "ambiguous", "retired"), 0)
    diagnostics: dict[str, str] = {}
    message_counts = Counter(
        row["message_id"] for row in entries.values() if isinstance(row, dict) and _positive_int(row.get("message_id"))
    )
    latest: datetime | None = None
    pending_ids: list[str] = []
    published_ids: dict[str, int] = {}
    published_dates: set[str] = set()
    review_ids: list[str] = []
    unknown_ids: list[str] = []
    expired_skips: list[str] = []
    annotated_expirations: list[str] = []
    pending_dates: list[str] = []
    pending_undated = 0
    for pid, entry in entries.items():
        if (
            not isinstance(entry, dict)
            or not isinstance(pid, str)
            or not pid
            or pid.strip() != pid
            or entry.get("publication_id") != pid
        ):
            counts["ambiguous"] += 1
            diagnostics[pid] = "invalid_receipt_identity"
            continue
        state = entry.get("state")
        effect = entry.get("provider_effect")
        if not isinstance(state, str) or not isinstance(effect, str):
            counts["ambiguous"] += 1
            diagnostics[pid] = "invalid_receipt_state_or_effect"
            continue
        if pid in retired_publication_ids and state == "unknown" and effect == "may_exist":
            counts["retired"] += 1
            continue
        if state in {"unknown", "dispatching"} or effect not in {
            "impossible",
            "verified",
            "confirmed_absent",
            "not_dispatched",
        }:
            unknown_ids.append(pid)
        if state == "published" and effect == "verified":
            message_id = entry.get("message_id")
            url = entry.get("message_url")
            ts = entry.get("published_at_utc")
            # The Milovi index and Svodka schedule are not send timestamps.
            username = entry.get("actual_chat_username")
            chat = entry.get("actual_chat_id")
            published_on = _published_date(ts)
            if (
                not _positive_int(message_id)
                or message_counts[message_id] > 1
                or url != f"https://t.me/{channel.lstrip('@')}/{message_id}"
                or (ts is not None and published_on is None)
                or (
                    channel == "@lordchrist"
                    and (
                        published_on is None
                        or (chat is not None and (type(chat) is not int or chat != LORDCHRIST_CHAT_ID))
                    )
                )
                or (username is not None and username not in (channel, channel.lstrip("@")))
            ):
                counts["ambiguous"] += 1
                diagnostics[pid] = "invalid_published_receipt"
                continue
            counts["published"] += 1
            published_ids[pid] = message_id
            if published_on is None:
                continue
            published_dates.add(published_on)
            stamp = datetime.fromisoformat(ts)
            if latest is None or stamp > latest:
                latest = stamp
        elif state == "pending" and effect == "impossible":
            if archival_day is not None and _historical_expiry_note(entry, archival_day):
                counts["blocked"] += 1
                review_ids.append(pid)
                annotated_expirations.append(pid)
            elif entry.get("message_id") is not None or entry.get("message_url") is not None:
                counts["ambiguous"] += 1
                diagnostics[pid] = "pending_receipt_has_provider_identity"
            elif any(
                entry.get(field) is not None
                for field in (
                    "intent_id",
                    "intent_created_at_utc",
                    "dispatch_mode",
                    "workflow_run_id",
                    "workflow_run_attempt",
                    "github_sha",
                    "github_workflow_sha",
                    "attempted_at_utc",
                    "published_at_utc",
                    "actual_chat_id",
                    "actual_chat_username",
                    "bot_id",
                    "bot_username",
                    "last_error",
                    "error",
                    "scheduled_slot",
                    "resolved_at_utc",
                    "resolved_by",
                    "reconciliation_note",
                    "document_sha256",
                    "attempt_history",
                    "retry_history",
                    "retry_evidence",
                    "telegram_message_id",
                    "telegram_claimed_at_utc",
                )
            ):
                counts["ambiguous"] += 1
                diagnostics[pid] = "pending_receipt_has_attempt_evidence"
            else:
                counts["pending"] += 1
                pending_ids.append(pid)
                scheduled_on = _published_date(entry.get("scheduled_at"))
                if "scheduled_date_moscow" in entry and "scheduled_at" not in entry:
                    try:
                        scheduled_on = date.fromisoformat(entry["scheduled_date_moscow"]).isoformat()
                    except (TypeError, ValueError):
                        scheduled_on = None
                if scheduled_on is None:
                    pending_undated += 1
                else:
                    pending_dates.append(scheduled_on)
        elif state in ("skipped", "skipped_blocked", "failed", "failed_no_effect") and any(
            entry.get(field) is not None for field in ("message_id", "message_url", "published_at_utc", "intent_id")
        ):
            counts["ambiguous"] += 1
            diagnostics[pid] = "contradictory_terminal_evidence"
        elif state == "skipped" and effect in {"impossible", "not_dispatched", "confirmed_absent"}:
            counts["skipped"] += 1
            review_ids.append(pid)
            if str(entry.get("last_error")).startswith("publication freshness deadline expired at "):
                expired_skips.append(pid)
        elif state in {"skipped_blocked", "failed", "failed_no_effect"} and effect in {
            "impossible",
            "not_dispatched",
            "confirmed_absent",
        }:
            counts["blocked"] += 1
            review_ids.append(pid)
        else:
            counts["ambiguous"] += 1
    assert sum(counts.values()) == len(entries)
    if not counts["retired"]:
        del counts["retired"]
    return {
        **counts,
        "entry_count": len(entries),
        "unknown": len(unknown_ids),
        "unknown_ids": unknown_ids,
        "review_ids": review_ids,
        "pending_ids": pending_ids,
        "published_messages": published_ids,
        "published_dates_moscow": sorted(published_dates),
        "expired_skips": expired_skips,
        **({"annotated_expirations": annotated_expirations} if annotated_expirations else {}),
        "source_status": "invalid_entries" if diagnostics else "complete",
        "diagnostics": diagnostics,
        "latest_published_on_moscow": latest.astimezone(MOSCOW).date().isoformat() if latest else None,
        "pending_schedule": {
            "dated": len(pending_dates),
            "undated": pending_undated,
            "earliest": min(pending_dates) if pending_dates else None,
            "latest": max(pending_dates) if pending_dates else None,
        },
    }


def _pending_window_status(stats: dict[str, Any], today: date) -> str:
    pending = stats.get("pending", 0)
    if pending == 0:
        return "none"
    schedule = stats.get("pending_schedule", {})
    dated = schedule.get("dated", 0)
    if schedule.get("undated", 0) or dated != pending:
        return "undated"
    earliest = schedule.get("earliest")
    latest = schedule.get("latest")
    if not isinstance(earliest, str) or not isinstance(latest, str):
        return "undated"
    if latest < today.isoformat():
        return "expired"
    if earliest == latest == today.isoformat():
        return "today"
    if earliest > today.isoformat():
        return "future"
    return "mixed"


# Runtime filenames are a closed mapping: never use a ledger-supplied path.
_RUNTIME = {
    **{
        path: {
            f"lordchrist-quiz-series-{n:02}-v{v}": f"lordchrist-quiz-series-{n:02}{'-v2' if v == 2 else ''}-runtime.json"
            for v in (1, 2)
        }
        for n, path in QUIZ_FUTURE_PATHS.items()
    },
    HYMNS_LEDGER_PATH: {"hymns-cycle-2027-01-christmas-v1": HYMNS_RELEASE_PATH},
    QUIZ_S03_LEDGER_PATH: {"lordchrist-quiz-series-03-v1": "lordchrist-quiz-series-03-runtime.json"},
    QUIZ_S04_LEDGER_PATH: {
        "lordchrist-quiz-series-04-v1": "lordchrist-quiz-series-04-runtime.json",
        "lordchrist-quiz-series-04-v2": "lordchrist-quiz-series-04-v2-runtime.json",
    },
    SHORTS_V1_LEDGER_PATH: {"lordchrist-shorts-v1-20261106": "shorts-v1-release.json"},
    SHORTS_V2_LEDGER_PATH: {"lordchrist-shorts-v2-20261106": "shorts-v2-release.json"},
}


def _bound_schedule(
    root: Path, path: Path, doc: dict[str, Any], stats: dict[str, Any], *, observed_at: datetime | None = None
) -> None:
    from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue
    from video_channel_manager.telegram_multichannel_state import (
        GenericPublicationLedger,
        verify_ledger_against_release,
    )
    from video_channel_manager.telegram_publication_freshness import publication_deadline
    from video_channel_manager.telegram_editorial_hold import EditorialExecutionHold, require_execution_not_held

    try:
        ledger = GenericPublicationLedger.model_validate(doc)
        runtime = HYMNS_RELEASE_PATH if path == HYMNS_LEDGER_PATH else path.with_name(_RUNTIME[path][ledger.release_id])
        raw = _read_optional_json_from_ref(root, "HEAD", runtime)
        release = GenericReleaseQueue.model_validate(raw)
        if path == QUIZ_S04_LEDGER_PATH:
            # A reason prefix alone is not proof. Share the observer's exact entry check.
            stats["expired_skips"] = []
            observed = observed_at or datetime.now(MOSCOW)
            inventory = series04_recovery(release, ledger, observed)
            stats["recovery"] = {
                **inventory,
                "observed_at": observed.isoformat(),
                "calendar_end": release.items[-1].scheduled_at.astimezone(MOSCOW).isoformat(),
            }
            stats["expired_skips"] = [
                row["publication_id"] for row in inventory["items"] if row["reason"] == "expired_before_dispatch"
            ]
        else:
            verify_ledger_against_release(ledger, release)
        if release.chat_id != (-1001272107432 if path == HYMNS_LEDGER_PATH else LORDCHRIST_CHAT_ID):
            raise ValueError("wrong runtime target")
        slots = {
            item.publication_id: {
                "scheduled_at": item.scheduled_at.astimezone(MOSCOW).isoformat(),
                "deadline": publication_deadline(
                    release,
                    item.publication_id,
                    max_lag_minutes=360
                    if path == HYMNS_LEDGER_PATH
                    else QUIZ_LAG_MINUTES
                    if path == QUIZ_S04_LEDGER_PATH or path in QUIZ_FUTURE_PATHS.values()
                    else 120,
                )
                .astimezone(MOSCOW)
                .isoformat(),
            }
            for item in release.items
            if ledger.entries[item.publication_id].state != "published"
        }
    except (KeyError, ValueError, OverflowError):
        stats["expired_skips"] = []
        stats["runtime_status"] = "unresolved"
        stats["pending_schedule"] = {"dated": 0, "undated": stats["pending"], "earliest": None, "latest": None}
        return
    try:
        require_execution_not_held(release)
    except EditorialExecutionHold:
        stats["execution_status"] = "editorial_hold"
    dates = [slot["scheduled_at"][:10] for pid, slot in slots.items() if pid in stats["pending_ids"]]
    stats.update(
        runtime_status="bound",
        slots=slots,
        pending_schedule={
            "dated": len(dates),
            "undated": 0,
            "earliest": min(dates, default=None),
            "latest": max(dates, default=None),
        },
    )


def _research_retirement(doc: dict[str, Any], retirement: dict[str, Any]) -> str:
    from video_channel_manager.lordchrist_research_retirement import (
        LordchristResearchRetirement,
        verify_research_retirement,
    )
    from video_channel_manager.telegram_multichannel_state import GenericPublicationLedger

    proof = LordchristResearchRetirement.model_validate(retirement)
    return verify_research_retirement(proof, GenericPublicationLedger.model_validate(doc)).publication_id


_MILOVI_SUBSETS = ("milovi_muted15", "milovi_school")


def _milovi_subsets(root: Path, tip: str, feed: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Run existing expiry audits against a disposable data-only copy of one pinned feed."""
    from video_channel_manager.milovi_telegram_feed import exact_paths
    from video_channel_manager.telegram_multichannel_release import load_release

    if __package__:
        from scripts import milovi_muted15_due as videos, milovi_school_reading_due as school
    else:  # The daily workflow invokes this file directly with PYTHONPATH=src.
        import milovi_muted15_due as videos
        import milovi_school_reading_due as school

    unknown = {"status": "reconcile_first", "execution_authorized": False}
    if (
        root.resolve() != ROOT
        or Path.cwd() != ROOT
        or now.utcoffset() is None
        or feed.get("source_status") != "complete"
        or feed.get("ambiguous")
        or feed.get("unknown")
    ):
        return unknown
    try:
        index = _read_optional_json_from_ref(root, tip, MILOVI_FEED_INDEX_PATH)
        if not index or _milovi_inventory(root, tip) != index["entries"].keys():
            return unknown
        # A deleted or reset verified sibling must not turn a known overlap into a fresh miss.
        published = feed["published_messages"]
        if published.get(school.OWNER_EARLY_PARIS_BREST) != 27 or published.get("milovi-feed-20261124-001") != 30:
            return unknown
        pending = set(feed["pending_ids"])
        if pending | published.keys() != index["entries"].keys() or pending & published.keys():
            return unknown
        media = {}
        with tempfile.TemporaryDirectory() as tmp:
            checkout = Path(tmp)
            (checkout / MILOVI_FEED_INDEX_PATH.parent).mkdir(parents=True)
            (checkout / MILOVI_FEED_INDEX_PATH).write_text(json.dumps(index), encoding="utf-8")
            for pid in index["entries"]:
                paths = exact_paths(pid)
                ledger = _read_optional_json_from_ref(root, tip, paths["ledger"])
                release = load_release(root / paths["release"])
                if not ledger or ledger["release_digest"] != release.digest:
                    return unknown
                if pid in published and datetime.fromisoformat(ledger["entries"][pid]["published_at_utc"]) > now:
                    return unknown
                (checkout / paths["ledger"]).write_text(json.dumps(ledger), encoding="utf-8")
                media[pid] = release.items[0].payload
            rows = videos.reviewed_items()
            video_ids = [row["publication_id"] for row in rows]
            missed = videos.missed_delivery_windows(now, rows, checkout=checkout)
            school_ids = [pid for _, pid, _ in school.RELEASES]
            audit = school.audit_expired(now, checkout=checkout)
        suppressed = audit["suppressed_early_duplicate"]
        groups = {}
        for key, ids, elapsed, duplicates in (
            ("milovi_muted15", video_ids, missed, []),
            ("milovi_school", school_ids, audit["missed_windows"], suppressed),
        ):
            verified = [pid for pid in ids if pid in published]
            waiting = [pid for pid in ids if pid in pending]
            if len(ids) != len(verified) + len(waiting) or set(waiting) != set(elapsed + duplicates):
                return unknown
            groups[key] = dict(
                source_status="complete",
                execution_status="editorial_hold",
                runtime_status="feed_subset",
                entry_count=len(ids),
                published=len(verified),
                pending=len(waiting),
                skipped=0,
                blocked=0,
                ambiguous=0,
                unknown=0,
                pending_window_status="expired" if waiting else "none",
                pending_ids=waiting,
                verified_ids=verified,
                missed_windows=elapsed,
                suppressed_early_duplicate=duplicates,
            )
        overlaps = {}
        for pid in sorted(pending):
            for other, mid in published.items():
                if media[pid].media_sha256 == media[other].media_sha256:
                    if media[pid].media_byte_size != media[other].media_byte_size:
                        return unknown
                    overlaps.setdefault(pid, []).append(
                        dict(
                            publication_id=other,
                            message_id=mid,
                            media_sha256=media[pid].media_sha256,
                            same_caption=media[pid].caption == media[other].caption,
                            next_action="reconcile_first_no_replay",
                        )
                    )
        if videos.EXACT_FIRST in pending and not any(
            m["message_id"] == 30 for m in overlaps.get(videos.EXACT_FIRST, [])
        ):
            return unknown
        if not set(suppressed) <= overlaps.keys():
            return unknown
        return dict(
            status="complete",
            execution_authorized=False,
            observed_at=now.isoformat(),
            lanes=groups,
            media_overlaps=overlaps,
            editorial_blockers={r["publication_id"]: r["editorial_blockers"] for r in rows if r["editorial_blockers"]},
            outside_subset_pending_ids=sorted(pending - set(video_ids) - set(school_ids)),
        )
    except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError, OverflowError):
        return unknown


def _milovi_inventory(root: Path, ref: str) -> set[str] | None:
    # An index cannot prove its own completeness. Read the sibling blobs at the same ref.
    try:
        data = subprocess.check_output(
            [
                "git",
                "-C",
                str(root),
                "ls-tree",
                "-z",
                "--end-of-options",
                f"{ref}:{MILOVI_FEED_INDEX_PATH.parent.as_posix()}",
            ],
            stderr=subprocess.PIPE,
        )
        recorded = set()
        for row in data.split(b"\0"):
            if not row:
                continue
            meta, name = row.decode("utf-8").split("\t", 1)
            if name.startswith("milovi-feed-") and name.endswith(".json"):
                if not meta.startswith(("100644 blob ", "100755 blob ")):
                    return None
                recorded.add(name[:-5])
        return recorded
    except (subprocess.CalledProcessError, OSError, ValueError):
        return None


def _milovi_receipts(root: Path, ref: str, entries: dict[str, Any]) -> dict[str, Any]:
    from video_channel_manager.milovi_telegram_feed import (
        MiloviFeedIndexEntry,
        exact_paths,
        verify_index_receipt,
        PENDING_NULL_ATTEMPT_FIELDS,
    )
    from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue
    from video_channel_manager.telegram_multichannel_state import GenericPublicationLedger

    result: dict[str, Any] = {}
    for pid, raw in entries.items():
        try:
            paths = exact_paths(pid)
            existing = MiloviFeedIndexEntry.model_validate(raw)
            ledger_doc = _read_optional_json_from_ref(root, ref, paths["ledger"])
            release = GenericReleaseQueue.model_validate(_read_optional_json_from_ref(root, "HEAD", paths["release"]))
            ledger = GenericPublicationLedger.model_validate(ledger_doc)
            verify_index_receipt(existing, release, ledger)
            entry = ledger_doc["entries"][pid]
            if entry.get("state") == "pending" and any(field not in entry for field in PENDING_NULL_ATTEMPT_FIELDS):
                raise ValueError("missing provenance")
            if entry.get("state") == "published" and (
                type(raw.get("message_id")) is not int
                or type(entry.get("actual_chat_id")) is not int
                or entry["actual_chat_id"] != release.chat_id
                or type(entry.get("bot_id")) is not int
                or entry["bot_id"] != release.bot_id
            ):
                raise ValueError("invalid target")
            result[pid] = {**entry, "scheduled_at": release.items[0].scheduled_at.isoformat()}
        except (ValueError, KeyError, TypeError):
            result[pid] = None
    return result


def _lane_summary(
    root: Path,
    ref: str,
    path: Path,
    *,
    project: str,
    channel: str,
    schema: str,
    version: int = 1,
    retirement: dict[str, Any] | None = None,
    observed_at: datetime | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    try:
        doc = _read_optional_json_from_ref(root, ref, path)
    except ValueError:
        return _unavailable_lane("invalid_json")
    if doc is None:
        return _unavailable_lane("unavailable")
    entries = doc.get("entries")
    if (
        doc.get("schema_name") != schema
        or type(doc.get("schema_version")) is not int
        or doc["schema_version"] != version
        or doc.get("project_key") != project
        or doc.get("channel_username") != channel
        or not isinstance(entries, dict)
    ):
        return _unavailable_lane("invalid_schema_or_binding")
    retired_publication_ids: frozenset[str] = frozenset()
    if retirement is not None:
        try:
            retired_publication_ids = frozenset({_research_retirement(doc, retirement)})
        except ValueError:
            pass
    if path == MILOVI_FEED_INDEX_PATH:
        recorded = _milovi_inventory(root, ref)
        entries = _milovi_receipts(root, ref, entries)
        if recorded is not None:
            for pid in recorded - entries.keys():
                entries[pid] = None
    stats = _summarize_entries_dict(
        entries,
        channel=channel,
        retired_publication_ids=retired_publication_ids,
        archival_day=today if path == HISTORICAL_LEDGER_PATH and channel == "@lordchrist" else None,
    )
    if path == MILOVI_FEED_INDEX_PATH:
        if recorded is None:
            stats["source_status"] = "inventory_unavailable"
        for pid, entry in entries.items():
            if entry is None:
                stats["diagnostics"][pid] = "unbound_feed_index_or_ledger"
    stats["queue_digest"] = doc.get("queue_digest") or doc.get("release_digest") or doc.get("release_sha256")
    stats["release_id"] = doc.get("release_id")
    if path in (QUOTE_V6_LEDGER_PATH, SVODKA_RICH_SUCCESSOR_V4_LEDGER_PATH):
        # Counts from a ledger alone cannot prove complete release coverage.
        stats["runtime_status"] = "ledger_only"
    if retirement is not None:
        if retired_publication_ids:
            stats["execution_status"] = "retired_no_replay"
        else:
            stats["retirement_source_status"] = "invalid_schema_or_binding"
    if path in _RUNTIME:
        _bound_schedule(root, path, doc, stats, observed_at=observed_at)
    if today is not None:
        if path == MILOVI_FEED_INDEX_PATH and stats["source_status"] == "complete":
            # Paired release/index/ledger only; an elapsed date does not lift the feed hold.
            stats["review_days"] = {
                pid: (today - day).days
                for pid in stats["pending_ids"]
                if (day := datetime.fromisoformat(entries[pid]["scheduled_at"]).astimezone(MOSCOW).date()) < today
            }
        if stats.get("runtime_status") == "bound":
            # Day-level backlog: today's exact expiry is handled by the clock-based observer.
            stats["review_days"] = {
                pid: max(0, (today - date.fromisoformat(slot["deadline"][:10])).days)
                for pid, slot in stats["slots"].items()
                if pid not in stats["pending_ids"] or slot["deadline"][:10] < today.isoformat()
            }
        stats["pending_window_status"] = _pending_window_status(stats, today)
        if path in (SHORTS_V1_LEDGER_PATH, SHORTS_V2_LEDGER_PATH) and stats["pending_window_status"] == "expired":
            stats["execution_status"] = "windows_elapsed"
    return stats


_GENERIC_SCHEMA = "video-channel-manager.telegram-generic-publication-ledger"
_QUOTE_SCHEMA = "video-channel-manager.telegram-publication-ledger"
_BATCH_SCHEMA = "video-channel-manager.telegram-quote-batch-ledger"
_CHANNEL_LANES = (
    *((f"quote_v{n}", batch_path(n, "publication-ledger"), _BATCH_SCHEMA, 1) for n in BATCH_VERSIONS),
    *((f"quiz_s{n:02}", p, _GENERIC_SCHEMA, 1) for n, p in QUIZ_FUTURE_PATHS.items()),
    *(
        (
            key,
            HISTORICAL_LEDGER_PATH.with_name(f"publication-ledger-{suffix}-2027.json"),
            "video-channel-manager.telegram-historical-production-ledger",
            1,
        )
        for key, suffix in (
            ("historical_christmas", "christmas"),
            ("historical_archival_next", "archival-successor"),
            ("historical_christmas_next", "christmas-successor"),
        )
    ),
    ("quote_v6", QUOTE_V6_LEDGER_PATH, _QUOTE_SCHEMA, 3),
    ("quiz_s03", QUIZ_S03_LEDGER_PATH, _GENERIC_SCHEMA, 1),
    ("quiz_s04", QUIZ_S04_LEDGER_PATH, _GENERIC_SCHEMA, 1),
    ("historical", HISTORICAL_LEDGER_PATH, "video-channel-manager.telegram-historical-production-ledger", 1),
    ("shorts_v1", SHORTS_V1_LEDGER_PATH, _GENERIC_SCHEMA, 1),
    ("shorts_v2", SHORTS_V2_LEDGER_PATH, _GENERIC_SCHEMA, 1),
    ("successor_depth_v3", SUCCESSOR_DEPTH_V3_LEDGER_PATH, _QUOTE_SCHEMA, 3),
    ("research_v2", RESEARCH_V2_LEDGER_PATH, _GENERIC_SCHEMA, 1),
)


def _quote_lanes(root: Path, ref: str, today: date) -> dict[str, Any]:
    def read(path: Path) -> bytes:
        return subprocess.check_output(
            ["git", "show", f"{ref}:{path.as_posix()}"], cwd=root, stderr=subprocess.PIPE, timeout=10
        )

    try:
        raw = subprocess.check_output(
            ["git", "ls-tree", "-z", ref, "--", f"{DIRECTORY.as_posix()}/"],
            cwd=root,
            stderr=subprocess.PIPE,
            timeout=10,
        )
        files = set()
        for row in raw.decode().split("\0"):
            if not row:
                continue
            mode, name = row.split("\t", 1)
            if Path(name).name.startswith("quote-"):
                if not mode.startswith("100644 blob "):
                    raise ValueError("unexpected quote file type")
                files.add(Path(name))
        snapshots = quote_snapshots(root, files, read)
    except (ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError):
        return {f"quote_v{n}": _unavailable_lane("quote_chain_unresolved") for n in BATCH_VERSIONS}
    lanes = {f"quote_v{n}": _unavailable_lane("not_activated") for n in BATCH_VERSIONS}
    for snap in snapshots:
        windows = snap.windows()
        slots = {
            pid: {"scheduled_at": start.isoformat(), "deadline": end.isoformat()}
            for pid, (start, end) in windows.items()
        }
        if snap.ledger is None:
            stats = _unavailable_lane("activation_without_ledger")
            stats["planned_count"] = len(slots)
        else:
            entries = snap.ledger.model_dump(mode="json")["entries"]
            stats = _summarize_entries_dict(entries, channel="@lordchrist")
            stats["entries"] = entries
            stats["runtime_status"] = "bound"
            days = [slots[pid]["scheduled_at"][:10] for pid in stats["pending_ids"]]
            stats["pending_schedule"] = {
                "dated": len(days),
                "undated": 0,
                "earliest": min(days, default=None),
                "latest": max(days, default=None),
            }
            stats["pending_window_status"] = _pending_window_status(stats, today)
        stats.update(
            release_id=snap.queue.release_id,
            queue_digest=snap.queue.digest,
            activation_status=snap.activation_source,
            slots=slots,
        )
        lanes[f"quote_v{snap.version}"] = stats
    return lanes


def summarize_channel_lanes(
    root: Path, ref: str, *, today: date | None = None, observed_at: datetime | None = None
) -> dict[str, Any]:
    """Every expected lane is represented, even if its evidence cannot be read."""
    retirement_status = "complete"
    try:
        retirement_doc = _read_optional_json_from_ref(root, ref, RESEARCH_V2_RETIREMENT_PATH)
    except ValueError:
        retirement_doc = None
        retirement_status = "invalid_json"
    if retirement_doc is None and retirement_status == "complete":
        retirement_status = "unavailable"

    lanes = _quote_lanes(root, ref, today or datetime.now(MOSCOW).date())
    for lane_name, rel_path, schema, version in _CHANNEL_LANES:
        if schema == _BATCH_SCHEMA:
            continue
        stats = _lane_summary(
            root,
            ref,
            rel_path,
            project="lord-god-strength",
            channel="@lordchrist",
            schema=schema,
            version=version,
            retirement=retirement_doc if lane_name == "research_v2" else None,
            observed_at=observed_at,
            today=today,
        )
        if lane_name.startswith("historical") and stats["source_status"] == "complete":
            stats["runtime_status"] = "ledger_only"
        if lane_name == "research_v2":
            stats.setdefault("retirement_source_status", retirement_status)
        if lane_name == "successor_depth_v3":
            stats.update(_successor_depth_v3_lifecycle(root))
        lanes[lane_name] = stats
    return lanes


_SVODKA_LANES = (
    ("pilot", SVODKA_PILOT_LEDGER_PATH),
    ("august_tail", SVODKA_TAIL_LEDGER_PATH),
    ("new_year", SVODKA_NY_LEDGER_PATH),
    ("rich_v1", SVODKA_RICH_PRODUCTION_LEDGER_PATH),
    ("rich_v2", SVODKA_RICH_SUCCESSOR_LEDGER_PATH),
    ("rich_v3", SVODKA_RICH_SUCCESSOR_V3_LEDGER_PATH),
    ("rich_v4", SVODKA_RICH_SUCCESSOR_V4_LEDGER_PATH),
)


# Fixed historical releases, in predecessor order. No runtime path is taken from state.
_SVODKA_RICH_DIR = SVODKA_PILOT_LEDGER_PATH.parent / "rich-v1"
_RICH_RELEASES = {
    "rich_v1": ("production-release", "rich-dispatches"),
    "rich_v2": ("successor-release", "rich-successor-dispatches"),
    "rich_v3": ("successor-v3-finalizer", "rich-successor-v3-dispatches"),
    "rich_v4": ("successor-v4-cdn-finalizer", "rich-successor-v4-dispatches"),
}


# The historical denominator must not shrink when both a ledger and its release change.
_RICH_DIGESTS = {
    "rich_v1": "sha256:ca7a4047c4808c5800022aebd2a9e8334ad0751197a121aa1c54d707d36b7b9c",
    "rich_v2": "sha256:4a76be3fd8c5ba492ba39a9b2f04c9237e7795768cc269cb048225a7e634763b",
    "rich_v3": "sha256:4d92af8029b5a25c392376c6eac9e2dd4676ae0e0dabfd82ab3fdcda01f2b029",
    "rich_v4": "sha256:67bdf422b9f205484a4b5642373989448ca397124b89394009b333b472791ace",
}


def _svodka_blobs(root: Path, ref: str, directory: Path) -> dict[str, str]:
    data = subprocess.check_output(
        ["git", "-C", str(root), "ls-tree", "-rz", ref, "--", directory.as_posix()], stderr=subprocess.PIPE, timeout=15
    )
    blobs = {}
    for line in data.decode().split("\0"):
        if line:
            meta, path = line.split("\t", 1)
            if meta.startswith(("100644 blob ", "100755 blob ")):
                blobs[path] = meta.split()[-1]
    return blobs


def _svodka_attempt(
    root: Path,
    tip: str,
    ledger: dict[str, Any],
    entry: dict[str, Any],
    folder: Path,
    blobs: dict[str, str],
    code: dict[str, str],
) -> dict[str, Any]:
    run, attempt = entry["workflow_run_id"], entry["workflow_run_attempt"]
    if not all(re.fullmatch("[1-9][0-9]*", s) for s in (run, attempt)):
        raise ValueError("invalid run")
    base = folder / f"{run}-{attempt}"
    intent = _read_optional_json_from_ref(root, tip, base / "intent.json")
    outcome = _read_optional_json_from_ref(root, tip, base / "outcome.json")
    if (
        not intent
        or not outcome
        or any(
            intent[k] != entry[k]
            for k in ("publication_id", "document_sha256", "workflow_run_id", "workflow_run_attempt", "dispatch_mode")
        )
        or intent["release_sha256"] != ledger["release_sha256"]
        or any(intent[k] != outcome[k] for k in ("publication_id", "document_sha256", "target_proof_sha256"))
        or not re.fullmatch("sha256:[a-f0-9]{64}", entry["document_sha256"])
        or not re.fullmatch("sha256:[a-f0-9]{64}", intent["target_proof_sha256"])
    ):
        raise ValueError("unbound attempt")
    mid = outcome["observed_message_id"]
    if (
        outcome["expected_chat_id"] != -1003527567039
        or outcome["channel_username"] != "@deep_info_life"
        or outcome["exact_target_binding_verified"] is not True
        or outcome["automatic_retry_allowed"] is not False
        or (
            mid is not None
            and (
                not _positive_int(mid)
                or outcome["observed_chat_id"] != -1003527567039
                or outcome["observed_chat_username"] != "deep_info_life"
            )
        )
    ):
        raise ValueError("unbound target")
    effect = entry["provider_effect"]
    proof = "outcome"
    if effect == "verified":
        if (
            entry["state"] != "published"
            or not _positive_int(entry["message_id"])
            or mid != entry["message_id"]
            or entry["message_url"] != f"https://t.me/deep_info_life/{mid}"
            or entry["error"] is not None
        ):
            raise ValueError("invalid receipt")
        if outcome["provider_effect"] == "may_exist":
            # The only reviewed normalization exception. Bind both authorizing and archived evidence.
            if (
                mid != 28
                or run != "32147454449"
                or attempt != "1"
                or code[(_SVODKA_RICH_DIR / "reconcile-message-28.json").as_posix()]
                != "46b0cd010cdc094e35f0bdb7a3199bab6416d42c"
                or blobs[(base / "reconciliation.json").as_posix()] != "2d6ef5220d94e12ff031698dd404e92358203d0e"
                or blobs[(base / "intent.json").as_posix()] != "c644b71a6f59a2faf761d6cd914eb737099a3a3f"
                or blobs[(base / "outcome.json").as_posix()] != "a1641011b80eb6b709cbaa00ff065ce8895925d5"
            ):
                raise ValueError("unbound reconciliation")
            proof = "archived_reconciliation"
        elif (
            outcome["provider_effect"] != "verified"
            or outcome["message_id"] != mid
            or outcome["message_url"] != entry["message_url"]
        ):
            raise ValueError("contradictory receipt")
    elif effect == "confirmed_absent":
        if (
            entry["state"] != "failed_no_effect"
            or outcome["provider_effect"] != effect
            or mid is not None
            or entry["message_id"] is not None
            or entry["message_url"] is not None
            or outcome["message_id"] is not None
            or outcome["message_url"] is not None
            or entry["error"] != outcome["error"]
        ):
            raise ValueError("contradictory absence")
    elif effect != "may_exist" or outcome["provider_effect"] != effect:
        raise ValueError("unknown transition")
    return {
        "run": f"{run}/{attempt}",
        "observed_message_id": mid,
        "outcome_effect": outcome["provider_effect"],
        "proof": proof,
    }


def _svodka_lineage(root: Path, tip: str, today: date) -> dict[str, Any]:
    """Group the four rich ledgers by source, not by queue head. Never infer cancellation."""
    review: dict[str, Any] = {"status": "reconcile_first", "execution_authorized": False, "items": []}
    try:
        code = _svodka_blobs(root, "HEAD", _SVODKA_RICH_DIR)
        directory = SVODKA_PILOT_LEDGER_PATH.parent
        blobs = _svodka_blobs(root, tip, directory)
        ledgers = {}
        cards = {}
        attempts = set()
        messages = set()
        if {p for p in blobs if Path(p).name.startswith("rich-") and p.endswith("-ledger.json")} != {
            path.as_posix() for lane, path in _SVODKA_LANES if lane in _RICH_RELEASES
        }:
            return review
        for lane, (stem, dispatches) in _RICH_RELEASES.items():
            review["check_locus"] = lane
            release = _read_optional_json_from_ref(root, "HEAD", _SVODKA_RICH_DIR / f"{stem}-2026-08.json")
            ledger = _read_optional_json_from_ref(root, tip, dict(_SVODKA_LANES)[lane])
            canonical = json.dumps(release, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
            if (
                not release
                or not ledger
                or ledger["release_sha256"] != _RICH_DIGESTS[lane]
                or ledger["release_sha256"] != "sha256:" + hashlib.sha256(canonical).hexdigest()
                or ledger["schema_name"] != "video-channel-manager.svodka-rich-production-ledger"
                or type(ledger["schema_version"]) is not int
                or ledger["schema_version"] != 1
                or release["chat_id"] != -1003527567039
                or release["state_branch"] != "state/svodka-telegram"
                or release["project_key"] != "svodka"
                or release["channel_username"] != "@deep_info_life"
                or any(ledger[k] != release[k] for k in ("release_id", "project_key", "channel_username"))
            ):
                return review
            entries = ledger["entries"]
            if (
                not entries
                or len(entries) != len(release["items"])
                or entries.keys() != {item["publication_id"] for item in release["items"]}
            ):
                return review
            ledgers[lane] = ledger
            for predecessor, key in [
                ("rich_v2", "verified_predecessor_canary"),
                ("rich_v3", "confirmed_absent_predecessor"),
            ]:
                if lane == "rich_v4" or (lane == "rich_v3" and predecessor == "rich_v2"):
                    req = release[key]
                    prior = ledgers[predecessor]
                    row = prior["entries"][req["publication_id"]]
                    if req["release_id"] != prior["release_id"] or any(
                        row[k.removeprefix("required_")] != v for k, v in req.items() if k != "release_id"
                    ):
                        return review
            for item in release["items"]:
                pid = item["publication_id"]
                review["check_locus"] = f"{lane}:{pid}"
                entry = entries[pid]
                article = item["article"]
                blob = article["git_blob_sha"]
                if (
                    entry["publication_id"] != pid
                    or entry["scheduled_at"] != item["scheduled_at"]
                    or article["path"] != (_SVODKA_RICH_DIR / "articles" / f"{pid}.json").as_posix()
                    or code[article["path"]] != blob
                ):
                    return review
                card = cards.setdefault(pid, {"publication_id": pid, "article_blob": blob, "history": []})
                if card["article_blob"] != blob:
                    return review
                step = {
                    "lane": lane,
                    "state": entry["state"],
                    "provider_effect": entry["provider_effect"],
                    "scheduled_at": item["scheduled_at"],
                }
                if entry["state"] == "pending":
                    clean = {
                        "publication_id": pid,
                        "scheduled_at": item["scheduled_at"],
                        "state": "pending",
                        "provider_effect": "impossible",
                        "dispatch_mode": None,
                        "workflow_run_id": None,
                        "workflow_run_attempt": None,
                        "document_sha256": None,
                        "message_id": None,
                        "message_url": None,
                        "error": None,
                    }
                    if entry != clean:
                        return review
                else:
                    step.update(_svodka_attempt(root, tip, ledger, entry, directory / dispatches, blobs, code))
                    base = directory / dispatches / step["run"].replace("/", "-")
                    if (base / "intent.json").as_posix() in attempts:
                        return review
                    attempts.update((base / name).as_posix() for name in ("intent.json", "outcome.json"))
                    if (mid := step["observed_message_id"]) is not None:
                        if mid in messages:
                            return review
                        messages.add(mid)
                card["history"].append(step)
        review["check_locus"] = "dispatch_inventory"
        if attempts != {
            p for p in blobs if "-dispatches/" in p and Path(p).name in {"intent.json", "outcome.json"}
        } or len({c["article_blob"] for c in cards.values()}) != len(cards):
            return review
        for card in cards.values():
            history = card["history"]
            first = datetime.fromisoformat(history[0]["scheduled_at"]).astimezone(MOSCOW)
            card["days_since_first_slot"] = (today - first.date()).days
            effects = [s["provider_effect"] for s in history]
            if "may_exist" in effects or effects.count("verified") > 1:
                action = "reconcile_first"
            elif "verified" in effects:
                action = "review_verified_overlap_no_replay"
            elif all(e == "impossible" for e in effects) and first.date() < today:
                action = "review_elapsed_pending"
            else:
                action = "review_on_hold"
            card["next_action"] = action
        del review["check_locus"]
        review.update(
            status="complete",
            items=list(cards.values()),
            counts=dict(Counter(c["next_action"] for c in cards.values())),
        )
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, AttributeError, TypeError, OverflowError):
        pass
    return review


def summarize_external_channels(
    root: Path,
    *,
    milovi_ref: str | None = None,
    svodka_ref: str | None = None,
    today: date | None = None,
) -> dict[str, Any] | None:
    """Summarize independent requested channels without silently dropping evidence."""
    channels: dict[str, Any] = {}
    if milovi_ref:
        channels["milovi_cake"] = {
            "channel_username": "@MiloviCake",
            "state_ref": milovi_ref,
            "feed_index": _lane_summary(
                root,
                milovi_ref,
                MILOVI_FEED_INDEX_PATH,
                project="milovi-cake",
                channel="@MiloviCake",
                schema="video-channel-manager.milovi-telegram-feed-index",
                today=today,
            ),
        }
    if svodka_ref:
        svodka_lanes: dict[str, Any] = {}
        for lane_name, rel_path in _SVODKA_LANES:
            schema = (
                "video-channel-manager.telegram-generic-publication-ledger"
                if lane_name in {"pilot", "august_tail"}
                else "video-channel-manager.svodka-new-year-ledger"
                if lane_name == "new_year"
                else "video-channel-manager.svodka-rich-production-ledger"
            )
            svodka_lanes[lane_name] = _lane_summary(
                root,
                svodka_ref,
                rel_path,
                project="svodka",
                channel="@deep_info_life",
                schema=schema,
                today=today,
            )
        for name in ("august_tail", "new_year"):
            stats = svodka_lanes[name]
            if stats["source_status"] == "complete":
                stats["runtime_status"] = "ledger_only"
                try:
                    if name == "new_year":
                        from video_channel_manager.svodka_new_year import load_release, release_digest

                        release = load_release(
                            root / "content/telegram/svodka/new-year-2027/release-svodka-new-year-2027.json", root
                        )
                        doc = _read_optional_json_from_ref(root, svodka_ref, SVODKA_NY_LEDGER_PATH)
                        if (
                            not doc
                            or stats["queue_digest"] != release_digest(release)
                            or stats["release_id"] != release["release_id"]
                            or [(k, v["scheduled_at"]) for k, v in doc["entries"].items()]
                            != [(i["publication_id"], i["scheduled_at"]) for i in release["items"]]
                        ):
                            raise ValueError("wrong new year ledger")
                        stats["runtime_status"] = "bound"
                    else:
                        approval = _read_optional_json_from_ref(
                            root, "HEAD", Path("content/telegram/svodka/august-tail/release-approval.json")
                        )
                        if (
                            not approval
                            or stats["queue_digest"] != approval["approved_release_sha256"]
                            or stats["release_id"] != approval["release_id"]
                        ):
                            raise ValueError("wrong august ledger")
                except (ValueError, KeyError, OSError, TypeError):
                    stats["runtime_status"] = "unresolved"
        # Same target + ID is a reconciliation lead, not proof of identical content.
        overlaps: dict[str, Any] = {}
        for lane, stats in svodka_lanes.items():
            for pid in dict.fromkeys(
                stats.get("pending_ids", []) + stats.get("review_ids", []) + stats.get("unknown_ids", [])
            ):
                other_messages = {
                    name: other["published_messages"][pid]
                    for name, other in svodka_lanes.items()
                    if pid in other.get("published_messages", {})
                }
                if other_messages:
                    overlap = overlaps.setdefault(pid, {"pending_lanes": [], "verified_messages": other_messages})
                    bucket = "pending_lanes" if pid in stats.get("pending_ids", []) else "reconcile_lanes"
                    overlap.setdefault(bucket, []).append(lane)
        channels["svodka"] = {
            "cross_release_review": overlaps,
            "inventory_complete": all(lane["source_status"] == "complete" for lane in svodka_lanes.values()),
            "channel_username": "@deep_info_life",
            "state_ref": svodka_ref,
            "lanes": svodka_lanes,
        }
    return channels or None


def _instagram_lane(root: Path, *, today: date) -> dict[str, Any]:
    """Local inventory, not live provider receipts. Never use paths supplied by registry data."""
    target = root / INSTAGRAM_REELS_QUEUE_PATH
    if not target.is_file():
        return _unavailable_lane("queue_absent")
    try:
        doc = json.loads(target.read_bytes(), object_pairs_hook=_unique_json_object)
    except (OSError, ValueError):
        return _unavailable_lane("invalid_json")
    if (
        not isinstance(doc, dict)
        or doc.get("schema_name") != "video-manager.instagram-daily-reels-queue"
        or type(doc.get("schema_version")) is not int
        or doc["schema_version"] != 1
        or not isinstance(doc.get("items"), list)
    ):
        return _unavailable_lane("invalid_schema_or_binding")
    if (
        doc.get("project_key") != "legendary-poet"
        or doc.get("account_id") != "17841435926122104"
        or type(doc.get("item_count")) is not int
        or doc.get("item_count") != len(doc["items"])
    ):
        return _unavailable_lane("invalid_schema_or_binding")
    allowed = ("published", "ready", "rights_review")
    counts: Counter[str] = Counter()
    dates = []
    for item in doc["items"]:
        if not isinstance(item, dict) or item.get("status") not in allowed:
            return _unavailable_lane("invalid_entries")
        counts[item["status"]] += 1
        if item["status"] == "ready" and item.get("scheduled_at") is not None:
            scheduled = _published_date(item["scheduled_at"])
            if scheduled is None:
                return _unavailable_lane("invalid_entries")
            dates.append(scheduled)
    if any(doc.get(f"{key}_count") != counts[key] for key in allowed):
        return _unavailable_lane("invalid_entries")
    pending = counts["ready"]
    stats = {
        "source_status": "complete",
        "published": counts["published"],
        "pending": pending,
        "unknown": 0,
        "ambiguous": 0,
        "skipped": 0,
        "blocked": counts["rights_review"],
        "pending_schedule": {
            "dated": len(dates),
            "undated": pending - len(dates),
            "earliest": min(dates, default=None),
            "latest": max(dates, default=None),
        },
    }
    stats["pending_window_status"] = _pending_window_status(stats, today)
    return stats


def _article_window(total: int, overdue: int) -> str:
    if not total:
        return "none"
    if overdue == total:
        return "expired"
    return "mixed" if overdue else "open"


def build_lifecycle_view(repo_root: Path, plan: dict[str, Any], *, today: date) -> dict[str, Any]:
    """Join the reviewed inventory to the same snapshot; never schedule from a declaration."""
    try:
        registry = load_registry(repo_root)
    except (QueueLifecycleError, OSError, UnicodeError):
        return {"source_status": "unavailable", "detail": "missing or invalid lifecycle registry", "queues": []}
    observed = dict(plan.get("channel_lanes") or {})
    quiz = observed.get("quiz_s04", {})
    if quiz.get("skip_history", {}).get("status") == "reconcile_first":
        observed["quiz_s04"] = {**quiz, "runtime_status": "unresolved"}
    external = plan.get("external_channels") or {}
    if "hymnsforgod" in external:
        observed["hymns_christmas"] = external["hymnsforgod"]
    if "feed_index" in external.get("milovi_cake", {}):
        observed["milovi_feed"] = external["milovi_cake"]["feed_index"]
        subsets = external["milovi_cake"].get("subset_review", {})
        for key in _MILOVI_SUBSETS:
            observed[key] = subsets.get("lanes", {}).get(key, _unavailable_lane("reconcile_first"))
    svodka = external.get("svodka", {})
    observed.update(svodka.get("lanes", {}))
    if svodka.get("rich_lineage", {}).get("status") == "reconcile_first" and "rich_v4" in observed:
        observed["rich_v4"] = {**observed["rich_v4"], "runtime_status": "unresolved"}
    observed["legendary-poet-instagram-reels"] = _instagram_lane(repo_root, today=today)
    # VK's generated drafts and caller-supplied YouTube plans are not durable receipts.
    observed["lord-god-vk-postponed-wave"] = _unavailable_lane("unavailable")
    observed["lord-god-youtube-release"] = _unavailable_lane("unavailable")

    # The two article views share a ledger, not a denominator. Keep the calendar
    # group out of ordinary receipts; its missing approvals are not fresh claims.
    counts = plan["counts"]
    source = "unavailable" if plan["ledger_source"] == "absent" else "complete"
    pending = counts["overdue"] + counts["upcoming"] + counts["undated"]
    verified = [r for r in plan["published"] if r.get("calendar_version") == 4]
    ordinary_receipts = counts["published"] - len(verified)
    observed["telegraph_v1"] = {
        "source_status": source,
        "published": ordinary_receipts,
        "pending": pending,
        "unknown": sum(r.get("receipt_status") == "ambiguous" for r in plan["ledger_only"]),
        "ambiguous": counts["needs_reconciliation"],
        "skipped": 0,
        "blocked": 0,
        "entry_count": pending + ordinary_receipts,
        "runtime_status": "calendar_owned" if counts["calendar_owned"] else "historical_receipts",
        "pending_window_status": _article_window(pending, counts["overdue"]),
    }
    calendar = [r for r in plan["calendar_owned"] if r.get("calendar_version") != 4]
    live = [r for r in plan["calendar_owned"] if r.get("calendar_version") == 4]
    if live or verified:
        observed["charnock_recovery_v4"] = {
            "source_status": source if len(live) + len(verified) == 6 else "incomplete",
            "entry_count": len(live) + len(verified),
            "published": len(verified),
            "pending": len(live),
            "unknown": sum(r["receipt_status"] == "ambiguous" for r in live),
            "ambiguous": sum(r["receipt_status"] != "unclaimed" for r in live),
            "skipped": 0,
            "blocked": sum(
                bool(set(r["proposal_blockers"]) - {"v4_calendar_owned_no_automatic_reschedule"}) for r in live
            ),
            "runtime_status": "calendar_owned",
            "pending_window_status": _article_window(
                len(live), sum(bool(r.get("calendar_overdue_days")) for r in live)
            ),
        }

    observed["charnock_recovery_v3"] = {
        "source_status": source,
        "published": 0,
        "pending": len(calendar),
        "unknown": len(plan["expired_v3_review"]["reconcile"]),
        "ambiguous": sum(r["receipt_status"] != "unclaimed" for r in calendar),
        "skipped": 0,
        "blocked": sum(bool(r["proposal_blockers"]) for r in calendar),
        "pending_window_status": _article_window(len(calendar), plan["calendar_expired_counts"]["total"]),
    }
    declarations = registry.by_report_key()
    if observed.keys() - declarations.keys():
        return {"source_status": "unavailable", "detail": "unregistered report lane", "queues": []}
    # A syntactically valid registry must not relabel one Telegram source as another.
    targets = [
        (
            "@lordchrist",
            "state/lordchrist-telegram",
            [(k, p) for k, p, *_ in _CHANNEL_LANES]
            + [
                ("telegraph_v1", LEDGER_PATH),
                ("charnock_recovery_v3", LEDGER_PATH),
                ("charnock_recovery_v4", LEDGER_PATH),
            ],
        ),
        ("@hymnsforgod", "state/lordchrist-telegram", [("hymns_christmas", HYMNS_LEDGER_PATH)]),
        ("@deep_info_life", "state/svodka-telegram", _SVODKA_LANES),
        (
            "@MiloviCake",
            "state/milovi-cake-telegram",
            [(key, MILOVI_FEED_INDEX_PATH) for key in ("milovi_feed", *_MILOVI_SUBSETS)],
        ),
    ]
    for channel, state, lanes in targets:
        for key, path in lanes:
            lane = declarations.get(key)
            if not lane or (lane.channel, lane.platform, lane.ledger_path, lane.state_ref) != (
                channel,
                "telegram",
                path.as_posix(),
                state,
            ):
                return {"source_status": "unavailable", "detail": "lane binding mismatch", "queues": []}
    for n in BATCH_VERSIONS:
        declaration = declarations[f"quote_v{n}"]
        if (
            declaration.queue_id != f"lordchrist-quote-v{n}"
            or declaration.release_id != batch_release_id(n)
            or declaration.activation_path != batch_path(n, "activation").as_posix()
            or declaration.executor != ".github/workflows/lordchrist-quote-v6-publisher.yml"
            or declaration.digest_binding != "activation.queue_digest=ledger.queue_digest"
            or declaration.lifecycle != "active"
        ):
            return {"source_status": "unavailable", "detail": "quote declaration mismatch", "queues": []}
    # The index path is shared, so it cannot detect swapped subset declarations.
    if (
        declarations["milovi_feed"].queue_id,
        declarations["milovi_muted15"].queue_id,
        declarations["milovi_school"].queue_id,
    ) != ("milovi-cake-feed", "milovi-cake-muted-video", "milovi-cake-school-reading"):
        return {"source_status": "unavailable", "detail": "Milovi subset binding mismatch", "queues": []}
    statuses = evaluate_registry(registry, observed, today=today)
    review = [
        status.queue_id
        for status in statuses
        if not status.terminal
        and (
            status.consistency.startswith("drift_")
            or status.consistency == "recovery_open"
            or (status.consistency == "unmonitored" and status.report_key is not None)
            or status.blocked
            or status.skipped
            or status.pending_window_status == "expired"
        )
    ]
    return {
        "source_status": "complete",
        "as_of_date": registry.as_of_date.isoformat(),
        "observed_for": today.isoformat(),
        "registry_path": str(REGISTRY_PATH),
        "queues": [status.model_dump(mode="json") for status in statuses],
        "review_lanes": review,
        "drain_lanes": [d for status in statuses if (d := drain_state(status)) is not None],
        "lines": render_lifecycle(statuses),
    }


def load_calendar_manifest(path: Path) -> dict[str, dict[str, Any]]:
    """Read exact reviewed incident bindings, never a proposal file."""
    document = _read_json(path)
    items = document.get("items") if isinstance(document, dict) else None
    if (
        not isinstance(document, dict)
        or document.get("schema_name") != "video-channel-manager.lordchrist-charnock-2026-reissue-v1"
        or type(document.get("schema_version")) is not int
        or document.get("schema_version") != 1
        or document.get("channel") != "@lordchrist"
        or document.get("timezone") != "Europe/Moscow"
        or document.get("release_time") != "12:00"
        or "proposal_status" in document
        or not isinstance(items, list)
        or not items
    ):
        raise SystemExit(f"{path}: missing, unreviewed or invalid Charnock calendar; no safe proposal")
    result: dict[str, dict[str, Any]] = {}
    dates: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            raise SystemExit(f"{path}: invalid calendar entry")
        pid = item.get("publication_id")
        when = item.get("scheduled_on_moscow")
        blob = item.get("article_git_blob_sha")
        source = item.get("source_article_sha256")
        url = item.get("verified_telegraph_url")
        deleted = item.get("deleted_telegram_message_id")
        if (
            not isinstance(pid, str)
            or not pid
            or not isinstance(blob, str)
            or re.fullmatch(r"[0-9a-f]{40}", blob) is None
            or not isinstance(source, str)
            or re.fullmatch(r"sha256:[0-9a-f]{64}", source) is None
            or not isinstance(url, str)
            or not url.startswith("https://telegra.ph/")
            or type(deleted) is not int
            or deleted <= 0
        ):
            raise SystemExit(f"{path}: incomplete immutable calendar binding")
        _iso_date(when, field=f"{pid} calendar date")
        if pid in result or when in dates:
            raise SystemExit(f"{path}: duplicate publication or date in calendar")
        result[pid] = dict(item)
        dates.add(when)
    return result


def load_report_calendar(path: Path, root: Path, *, version: int = 4) -> dict[str, dict[str, Any]]:
    """Use current V4 slots, retaining historical #09 and the independent #13 hold."""
    calendar = load_calendar_manifest(path)
    if path.resolve() != (root / MANIFEST_PATH).resolve():
        # Explicit noncanonical manifest: historical/offline analysis only.
        return calendar
    from video_channel_manager.lordchrist_charnock_reschedule import V3_CALENDAR, load_recovery_calendar_v3

    try:
        resolved = load_recovery_calendar_v3(root, require_approved=False)
    except (OSError, ValueError, RuntimeError) as exc:
        raise SystemExit(f"{root / V3_CALENDAR}: invalid V3 calendar; no safe proposal: {exc}") from exc
    for binding in resolved:
        calendar[binding["publication_id"]] = {**binding, "report_calendar_version": 3}
    if version == 4:
        from video_channel_manager.lordchrist_charnock_reschedule import load_recovery_calendar_v4

        try:
            for binding in load_recovery_calendar_v4(root, require_approved=False):
                if not binding["scheduled_on_moscow"]:
                    raise ValueError("draft V4 schedule")
                calendar[binding["publication_id"]] = {**binding, "report_calendar_version": 4}
        except (OSError, ValueError, RuntimeError) as exc:
            raise SystemExit(f"invalid V4 calendar; no safe proposal: {exc}") from exc
    return calendar


def _published_date(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is None:
            return None
        return stamp.astimezone(MOSCOW).date().isoformat()
    except (ValueError, OverflowError):
        return None


def _positive_int(value: Any) -> bool:
    return type(value) is int and value > 0


def _ordinary_receipt_status(entry: Any, pid: str) -> tuple[str, str | None]:
    """Return evidence class, not an assertion about current public visibility."""
    if not isinstance(entry, dict) or entry.get("publication_id") != pid:
        return "ambiguous", None
    message_id = entry.get("telegram_message_id")
    url = entry.get("telegraph_url")
    published_on = _published_date(entry.get("telegram_published_at_utc"))
    if (
        not _positive_int(message_id)
        or type(entry.get("telegram_chat_id")) is not int
        or entry.get("telegram_chat_id") != LORDCHRIST_CHAT_ID
        or not isinstance(url, str)
        or not url.startswith("https://telegra.ph/")
        or published_on is None
        or "scheduled_reissue" in entry
    ):
        return "ambiguous", None
    state = entry.get("state")
    effect = entry.get("provider_effect")
    telegram_effect = entry.get("telegram_provider_effect")
    if state == "published" and effect == "verified" and telegram_effect == "verified":
        return "verified_receipt", published_on
    if not any(
        key in entry
        for key in (
            "state",
            "provider_effect",
            "telegram_provider_effect",
            "run_id",
            "run_attempt",
            "page_intent_at_utc",
            "page_attempted_at_utc",
            "telegram_intent_at_utc",
            "telegram_attempted_at_utc",
            "telegram_claimed_at_utc",
        )
    ):
        # Pre-staged legacy schema: message + exact target + page + timestamp.
        return "legacy_receipt", published_on
    return "ambiguous", None


def _calendar_receipt_status(entry: Any, calendar: dict[str, Any]) -> tuple[str, str | None]:
    """Match the durable replacement receipt to the immutable incident identity."""
    if not isinstance(entry, dict):
        return "ambiguous", None
    if (
        entry.get("publication_id") != calendar["publication_id"]
        or entry.get("state") != "published"
        or entry.get("provider_effect") != "verified"
        or type(entry.get("telegram_chat_id")) is not int
        or entry.get("telegram_chat_id") != LORDCHRIST_CHAT_ID
        or entry.get("telegram_provider_effect", "verified") != "verified"
        or not _positive_int(entry.get("telegram_message_id"))
        or entry.get("telegram_message_id") != calendar["deleted_telegram_message_id"]
        or entry.get("telegraph_url") != calendar["verified_telegraph_url"]
        or entry.get("article_sha256")
        != calendar.get("historical_source_article_sha256", calendar["source_article_sha256"])
        or (
            calendar.get("report_calendar_version") in (3, 4)
            and (
                entry.get("github_sha") != calendar["original_github_sha"]
                or entry.get("cover_sha256") != calendar["original_cover_sha256"]
            )
        )
    ):
        return "ambiguous", None
    if "scheduled_reissue" not in entry:
        return "unclaimed", None
    receipt = entry["scheduled_reissue"]
    expected = {
        "scheduled_on_moscow": calendar["scheduled_on_moscow"],
        "original_deleted_message_id": calendar["deleted_telegram_message_id"],
        "source_article_sha256": calendar["source_article_sha256"],
        "telegraph_url": calendar["verified_telegraph_url"],
    }
    if calendar.get("binding_git_blob_sha"):
        expected["binding_git_blob_sha"] = calendar["binding_git_blob_sha"]
    if (
        isinstance(receipt, dict)
        and receipt.get("state") == "verified"
        and receipt.get("provider_effect") == "verified"
        and _positive_int(receipt.get("new_message_id"))
        and _positive_int(receipt.get("original_deleted_message_id"))
        and receipt.get("new_message_id") != calendar["deleted_telegram_message_id"]
        and all(receipt.get(key) == value for key, value in expected.items())
    ):
        # Verification may occur after the send, even on a different date.
        # A missing send timestamp must not be replaced by an expected date.
        return "verified", _published_date(receipt.get("sent_at_moscow"))
    return "ambiguous", None


def _calendar_source_blockers(item: dict[str, Any], calendar: dict[str, Any], root: Path) -> list[str]:
    """Check queue/manifest/file bindings, not live page or rendered payload."""
    blockers: list[str] = []
    if calendar.get("report_calendar_version") in (3, 4):
        from video_channel_manager.lordchrist_charnock_reschedule import read_v3_source

        try:
            read_v3_source(root, calendar)
        except (OSError, RuntimeError):
            blockers.append("v3_reviewed_source_unbound")
    if item.get("scheduled_on_moscow") != calendar.get("previous_scheduled_on_moscow", calendar["scheduled_on_moscow"]):
        blockers.append("queue_calendar_date_mismatch")
    article = item.get("article")
    if not isinstance(article, dict):
        return [*blockers, "queue_article_missing"]
    queue_blob = article.get("git_blob_sha")
    if queue_blob != calendar.get("queue_article_git_blob_sha", calendar["article_git_blob_sha"]):
        blockers.append("queue_calendar_blob_mismatch")
    raw_path = article.get("path")
    if not isinstance(raw_path, str) or not raw_path:
        return [*blockers, "queue_article_path_missing"]
    root = root.resolve()
    path = (root / raw_path).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return [*blockers, "queue_article_file_unavailable"]
    try:
        data = path.read_bytes()
    except OSError:
        return [*blockers, "queue_article_file_unavailable"]
    actual = hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data).hexdigest()
    if actual != queue_blob:
        blockers.append("queue_article_file_blob_mismatch")
    return blockers


def classify(
    items: list[dict[str, Any]],
    ledger: dict[str, Any] | None,
    calendar: dict[str, dict[str, Any]],
    *,
    today: date,
    root: Path = ROOT,
    holds: frozenset[str] = EDITORIAL_HOLDS,
) -> dict[str, list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = {
        "published": [],
        "overdue": [],
        "upcoming": [],
        "undated": [],
        "calendar_owned": [],
        "needs_reconciliation": [],
        "ledger_only": [],
    }
    represented_receipt_ids: set[str] = set()
    for item in items:
        pid = item["publication_id"]
        record: dict[str, Any] = {
            "publication_id": pid,
            "status": item.get("status"),
            "scheduled_on_moscow": item.get("scheduled_on_moscow"),
            "canary": bool(item.get("is_canary")),
            "held": pid in holds,
            "proposal_blockers": [],
        }
        if record["held"]:
            record["proposal_blockers"].append("editorial_hold")
        if record["canary"]:
            record["proposal_blockers"].append("canary")
        if record["status"] != "ready":
            record["proposal_blockers"].append("queue_not_ready")
        if pid in PROPOSAL_ONLY_HOLDS:
            record["proposal_blockers"].append(PROPOSAL_ONLY_HOLDS[pid])
        if pid == REFORMATION_QUEUE_ID:
            record["historical_receipt_id"] = REFORMATION_RECEIPT_ID
            record["proposal_blockers"].append("historical_article_no_replay")
            entry = ledger.get(REFORMATION_RECEIPT_ID) if ledger is not None else None
            status, published_on = _ordinary_receipt_status(entry, REFORMATION_RECEIPT_ID)
            article = item.get("article")
            if (
                ledger is not None
                and pid not in ledger
                and isinstance(article, dict)
                and article.get("git_blob_sha") == REFORMATION_QUEUE_BLOB
                and status in {"legacy_receipt", "verified_receipt"}
                and entry["telegram_message_id"] == REFORMATION_MESSAGE_ID
                and entry["telegraph_url"] == REFORMATION_PAGE_URL
            ):
                record["receipt_status"] = status
                record["telegram_message_id"] = REFORMATION_MESSAGE_ID
                record["published_on_moscow"] = published_on
                represented_receipt_ids.add(REFORMATION_RECEIPT_ID)
                groups["published"].append(record)
            else:
                record["receipt_status"] = "unavailable" if ledger is None else "ambiguous"
                record["proposal_blockers"].append("historical_receipt_requires_reconciliation")
                groups["needs_reconciliation"].append(record)
            continue
        if pid in calendar:
            binding = calendar[pid]
            record["calendar_date"] = binding["scheduled_on_moscow"]
            record["calendar_release_approval_present"] = bool(binding.get("release_approval"))
            record["deleted_telegram_message_id"] = binding["deleted_telegram_message_id"]
            if binding.get("report_calendar_version") == 4:
                record["calendar_version"] = 4
                record["binding_git_blob_sha"] = binding["binding_git_blob_sha"]
                record["calendar_release_approval_present"] = record["status"] == "ready"
                record["proposal_blockers"].append("v4_calendar_owned_no_automatic_reschedule")
            if binding.get("report_calendar_version") == 3:
                from video_channel_manager.lordchrist_charnock_reschedule import has_v3_release_evidence

                record["calendar_release_approval_present"] = has_v3_release_evidence(binding)
                record["calendar_version"] = 3
                record["binding_git_blob_sha"] = binding["binding_git_blob_sha"]
                record["proposal_blockers"].append("v3_calendar_owned_no_automatic_reschedule")
                if not record["calendar_release_approval_present"]:
                    record["proposal_blockers"].append("v3_release_approval_missing")
            record["proposal_blockers"].extend(_calendar_source_blockers(item, binding, root))
            if ledger is None:
                status, published_on = "unavailable", None
            else:
                status, published_on = _calendar_receipt_status(ledger.get(pid), binding)
            record["receipt_status"] = status
            if status in ("unclaimed", "verified"):
                # The original was deleted, but its real publication date is
                # still relevant to a channel-wide one-article-per-day plan.
                original_date = _published_date(ledger[pid].get("telegram_published_at_utc"))  # type: ignore[index]
                record["original_published_on_moscow"] = original_date
                if original_date is None:
                    record["proposal_blockers"].append("original_publication_date_unresolved")
            if status == "verified":
                receipt = ledger[pid]["scheduled_reissue"]  # type: ignore[index]
                record["telegram_message_id"] = receipt["new_message_id"]
                record["published_on_moscow"] = published_on
                if published_on is None:
                    record["proposal_blockers"].append("publication_date_unresolved")
                groups["published"].append(record)
                continue
            if status != "unclaimed":
                record["proposal_blockers"].append(f"reissue_receipt_{status}")
            if binding["scheduled_on_moscow"] < today.isoformat():
                record["calendar_overdue_days"] = (today - date.fromisoformat(binding["scheduled_on_moscow"])).days
            groups["calendar_owned"].append(record)
            continue
        if ledger is None:
            record["receipt_status"] = "unavailable"
            record["proposal_blockers"].append("ledger_unavailable")
            groups["needs_reconciliation"].append(record)
            continue
        if pid in ledger:
            status, published_on = _ordinary_receipt_status(ledger[pid], pid)
            record["receipt_status"] = status
            if status == "ambiguous":
                record["proposal_blockers"].append("publication_receipt_ambiguous")
                groups["needs_reconciliation"].append(record)
            else:
                record["telegram_message_id"] = ledger[pid]["telegram_message_id"]
                record["published_on_moscow"] = published_on
                groups["published"].append(record)
            continue
        record["receipt_status"] = "no_ledger_entry"
        raw = item.get("scheduled_on_moscow")
        if not raw:
            groups["undated"].append(record)
        elif raw < today.isoformat():
            record["overdue_days"] = (today - date.fromisoformat(raw)).days
            groups["overdue"].append(record)
        else:
            groups["upcoming"].append(record)

    # A protected receipt can outlive its queue item. It must reserve its real
    # date without ever being turned back into a candidate for publication.
    if ledger is not None:
        if any(not isinstance(pid, str) or not pid for pid in ledger):
            raise SystemExit("ledger contains an invalid publication identity; no safe proposal")
        queue_ids = {item["publication_id"] for item in items}
        for pid in sorted(ledger.keys() - queue_ids - represented_receipt_ids):
            status, published_on = _ordinary_receipt_status(ledger[pid], pid)
            extra: dict[str, Any] = {
                "publication_id": pid,
                "receipt_status": status,
                "published_on_moscow": published_on,
            }
            if status != "ambiguous":
                extra["telegram_message_id"] = ledger[pid]["telegram_message_id"]
            groups["ledger_only"].append(extra)
    for records in groups.values():
        records.sort(
            key=lambda r: (r.get("calendar_date") or r.get("scheduled_on_moscow") or "9999", r["publication_id"])
        )
    return groups


def propose_slots(
    waiting: list[dict[str, Any]],
    *,
    start: date,
    gap_days: int,
    busy: set[date],
    horizon_days: int = 180,
) -> list[dict[str, Any]]:
    """Space from all occupied dates in both directions, not only new slots."""
    if gap_days < 1 or horizon_days < 0:
        raise SystemExit("--gap must be at least 1 day and horizon must be non-negative")
    proposal: list[dict[str, Any]] = []
    occupied = set(busy)
    cursor = start
    limit = start + timedelta(days=horizon_days)
    for item in waiting:
        if item.get("held") or item.get("canary") or item.get("proposal_blockers"):
            continue
        while cursor <= limit and any(abs((cursor - day).days) < gap_days for day in occupied):
            cursor += timedelta(days=1)
        if cursor > limit:
            break
        proposal.append(
            {
                "publication_id": item["publication_id"],
                "proposed_date": cursor.isoformat(),
                "was_scheduled_for": item.get("calendar_date") or item.get("scheduled_on_moscow") or "—",
                "source": item["source"],
            }
        )
        occupied.add(cursor)
        cursor += timedelta(days=gap_days)
    return proposal


def _quiz_recovery_review(plan: dict[str, Any]) -> dict[str, Any]:
    """Draft non-executable windows for exact pre-dispatch misses, never a second queue."""
    lanes = plan["channel_lanes"]
    quiz = lanes.get("quiz_s04", {})
    evidence = quiz.get("recovery")
    blocks: list[str] = []
    review: dict[str, Any] = {"suppressed_by": blocks, "windows": [], "execution_authorized": False}
    duplicates = quiz.get("duplicate_review", {})
    if duplicates.get("status") != "complete":
        blocks.append("quiz_s04:duplicate_inventory_unresolved")
    if duplicates.get("matches"):
        blocks.append("quiz_s04:possible_duplicate")
    history = quiz.get("skip_history", {})
    if history.get("status") != "continuous":
        blocks.append("quiz_s04:history_reconciliation_required")
    if not evidence or quiz.get("runtime_status") != "bound" or quiz.get("source_status") != "complete":
        blocks.append("quiz_s04:unbound_snapshot")
        return review
    rows = evidence["items"]
    if not rows:
        return review
    lifecycle = plan["queue_lifecycle"]
    status = next((s for s in lifecycle["queues"] if s["report_key"] == "quiz_s04"), None)
    if (
        lifecycle.get("source_status") != "complete"
        or not status
        or status["declared_lifecycle"] != "active"
        or status["consistency"] != "recovery_open"
    ):
        blocks.append("quiz_s04:lifecycle_not_ready")
    if evidence["release_digest"] != QUIZ_DIGEST or quiz.get("execution_status"):
        blocks.append("quiz_s04:release_on_hold")
    if quiz["pending"]:
        blocks.append("quiz_s04:original_calendar_pending")
    if any(row["reason"] != "expired_before_dispatch" or row["provider_effect"] != "impossible" for row in rows):
        blocks.append("quiz_s04:reconcile_first")
    ids = {row["publication_id"] for row in rows}
    if (
        quiz["published"] + quiz["skipped"] + quiz["pending"] != quiz["entry_count"]
        or ids != set(duplicates.get("original_ids", []))
        or ids != set(history.get("skip_commits", {}))
        or ids != set(quiz["expired_skips"])
        or len(ids) != quiz["skipped"]
        or len(ids) != len(rows)
    ):
        blocks.append("quiz_s04:incomplete_skip_evidence")
    for lane, stats in lanes.items():
        if lane == "quiz_s04":
            continue
        if any(
            ids.intersection(stats.get(key, ()))
            for key in ("published_messages", "pending_ids", "review_ids", "unknown_ids")
        ):
            blocks.append(f"{lane}:cross_release_review")
    # Include article drafts in addition to all historical and scheduled occupancy.
    blocks.extend(plan["proposal_suppressed_by"])
    if blocks:
        return review
    busy = {date.fromisoformat(day) for day in plan["occupied_dates_moscow"]}
    busy.update(date.fromisoformat(slot["proposed_date"]) for slot in plan["proposal"])
    last = datetime.fromisoformat(evidence["calendar_end"])
    today = date.fromisoformat(plan["generated_for"])
    start = max(date.fromisoformat(plan["proposal_start"]), today + timedelta(days=1), last.date() + timedelta(days=2))
    # Reuse the report's two-sided spacing. A smaller CLI gap cannot relax Quiz cadence.
    waiting = [{"publication_id": row["publication_id"], "source": "quiz_s04"} for row in rows]
    slots = propose_slots(waiting, start=start, gap_days=max(2, plan["gap_days"]), busy=busy)
    if len(slots) != len(rows):
        blocks.append("quiz_s04:insufficient_horizon")
        return review
    for row, slot in zip(rows, slots, strict=True):
        opens = datetime.combine(date.fromisoformat(slot["proposed_date"]), last.timetz())
        review["windows"].append(
            {
                "publication_id": row["publication_id"],
                "source_sha256": row["source_sha256"],
                "provider_payload_sha256": row["provider_payload_sha256"],
                "original_scheduled_at": row["scheduled_at"],
                "skip_commit": history["skip_commits"][row["publication_id"]],
                "state_commit": plan["state_commit"],
                "release_digest": evidence["release_digest"],
                "opens": opens.isoformat(),
                "deadline": (opens + timedelta(minutes=QUIZ_LAG_MINUTES)).isoformat(),
            }
        )
    return review


def _expired_v3_review(expired: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Triage expired slots only. Absence of a claim in this snapshot is not proof of non-delivery."""
    review: dict[str, list[str]] = {"reconcile": [], "editorial_hold": [], "unclaimed_in_snapshot": []}
    expected_blocks = {"v3_calendar_owned_no_automatic_reschedule", "v3_release_approval_missing", "editorial_hold"}
    for row in expired:
        if row.get("calendar_version") != 3:
            continue
        pid = row["publication_id"]
        if row["receipt_status"] != "unclaimed" or set(row["proposal_blockers"]) - expected_blocks:
            bucket = "reconcile"
        elif row["held"]:
            bucket = "editorial_hold"
        else:
            bucket = "unclaimed_in_snapshot"
        review[bucket].append(pid)
    return review


def build_plan(
    *,
    queue_path: Path,
    ledger_path: Path,
    manifest_path: Path,
    today: date,
    start: date,
    gap_days: int,
    ledger_entries: dict[str, Any] | None = None,
    priority: tuple[str, ...] = (),
    holds: frozenset[str] = EDITORIAL_HOLDS,
    ledger_source: str = "file",
    calendar_version: int = 4,
    repo_root: Path = ROOT,
    channel_lanes: dict[str, Any] | None = None,
    external_channels: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if gap_days < 1:
        raise SystemExit("--gap must be at least 1 day")
    if start < today:
        raise SystemExit("--start cannot be before --today")
    items = load_queue(queue_path)
    ledger = ledger_entries if ledger_entries is not None else load_ledger(ledger_path)
    if ledger_source == "absent":
        ledger = None
    elif ledger is None:
        ledger_source = "absent"
    calendar = load_report_calendar(manifest_path, repo_root, version=calendar_version)
    if set(calendar) - {item["publication_id"] for item in items}:
        raise SystemExit("calendar contains publication identities missing from the queue")
    from video_channel_manager.lordchrist_charnock_reschedule import CHARNOCK_EDITORIAL_HOLDS, article_receipt_days

    holds = holds | (CHARNOCK_EDITORIAL_HOLDS & calendar.keys())
    groups = classify(items, ledger, calendar, today=today, root=repo_root, holds=holds)

    # Reserve even held, ambiguous and already-sent dates. A local Git ref can
    # be stale: every proposal still needs a fresh protected-state recheck.
    occupied: set[date] = set()
    for records in groups.values():
        for record in records:
            for key in ("scheduled_on_moscow", "calendar_date", "published_on_moscow", "original_published_on_moscow"):
                if key == "scheduled_on_moscow" and record.get("calendar_version") in (3, 4):
                    # Historical queue date is an immutable identity, not a second active V3 reservation.
                    continue
                if record.get(key):
                    occupied.add(date.fromisoformat(record[key]))
    waiting = [{**r, "source": "queue"} for key in ("overdue", "undated") for r in groups[key]]
    waiting += [
        {**r, "source": "charnock_calendar"} for r in groups["calendar_owned"] if r.get("calendar_overdue_days")
    ]
    rank = {pid: index for index, pid in enumerate(priority)}
    waiting.sort(
        key=lambda r: (
            rank.get(r["publication_id"], len(rank)),
            r.get("calendar_date") or r.get("scheduled_on_moscow") or "9999",
            r["publication_id"],
        )
    )
    # Unknown effects or publication dates cannot establish which day is free.
    # Retain verified receipts as terminal, but stop all date suggestions until
    # those unknowns are reconciled; this is still only an advisory report.
    suppressed_by: list[str] = []
    if ledger is None:
        suppressed_by.append("ledger_unavailable")
    else:
        suppressed_by.extend(
            f"{record['publication_id']}:publication_date_unresolved"
            for record in groups["published"]
            if record.get("published_on_moscow") is None
        )
        suppressed_by.extend(
            f"{record['publication_id']}:original_publication_date_unresolved"
            for group in ("published", "calendar_owned")
            for record in groups[group]
            if "original_published_on_moscow" in record and record["original_published_on_moscow"] is None
        )
        suppressed_by.extend(
            f"{record['publication_id']}:publication_receipt_ambiguous" for record in groups["needs_reconciliation"]
        )
        suppressed_by.extend(
            f"{record['publication_id']}:reissue_receipt_ambiguous"
            for record in groups["calendar_owned"]
            if record["receipt_status"] == "ambiguous"
        )
        suppressed_by.extend(
            f"{record['publication_id']}:ledger_only_receipt_ambiguous"
            for record in groups["ledger_only"]
            if record["receipt_status"] == "ambiguous"
        )
    # The writer and planner must agree on claim days (also for ledger-only
    # entries). Never turn missing history or two claims on one ID into a free day.

    message_owners: dict[int, str] = {}
    collisions: set[int] = set()
    unresolved_days: set[str] = set()
    for pid, entry in (ledger or {}).items():
        if not isinstance(entry, dict):
            continue
        try:
            occupied.update(article_receipt_days(entry))
        except RuntimeError:
            unresolved_days.add(pid)
            suppressed_by.append(f"{pid}:receipt_day_unresolved")
        replacement = entry.get("scheduled_reissue")
        for mid in (
            entry.get("telegram_message_id"),
            replacement.get("new_message_id") if isinstance(replacement, dict) else None,
        ):
            if _positive_int(mid):
                if mid in message_owners:
                    collisions.add(mid)
                    suppressed_by.append(f"{message_owners[mid]}:{pid}:message_identity_collision")
                message_owners[mid] = pid
    # Explicit offline fixtures cover articles only. A production snapshot
    # must never imply complete occupancy when adjacent sources are absent.
    canonical = queue_path.resolve() == (repo_root / QUEUE_PATH).resolve()
    if canonical or channel_lanes is not None:
        expected_lanes = {
            spec[0]
            for spec in _CHANNEL_LANES
            if spec[2] != _BATCH_SCHEMA or spec[0] in {"quote_v7", "quote_v8", "quote_v9"}
        }
        for lane in sorted(expected_lanes | set(channel_lanes or {})):
            stats = (channel_lanes or {}).get(lane, {})
            if (
                stats.get("source_status") != "complete"
                or stats.get("ambiguous")
                or stats.get("retirement_source_status", "complete") != "complete"
                or stats.get("runtime_status") == "unresolved"
                or stats.get("authority_consistency", "consistent") != "consistent"
                or not isinstance(stats.get("published_dates_moscow"), list)
                or not isinstance(stats.get("pending_ids"), list)
                or stats.get("pending") != len(stats["pending_ids"])
            ):
                suppressed_by.append(f"{lane}:occupancy_unresolved")
                continue
            for pid, mid in stats.get("published_messages", {}).items():
                if mid in message_owners:
                    collisions.add(mid)
                    suppressed_by.append(f"{message_owners[mid]}:{lane}:{pid}:message_identity_collision")
                message_owners[mid] = f"{lane}:{pid}"
            occupied.update(date.fromisoformat(day) for day in stats["published_dates_moscow"])
            if stats.get("execution_status") in ("retired", "retired_no_replay", "editorial_hold", "windows_elapsed"):
                continue
            if stats.get("pending_window_status") == "expired":
                continue
            for pid in stats["pending_ids"]:
                slot = stats.get("slots", {}).get(pid)
                if slot is None:
                    suppressed_by.append(f"{lane}:schedule_unresolved")
                    break
                occupied.add(date.fromisoformat(slot["scheduled_at"][:10]))
    proposal = propose_slots(waiting, start=start, gap_days=gap_days, busy=occupied) if not suppressed_by else []
    result_plan: dict[str, Any] = {
        "schema_name": "video-channel-manager.lordchrist-telegraph-backlog-plan",
        "schema_version": 1,
        "generated_for": today.isoformat(),
        "read_only": True,
        "ledger_source": ledger_source,
        "ledger_freshness": "not_proven_by_local_ref; re-read protected state before any decision",
        "proposal_start": start.isoformat(),
        "gap_days": gap_days,
        "counts": {name: len(records) for name, records in groups.items()},
        **groups,
        "proposal_suppressed_by": suppressed_by,
        "proposal": proposal,
        "occupancy_scope": "reported_channel_lanes" if channel_lanes is not None else "articles_only",
        "occupied_dates_moscow": sorted(day.isoformat() for day in occupied),
        "editorial_holds": sorted(holds),
    }
    expired = [record for record in groups["calendar_owned"] if record.get("calendar_overdue_days")]
    for record in expired:
        if record.get("calendar_version") != 3:
            continue
        entry = (ledger or {}).get(record["publication_id"])
        if isinstance(entry, dict) and entry.get("telegram_provider_effect") != "verified":
            record["proposal_blockers"].append("telegram_effect_unverified")
        if record["deleted_telegram_message_id"] in collisions:
            record["proposal_blockers"].append("message_identity_collision")
        if record["publication_id"] in unresolved_days:
            record["proposal_blockers"].append("receipt_day_unresolved")
    result_plan["expired_v3_review"] = _expired_v3_review(expired)
    result_plan["calendar_expired_counts"] = {
        "total": len(expired),
        # Approval status partitions the expired set; editorial hold is an independent flag.
        "approval_present": sum(bool(r["calendar_release_approval_present"]) for r in expired),
        "approval_missing": sum(not r["calendar_release_approval_present"] for r in expired),
        "editorial_hold": sum(bool(r["held"]) for r in expired),
        "approval_missing_or_held": sum(not r["calendar_release_approval_present"] or r["held"] for r in expired),
    }
    risks = [
        r
        for r in groups["calendar_owned"]
        if 0 <= (date.fromisoformat(r["calendar_date"]) - today).days <= 7
        and (
            not r["calendar_release_approval_present"]
            or r["held"]
            or r["receipt_status"] != "unclaimed"
            or any(
                blocker
                not in {"v3_calendar_owned_no_automatic_reschedule", "v4_calendar_owned_no_automatic_reschedule"}
                for blocker in r["proposal_blockers"]
            )
        )
    ]
    result_plan["calendar_at_risk"] = {
        "within_days": {
            str(limit): sum((date.fromisoformat(r["calendar_date"]) - today).days <= limit for r in risks)
            for limit in (1, 3, 7)
        },
        "next_date": risks[0]["calendar_date"] if risks else None,
        "publication_ids": [r["publication_id"] for r in risks],
    }
    if channel_lanes is not None:
        result_plan["channel_lanes"] = channel_lanes
    if external_channels is not None:
        result_plan["external_channels"] = external_channels
    result_plan["queue_lifecycle"] = build_lifecycle_view(repo_root, result_plan, today=today)
    return result_plan


def _render_lane(label: str, stats: dict[str, Any]) -> str:
    status = stats.get("source_status", "complete")
    lifecycle = []
    for key in ("execution_status", "activation_status", "authority_consistency"):
        if stats.get(key):
            lifecycle.append(f"{key.removesuffix('_status')}={stats[key]}")
    lifecycle_note = f", lifecycle={';'.join(lifecycle)}" if lifecycle else ""
    if stats.get("planned_count"):
        lifecycle_note += f", planned={stats['planned_count']}"
    if stats.get("review_days"):
        lifecycle_note += f", review_days_moscow={stats['review_days']}"
    if stats.get("runtime_status"):
        lifecycle_note += f", runtime={stats['runtime_status']}"
    if stats.get("expired_skips"):
        lifecycle_note += ", missed_before_dispatch=" + str(len(stats["expired_skips"]))
    for pid, slot in stats.get("slots", {}).items():
        if pid in stats.get("pending_ids", []) and label.startswith(("quiz_s", "quote_v")):
            lifecycle_note += f", {pid}={slot['scheduled_at']}..{slot['deadline']}"
    for pid, coverage in stats.get("schedule_coverage", {}).items():
        lifecycle_note += f", {pid}={coverage}"
    window_status = stats.get("pending_window_status")
    pending_schedule = stats.get("pending_schedule", {})
    if window_status and window_status != "none":
        window_range = f"{pending_schedule.get('earliest') or '?'}..{pending_schedule.get('latest') or '?'}"
        lifecycle_note += f", pending_window={window_status}[{window_range}]"
    if "published" not in stats:
        return f"  {label}: source_status={status}; counts=unknown{lifecycle_note}"
    last = stats.get("latest_published_on_moscow") or "-"
    retired_note = f", retired={stats['retired']}" if stats.get("retired") else ""
    diagnostics = stats.get("diagnostics", {})
    for field in ("review_ids", "unknown_ids", "annotated_expirations"):
        if stats.get(field):
            lifecycle_note += f", {field}={','.join(stats[field])}"
    detail = f", invalid_ids={','.join(sorted(diagnostics))}" if diagnostics else ""
    retirement = stats.get("retirement_source_status")
    retirement_note = f", retirement_source_status={retirement}" if retirement and retirement != "complete" else ""
    return (
        f"  {label}: published={stats['published']}, pending={stats['pending']}, "
        f"skipped={stats.get('skipped', 0)}, blocked={stats['blocked']}, ambiguous={stats['ambiguous']}{retired_note}, "
        f"last_moscow={last}, source_status={status}{detail}{retirement_note}{lifecycle_note}"
    )


def render(plan: dict[str, Any]) -> str:
    counts = plan["counts"]
    lines = [
        "Квитанции очереди: {published} | вне очереди: {ledger_only} | просрочено: {overdue} | "
        "впереди: {upcoming} | без даты: {undated} | календарь Чарнока: {calendar_owned} | "
        "сверить: {needs_reconciliation}".format(**counts)
    ]
    expired = plan["calendar_expired_counts"]
    lines[0] += (
        f" | calendar_expired={expired['total']}"
        f" (approval_present={expired['approval_present']}, approval_missing={expired['approval_missing']}); "
        f"editorial_hold={expired['editorial_hold']} (independent); "
        f"approval_missing_or_held={expired['approval_missing_or_held']}"
    )
    risks = plan["calendar_at_risk"]
    lanes = plan.get("channel_lanes", {})
    quiz = lanes.get("quiz_s04", {})
    for number in sorted(QUIZ_FUTURE_PATHS, reverse=True):
        candidate = lanes.get(f"quiz_s{number:02}", {})
        if candidate.get("runtime_status") == "bound" and candidate.get("source_status") == "complete":
            quiz = candidate
            lines[0] += f" | quiz_series={number:02}"
            break
    lines[0] += f" | calendar_at_risk_7d={risks['within_days']['7']} next={risks['next_date'] or '-'}"
    if quiz:
        missed = (
            len(quiz["expired_skips"])
            if quiz.get("runtime_status") == "bound"
            and quiz.get("source_status") == "complete"
            and quiz.get("skip_history", {}).get("status") != "reconcile_first"
            else "unknown"
        )
        duplicates = quiz.get("duplicate_review")
        if duplicates:
            count = len(duplicates["matches"]) if duplicates["status"] == "complete" else "unknown"
            lines[0] += f" | quiz_overlap={count}"
        lines[0] += f" | quiz_next={quiz.get('pending_schedule', {}).get('earliest') or '?'} missed={missed}"
    lines.append(
        "Календарь не подтверждает запуск или отправку. Для Quiz показаны старты schedule, не резервного запуска."
    )
    review = plan["expired_v3_review"]
    if any(review.values()):
        lines[0] += f" | v3_expired_review={sum(map(len, review.values()))}"
        lines.append("\nИСТЁКШИЕ СЛОТЫ ЧАРНОКА V3 (только сверка; даты не перенесены):")
        for key, label in (
            ("reconcile", "Сначала проверить доказательства"),
            ("editorial_hold", "Редакционный запрет"),
            ("unclaimed_in_snapshot", "В снимке нет заявки на перевыпуск; это не доказательство отсутствия отправки"),
        ):
            if review[key]:
                lines.append(f"  {label}: {', '.join(review[key])}")
    if plan["overdue"]:
        lines.append("\nПРОСРОЧЕНО (не разрешение на выпуск):")
        for r in plan["overdue"]:
            blockers = f"; блокеры: {', '.join(r['proposal_blockers'])}" if r["proposal_blockers"] else ""
            lines.append(
                f"  {r['publication_id']} — было {r['scheduled_on_moscow']}, {r['overdue_days']} дн.{blockers}"
            )
    if plan["undated"]:
        lines.append("\nБЕЗ ДАТЫ:")
        for r in plan["undated"]:
            blockers = f"; блокеры: {', '.join(r['proposal_blockers'])}" if r["proposal_blockers"] else ""
            lines.append(f"  {r['publication_id']}{blockers}")
    if plan["calendar_owned"]:
        lines.append("\nКАЛЕНДАРЬ ЧАРНОКА (оригинальные удалённые ID не подтверждают перевыпуск):")
        for r in plan["calendar_owned"]:
            overdue_tag = (
                f" [слот истёк {r['calendar_overdue_days']} дн. назад]" if r.get("calendar_overdue_days") else ""
            )
            blockers = ", ".join(r["proposal_blockers"]) or "нет локальных блокеров; provider не проверен"
            lines.append(
                f"  {r['publication_id']} — {r['calendar_date']}{overdue_tag}, удалённое сообщение "
                f"{r['deleted_telegram_message_id']}, receipt={r['receipt_status']}; {blockers}"
            )
    aliases = [r for r in plan["published"] if r.get("historical_receipt_id")]
    if aliases:
        lines.append("\nИСТОРИЧЕСКИЕ КВИТАНЦИИ ПОД ПРЕЖНИМ ID (не планировать повтор):")
        for r in aliases:
            lines.append(
                f"  {r['publication_id']} → {r['historical_receipt_id']}, "
                f"Telegram #{r['telegram_message_id']}, {r['published_on_moscow']}"
            )
    if plan["ledger_only"]:
        lines.append("\nКВИТАНЦИИ ВНЕ ТЕКУЩЕЙ ОЧЕРЕДИ (не планировать повтор):")
        for r in plan["ledger_only"]:
            when = r["published_on_moscow"] or "дата неизвестна"
            lines.append(f"  {r['publication_id']} — receipt={r['receipt_status']}, {when}")
    if plan["needs_reconciliation"]:
        lines.append("\nНУЖНА СВЕРКА (не планировать повтор):")
        for r in plan["needs_reconciliation"]:
            lines.append(f"  {r['publication_id']} — {r['receipt_status']}")
    if plan["upcoming"]:
        lines.append("\nВПЕРЕДИ (не разрешение на выпуск):")
        for r in plan["upcoming"]:
            lines.append(f"  {r['publication_id']} — {r['scheduled_on_moscow']}")
    if plan["proposal_suppressed_by"]:
        lines.append("\nЧЕРНОВИК ДАТ ОТКЛЮЧЁН ДО СВЕРКИ: " + ", ".join(plan["proposal_suppressed_by"]))
    if plan["proposal"]:
        lines.append(f"\nЧЕРНОВИК ДАТ (зазор {plan['gap_days']} дн. от занятых дат; не разрешение):")
        for slot in plan["proposal"]:
            lines.append(f"  {slot['proposed_date']} — {slot['publication_id']} (было {slot['was_scheduled_for']})")
    quiz_review = plan.get("quiz_recovery_review")
    if quiz_review:
        lines.append("\nQUIZ S04 — только разбор исходных карточек; не расписание и не разрешение на повтор.")
        duplicates = quiz.get("duplicate_review", {})
        if duplicates:
            lines.append(
                f"  Сверка Quiz: {duplicates['status']}, карточек: {duplicates['checked_items']}; исходные ID: {', '.join(duplicates['original_ids'])}"
            )
            for match in duplicates["matches"]:
                lines.append(
                    f"  {match['original_id']} ↔ {match['release_id']}/{match['publication_id']} ({match['state']}, {', '.join(match['matched_on'])}) — сверить, не повторять"
                )
        for pid, sha in quiz.get("skip_history", {}).get("skip_commits", {}).items():
            lines.append(f"  {pid} — запись о пропуске {sha}")
        for row in quiz.get("recovery", {}).get("items", []):
            lines.append(f"  {row['publication_id']} — {row['reason']}; {row['next_action']}")
        if quiz_review["suppressed_by"]:
            lines.append("  Подбор окон остановлен: " + ", ".join(quiz_review["suppressed_by"]))
        for slot in quiz_review["windows"]:
            lines.append(f"  {slot['publication_id']} — на рассмотрение {slot['opens']} .. {slot['deadline']}")
    if plan.get("channel_lanes"):
        lines.append("\nСОСЕДНИЕ ЛЕЙНЫ @lordchrist (из того же state ref, только чтение):")
        for lane_key, stats in plan["channel_lanes"].items():
            lines.append(_render_lane(lane_key, stats))
    if plan.get("external_channels"):
        lines.append("\nДРУГИЕ TELEGRAM-КАНАЛЫ РЕПОЗИТОРИЯ (только чтение):")
        if hymns := plan["external_channels"].get("hymnsforgod"):
            lines.append(_render_lane("@hymnsforgod", hymns))
        milovi = plan["external_channels"].get("milovi_cake")
        if isinstance(milovi, dict) and isinstance(milovi.get("feed_index"), dict):
            lines.append(
                _render_lane(f"{milovi.get('channel_username', '@MiloviCake')} (feed_index)", milovi["feed_index"])
            )
            if subsets := milovi.get("subset_review"):
                lines.append("  MiloviCake: части общей ленты, не складывать с feed_index; повтор не разрешён.")
                if subsets["status"] != "complete":
                    lines.append("  Неполная сверка MiloviCake; проверить журналы до любых решений.")
                for key, subset in subsets.get("lanes", {}).items():
                    lines.append(
                        f"  {key}: истёкшие окна={len(subset['missed_windows'])}, ранее опубликованный дубль={len(subset['suppressed_early_duplicate'])}"
                    )
                if subsets.get("editorial_blockers"):
                    lines.append(
                        f"  Видео с редакционными ограничениями: {len(subsets['editorial_blockers'])}; проверить права и историю дублей."
                    )
                if subsets.get("outside_subset_pending_ids"):
                    lines.append("  Вне обеих подборок (pending): " + ", ".join(subsets["outside_subset_pending_ids"]))
                for pid, matches in subsets.get("media_overlaps", {}).items():
                    for other in matches:
                        lines.append(
                            f"  {pid} ↔ {other['publication_id']} №{other['message_id']}: совпадение медиа, сверить без повтора"
                        )
        svodka = plan["external_channels"].get("svodka")
        if isinstance(svodka, dict) and isinstance(svodka.get("lanes"), dict):
            if lineage := svodka.get("rich_lineage"):
                elapsed = (
                    lineage.get("counts", {}).get("review_elapsed_pending", 0)
                    if lineage["status"] == "complete"
                    else "unknown"
                )
                lines[0] += f" | svodka_rich_elapsed={elapsed}"
                lines.append(
                    f"  Сводка Rich V1–V4: {lineage['status']}; сверка исходных статей, не разрешение на повтор."
                )
                for card in lineage["items"]:
                    lines.append(
                        f"    {card['publication_id']} — {card['next_action']}, дней от первого слота: {card['days_since_first_slot']}"
                    )
            for pid, evidence in svodka.get("cross_release_review", {}).items():
                lines.append(
                    f"  {pid}: pending={','.join(evidence['pending_lanes'])}, reconcile={','.join(evidence.get('reconcile_lanes', []))}, verified={evidence['verified_messages']}; сверить, не повторять"
                )
            for lane_key, s in svodka["lanes"].items():
                lines.append(_render_lane(f"{svodka.get('channel_username', '@deep_info_life')} ({lane_key})", s))
    if vk := plan.get("vk_postponed_history"):
        count = vk.get("accepted_count", "unknown")
        lines[0] += f" | vk_historical_accepted={count}"
        if vk["status"] == "historical_only":
            lines[0] += (
                f" vk_future_dates={vk['slot_days'].get('future', 0)} vk_archived_readback={vk['archived_readbacks']}"
            )
        lines.append(
            f"\nVK 60805374: архивные принятия в отложенные — {count}. Журнал apply {vk['missing_apply_run']} недоступен. Видимость на стене неизвестна; не повторять."
        )
        for run in vk["runs"]:
            lines.append(f"  {run['run_id']}/1: {run['status']}")
        for item in vk.get("accepted", []):
            lines.append(
                f"  {item['scheduled_at']} — {item['remote_id']} — {item['source_id']} ({item['slot_day']}; архивная проверка: {item['archived_readback']})"
            )
    lifecycle = plan.get("queue_lifecycle", {})
    if lifecycle.get("source_status") == "complete":
        lines[0] += f" | lifecycle_review={len(lifecycle['review_lanes'])}"
        lines.append("\nСОСТОЯНИЕ ОЧЕРЕДЕЙ (не разрешение на отправку; завершение календаря не отменяет карточки):")
        lines.extend(lifecycle["lines"])
    else:
        lines[0] += " | lifecycle_review=unknown"
        lines.append("Реестр очередей недоступен; нужна независимая сверка.")
    if plan["ledger_source"] == "absent":
        lines.append("\nВНИМАНИЕ: ledger не прочитан; все предложения дат отключены.")
    lines.append(
        "\nТолько чтение. Свежесть local ref, публичный readback, права, приёмка и разрешение владельца "
        "этим отчётом не подтверждаются. Pending — состояние ledger, а не разрешённая к отправке очередь."
    )
    return "\n".join(lines)


def _default_proposal_start(today: date, now: datetime) -> date:
    """Offer today's midday slot only before its 14:00 Moscow cutoff."""
    if now.tzinfo is None:
        raise ValueError("proposal clock must be timezone-aware")
    local = now.astimezone(MOSCOW)
    if local.date() == today and local.hour < 14:
        return today
    return today + timedelta(days=1)


def _safe_output_path(root: Path, out: Path, inputs: tuple[Path, ...]) -> Path:
    """An optional report must not overwrite content, a ledger or source code."""
    root = root.resolve()
    out = out.resolve()
    if out in {path.resolve() for path in inputs}:
        raise SystemExit("report output cannot overwrite a planner input")
    artifacts = (root / "artifacts").resolve()
    if artifacts != root / "artifacts":
        raise SystemExit("artifacts/ must not be a symlink")
    if out.is_relative_to(root) and not out.is_relative_to(artifacts):
        raise SystemExit("report output inside the checkout must be under artifacts/")
    if out.exists() and not out.is_relative_to(artifacts):
        raise SystemExit("refusing to overwrite an existing report path outside artifacts/")
    return out


def _quiz_coverage(quiz: dict[str, Any], runs_path: Path | None) -> dict[str, str]:
    """Run starts are not admission, a provider attempt, or backup-clock proof."""
    missed = quiz.get("expired_skips", [])
    unknown = dict.fromkeys(missed, "schedule_coverage_unknown")
    if runs_path is None or not missed:
        return unknown
    try:
        pages = json.loads(runs_path.read_text(encoding="utf-8"), object_pairs_hook=_unique_json_object)
        if not isinstance(pages, list) or not pages:
            return unknown
        starts: dict[int, datetime] = {}
        for page in pages:
            for run in page["workflow_runs"]:
                if (
                    run["head_branch"] != "main"
                    or run["event"] != "schedule"
                    or run["path"] != ".github/workflows/lordchrist-quiz-series-04-poster.yml"
                    or type(run["id"]) is not int
                    or run["id"] <= 0
                    or run["id"] in starts
                    or type(run["run_attempt"]) is not int
                    or run["run_attempt"] != 1
                ):
                    return unknown
                stamp = datetime.fromisoformat(run["run_started_at"])
                if stamp.tzinfo is None:
                    return unknown
                starts[run["id"]] = stamp
        if not starts or any(
            type(page["total_count"]) is not int or page["total_count"] != len(starts) for page in pages
        ):
            return unknown
    except (ValueError, TypeError, KeyError, OSError):
        return unknown
    for pid in missed:
        slot = quiz.get("slots", {}).get(pid)
        if slot:
            begin, end = datetime.fromisoformat(slot["scheduled_at"]), datetime.fromisoformat(slot["deadline"])
            if min(starts.values()) <= begin and max(starts.values()) >= end:
                unknown[pid] = (
                    "schedule_start_observed"
                    if any(begin <= stamp < end for stamp in starts.values())
                    else "no_schedule_start_observed"
                )
    return unknown


# First protected S04 ledger, not a release or a permission to publish.
_QUIZ_INITIAL_STATE = "b9e56913316079bd768aadca58dd587b47a37bed"


# A rewind before the second documented miss cannot silently erase either case.
_QUIZ_HISTORY_FLOOR = "778347519fe75ad8995b2cb425f6aeef412c9668"


def _quiz_paths(root: Path, ref: str, suffix: str) -> set[Path]:
    raw = subprocess.check_output(
        ["git", "-C", str(root), "ls-tree", "-rz", "--name-only", ref, "--", QUIZ_S04_LEDGER_PATH.parent.as_posix()],
        stderr=subprocess.PIPE,
        timeout=15,
    )
    paths = {Path(name) for name in raw.decode().split("\0") if name.endswith(suffix)}
    if not paths or len(paths) > 64:
        raise ValueError("missing or oversized quiz inventory")
    return paths


def _quiz_text_keys(payload: Any) -> dict[str, Any]:
    """Review hints, not identity proofs. Both existing digests include the publication ID."""

    def normalize(text: str) -> str:
        return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())

    question = normalize(payload.question)
    options = tuple(sorted(normalize(option) for option in payload.options))
    if not question or not all(options) or payload.poll_type != "quiz":
        raise ValueError("uncomparable quiz")
    return {"question": question, "options": options}


def _quiz_duplicate_review(root: Path, tip: str, quiz: dict[str, Any]) -> dict[str, Any]:
    """Compare original misses with bound polls, including retired releases. Never close a case."""
    from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue
    from video_channel_manager.telegram_multichannel_state import (
        GenericPublicationLedger,
        verify_ledger_against_release,
    )

    result: dict[str, Any] = {
        "status": "reconcile_first",
        "original_ids": [],
        "matches": [],
        "checked_items": 0,
        "checked_releases": [],
    }
    try:
        # Preserve documented misses even if a later snapshot loses or replaces the S04 ledger.
        floor = GenericPublicationLedger.model_validate(
            _read_optional_json_from_ref(root, _QUIZ_HISTORY_FLOOR, QUIZ_S04_LEDGER_PATH)
        )
        if floor.release_digest != QUIZ_DIGEST:
            return result
        ids = {pid for pid, e in floor.entries.items() if e.state == "skipped"}
        ids.update(quiz.get("expired_skips", []))
        result["original_ids"] = sorted(ids)
        releases = {}
        for path in sorted(_quiz_paths(root, "HEAD", "-runtime.json")):
            release = GenericReleaseQueue.model_validate(_read_optional_json_from_ref(root, "HEAD", path))
            if (
                release.chat_id != LORDCHRIST_CHAT_ID
                or release.channel_username != "@lordchrist"
                or release.digest in releases
            ):
                return result
            releases[release.digest] = release
        original = releases[QUIZ_DIGEST]
        verify_ledger_against_release(floor, original)
        sources = {
            item.publication_id: _quiz_text_keys(item.payload) for item in original.items if item.publication_id in ids
        }
        if sources.keys() != ids:
            return result
        paths = _quiz_paths(root, tip, "-ledger.json")
        baseline_paths = _quiz_paths(root, _QUIZ_HISTORY_FLOOR, "-ledger.json")
        complete = baseline_paths <= paths
        for path in sorted(paths):
            ledger = GenericPublicationLedger.model_validate(_read_optional_json_from_ref(root, tip, path))
            if path in baseline_paths:
                baseline = (
                    floor
                    if path == QUIZ_S04_LEDGER_PATH
                    else GenericPublicationLedger.model_validate(
                        _read_optional_json_from_ref(root, _QUIZ_HISTORY_FLOOR, path)
                    )
                )
                if baseline.release_digest != ledger.release_digest:
                    complete = False
            release = releases.pop(ledger.release_digest)
            verify_ledger_against_release(ledger, release)
            if release.release_id in result["checked_releases"]:
                complete = False
            result["checked_releases"].append(release.release_id)
            for item in release.items:
                result["checked_items"] += 1
                keys = _quiz_text_keys(item.payload)
                pid = item.publication_id
                for source_id, source in sources.items():
                    if ledger.release_digest == QUIZ_DIGEST and pid == source_id:
                        continue
                    reasons = [k for k in keys if keys[k] == source[k]]
                    if pid == source_id:
                        reasons.append("publication_id")
                    if reasons:
                        entry = ledger.entries[pid]
                        result["matches"].append(
                            {
                                "original_id": source_id,
                                "publication_id": pid,
                                "release_id": ledger.release_id,
                                "release_digest": ledger.release_digest,
                                "state": entry.state,
                                "provider_effect": entry.provider_effect,
                                "message_id": entry.message_id,
                                "matched_on": reasons,
                                "next_action": "reconcile_first",
                            }
                        )
        # Only the exact known inert trainer preview may lack its own ledger.
        if complete and QUIZ_DIGEST not in releases and set(releases) <= {QUIZ_V2_DIGEST}:
            result["status"] = "complete"
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, AttributeError, TypeError, OverflowError):
        pass
    return result


def _quiz_history(root: Path, tip: str, quiz: dict[str, Any]) -> dict[str, Any]:
    """Prove continuous pristine -> skipped history; disappearance is not cancellation."""
    commits: dict[str, str] = {}
    result = {"status": "reconcile_first", "initial_state": _QUIZ_INITIAL_STATE, "skip_commits": commits}

    def git_lines(*args: str) -> list[str]:
        return subprocess.check_output(
            ["git", "-C", str(root), *args], text=True, stderr=subprocess.PIPE, timeout=15
        ).splitlines()

    try:
        # Refuse truncated or non-linear history, including a merge of an older state.
        parents = git_lines("rev-list", "--parents", "--first-parent", "--max-count=128", tip)
        seen_floor = False
        for line in parents:
            sha, *previous = line.split()
            if sha == _QUIZ_HISTORY_FLOOR:
                seen_floor = True
            if sha == _QUIZ_INITIAL_STATE:
                break
            if len(previous) != 1:
                return result
        else:
            return result
        if not seen_floor:
            return result
        revisions = git_lines("log", "--format=%H %ct", "--max-count=64", tip, "--", QUIZ_S04_LEDGER_PATH.as_posix())
        if not revisions or revisions[-1].split()[0] != _QUIZ_INITIAL_STATE:
            return result
        baseline = _read_optional_json_from_ref(root, _QUIZ_INITIAL_STATE, QUIZ_S04_LEDGER_PATH)
        if not baseline or baseline["release_digest"] != QUIZ_DIGEST:
            return result
        original = baseline["entries"]
        changed = set()
        frozen = {}
        for revision in reversed(revisions[:-1]):
            sha, stamp = revision.split()
            doc = _read_optional_json_from_ref(root, sha, QUIZ_S04_LEDGER_PATH)
            if not doc or doc != {**baseline, "entries": doc["entries"]} or doc["entries"].keys() != original.keys():
                return result
            for pid, initial in original.items():
                entry = doc["entries"][pid]
                if pid in frozen:
                    if entry != frozen[pid]:
                        return result
                elif entry["state"] == "skipped":
                    deadline = datetime.fromisoformat(quiz["slots"][pid]["deadline"])
                    if (
                        pid in changed
                        or int(stamp) < deadline.timestamp()
                        or entry != {**initial, "state": "skipped", "last_error": entry["last_error"]}
                    ):
                        return result
                    commits[pid] = sha
                    frozen[pid] = entry
                elif entry != initial:
                    changed.add(pid)
        if set(commits) == set(quiz["expired_skips"]):
            result["status"] = "continuous"
    except (OSError, subprocess.SubprocessError, KeyError, ValueError, TypeError, AttributeError, IndexError):
        pass
    return result


def _state_commit(root: Path, ref: str = DEFAULT_STATE_REMOTE_REF) -> str:
    try:
        sha = subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "--verify", ref + "^{commit}"],
            text=True,
            stderr=subprocess.PIPE,
        ).strip()
    except (subprocess.CalledProcessError, OSError) as exc:
        raise SystemExit("protected state unavailable") from exc
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise SystemExit("invalid protected state identity")
    return sha


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--queue", type=Path, default=QUEUE_PATH)
    parser.add_argument("--ledger", type=Path, default=LEDGER_PATH)
    parser.add_argument("--ledger-ref", help="read the durable ledger from this git ref instead")
    parser.add_argument("--milovi-ledger-ref", help="optional git ref for read-only @MiloviCake state summary")
    parser.add_argument("--svodka-ledger-ref", help="optional git ref for read-only @deep_info_life state summary")
    parser.add_argument("--manifest", type=Path, default=MANIFEST_PATH)
    parser.add_argument("--vk-archive-dir", type=Path, help="Local pinned VK apply ZIPs; historical acceptance only")
    parser.add_argument("--quiz-runs", type=Path, help="Read-only scheduled run pages (gh api --paginate | jq -s)")
    parser.add_argument("--today", help="override for tests: YYYY-MM-DD")
    parser.add_argument("--start", help="first proposed date: YYYY-MM-DD (default: today's remaining midday slot)")
    parser.add_argument("--gap", type=int, default=2, help="minimum days between proposal and every occupied slot")
    parser.add_argument("--priority", action="append", default=[], metavar="PUBLICATION_ID")
    parser.add_argument("--out", type=Path, help="write the advisory JSON plan")
    parser.add_argument("--json", action="store_true", help="print JSON instead of text")
    args = parser.parse_args(argv)

    root = args.repo_root
    resolve = lambda path: path if path.is_absolute() else root / path  # noqa: E731
    local_now = datetime.now(MOSCOW)
    today = _iso_date(args.today, field="--today") if args.today else local_now.date()
    start = _iso_date(args.start, field="--start") if args.start else _default_proposal_start(today, local_now)
    if start < today:
        raise SystemExit("--start cannot be before --today")
    ledger_entries: dict[str, Any] | None = None
    channel_lanes: dict[str, Any] | None = None
    ledger_source = "file"
    state_commit = None
    if args.ledger_ref:
        ref = args.ledger_ref
        if ref in {DEFAULT_STATE_REMOTE_REF, "origin/" + DEFAULT_STATE_REF}:
            state_commit = _state_commit(root)
            ref = state_commit
        ledger_entries = load_ledger_from_ref(root, ref, args.ledger)
        channel_lanes = summarize_channel_lanes(root, ref, today=today, observed_at=local_now)
        ledger_source = args.ledger_ref
    elif not resolve(args.ledger).is_file():
        try:
            state_commit = _state_commit(root)
            ledger_entries = load_ledger_from_ref(root, state_commit, args.ledger)
            channel_lanes = summarize_channel_lanes(root, state_commit, today=today, observed_at=local_now)
            ledger_source = DEFAULT_STATE_REF
        except SystemExit:
            state_commit = None
            ledger_source = "absent"

    if channel_lanes and "quiz_s04" in channel_lanes:
        quiz = channel_lanes["quiz_s04"]
        quiz["schedule_coverage"] = _quiz_coverage(quiz, args.quiz_runs)
        if state_commit:
            quiz["skip_history"] = _quiz_history(root, state_commit, quiz)
            quiz["duplicate_review"] = _quiz_duplicate_review(root, state_commit, quiz)
    pinned = {}
    refs = {"milovi_cake": args.milovi_ledger_ref, "svodka": args.svodka_ledger_ref}
    for channel, ref in refs.items():
        remote = f"origin/state/{channel.replace('_', '-')}-telegram"
        if ref in (remote, "refs/remotes/" + remote):
            pinned[channel] = _state_commit(root, "refs/remotes/" + remote)
    external_channels = summarize_external_channels(
        root,
        milovi_ref=pinned.get("milovi_cake", args.milovi_ledger_ref),
        svodka_ref=pinned.get("svodka", args.svodka_ledger_ref),
        today=today,
    )
    if external_channels:
        for channel, sha in pinned.items():
            external_channels[channel].update(state_commit=sha, state_ref=refs[channel])
        if "milovi_cake" in pinned and today == local_now.date():
            milovi = external_channels["milovi_cake"]
            milovi["subset_review"] = _milovi_subsets(root, pinned["milovi_cake"], milovi["feed_index"], local_now)
        if "svodka" in pinned:
            external_channels["svodka"]["rich_lineage"] = _svodka_lineage(root, pinned["svodka"], today)

    if state_commit:
        external_channels = external_channels or {}
        external_channels["hymnsforgod"] = _lane_summary(
            root,
            state_commit,
            HYMNS_LEDGER_PATH,
            project="lord-god-strength",
            channel="@hymnsforgod",
            schema=_GENERIC_SCHEMA,
            today=today,
        )
    plan = build_plan(
        queue_path=resolve(args.queue),
        ledger_path=resolve(args.ledger),
        manifest_path=resolve(args.manifest),
        today=today,
        start=start,
        gap_days=args.gap,
        priority=tuple(args.priority),
        ledger_entries=ledger_entries,
        ledger_source=ledger_source,
        repo_root=root,
        channel_lanes=channel_lanes,
        external_channels=external_channels,
    )
    archive_inputs: tuple[Path, ...] = ()
    if args.vk_archive_dir:
        from video_channel_manager.vk_postponed_history import ARCHIVES, review_history

        directory = resolve(args.vk_archive_dir)
        archive_inputs = tuple(directory / f"{pin.artifact}.zip" for pin in ARCHIVES)
        plan["vk_postponed_history"] = review_history(directory, today=today)
    if state_commit:
        if _state_commit(root) != state_commit:
            raise SystemExit("protected state moved during report; repeat the observation")
        plan["state_commit"] = state_commit
        if (
            root.resolve() == ROOT
            and args.queue == QUEUE_PATH
            and args.ledger == LEDGER_PATH
            and args.manifest == MANIFEST_PATH
            and today == local_now.date()
        ):
            plan["quiz_recovery_review"] = _quiz_recovery_review(plan)
    for channel, sha in pinned.items():
        if _state_commit(root, f"refs/remotes/origin/state/{channel.replace('_', '-')}-telegram") != sha:
            raise SystemExit("protected state moved during report; repeat the observation")
    if args.out:
        requested_out = args.out if args.out.is_absolute() else root / args.out
        out = _safe_output_path(
            root,
            requested_out,
            (resolve(args.queue), resolve(args.ledger), resolve(args.manifest))
            + ((args.quiz_runs,) if args.quiz_runs else ())
            + archive_inputs,
        )
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(plan, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(plan, ensure_ascii=False, indent=1) if args.json else render(plan))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
