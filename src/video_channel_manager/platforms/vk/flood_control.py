from __future__ import annotations

import json
import os
import socket
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from collections.abc import Iterator, Mapping
from typing import Any, NamedTuple

from video_channel_manager.platforms.vk.store import VkAccountNotFoundError, VkTokenStore


VK_FLOOD_CONTROL_SCHEMA = "video-manager.vk-flood-control"
VK_FLOOD_CONTROL_VERSION = 1
VK_FLOOD_CONTROL_CODE = 9
_WINDOWS_LOCK_PERMISSION_IS_CONTENTION = os.name == "nt"
_LOCK_GUARD_MUTEXES: dict[str, Any] = {}
_LOCK_GUARD_MUTEXES_GUARD = threading.Lock()


def _local_lock_guard_mutex(path: Path) -> Any:
    key = os.path.normcase(str(path.resolve()))
    with _LOCK_GUARD_MUTEXES_GUARD:
        mutex = _LOCK_GUARD_MUTEXES.get(key)
        if mutex is None:
            mutex = threading.Lock()
            _LOCK_GUARD_MUTEXES[key] = mutex
        return mutex


class _LockSnapshot(NamedTuple):
    device: int
    inode: int
    mtime_ns: int
    size: int
    payload: bytes


@dataclass(frozen=True, slots=True)
class VkFloodControlEntry:
    method: str
    first_observed_at: str
    last_observed_at: str
    occurrences: int

    @classmethod
    def from_mapping(cls, method: str, raw: Mapping[str, Any]) -> "VkFloodControlEntry":
        normalized_method = method.strip()
        if not normalized_method:
            raise ValueError("VK flood-control method cannot be blank")
        first_observed_at = str(raw.get("first_observed_at") or "")
        last_observed_at = str(raw.get("last_observed_at") or "")
        occurrences = raw.get("occurrences")
        for field, value in (
            ("first_observed_at", first_observed_at),
            ("last_observed_at", last_observed_at),
        ):
            try:
                observed = datetime.fromisoformat(value)
            except ValueError as exc:
                raise ValueError(f"VK flood-control {field} must be ISO-8601") from exc
            if observed.tzinfo is None or observed.utcoffset() is None:
                raise ValueError(f"VK flood-control {field} must be timezone-aware")
        if type(occurrences) is not int or occurrences <= 0:
            raise ValueError("VK flood-control occurrences must be a positive exact integer")
        return cls(
            method=normalized_method,
            first_observed_at=first_observed_at,
            last_observed_at=last_observed_at,
            occurrences=occurrences,
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "first_observed_at": self.first_observed_at,
            "last_observed_at": self.last_observed_at,
            "occurrences": self.occurrences,
        }


class VkFloodControlGate:
    """Durable, method-scoped VK API code-9 circuit.

    VK documents code 9 separately as Flood control but does not publish a
    universal recovery TTL. The gate therefore never invents a timer. The first
    observed code-9 response opens the method circuit durably; later processes
    fail locally until an operator explicitly clears that exact method.
    """

    def __init__(self, data_dir: Path, account_alias: str) -> None:
        normalized_alias = account_alias.strip()
        if not normalized_alias:
            raise ValueError("VK flood-control account alias cannot be blank")
        self.data_dir = data_dir
        self.account_alias = normalized_alias
        self.path = data_dir / "vk" / "flood-control" / f"{normalized_alias}.json"
        self.lock_path = self.path.with_name(f"{self.path.name}.lock")

    @staticmethod
    def _lock_snapshot(path: Path) -> _LockSnapshot | None:
        """Read payload and file identity from one stable open file description."""
        try:
            with path.open("rb") as stream:
                before = os.fstat(stream.fileno())
                payload = stream.read()
                after = os.fstat(stream.fileno())
        except OSError:
            return None

        before_identity = (before.st_dev, before.st_ino, before.st_mtime_ns, before.st_size)
        after_identity = (after.st_dev, after.st_ino, after.st_mtime_ns, after.st_size)
        if before_identity != after_identity or len(payload) != after.st_size:
            return None
        return _LockSnapshot(*after_identity, payload)

    def _is_reclaimable_stale_lock(self, age_seconds: float) -> bool:
        return self._is_reclaimable_stale_lock_at(self.lock_path, age_seconds)

    def _is_reclaimable_stale_lock_at(self, path: Path, age_seconds: float) -> bool:
        """Only reclaim locks proven dead on this host; never steal by age alone."""
        from video_channel_manager.platforms.vk.lock import _pid_is_running

        try:
            raw = path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return False
        except OSError:
            return False
        parts = raw.split()
        if len(parts) == 3:
            owner_host, pid_text, _nonce = parts
            if owner_host != socket.gethostname():
                return False
            try:
                owner_pid = int(pid_text)
            except ValueError:
                return age_seconds > 30.0
            return not _pid_is_running(owner_pid)
        if len(parts) == 2:
            # Legacy "<pid> <nonce>" format: still require proven-dead PID.
            try:
                owner_pid = int(parts[0])
            except ValueError:
                return age_seconds > 30.0
            return not _pid_is_running(owner_pid)
        # Empty/corrupt lock: wait out grace period so a concurrent writer can finish flushing metadata.
        return age_seconds > 30.0

    @contextmanager
    def _lock_state_guard(self, deadline: float) -> Iterator[None]:
        """Serialize lock creation, stale recovery, and release across processes.

        The companion path is intentionally persistent. Unlinking a locked
        inode could split waiters across different files with the same pathname.
        Kernel advisory locks are released automatically if a holder exits or
        crashes; callers hold this guard for the complete owner-lock lifetime.
        """
        from video_channel_manager.platforms.vk.lock import _release_os_lock, _try_acquire_os_lock

        guard_path = self.lock_path.with_name(f"{self.lock_path.name}.reclaim")
        guard_path.parent.mkdir(parents=True, exist_ok=True)
        local_mutex = _local_lock_guard_mutex(guard_path)
        remaining = max(0.0, deadline - time.monotonic())
        if not local_mutex.acquire(timeout=remaining):
            raise TimeoutError(f"Timed out waiting for VK flood-control state lock: {self.lock_path}")

        descriptor: int | None = None
        process_lock_acquired = False
        try:
            flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0)
            descriptor = os.open(guard_path, flags, 0o600)
            while not _try_acquire_os_lock(descriptor):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"Timed out waiting for VK flood-control state lock: {self.lock_path}")
                time.sleep(min(0.01, remaining))
            process_lock_acquired = True

            yield
        finally:
            try:
                if descriptor is not None:
                    try:
                        if process_lock_acquired:
                            _release_os_lock(descriptor)
                    finally:
                        os.close(descriptor)
            finally:
                local_mutex.release()

    def _quarantine_stale_lock(self, *, deadline: float | None = None) -> bool:
        if deadline is None:
            deadline = time.monotonic() + 5.0
        with self._lock_state_guard(deadline):
            return self._quarantine_stale_lock_guarded()

    def _quarantine_stale_lock_guarded(self) -> bool:
        snapshot = self._lock_snapshot(self.lock_path)
        if snapshot is None:
            return False
        age_seconds = max(0.0, time.time() - snapshot.mtime_ns / 1_000_000_000)
        if not self._is_reclaimable_stale_lock(age_seconds):
            return False
        if self._lock_snapshot(self.lock_path) != snapshot:
            return False

        quarantine = self.lock_path.with_name(f"{self.lock_path.name}.stale.{uuid.uuid4().hex}")
        try:
            os.replace(self.lock_path, quarantine)
        except FileNotFoundError:
            return False
        except OSError:
            return False

        quarantined = self._lock_snapshot(quarantine)
        if (
            quarantined is None
            or quarantined != snapshot
            or not self._is_reclaimable_stale_lock_at(quarantine, age_seconds)
        ):
            self._restore_quarantined_lock(quarantine)
            return False
        try:
            quarantine.unlink(missing_ok=True)
        except OSError:
            pass
        return True

    def _restore_quarantined_lock(self, quarantine: Path) -> None:
        """Restore a raced owner lock without overwriting a newer pathname."""
        try:
            os.link(quarantine, self.lock_path)
        except FileExistsError as exc:
            raise RuntimeError(
                f"VK lock path reappeared during recovery; preserving changed owner at {quarantine}"
            ) from exc
        except OSError as exc:
            raise RuntimeError(f"Cannot safely restore changed VK lock from {quarantine} to {self.lock_path}") from exc
        try:
            quarantine.unlink(missing_ok=True)
        except OSError:
            pass

    def _discard_created_lock(self, descriptor: int, expected_payload: bytes) -> None:
        try:
            owner_stat = os.fstat(descriptor)
        except OSError:
            return
        finally:
            os.close(descriptor)
        try:
            snapshot = self._lock_snapshot(self.lock_path)
            if (
                snapshot is not None
                and (snapshot.device, snapshot.inode) == (owner_stat.st_dev, owner_stat.st_ino)
                and snapshot.payload == expected_payload
            ):
                self.lock_path.unlink(missing_ok=True)
        except OSError:
            pass

    def _release_owned_lock(self, descriptor: int, host: str, owner_pid: int, nonce: str) -> None:
        try:
            owner_stat = os.fstat(descriptor)
        except OSError:
            return
        finally:
            os.close(descriptor)
        snapshot = self._lock_snapshot(self.lock_path)
        if snapshot is None or (snapshot.device, snapshot.inode) != (owner_stat.st_dev, owner_stat.st_ino):
            return
        try:
            current = snapshot.payload.decode("utf-8").strip().split()
        except UnicodeDecodeError:
            return
        if current == [host, str(owner_pid), nonce]:
            self.lock_path.unlink(missing_ok=True)

    @contextmanager
    def _mutation_lock(self, *, timeout_seconds: float = 5.0) -> Iterator[None]:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + timeout_seconds
        host = socket.gethostname()
        owner_pid = os.getpid()
        nonce = uuid.uuid4().hex
        descriptor: int | None = None

        while True:
            waiting_for_owner = False
            with self._lock_state_guard(deadline):
                while descriptor is None:
                    flags = os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, "O_BINARY", 0)
                    try:
                        descriptor = os.open(self.lock_path, flags, 0o600)
                    except OSError as exc:
                        if not isinstance(exc, (FileExistsError, PermissionError)):
                            raise
                        if isinstance(exc, PermissionError) and not _WINDOWS_LOCK_PERMISSION_IS_CONTENTION:
                            raise
                        if self._quarantine_stale_lock_guarded():
                            continue
                        waiting_for_owner = True
                        break

                    payload = f"{host} {owner_pid} {nonce}\n".encode("utf-8")
                    written = 0
                    try:
                        while written < len(payload):
                            count = os.write(descriptor, payload[written:])
                            if count <= 0:
                                raise OSError("os.write returned no progress while writing VK lock metadata")
                            written += count
                        os.fsync(descriptor)
                    except BaseException:
                        self._discard_created_lock(descriptor, payload[:written])
                        descriptor = None
                        raise

                if descriptor is not None:
                    try:
                        yield
                    finally:
                        self._release_owned_lock(descriptor, host, owner_pid, nonce)
                    return

            if waiting_for_owner:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"Timed out waiting for VK flood-control state lock: {self.lock_path}") from None
                time.sleep(min(0.01, remaining))

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat()

    def _empty(self) -> dict[str, object]:
        return {
            "schema_name": VK_FLOOD_CONTROL_SCHEMA,
            "schema_version": VK_FLOOD_CONTROL_VERSION,
            "account_alias": self.account_alias,
            "methods": {},
        }

    def _load(self) -> dict[str, object]:
        if not self.path.is_file():
            return self._empty()
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"Cannot read VK flood-control state: {self.path}") from exc
        if not isinstance(payload, dict):
            raise ValueError("VK flood-control state must be a JSON object")
        if payload.get("schema_name") != VK_FLOOD_CONTROL_SCHEMA:
            raise ValueError("Unsupported VK flood-control state schema")
        if payload.get("schema_version") != VK_FLOOD_CONTROL_VERSION:
            raise ValueError("Unsupported VK flood-control state version")
        if payload.get("account_alias") != self.account_alias:
            raise ValueError("VK flood-control state belongs to another account alias")
        methods = payload.get("methods")
        if not isinstance(methods, dict):
            raise ValueError("VK flood-control methods must be an object")
        for method, raw in methods.items():
            if not isinstance(method, str) or not isinstance(raw, Mapping):
                raise ValueError("VK flood-control method entry is invalid")
            VkFloodControlEntry.from_mapping(method, raw)
        return payload

    def _save(self, payload: Mapping[str, object]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f".{self.path.name}.{uuid.uuid4().hex}.tmp")
        serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        try:
            with temporary.open("w", encoding="utf-8", newline="\n") as stream:
                stream.write(serialized)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def get(self, method: str) -> VkFloodControlEntry | None:
        normalized = method.strip()
        if not normalized:
            raise ValueError("VK flood-control method cannot be blank")
        payload = self._load()
        methods = payload["methods"]
        assert isinstance(methods, dict)
        raw = methods.get(normalized)
        if raw is None:
            return None
        assert isinstance(raw, Mapping)
        return VkFloodControlEntry.from_mapping(normalized, raw)

    def list_open(self) -> tuple[VkFloodControlEntry, ...]:
        payload = self._load()
        methods = payload["methods"]
        assert isinstance(methods, dict)
        return tuple(
            VkFloodControlEntry.from_mapping(method, raw)
            for method, raw in sorted(methods.items())
            if isinstance(method, str) and isinstance(raw, Mapping)
        )

    def record(self, method: str) -> VkFloodControlEntry:
        normalized = method.strip()
        if not normalized:
            raise ValueError("VK flood-control method cannot be blank")
        with self._mutation_lock():
            payload = self._load()
            methods = payload["methods"]
            assert isinstance(methods, dict)
            now = self._now()
            raw = methods.get(normalized)
            if raw is None:
                entry = VkFloodControlEntry(
                    method=normalized,
                    first_observed_at=now,
                    last_observed_at=now,
                    occurrences=1,
                )
            else:
                if not isinstance(raw, Mapping):
                    raise ValueError("VK flood-control method entry is invalid")
                previous = VkFloodControlEntry.from_mapping(normalized, raw)
                entry = VkFloodControlEntry(
                    method=normalized,
                    first_observed_at=previous.first_observed_at,
                    last_observed_at=now,
                    occurrences=previous.occurrences + 1,
                )
            methods[normalized] = entry.as_dict()
            self._save(payload)
            return entry

    def clear(self, method: str) -> bool:
        normalized = method.strip()
        if not normalized:
            raise ValueError("VK flood-control method cannot be blank")
        with self._mutation_lock():
            payload = self._load()
            methods = payload["methods"]
            assert isinstance(methods, dict)
            if normalized not in methods:
                return False
            del methods[normalized]
            self._save(payload)
            return True


class VkCredentialFloodControl:
    """Credential-scoped view over all local aliases sharing one access token."""

    def __init__(self, token_store: VkTokenStore, account_alias: str) -> None:
        self.token_store = token_store
        self.account_alias = token_store.validate_alias(account_alias)

    def _gates(self) -> tuple[VkFloodControlGate, ...]:
        try:
            aliases = self.token_store.aliases_sharing_access_token(self.account_alias)
        except VkAccountNotFoundError:
            aliases = (self.account_alias,)
        return tuple(VkFloodControlGate(self.token_store.data_dir, alias) for alias in aliases)

    @staticmethod
    def _merge(method: str, entries: list[VkFloodControlEntry]) -> VkFloodControlEntry | None:
        if not entries:
            return None
        first = min(entries, key=lambda entry: datetime.fromisoformat(entry.first_observed_at))
        last = max(entries, key=lambda entry: datetime.fromisoformat(entry.last_observed_at))
        return VkFloodControlEntry(
            method=method,
            first_observed_at=first.first_observed_at,
            last_observed_at=last.last_observed_at,
            occurrences=max(entry.occurrences for entry in entries),
        )

    def get(self, method: str) -> VkFloodControlEntry | None:
        normalized = method.strip()
        if not normalized:
            raise ValueError("VK flood-control method cannot be blank")
        entries = [entry for gate in self._gates() if (entry := gate.get(normalized)) is not None]
        return self._merge(normalized, entries)

    def list_open(self) -> tuple[VkFloodControlEntry, ...]:
        methods = {entry.method for gate in self._gates() for entry in gate.list_open()}
        return tuple(entry for method in sorted(methods) if (entry := self.get(method)) is not None)

    def record(self, method: str) -> VkFloodControlEntry:
        normalized = method.strip()
        if not normalized:
            raise ValueError("VK flood-control method cannot be blank")
        entries = [gate.record(normalized) for gate in self._gates()]
        merged = self._merge(normalized, entries)
        assert merged is not None
        return merged

    def clear(self, method: str) -> bool:
        normalized = method.strip()
        if not normalized:
            raise ValueError("VK flood-control method cannot be blank")
        cleared = False
        for gate in self._gates():
            cleared = gate.clear(normalized) or cleared
        return cleared


__all__ = [
    "VK_FLOOD_CONTROL_CODE",
    "VK_FLOOD_CONTROL_SCHEMA",
    "VK_FLOOD_CONTROL_VERSION",
    "VkCredentialFloodControl",
    "VkFloodControlEntry",
    "VkFloodControlGate",
]
