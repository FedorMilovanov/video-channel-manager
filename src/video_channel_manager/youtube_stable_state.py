from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from video_channel_manager.youtube_upload_plan import UploadPlanError


def read_json(path: Path) -> dict[str, Any]:
    def reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        for key, value in pairs:
            if key in payload:
                raise ValueError(f"duplicate JSON object key {key!r}")
            payload[key] = value
        return payload

    try:
        payload = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=reject_duplicate_keys,
        )
    except (OSError, ValueError) as exc:
        raise UploadPlanError(f"Cannot read JSON {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise UploadPlanError(f"Expected JSON object: {path}")
    return payload


def write_new_json(path: Path, payload: dict[str, Any]) -> None:
    """Publish immutable JSON once, without a check-then-write race or partial target."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        try:
            # Same-directory hard-link creation is atomic and fails if the
            # immutable destination already exists; os.replace would overwrite it.
            os.link(temporary, path)
        except FileExistsError as exc:
            raise UploadPlanError(f"Refusing to overwrite immutable evidence: {path}") from exc
        except OSError as exc:
            raise UploadPlanError(f"Cannot atomically publish immutable evidence {path}: {exc}") from exc
    finally:
        temporary.unlink(missing_ok=True)


def _journal_temp_prefix(path: Path) -> str:
    """Give each exact stable journal a non-overlapping temporary-file namespace."""
    digest = hashlib.sha256(os.fsencode(str(path.resolve()))).hexdigest()
    return f".vcm-youtube-journal-{digest}."


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    """Durably replace mutable JSON without exposing a partial target file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=_journal_temp_prefix(path),
        suffix=".tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
        if os.name != "nt":
            directory_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def stable_key_mutation_lock(stable_journal: Path) -> Iterator[Path]:
    """Serialize stable-key mutations and recover only a provably dead local owner.

    This is a filesystem-local lock, not a distributed lock service. Cross-host
    coordination depends on the shared filesystem's atomic-create and advisory
    locking semantics; separate per-host data directories never coordinate.
    """
    lock_path = stable_journal.with_suffix(stable_journal.suffix + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    from contextlib import ExitStack

    from video_channel_manager.platforms.youtube.write_lock import local_youtube_write_lock
    from video_channel_manager.platforms.youtube.writer import YouTubeWriteError

    # Do not let the new guarded lock reclaim a legacy text-only lock: older
    # releases do not hold the companion OS guard, so age/PID-based cleanup
    # cannot prove that such an owner has stopped.
    if lock_path.exists():
        try:
            existing_lock = read_json(lock_path)
        except (OSError, ValueError, UploadPlanError) as exc:
            # A compliant owner may release the lock between exists() and the
            # read. If it is still present, preserve the fail-closed legacy-lock
            # rule; if it vanished, let the guarded acquisition arbitrate again.
            if lock_path.exists():
                raise UploadPlanError(
                    f"Stable upload identity is already locked: {lock_path}. "
                    "legacy or incomplete metadata was found; inspect the prior owner before manual recovery; it was not removed."
                ) from exc
            existing_lock = None
        if existing_lock is not None and (
            not isinstance(existing_lock, dict)
            or existing_lock.get("account") != "youtube-stable-state"
            or existing_lock.get("channel_id") != stable_journal.stem
            or not isinstance(existing_lock.get("nonce"), str)
            or not existing_lock["nonce"].strip()
            or type(existing_lock.get("pid")) is not int
            or existing_lock["pid"] <= 0
            or not isinstance(existing_lock.get("hostname"), str)
            or not existing_lock["hostname"].strip()
            or not isinstance(existing_lock.get("started_at"), str)
            or not existing_lock["started_at"].strip()
        ):
            raise UploadPlanError(
                f"Stable upload identity is already locked: {lock_path}. "
                "Inspect the prior owner before manual recovery; it was not removed."
            )

    with ExitStack() as stack:
        try:
            stack.enter_context(
                local_youtube_write_lock(
                    lock_path,
                    account="youtube-stable-state",
                    channel_id=stable_journal.stem,
                )
            )
        except YouTubeWriteError as exc:
            raise UploadPlanError(f"Stable upload identity is already locked: {lock_path}. {exc}") from exc

        # A process can die after writing/fsyncing its unique temporary
        # journal but before the atomic replace. Once this exclusive lock
        # is held, no compliant writer can still own one of these files.
        for abandoned in stable_journal.parent.glob(f"{_journal_temp_prefix(stable_journal)}*.tmp"):
            try:
                abandoned.unlink(missing_ok=True)
            except OSError as exc:
                raise UploadPlanError(
                    f"Cannot remove abandoned stable journal temporary file: {abandoned}: {exc}"
                ) from exc
        yield lock_path
