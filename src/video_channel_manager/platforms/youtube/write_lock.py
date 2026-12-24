from __future__ import annotations

import hashlib
import json
import os
import socket
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from video_channel_manager.platforms.youtube.writer import YouTubeWriteError

_WINDOWS_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_WINDOWS_STILL_ACTIVE = 259
_WINDOWS_ERROR_INVALID_PARAMETER = 87


def _windows_pid_is_running(pid: int, *, kernel32: Any | None = None) -> bool:
    """Check a Windows PID without destructive ``os.kill`` semantics."""

    if pid <= 0:
        return False

    import ctypes
    from ctypes import wintypes

    if kernel32 is None:
        win_dll = getattr(ctypes, "WinDLL", None)
        if win_dll is None:
            return True
        api: Any = win_dll("kernel32", use_last_error=True)
        api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        api.OpenProcess.restype = wintypes.HANDLE
        api.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        api.GetExitCodeProcess.restype = wintypes.BOOL
        api.CloseHandle.argtypes = [wintypes.HANDLE]
        api.CloseHandle.restype = wintypes.BOOL
    else:
        api = kernel32

    handle = api.OpenProcess(_WINDOWS_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        if kernel32 is None:
            get_last_error = getattr(ctypes, "get_last_error", None)
            error = int(get_last_error()) if callable(get_last_error) else 0
        else:
            raw_error = getattr(api, "last_error", 0)
            error = int(raw_error) if isinstance(raw_error, int | str) else 0
        return error != _WINDOWS_ERROR_INVALID_PARAMETER

    try:
        exit_code = wintypes.DWORD()
        if not api.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return True
        return exit_code.value == _WINDOWS_STILL_ACTIVE
    finally:
        api.CloseHandle(handle)


def _pid_is_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        return _windows_pid_is_running(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        # An unexpected kernel error is not proof that the owner has exited.
        return True
    return True


def _read_lock_payload(path: Path) -> dict[str, object] | None:
    def reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
        payload: dict[str, object] = {}
        for key, value in pairs:
            if key in payload:
                raise ValueError(f"duplicate lock metadata key {key!r}")
            payload[key] = value
        return payload

    try:
        payload = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=reject_duplicate_keys,
        )
    except (OSError, UnicodeError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _existing_lock_is_stale(path: Path) -> bool:
    """Only reclaim a lock when its complete local owner identity is provably dead."""
    payload = _read_lock_payload(path)
    if payload is None:
        return False

    hostname = str(payload.get("hostname") or "").strip()
    if not hostname or hostname != socket.gethostname():
        return False

    raw_pid = payload.get("pid")
    if isinstance(raw_pid, bool) or not isinstance(raw_pid, int | str):
        return False
    try:
        pid = int(raw_pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    return not _pid_is_running(pid)


def _guard_lock_path(path: Path) -> Path:
    """Return the companion OS-advisory lock file (never unlinked)."""

    return path.with_name(f"{path.name}.guard")


def _try_acquire_os_lock(fd: int) -> bool:
    if os.name == "nt":
        import msvcrt

        try:
            if os.fstat(fd).st_size == 0:
                os.write(fd, b"\x00")
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
        except OSError:
            return False
        return True

    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _release_os_lock(fd: int) -> None:
    if os.name == "nt":
        import msvcrt

        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]
        except OSError:
            pass
        return

    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass


def _try_open_guard(path: Path) -> int | None:
    guard_path = _guard_lock_path(path)
    fd = os.open(guard_path, os.O_CREAT | os.O_RDWR, 0o600)
    if not _try_acquire_os_lock(fd):
        os.close(fd)
        return None
    return fd


def _close_guard(fd: int) -> None:
    try:
        _release_os_lock(fd)
    finally:
        os.close(fd)


def _lock_file_identity(path: Path) -> tuple[int, int] | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return (info.st_dev, info.st_ino)


def _remove_stale_lock(path: Path, *, _guard_held: bool = False) -> bool:
    """Atomically quarantine a stale lock without evicting a fresh replacement."""

    guard_fd: int | None = None
    if not _guard_held:
        guard_fd = _try_open_guard(path)
        if guard_fd is None:
            return False
    try:
        before_identity = _lock_file_identity(path)
        if before_identity is None:
            return True
        before_payload = _read_lock_payload(path)
        if not _existing_lock_is_stale(path):
            return False
        after_identity = _lock_file_identity(path)
        after_payload = _read_lock_payload(path)
        if after_identity != before_identity or after_payload != before_payload:
            return False
        quarantine = path.with_name(f"{path.name}.stale-{uuid.uuid4().hex}")
        try:
            os.replace(path, quarantine)
        except FileNotFoundError:
            return True
        except OSError:
            return False
        moved_identity = _lock_file_identity(quarantine)
        moved_payload = _read_lock_payload(quarantine)
        if (
            moved_identity != before_identity
            or moved_payload != before_payload
            or not _existing_lock_is_stale(quarantine)
        ):
            try:
                os.link(quarantine, path)
            except FileExistsError:
                pass
            except OSError:
                return False
            quarantine.unlink(missing_ok=True)
            return False
        quarantine.unlink(missing_ok=True)
        return True
    finally:
        if guard_fd is not None:
            _close_guard(guard_fd)


def _lock_temp_prefix(path: Path) -> str:
    """Give each exact lock path a non-overlapping temporary-file namespace."""
    digest = hashlib.sha256(os.fsencode(str(path.resolve()))).hexdigest()
    return f".vcm-youtube-lock-{digest}."


def _cleanup_abandoned_lock_temps(path: Path) -> None:
    """Remove only this lock's unpublished temp files while its OS guard is held."""
    for temporary in path.parent.glob(f"{_lock_temp_prefix(path)}*.tmp"):
        try:
            temporary.unlink(missing_ok=True)
        except OSError as exc:
            raise YouTubeWriteError(f"Cannot remove abandoned YouTube lock temp {temporary}: {exc}") from exc


def _write_lock_file_atomically(path: Path, payload: dict[str, Any]) -> None:
    """Write complete metadata privately, then atomically publish the lock name."""
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=_lock_temp_prefix(path),
        suffix=".tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        encoded = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        written = 0
        while written < len(encoded):
            count = os.write(descriptor, encoded[written:])
            if count <= 0:
                raise OSError("os.write returned no progress while writing YouTube lock metadata")
            written += count
        os.fsync(descriptor)
        os.close(descriptor)
        descriptor = -1
        # The final lock path is visible only after its complete metadata is
        # durable. A crash before this link leaves an orphan temp, not a stale
        # sentinel that can permanently block the next writer.
        try:
            os.link(temporary, path)
        except FileExistsError:
            raise
        except OSError as exc:
            raise YouTubeWriteError(f"Cannot atomically publish YouTube lock {path}: {exc}") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        temporary.unlink(missing_ok=True)


def _release_owned_lock(path: Path, nonce: str) -> None:
    payload = _read_lock_payload(path)
    if payload is None or str(payload.get("nonce") or "") != nonce:
        return
    path.unlink(missing_ok=True)


@contextmanager
def local_youtube_write_lock(path: Path, *, account: str, channel_id: str) -> Iterator[None]:
    """Prevent two local mutation processes from writing the same channel."""

    account = account.strip()
    channel_id = channel_id.strip()
    if not account or not channel_id:
        raise ValueError("account and channel_id cannot be blank")

    path.parent.mkdir(parents=True, exist_ok=True)
    guard_fd = _try_open_guard(path)
    if guard_fd is None:
        try:
            details = path.read_text(encoding="utf-8").strip()
        except OSError:
            details = "unreadable lock metadata"
        raise YouTubeWriteError(
            f"Another local YouTube write process is already active for this channel. Lock: {path}. Details: {details}"
        )
    nonce = uuid.uuid4().hex

    try:
        # The OS guard excludes every compliant writer while abandoned temp
        # files are cleaned and the complete lock record is atomically linked.
        _cleanup_abandoned_lock_temps(path)
        for attempt in range(2):
            payload = {
                "pid": os.getpid(),
                "hostname": socket.gethostname(),
                "nonce": nonce,
                "account": account,
                "channel_id": channel_id,
                "started_at": datetime.now(UTC).isoformat(),
            }
            try:
                _write_lock_file_atomically(path, payload)
            except FileExistsError as exc:
                if attempt == 0 and _remove_stale_lock(path, _guard_held=True):
                    continue
                try:
                    details = path.read_text(encoding="utf-8").strip()
                except OSError:
                    details = "unreadable lock metadata"
                raise YouTubeWriteError(
                    "Another local YouTube write process is already active for this channel. "
                    f"Lock: {path}. Details: {details}"
                ) from exc
            break
        else:
            raise YouTubeWriteError(f"Cannot acquire local YouTube write lock: {path}")

        try:
            yield
        finally:
            _release_owned_lock(path, nonce)
    finally:
        _close_guard(guard_fd)


__all__ = ["local_youtube_write_lock"]
