"""Read-only inventory of reviewed quote releases at a fixed pair of Git commits."""

from __future__ import annotations

import re
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .lordchrist_quote_batch import (
    QuoteBatchActivation,
    QuoteBatchCalendar,
    QuoteBatchLedger,
    QuoteBatchQueue,
    quote_slot_window,
    sha256_prefixed,
    validate_batch_calendar,
)
from .telegram_evidence import parse_evidence
from .telegram_models import TelegramLedger

DIRECTORY = Path("content/telegram/lordchrist")
BATCH_VERSIONS = range(7, 14)
_ACTIVATION = re.compile(r"quote-batch(?:-v[0-9]+)?-activation\.json")


def batch_name(version: int) -> str:
    return "quote-batch" if version == 7 else f"quote-batch-v{version}"


def batch_release_id(version: int) -> str:
    return f"lordchrist-quote-v{version}-christmas-{2026 if version <= 11 else 2027}"


def batch_path(version: int, role: str) -> Path:
    return DIRECTORY / f"{batch_name(version)}-{role}.json"


@dataclass(frozen=True)
class QuoteSnapshot:
    version: int
    queue: QuoteBatchQueue
    calendar: QuoteBatchCalendar
    ledger: QuoteBatchLedger | None
    activation_source: str

    def windows(self) -> dict[str, tuple[datetime, datetime]]:
        return {s.publication_id: quote_slot_window(s.scheduled_on, s.slot) for s in self.calendar.slots}


def _document(raw: bytes) -> dict[str, Any]:
    value = parse_evidence(raw.decode("utf-8"))
    if not isinstance(value, dict) or type(value.get("schema_version")) is not int:
        raise ValueError("invalid batch document")
    return value


def _validate_ledger(queue: QuoteBatchQueue, raw: bytes) -> QuoteBatchLedger:
    data = _document(raw)
    ledger = QuoteBatchLedger.model_validate(data)
    if (
        data.get("channel_username") != queue.channel_username
        or data.get("project_key") != queue.project_key
        or ledger.release_id != queue.release_id
        or ledger.queue_digest != queue.digest
        or ledger.predecessor_queue_digest != queue.predecessor_queue_digest
        or ledger.predecessor_ledger_sha256 != queue.predecessor_ledger_sha256
        or set(ledger.entries) != {post.publication_id for post in queue.posts}
    ):
        raise ValueError("quote ledger identity, digest or coverage mismatch")
    for post in queue.posts:
        entry = ledger.entries[post.publication_id]
        if entry.payload_sha256 != post.payload_sha256:
            raise ValueError("quote ledger payload mismatch")
        if entry.state == "published" and (
            entry.actual_chat_id != -1001295216957
            or entry.bot_id != 8716602202
            or entry.message_url != f"https://t.me/lordchrist/{entry.message_id}"
        ):
            raise ValueError("unbound quote receipt")
    return ledger


def quote_snapshots(
    root: Path, state_files: Collection[Path], read_state: Callable[[Path], bytes]
) -> list[QuoteSnapshot]:
    """Resolve main and state activations together. Absence is proven by a complete tree listing.

    Missing the newest ledger can be normal before the first slot. Never synthesize
    pending receipts in that case. No later activation can bridge a missing ledger.
    """
    sources = {batch_path(v, "activation"): v for v in BATCH_VERSIONS}
    local = {p.relative_to(root) for p in (root / DIRECTORY).glob("quote-batch*-activation.json")}
    protected = {p for p in state_files if p.parent == DIRECTORY and _ACTIVATION.fullmatch(p.name)}
    if (local | protected) - sources.keys() or local & protected:
        raise ValueError("unregistered or duplicate quote activation")
    versions = sorted(sources[p] for p in local | protected)
    if not versions or versions != list(range(7, versions[-1] + 1)):
        raise ValueError("missing or non-contiguous quote activation")
    for version in BATCH_VERSIONS:
        if version not in versions and any(
            batch_path(version, part) in state_files for part in ("publication-ledger", "queue", "review")
        ):
            raise ValueError("protected quote files without an activation")

    def main_bytes(path: Path) -> bytes:
        file = root / path
        if file.resolve() != root.resolve() / path or not file.is_file():
            raise ValueError("missing or redirected quote input")
        return file.read_bytes()

    snapshots: list[QuoteSnapshot] = []
    previous_raw = read_state(DIRECTORY / "quote-v6-publication-ledger.json")
    previous: TelegramLedger | QuoteBatchLedger | None = TelegramLedger.model_validate(_document(previous_raw))
    for version in versions:
        in_main = batch_path(version, "activation") in local
        read = main_bytes if in_main else read_state
        activation = QuoteBatchActivation.model_validate(_document(read(batch_path(version, "activation"))))
        queue = QuoteBatchQueue.model_validate(_document(read(batch_path(version, "queue"))))
        review_raw = read(batch_path(version, "review"))
        review = _document(review_raw)
        calendar = QuoteBatchCalendar.model_validate(review.get("calendar"))
        validate_batch_calendar(calendar, queue)
        if (
            activation.release_id != batch_release_id(version)
            or activation.release_id != queue.release_id
            or activation.queue_digest != queue.digest
            or activation.review_sha256 != sha256_prefixed(review_raw)
            or review.get("schema_name") != "video-channel-manager.lordchrist-quote-batch-review-candidate"
            or review.get("schema_version") != 1
            or review.get("release_id") != queue.release_id
            or review.get("queue_digest") != queue.digest
            or review.get("release_authorized") is not True
            or not isinstance(review.get("items"), list)
            or [item.get("runtime_publication_id") for item in review["items"] if isinstance(item, dict)]
            != [post.publication_id for post in queue.posts]
            or len(review["items"]) != len(queue.posts)
        ):
            raise ValueError("quote activation, queue or review mismatch")
        if (
            previous is None
            or previous.queue_digest != queue.predecessor_queue_digest
            or sha256_prefixed(previous_raw) != queue.predecessor_ledger_sha256
            or not previous.entries
            or any(
                (e.state, e.provider_effect) not in {("published", "verified"), ("skipped", "impossible")}
                for e in previous.entries.values()
            )
        ):
            raise ValueError("unresolved or mismatched quote predecessor")
        ledger_path = batch_path(version, "publication-ledger")
        ledger = None
        if ledger_path in state_files:
            previous_raw = read_state(ledger_path)
            ledger = _validate_ledger(queue, previous_raw)
        snapshots.append(QuoteSnapshot(version, queue, calendar, ledger, "main" if in_main else "protected_state"))
        previous = ledger
    return snapshots
