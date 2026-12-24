from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from video_channel_manager.youtube_upload_plan import UploadPlanError


def read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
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


def write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


@contextmanager
def stable_key_mutation_lock(stable_journal: Path) -> Iterator[Path]:
    lock_path = stable_journal.with_suffix(stable_journal.suffix + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with lock_path.open("x", encoding="utf-8") as handle:
            handle.write("stable YouTube identity mutation in progress\n")
    except FileExistsError as exc:
        raise UploadPlanError(
            f"Stable upload identity is already locked: {lock_path}. "
            "Inspect the existing journal/lock; do not bypass concurrent or interrupted mutation."
        ) from exc
    try:
        yield lock_path
    finally:
        lock_path.unlink(missing_ok=True)
