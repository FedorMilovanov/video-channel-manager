"""One reviewed HymnsForGod state transition. No credentials, dispatch or state bootstrap."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from .telegram_multichannel_release import GenericReleaseQueue, load_release
from .telegram_multichannel_state import (
    GenericPublicationLedger,
    load_ledger_snapshot,
    save_ledger,
    verify_ledger_against_release,
)
from .telegram_multichannel_transport import GenericRichMediaMessagePayload
from .telegram_publication_freshness import next_publication_freshness, skip_expired_pending_by_freshness

PREVIOUS = "sha256:fa9fb7f33adba9bc13011f0991ee0964faa335146bd5f32acda7a7e70686b142"
APPROVED = "sha256:6e07c7d3e404a167d4af43f397bf5bf9f0d3b4091ec4b12e74f8132aca5fbc6f"
# Sorted paths and byte hashes of all fourteen files in the exact cycle directory
# at state/lordchrist-telegram 4a18fb5. Unrelated channel commits do not invalidate it.
SNAPSHOT = "36a5f7c590a3fdebd2cafaba0a9c5cd4a24a706902f56ffdad9c2d78f90598b3"
ARTICLE = "hymnsforgod-hark-herald-angels"
TEXT_SHA = "ce88a0c0ef6798d2b47a671a75ff940e3dfedecff292f4f31c05cd8bc1324cfd"
MESSAGE = "https://t.me/hymnsforgod/196"
PUBLISHED = datetime(2026, 12, 31, 16, 48, 52, tzinfo=UTC)
PROOF = "january-2027-transition.json"


def _snapshot(directory: Path) -> str:
    files = {}
    for path in directory.rglob("*"):
        if path.is_symlink():
            raise ValueError("redirected cycle evidence")
        if path.is_file():
            files[path.relative_to(directory).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    data = json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


def _receipt() -> bytes:
    data = {
        "previous_release": PREVIOUS,
        "approved_release": APPROVED,
        "previous_inventory_sha256": SNAPSHOT,
        "reconciliation": {
            "publication_id": ARTICLE,
            "workflow_run_id": "53002589875",
            "attempt": "1",
            "method": "public Telegram post identity and time plus full owner-supplied visible text",
            "text_normalization": "91 nonempty lines, no standalone Photo UI label, UTF-8 LF, no trailing LF",
            "visible_text_sha256": TEXT_SHA,
            "message_url": MESSAGE,
            "published_at_utc": PUBLISHED.isoformat(),
            "formatting_and_image_bytes_verified": False,
            "original_outcome_preserved": True,
        },
        "new_provider_requests": 0,
    }
    return (json.dumps(data, indent=2) + "\n").encode()


def _rebind(previous: GenericReleaseQueue, approved: GenericReleaseQueue, ledger: GenericPublicationLedger) -> None:
    if (
        previous.digest != PREVIOUS
        or len(previous.items) != 6
        or previous.items[:3] != approved.items[:3]
        or [(i.publication_id, i.scheduled_at) for i in previous.items]
        != [(i.publication_id, i.scheduled_at) for i in approved.items]
    ):
        raise ValueError("historical payload or schedule drift")
    row = ledger.entries[ARTICLE]
    payload = previous.items[2].payload
    if not isinstance(payload, GenericRichMediaMessagePayload):
        raise ValueError("unexpected historical message format")
    visible = payload.expected_plain_text
    lines = [line for line in visible.splitlines() if line.strip()]
    if (
        len(lines) != 91
        or hashlib.sha256("\n".join(lines).encode()).hexdigest() != TEXT_SHA
        or (row.state, row.provider_effect, row.workflow_run_id, row.workflow_run_attempt)
        != ("unknown", "may_exist", "53002589875", "1")
        or row.last_error != "Telegram returned rich text that differs from the exact provider payload"
        or row.attempted_at_utc is None
        or not 0 <= (PUBLISHED - row.attempted_at_utc).total_seconds() <= 10
    ):
        raise ValueError("the reviewed message no longer matches the original attempt")
    for item in approved.items[3:]:
        pending = ledger.entries[item.publication_id]
        if pending.pending_blocker() or item.payload.provider_payload_sha256 == pending.provider_payload_sha256:
            raise ValueError("revisions require three untouched pending rows and new payloads")
        pending.provider_payload_sha256 = item.payload.provider_payload_sha256
    row.state = "published"
    row.provider_effect = "verified"
    row.message_id = 196
    row.message_url = MESSAGE
    row.published_at_utc = PUBLISHED
    row.last_error = None
    ledger.release_digest = approved.digest


def maintain(directory: Path, release_path: Path, *, now: datetime, write: bool = False) -> tuple[bool, bool]:
    """Plan or stage local files. The serialized workflow must commit the complete set atomically."""
    state_release = directory / "release.json"
    journal = directory / "ledger.json"
    proof = directory / PROOF
    if directory.is_symlink() or any(p.is_symlink() for p in (state_release, journal, proof, release_path)):
        raise ValueError("redirected transition path")
    approved = load_release(release_path)
    if approved.digest != APPROVED or not approved.release_authorized or now.utcoffset() is None or now < PUBLISHED:
        raise ValueError("wrong approved revision or clock")
    current = load_release(state_release)
    converting = current.digest != approved.digest
    if converting and _snapshot(directory) != SNAPSHOT:
        raise ValueError("protected predecessor changed, review before switching")
    ledger, revision = load_ledger_snapshot(journal, current)
    if converting:
        _rebind(current, approved, ledger)
    elif state_release.read_bytes() != release_path.read_bytes() or proof.read_bytes() != _receipt():
        raise ValueError("missing or changed handoff evidence")
    verify_ledger_against_release(ledger, approved)
    for item, mid in zip(approved.items[:3], (192, 194, 196), strict=True):
        entry = ledger.entries[item.publication_id]
        if entry.state != "published" or entry.message_id != mid or entry.provider_effect != "verified":
            raise ValueError("historical receipt changed, refusing replay")
    if ledger.entries[ARTICLE].published_at_utc != PUBLISHED:
        raise ValueError("reconciled timestamp changed")
    if any(
        entry.state not in {"pending", "published", "skipped"} or (entry.state == "pending" and entry.pending_blocker())
        for entry in ledger.entries.values()
    ):
        raise ValueError("unresolved attempt blocks maintenance")
    skipped = skip_expired_pending_by_freshness(approved, ledger, now=now, max_lag_minutes=360)
    due = next_publication_freshness(approved, ledger, now=now, max_lag_minutes=360)
    changed = converting or bool(skipped)
    if changed and write:
        if converting:
            if _snapshot(directory) != SNAPSHOT:
                raise ValueError("predecessor changed during validation")
            with proof.open("xb") as handle:
                handle.write(_receipt())
            state_release.write_bytes(release_path.read_bytes())
        save_ledger(journal, ledger, expected_revision=revision)
    return changed, due.eligible


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--stage", action="store_true")
    args = parser.parse_args()
    changed, due = maintain(args.directory, args.release, now=datetime.now(UTC), write=args.stage)
    print("changed=" + str(changed).lower())
    print("eligible=" + str(due).lower())


if __name__ == "__main__":
    main()
