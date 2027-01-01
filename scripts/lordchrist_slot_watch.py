"""One-shot read-only check for an external clock. Zero never means permission to send."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from scripts.lordchrist_quote_v6_native_readonly import build_attribution_spacing_v6_queue
from video_channel_manager import telegram_state as quotes
from video_channel_manager import telegram_multichannel_state as generic
from video_channel_manager.lordchrist_quote_batch import QuoteBatchLedger
from video_channel_manager.lordchrist_queue_snapshot import DIRECTORY, quote_snapshots
from video_channel_manager.lordchrist_quiz import (
    QUIZ_LAG_MINUTES,
    QUIZ_V2_DIGEST,
    future_series_recovery,
    series04_recovery,
)
from video_channel_manager.telegram_evidence import parse_evidence
from video_channel_manager.telegram_models import LedgerEntry, TelegramLedger
from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue, load_release
from video_channel_manager.telegram_publication_freshness import publication_deadline

ROOT = Path(__file__).resolve().parents[1]
REPO = "FedorMilovanov/video-channel-manager"
MOSCOW = ZoneInfo("Europe/Moscow")
STATE = "state/lordchrist-telegram"
QUIZ = "quiz/lordchrist-quiz-series-04"
WORKFLOWS = {
    "quote": ("lordchrist-quote-v6-publisher.yml", 408915962),
    "quiz": ("lordchrist-quiz-series-04-poster.yml", 436263350),
}
QUOTE_REVIEW_THRESHOLD = 7
GRACE = timedelta(minutes=30)
REVIEW_LEAD = timedelta(hours=1)
LAST_HOUR_RISKS = {
    "no_creation_observed": "no_creation",
    "created_in_window": "run_unconfirmed",
    "unknown": "coverage_unknown",
}
READ_ERRORS = (ValueError, TypeError, KeyError, OSError, OverflowError, subprocess.SubprocessError)


def _get(path: str) -> str:
    response = subprocess.run(
        ["gh", "api", "--method", "GET", "-H", "Accept: application/vnd.github.raw+json", f"repos/{REPO}/{path}"],
        cwd=ROOT,
        capture_output=True,
        check=True,
        timeout=15,
    )
    return response.stdout.decode("utf-8")


def _ref(branch: str) -> str:
    ref = parse_evidence(_get(f"git/ref/heads/{branch}"))
    sha = ref["object"]["sha"]
    if (
        ref["ref"] != f"refs/heads/{branch}"
        or ref["object"]["type"] != "commit"
        or not re.fullmatch("[0-9a-f]{40}", sha)
    ):
        raise ValueError("invalid ref")
    return sha


def _check_main() -> str:
    head = _ref("main")
    if subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=normal"], cwd=ROOT, timeout=10):
        raise ValueError("use a clean checkout")
    if subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, timeout=10, text=True).strip() != head:
        raise ValueError("checkout differs from main")
    return head


def _created_runs(lane: str, start: datetime, end: datetime, now: datetime) -> list[int]:
    """Count only visible schedule records created in-window. Never infer jobs from them."""
    name, wid = WORKFLOWS[lane]
    day = start.astimezone(UTC).date()
    page = parse_evidence(_get(f"actions/workflows/{name}/runs?branch=main&event=schedule&created={day}&per_page=100"))
    rows = page["workflow_runs"]
    if not isinstance(rows, list) or type(page["total_count"]) is not int or page["total_count"] != len(rows):
        raise ValueError("partial run inventory")
    seen = set()
    matching = []
    for row in rows:
        rid = row["id"]
        if (
            type(rid) is not int
            or rid <= 0
            or rid in seen
            or row["event"] != "schedule"
            or row["head_branch"] != "main"
            or row["path"] != f".github/workflows/{name}"
            or type(row["workflow_id"]) is not int
            or row["workflow_id"] != wid
            or row["repository"]["full_name"] != REPO
            or type(row["run_attempt"]) is not int
            or row["run_attempt"] != 1
        ):
            raise ValueError("ambiguous run inventory")
        seen.add(rid)
        stamp = datetime.fromisoformat(row["created_at"])
        if stamp.utcoffset() is None or stamp > now or stamp.astimezone(UTC).date() != day:
            raise ValueError("ambiguous creation time")
        if start <= stamp < end:
            matching.append(rid)
    return sorted(matching)


def _active_quiz_series_id() -> str | None:
    activation_path = ROOT / "content/telegram/lordchrist/quiz/active-series.json"
    try:
        info = activation_path.lstat()
    except FileNotFoundError:
        return None
    if not (info.st_mode & 0o100000) or (info.st_mode & 0o170000) == 0o120000:
        raise ValueError("active-series.json must be a regular file")
    doc = parse_evidence(activation_path.read_text(encoding="utf-8"))
    return _series_from_pointer(doc)


def _series_from_pointer(doc: dict) -> str:
    if (
        not isinstance(doc, dict)
        or type(doc.get("schema_version")) is not int
        or not isinstance(doc.get("release_digest"), str)
        or doc.get("schema_name") != "video-channel-manager.lordchrist-quiz-activation"
        or doc.get("schema_version") != 1
        or doc.get("automatic_execution") is not True
    ):
        raise ValueError("invalid active-series.json for slot watch")
    sid = doc.get("series_id")
    if not isinstance(sid, str) or not re.fullmatch(r"lordchrist-quiz-series-(?:0[5-9]|[1-9][0-9])", sid):
        raise ValueError("invalid series_id in active-series.json")
    return sid


def _quiz_slot(raw: dict, now: datetime, *, active_series: str | None = None) -> dict:
    if type(raw["schema_version"]) is not int:
        raise ValueError("invalid schema")
    ledger = generic.GenericPublicationLedger.model_validate(raw)
    directory = ROOT / "content/telegram/lordchrist"
    if active_series is not None:
        if ledger.release_id == f"{active_series}-v1":
            rel_name = f"quiz/{active_series}-runtime.json"
        elif ledger.release_id == f"{active_series}-v2":
            rel_name = f"quiz/{active_series}-v2-runtime.json"
        else:
            raise ValueError("unexpected active quiz ledger release_id")
        release = load_release(directory / rel_name)
        recovery = future_series_recovery(release, ledger, now)
        return dict(_quiz_window(release, ledger, now), recovery=recovery)
    # Only the two fixed runtime artifacts known to the backlog. Never derive a path from state.
    successor = ledger.release_digest == QUIZ_V2_DIGEST
    release = load_release(directory / (f"{QUIZ}-v2-runtime.json" if successor else f"{QUIZ}-runtime.json"))
    recovery = series04_recovery(release, ledger, now)
    # A bound but inactive successor can show retained history, never a healthy live window.
    if successor:
        return {"status": "unknown", "recovery": recovery}
    return dict(_quiz_window(release, ledger, now), recovery=recovery)


def _quiz_window(release: GenericReleaseQueue, ledger: generic.GenericPublicationLedger, now: datetime) -> dict:
    local = now.astimezone(MOSCOW)
    item, reason = generic.strict_next_item(release, ledger)
    if item is None and reason != "release complete":
        return {"status": "blocked"}
    today = next((i for i in release.items if i.scheduled_at.astimezone(MOSCOW).date() == local.date()), None)
    if today and ledger.entries[today.publication_id].state in {"published", "skipped"}:
        entry = ledger.entries[today.publication_id]
        if item and item.sequence < today.sequence:
            return {"status": "unknown"}
        return {"status": entry.state, "publication_id": today.publication_id}
    if item is None:
        return {"status": "complete"}
    start = item.scheduled_at
    end = publication_deadline(release, item.publication_id, max_lag_minutes=QUIZ_LAG_MINUTES)
    return {"publication_id": item.publication_id, "start": start, "end": end}


def _quote_stock(ledger: TelegramLedger | QuoteBatchLedger) -> dict:
    """Count untouched cards, not days or authorizations. Check beyond the strict head."""
    remaining = 0
    for entry in ledger.entries.values():
        if entry.state in {"published", "skipped"}:
            continue
        template = LedgerEntry(publication_id=entry.publication_id, payload_sha256=entry.payload_sha256)
        if entry != template or entry.model_fields_set != set(LedgerEntry.model_fields):
            return {"status": "unknown"}
        remaining += 1
    status = "empty" if not remaining else "low" if remaining <= QUOTE_REVIEW_THRESHOLD else "above_threshold"
    return {"remaining": remaining, "status": status}


def _quote_slot(path: Path, now: datetime) -> dict:
    local = now.astimezone(MOSCOW)
    queue = build_attribution_spacing_v6_queue(ROOT)
    ledger = quotes.load_ledger(path, queue)
    for entry in ledger.entries.values():
        if entry.state == "published" and (
            entry.published_at_utc > now or entry.actual_chat_id != -1001295216957 or entry.bot_id != 8716602202
        ):
            raise ValueError("unbound quote receipt")
    stock = _quote_stock(ledger)
    item, reason = quotes.strict_next_post(queue, ledger)
    if item is None and reason != "queue complete":
        return {"status": "blocked", "stock": stock}
    if quotes.daily_slot_closed_reason(ledger, mode="scheduled", scheduled_slot="morning", now=now):
        return {"status": "daily_budget_closed", "stock": stock}
    if item is None:
        return {"status": "complete", "stock": stock}
    start = local.replace(hour=10, minute=0, second=0, microsecond=0)
    end = start.replace(hour=21)
    return {"publication_id": item.publication_id, "start": start, "end": end, "stock": stock}


def _batch_activation_present() -> bool:
    # lstat detects dangling links and malformed files as well as valid activation.
    # Inspection errors propagate: inaccessible is not the same as absent.
    try:
        (ROOT / "content/telegram/lordchrist/quote-batch-activation.json").lstat()
    except FileNotFoundError:
        return False
    return True


def _state_files(sha: str) -> set[Path]:
    tree = parse_evidence(_get(f"git/trees/{sha}?recursive=1"))
    if not isinstance(tree, dict) or tree.get("truncated") is not False or not isinstance(tree.get("tree"), list):
        raise ValueError("incomplete protected tree")
    files = set()
    for entry in tree["tree"]:
        path = Path(entry["path"])
        if entry["type"] == "tree" or DIRECTORY not in path.parents:
            continue
        if entry["type"] != "blob" or entry.get("mode") != "100644" or path in files:
            raise ValueError("invalid protected file")
        files.add(path)
    return files


def _batch_slot(sha: str, now: datetime) -> dict:
    # Validate the local marker before accessing any state. A malformed
    # activation must never send the observer back to a drained V6.
    from video_channel_manager.lordchrist_quote_batch import QuoteBatchActivation

    path = ROOT / DIRECTORY / "quote-batch-activation.json"
    if path.is_symlink() or not path.is_file():
        raise ValueError("invalid batch activation")
    QuoteBatchActivation.model_validate(parse_evidence(path.read_text(encoding="utf-8")))
    snapshots = quote_snapshots(ROOT, _state_files(sha), lambda p: _get(f"contents/{p.as_posix()}?ref={sha}").encode())
    for snapshot in snapshots:
        if snapshot.ledger and any(
            row.published_at_utc and row.published_at_utc > now for row in snapshot.ledger.entries.values()
        ):
            raise ValueError("future receipt")
    active = snapshots[-1]
    result = {"release_id": active.queue.release_id, "activation_source": active.activation_source}
    windows = active.windows()
    if active.ledger is None:
        # The writer can initialize a protected ledger at the first due slot.
        # The signed calendar is useful before then, but supplies no receipts.
        result.update(
            reason="activation_without_ledger",
            stock={"status": "unknown"},
            planned_count=len(active.queue.posts),
        )
    else:
        result["stock"] = _quote_stock(active.ledger)
    for index, post in enumerate(active.queue.posts):
        pid = post.publication_id
        if active.ledger is not None:
            entry = active.ledger.entries[pid]
            if entry.state in {"published", "skipped"}:
                continue
            if entry.state != "pending" or result["stock"]["status"] == "unknown":
                return dict(result, status="blocked", publication_id=pid)
        start, end = windows[pid]
        if now >= end and index + 1 < len(active.queue.posts):
            # A missed strict head can also hold the next planned card.
            successor = active.queue.posts[index + 1].publication_id
            opens, deadline = windows[successor]
            result["next_planned"] = {
                "publication_id": successor,
                "opens": opens.astimezone(MOSCOW).isoformat(),
                "deadline": deadline.astimezone(MOSCOW).isoformat(),
            }
        return dict(result, publication_id=pid, start=start, end=end)
    return dict(result, status="complete")


def _quiz_snapshot(sha: str, series: str, now: datetime) -> dict:
    def read(sid: str) -> dict:
        return parse_evidence(_get(f"contents/{DIRECTORY.as_posix()}/quiz/{sid}-ledger.json?ref={sha}"))

    doc = read(series)
    main = parse_evidence((ROOT / DIRECTORY / "quiz/active-series.json").read_text(encoding="utf-8"))
    if _series_from_pointer(main) != series or main["release_digest"] != doc["release_digest"]:
        raise ValueError("main quiz activation digest mismatch")
    slot = _quiz_slot(doc, now, active_series=series)
    if not all(row["state"] in {"published", "skipped"} for row in doc["entries"].values()):
        return slot
    # The writer advances the state pointer only once its predecessor is terminal.
    pointer = DIRECTORY / "quiz/active-series.json"
    if pointer not in _state_files(sha):
        return slot
    activation = parse_evidence(_get(f"contents/{pointer.as_posix()}?ref={sha}"))
    target = _series_from_pointer(activation)
    first, last = int(series[-2:]), int(target[-2:])
    if last < first:
        raise ValueError("protected quiz pointer moved backwards")
    for number in range(first + 1, last + 1):
        sid = f"lordchrist-quiz-series-{number:02}"
        doc = read(sid)
        slot = _quiz_slot(doc, now, active_series=sid)
        if number < last and not all(row["state"] in {"published", "skipped"} for row in doc["entries"].values()):
            raise ValueError("nonterminal quiz predecessor")
    if activation["release_digest"] != doc["release_digest"]:
        raise ValueError("protected quiz activation digest mismatch")
    return dict(slot, release_id=doc["release_id"])


def observe(lane: str, sha: str, now: datetime) -> dict:
    active_series = _active_quiz_series_id() if lane == "quiz" else None
    if lane == "quote" and _batch_activation_present():
        try:
            slot = _batch_slot(sha, now)
        except READ_ERRORS:
            return {"status": "unknown", "reason": "invalid or incomplete quote batch evidence"}
    elif active_series is not None:
        slot = _quiz_snapshot(sha, active_series, now)
    else:
        filename = "quote-v6-publication-ledger.json" if lane == "quote" else f"{QUIZ}-ledger.json"
        raw = _get(f"contents/content/telegram/lordchrist/{filename}?ref={sha}")
        doc = parse_evidence(raw)
        if type(doc["schema_version"]) is not int:
            raise ValueError("invalid schema")
        if lane == "quiz":
            slot = _quiz_slot(doc, now)
        else:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "snapshot.json"
                path.write_bytes(raw.encode("utf-8"))
                slot = _quote_slot(path, now)
    if "status" in slot:
        return slot
    start, end = slot["start"], slot["end"]
    result = {
        "publication_id": slot["publication_id"],
        "opens": start.astimezone(MOSCOW).isoformat(),
        "deadline": end.astimezone(MOSCOW).isoformat(),
    }
    for key in ("release_id", "activation_source", "next_planned", "planned_count", "reason"):
        if key in slot:
            result[key] = slot[key]
    if lane == "quote":
        result["stock"] = slot["stock"]
    else:
        result["recovery"] = slot["recovery"]
    if slot.get("reason") == "activation_without_ledger":
        # Report run coverage for the reviewed first window, including the
        # last-hour alarm. Never count the row as pending, expired or published.
        result.update(status="unknown", window_closed=now >= end)
        if now >= start + GRACE:
            result.update(_run_coverage(lane, start, end, now))
    else:
        result.update(_window_signal(lane, start, end, now))
    return result


def _window_signal(lane: str, start: datetime, end: datetime, now: datetime) -> dict:
    """Only for a bound pending slot. A scheduled run is never a receipt."""
    if now < start + GRACE:
        return {"status": "not_due" if now < start else "grace"}
    return dict(
        _run_coverage(lane, start, end, now), status="expired_pending" if now >= end else "pending_without_receipt"
    )


def _run_coverage(lane: str, start: datetime, end: datetime, now: datetime) -> dict:
    result: dict = {}
    try:
        runs = _created_runs(lane, start, end, now)
    except READ_ERRORS:
        result["coverage"] = "unknown"
    else:
        result.update(coverage="created_in_window" if runs else "no_creation_observed", run_ids=runs)
    if end - REVIEW_LEAD <= now < end:
        result["last_hour_risk"] = LAST_HOUR_RISKS[result["coverage"]]
    return result


def sample() -> dict:
    """Observe both lanes once; never combine readings across a moving snapshot."""
    now = datetime.now(UTC)
    report = {"observed_at": now.isoformat(), "read_only": True}
    try:
        report["main"] = _check_main()
        sha = report["state"] = _ref(STATE)
        lanes = report["lanes"] = {}
        for lane in WORKFLOWS:
            try:
                lanes[lane] = observe(lane, sha, now)
            except READ_ERRORS:
                lanes[lane] = {"status": "unknown"}
        if _ref(STATE) != sha or _ref("main") != report["main"]:
            raise ValueError("snapshot moved")
    except READ_ERRORS:
        return {"observed_at": now.isoformat(), "read_only": True, "status": "snapshot_unavailable"}
    return report


def needs_attention(row: dict) -> bool:
    return row["status"] not in {"not_due", "grace", "daily_budget_closed", "published", "complete", "unknown"}


def incomplete(row: dict) -> bool:
    return (
        row["status"] == "unknown"
        or row.get("coverage") == "unknown"
        or row.get("stock", {}).get("status") == "unknown"
        or any(i["next_action"] == "reconcile_first" for i in row.get("recovery", {}).get("items", []))
    )


def main() -> int:
    report = sample()
    print(json.dumps(report, sort_keys=True))
    lanes = report.get("lanes", {})
    if lanes.keys() != WORKFLOWS.keys() or any(incomplete(r) for r in lanes.values()):
        return 2
    return int(any(needs_attention(r) for r in lanes.values()) or bool(lanes["quiz"].get("recovery", {}).get("items")))


if __name__ == "__main__":
    raise SystemExit(main())
