"""Read only the four surviving October 2026 Lord God Wave results, never the VK wall."""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
import zlib
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

from .telegram_evidence import parse_evidence
from .wave_engine.models import OperationStatus, WaveResult, WaveStatus


class Archive(NamedTuple):
    run: int
    artifact: int
    digest: str
    accepted: int
    rejected: int
    not_attempted: int


# GitHub artifact digests, not hashes of extracted files. Run attempt 1 in each case.
# The expected split was recorded independently in #662, comment 7198742299.
ARCHIVES = (
    Archive(40146888160, 12581117859, "9319c95489119c9f5689b15ecf5265210ca12fed89b528381c78cbeb30acccce", 25, 0, 0),
    Archive(40197033579, 12600507194, "cbb75ec97a43b1d1690288bd7a5e42e0b4a1371a43987ebfb9d3f324ba39d061", 0, 1, 31),
    Archive(40199540052, 12601491686, "55c51ca39588324cdd2d389189a986eebb1a9c83fce80e04ad95832f0645be6a", 1, 1, 30),
    Archive(40206447369, 12603643949, "da02918cc7d98889c003c5a96af150b36c4e42bfc864d61346b27aa06b13d6cb", 31, 0, 0),
)
MOSCOW = ZoneInfo("Europe/Moscow")


def _result(directory: Path, pin: Archive) -> WaveResult:
    path = directory / f"{pin.artifact}.zip"
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing archive")
    with path.open("rb") as f:
        raw = f.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024 or hashlib.sha256(raw).hexdigest() != pin.digest:
        raise ValueError("unbound archive")
    # Never extract the archive or include credentials, flood state or raw errors in a report.
    with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
        (member,) = (item for item in bundle.infolist() if item.filename.split("/")[-1] == "result.json")
        if ".." in member.filename.split("/") or member.filename.startswith("/") or member.file_size > 1024 * 1024:
            raise ValueError("invalid result member")
        data = bundle.read(member)
    parse_evidence(data.decode("utf-8"))  # Reject duplicate keys before strict JSON validation.
    result = WaveResult.model_validate_json(data)
    expected = (
        [OperationStatus.SUCCEEDED] * pin.accepted
        + [OperationStatus.FAILED] * pin.rejected
        + [OperationStatus.NOT_ATTEMPTED] * pin.not_attempted
    )
    if (
        result.project.project_key != "lord-god-strength"
        or result.status != (WaveStatus.FAILED if pin.rejected else WaveStatus.SUCCEEDED)
        or [op.status for op in result.operations] != expected
        or any(op.error_kind != "provider_rejected" for op in result.operations if op.status == OperationStatus.FAILED)
    ):
        raise ValueError("wrong wave or outcome sequence")
    return result


def _receipt(evidence: dict[str, Any], today: date) -> dict[str, Any]:
    remote = evidence["remote_id"]
    source = evidence["source_id"]
    timestamp = evidence["publish_date"]
    readback = evidence["readback"]["status"]
    if (
        evidence["status"] != "scheduled_community_key"
        or evidence["surface"] != "postponed"
        or not re.fullmatch(r"-60805374_[1-9][0-9]*", remote)
        or not isinstance(source, str)
        or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,200}", source)
        or type(timestamp) is not int
        or timestamp <= 0
        or readback not in ("verified", "unavailable", "not_visible", "mismatch")
    ):
        raise ValueError("unbound wall acceptance")
    slot = datetime.fromtimestamp(timestamp, MOSCOW)
    return dict(
        source_id=source,
        remote_id=remote,
        scheduled_at=slot.isoformat(),
        archived_readback=readback,
        slot_day="elapsed" if slot.date() < today else "today" if slot.date() == today else "future",
    )


def review_history(directory: Path, *, today: date) -> dict[str, Any]:
    """An incomplete archive set cannot establish totals. Even four matches never prove live visibility."""
    review: dict[str, Any] = {
        "status": "reconcile_first",
        "missing_apply_run": 40146004759,
        "wall_visibility": "unknown",
        "execution_authorized": False,
        "runs": [],
    }
    accepted = []
    for pin in ARCHIVES:
        row = {"run_id": pin.run, "attempt": 1, "artifact_id": pin.artifact, "status": "unverified"}
        review["runs"].append(row)
        try:
            result = _result(directory, pin)
            receipts = [
                dict(_receipt(op.evidence, today), run_id=pin.run, operation_id=op.operation_id)
                for op in result.operations
                if op.status == OperationStatus.SUCCEEDED
            ]
        except (OSError, ValueError, KeyError, TypeError, OverflowError, zipfile.BadZipFile, zlib.error, RuntimeError):
            continue
        row.update(
            status="validated",
            result_digest=result.self_digest,
            accepted=pin.accepted,
            provider_rejected=pin.rejected,
            not_attempted=pin.not_attempted,
        )
        accepted.extend(receipts)
    if any(r["status"] != "validated" for r in review["runs"]):
        return review
    # Do not silently collapse repeated physical or logical identities or slot collisions.
    for field in ("source_id", "remote_id", "scheduled_at", "operation_id"):
        if len({item[field] for item in accepted}) != len(accepted):
            return review
    review.update(
        status="historical_only",
        accepted_count=len(accepted),
        archived_readbacks=dict(Counter(item["archived_readback"] for item in accepted)),
        slot_days=dict(Counter(item["slot_day"] for item in accepted)),
        accepted=sorted(accepted, key=lambda r: r["scheduled_at"]),
    )
    return review


def acceptance_snapshot(directory: Path) -> dict[str, Any]:
    """Export only validated, time-independent evidence. Never consume a caller-supplied report."""
    # The calendar classification is discarded; the same four archives always yield identical bytes.
    review = review_history(directory, today=date(2026, 10, 25))
    if review["status"] != "historical_only":
        raise ValueError("incomplete VK archive evidence; no snapshot")
    return {
        "schema_name": "video-channel-manager.vk-postponed-acceptance",
        "schema_version": 1,
        "project_key": "lord-god-strength",
        "owner_id": -60805374,
        "wall_visibility": "unknown",
        "execution_authorized": False,
        "missing_apply_run": review["missing_apply_run"],
        "runs": [dict(run, archive_sha256=pin.digest) for run, pin in zip(review["runs"], ARCHIVES, strict=True)],
        "accepted": [
            {
                key: row[key]
                for key in ("run_id", "operation_id", "source_id", "remote_id", "scheduled_at", "archived_readback")
            }
            for row in review["accepted"]
        ],
    }


def export_acceptance(directory: Path) -> tuple[bytes, list[str]]:
    """Return reproducible JSON and numbered, single-line parts for the Checks API."""
    snapshot = acceptance_snapshot(directory)
    data = (json.dumps(snapshot, sort_keys=True, indent=2) + "\n").encode("ascii")
    digest = hashlib.sha256(data).hexdigest()
    rows = snapshot.pop("accepted")
    parts = [snapshot] + [rows[i : i + 10] for i in range(0, len(rows), 10)]
    messages = []
    for i, part in enumerate(parts, 1):
        payload = json.dumps(part, sort_keys=True, separators=(",", ":"))
        messages.append(f"VK_ACCEPTANCE_V1 {digest} {i}/{len(parts)} {payload}")
    return data, messages
