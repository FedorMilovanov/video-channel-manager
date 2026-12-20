from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import httpx
import pytest

from video_channel_manager.platforms.http import HttpFailureKind, RetryPolicy
from video_channel_manager.platforms.vk import flood_control as vk_flood_control
from video_channel_manager.platforms.vk import lock as vk_lock
from video_channel_manager.platforms.vk.client import VkApiClient, VkApiError
from video_channel_manager.platforms.vk.flood_control import VkCredentialFloodControl, VkFloodControlGate
from video_channel_manager.platforms.vk.models import VkAccessToken
from video_channel_manager.platforms.vk.store import VkTokenStore
from video_channel_manager.platforms.vk.writer import VkVideoWriter, VkWriteError


def test_flood_gate_persists_exact_method_until_explicit_clear(tmp_path: Path) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")

    assert gate.get("wall.get") is None
    first = gate.record("wall.get")
    second = VkFloodControlGate(tmp_path, "legendary-poet").record("wall.get")

    assert first.occurrences == 1
    assert second.occurrences == 2
    assert second.first_observed_at == first.first_observed_at
    assert gate.get("video.get") is None
    assert [entry.method for entry in gate.list_open()] == ["wall.get"]

    assert gate.clear("wall.get") is True
    assert gate.get("wall.get") is None
    assert gate.clear("wall.get") is False


def test_flood_gate_retries_windows_permission_error_when_lock_disappears(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    original_open = vk_flood_control.os.open
    attempts = 0

    def flaky_open(path: object, flags: int, mode: int = 0o777) -> int:
        nonlocal attempts
        if Path(path) == gate.lock_path and attempts == 0:
            attempts += 1
            raise PermissionError(13, "simulated Windows O_EXCL contention", str(path))
        return original_open(path, flags, mode)

    monkeypatch.setattr(vk_flood_control, "_WINDOWS_LOCK_PERMISSION_IS_CONTENTION", True)
    monkeypatch.setattr(vk_flood_control.os, "open", flaky_open)
    monkeypatch.setattr(vk_flood_control.time, "sleep", lambda _seconds: None)

    entry = gate.record("wall.get")

    assert entry.occurrences == 1
    assert attempts == 1
    assert gate.get("wall.get") == entry


def test_read_client_code_9_is_single_attempt_and_opens_method_circuit(tmp_path: Path) -> None:
    store = VkTokenStore(tmp_path)
    store.save_token("synthetic-vk-flood-one", VkAccessToken(access_token="access", user_id=42))
    calls = 0
    sleeps: list[float] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={"error": {"error_code": 9, "error_msg": "Flood control"}},
        )

    client = VkApiClient(
        token_store=store,
        account_alias="synthetic-vk-flood-one",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        api_base_url="https://example.test/method",
        retry_policy=RetryPolicy(max_attempts=4, base_delay_seconds=0.01, jitter_seconds=0.0),
        sleep=sleeps.append,
    )

    with pytest.raises(VkApiError) as first:
        client.get_current_user()

    assert first.value.code == 9
    assert first.value.kind is HttpFailureKind.PROVIDER_FLOOD_CONTROL
    assert first.value.retryable is False
    assert first.value.attempts == 1
    assert calls == 1
    assert sleeps == []

    with pytest.raises(VkApiError) as second:
        client.get_current_user()

    assert second.value.code == 9
    assert second.value.kind is HttpFailureKind.PROVIDER_FLOOD_CONTROL
    assert second.value.retryable is False
    assert second.value.attempts == 0
    assert "circuit is open" in str(second.value)
    assert calls == 1


def test_credential_gate_reads_and_clears_legacy_alias_state(tmp_path: Path) -> None:
    store = VkTokenStore(tmp_path)
    shared = VkAccessToken(access_token="shared", user_id=42)
    # Seed an offline historical fixture directly: production store mutations
    # are forbidden, but legacy flood-state reconciliation remains testable.
    for retired_alias in ("default", "legendary-poet"):
        path = store.token_path(retired_alias)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(shared.model_dump_json(), encoding="utf-8")

    VkFloodControlGate(tmp_path, "legendary-poet").record("wall.get")
    credential_gate = VkCredentialFloodControl(store, "default")

    observed = credential_gate.get("wall.get")
    assert observed is not None
    assert observed.occurrences == 1
    assert credential_gate.clear("wall.get") is True
    assert VkFloodControlGate(tmp_path, "legendary-poet").get("wall.get") is None
    assert VkFloodControlGate(tmp_path, "default").get("wall.get") is None


def test_shared_token_code_9_blocks_equivalent_alias_without_second_provider_call(tmp_path: Path) -> None:
    store = VkTokenStore(tmp_path)
    shared = VkAccessToken(access_token="shared", user_id=42)
    store.save_token("synthetic-vk-flood-second", shared)
    store.save_token("synthetic-vk-flood-first", shared)
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={"error": {"error_code": 9, "error_msg": "Flood control"}},
        )

    transport = httpx.MockTransport(handler)
    legendary = VkApiClient(
        token_store=store,
        account_alias="synthetic-vk-flood-first",
        http_client=httpx.Client(transport=transport),
        api_base_url="https://example.test/method",
        retry_policy=RetryPolicy(max_attempts=4, base_delay_seconds=0.01, jitter_seconds=0.0),
        sleep=lambda _seconds: None,
    )
    default = VkApiClient(
        token_store=store,
        account_alias="synthetic-vk-flood-second",
        http_client=httpx.Client(transport=transport),
        api_base_url="https://example.test/method",
        retry_policy=RetryPolicy(max_attempts=4, base_delay_seconds=0.01, jitter_seconds=0.0),
        sleep=lambda _seconds: None,
    )

    with pytest.raises(VkApiError) as first:
        legendary.get_current_user()
    assert first.value.code == 9
    assert first.value.attempts == 1
    assert calls == 1

    with pytest.raises(VkApiError) as second:
        default.get_current_user()
    assert second.value.code == 9
    assert second.value.attempts == 0
    assert calls == 1

    assert VkFloodControlGate(tmp_path, "synthetic-vk-flood-first").get("users.get") is not None
    assert VkFloodControlGate(tmp_path, "synthetic-vk-flood-second").get("users.get") is not None


def test_write_client_safe_read_code_9_does_not_retry_or_block_other_methods(tmp_path: Path) -> None:
    store = VkTokenStore(tmp_path)
    store.save_token(
        "synthetic-vk-flood-writer",
        VkAccessToken(access_token="access", scopes=["video", "groups", "wall"]),
    )
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        calls.append(method)
        if method == "video.get":
            return httpx.Response(
                200,
                json={"error": {"error_code": 9, "error_msg": "Flood control"}},
            )
        if method == "video.getAlbumsByVideo":
            return httpx.Response(200, json={"response": []})
        raise AssertionError(method)

    writer = VkVideoWriter(
        token_store=store,
        account_alias="synthetic-vk-flood-writer",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        api_base_url="https://example.test/method",
        retry_policy=RetryPolicy(max_attempts=4, base_delay_seconds=0.01, jitter_seconds=0.0),
        sleep=lambda _seconds: (_ for _ in ()).throw(AssertionError("code 9 must not sleep/retry")),
    )

    with pytest.raises(VkWriteError) as captured:
        writer.read_video(owner_id=-235216998, video_id=501)

    assert captured.value.code == 9
    assert captured.value.kind is HttpFailureKind.PROVIDER_FLOOD_CONTROL
    assert captured.value.retryable is False
    assert captured.value.attempts == 1
    assert calls == ["video.get"]

    # The circuit is method-scoped: a successful unrelated read is still allowed.
    assert (
        writer.album_ids_for_video(
            community_id=235216998,
            owner_id=-235216998,
            video_id=501,
        )
        == set()
    )
    assert calls == ["video.get", "video.getAlbumsByVideo"]

    with pytest.raises(VkWriteError) as local_stop:
        writer.read_video(owner_id=-235216998, video_id=501)

    assert local_stop.value.attempts == 0
    assert calls == ["video.get", "video.getAlbumsByVideo"]


def test_flood_gate_concurrent_records_do_not_lose_occurrences(tmp_path: Path) -> None:
    def record_once(_index: int) -> None:
        VkFloodControlGate(tmp_path, "legendary-poet").record("video.get")

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(record_once, range(24)))

    entry = VkFloodControlGate(tmp_path, "legendary-poet").get("video.get")
    assert entry is not None
    assert entry.occurrences == 24
    assert not list((tmp_path / "vk" / "flood-control").glob("*.tmp"))


def _dead_pid() -> int:
    """Return a PID that is provably not running (a reaped child)."""
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait(timeout=15)
    return proc.pid


def _backdate(path: Path, seconds: float = 120.0) -> None:
    old = time.time() - seconds
    os.utime(path, (old, old))


def test_live_holder_lock_is_never_reclaimed(tmp_path: Path) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    gate.lock_path.parent.mkdir(parents=True, exist_ok=True)
    gate.lock_path.write_text(f"{socket.gethostname()} {os.getpid()} live-nonce\n", encoding="utf-8")
    _backdate(gate.lock_path)

    assert gate._is_reclaimable_stale_lock(120.0) is False


def test_release_does_not_unlink_same_host_lock_with_a_foreign_nonce(tmp_path: Path) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    with gate._mutation_lock(timeout_seconds=2.0):
        foreign_lock = f"{socket.gethostname()} {os.getpid()} foreign-nonce\n"
        gate.lock_path.write_text(foreign_lock, encoding="utf-8")

    try:
        assert gate.lock_path.read_text(encoding="utf-8") == foreign_lock
    finally:
        gate.lock_path.unlink(missing_ok=True)


def test_dead_holder_lock_is_reclaimed(tmp_path: Path) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    gate.lock_path.parent.mkdir(parents=True, exist_ok=True)
    gate.lock_path.write_text(f"{socket.gethostname()} {_dead_pid()} dead-nonce\n", encoding="utf-8")

    assert gate._is_reclaimable_stale_lock(120.0) is True


def test_lock_state_guard_serializes_across_processes(tmp_path: Path) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    started = tmp_path / "guard-contender-started"
    acquired = tmp_path / "guard-contender-acquired"
    project_root = Path(__file__).resolve().parents[1]
    child = """
import sys
import time
from pathlib import Path
from video_channel_manager.platforms.vk.flood_control import VkFloodControlGate
root = Path(sys.argv[1])
Path(sys.argv[2]).write_text("started", encoding="utf-8")
with VkFloodControlGate(root, "legendary-poet")._lock_state_guard(time.monotonic() + 5):
    Path(sys.argv[3]).write_text("acquired", encoding="utf-8")
"""
    env = os.environ.copy()
    src = str(project_root / "src")
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (src, env.get("PYTHONPATH", ""))))
    process: subprocess.Popen[str] | None = None
    try:
        with gate._lock_state_guard(time.monotonic() + 5):
            process = subprocess.Popen(
                [sys.executable, "-c", child, str(tmp_path), str(started), str(acquired)],
                cwd=project_root,
                env=env,
                text=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            deadline = time.monotonic() + 5
            while not started.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            assert started.exists(), "child process did not reach the reclaim guard"
            time.sleep(0.05)
            assert not acquired.exists(), "a second process entered the reclaim guard concurrently"
        _stdout, stderr = process.communicate(timeout=5)
        assert process.returncode == 0, stderr
        assert acquired.read_text(encoding="utf-8") == "acquired"
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def test_lock_state_guard_uses_msvcrt_and_retries_windows_contention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_os = vk_flood_control.os
    windows_os = types.ModuleType("os")
    windows_os.__dict__.update(vars(real_os))
    windows_os.name = "nt"
    monkeypatch.setattr(vk_flood_control, "os", windows_os)
    monkeypatch.setattr(vk_lock, "os", windows_os)

    nonblocking = 0x1
    unlock = 0x0
    calls: list[tuple[int, int]] = []
    fail_once = True
    msvcrt = types.ModuleType("msvcrt")
    msvcrt.LK_NBLCK = nonblocking
    msvcrt.LK_UNLCK = unlock

    def locking(_descriptor: int, mode: int, length: int) -> None:
        nonlocal fail_once
        calls.append((mode, length))
        if mode == nonblocking and fail_once:
            fail_once = False
            raise PermissionError(13, "simulated Windows lock contention")

    msvcrt.locking = locking
    monkeypatch.setitem(sys.modules, "msvcrt", msvcrt)
    monkeypatch.setattr(vk_flood_control.time, "sleep", lambda _seconds: None)

    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    with gate._lock_state_guard(time.monotonic() + 1):
        assert calls == [(nonblocking, 1), (nonblocking, 1)]

    assert calls == [(nonblocking, 1), (nonblocking, 1), (unlock, 1)]


def test_lock_state_guard_recovers_after_holder_process_exits(tmp_path: Path) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    child_marker = tmp_path / "child-held-lock-state-guard"
    project_root = Path(__file__).resolve().parents[1]
    child = """
import os
import sys
import time
from pathlib import Path
from video_channel_manager.platforms.vk.flood_control import VkFloodControlGate
root = Path(sys.argv[1])
with VkFloodControlGate(root, "legendary-poet")._lock_state_guard(time.monotonic() + 5):
    Path(sys.argv[2]).write_text("held", encoding="utf-8")
    os._exit(23)
"""
    env = os.environ.copy()
    src = str(project_root / "src")
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (src, env.get("PYTHONPATH", ""))))
    completed = subprocess.run(
        [sys.executable, "-c", child, str(tmp_path), str(child_marker)],
        cwd=project_root,
        env=env,
        text=True,
        capture_output=True,
        timeout=5,
        check=False,
    )

    assert completed.returncode == 23, completed.stderr
    assert child_marker.read_text(encoding="utf-8") == "held"
    guard_path = gate.lock_path.with_name(f"{gate.lock_path.name}.reclaim")
    assert guard_path.is_file()
    with gate._lock_state_guard(time.monotonic() + 1):
        assert guard_path.is_file()


def test_mutation_lock_reclaims_after_holder_process_exits(tmp_path: Path) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    holder_marker = tmp_path / "child-held-owner-lock"
    project_root = Path(__file__).resolve().parents[1]
    child = """
import os
import sys
from pathlib import Path
from video_channel_manager.platforms.vk.flood_control import VkFloodControlGate
root = Path(sys.argv[1])
with VkFloodControlGate(root, "legendary-poet")._mutation_lock(timeout_seconds=5):
    Path(sys.argv[2]).write_text("held", encoding="utf-8")
    os._exit(23)
"""
    env = os.environ.copy()
    src = str(project_root / "src")
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (src, env.get("PYTHONPATH", ""))))
    completed = subprocess.run(
        [sys.executable, "-c", child, str(tmp_path), str(holder_marker)],
        cwd=project_root,
        env=env,
        text=True,
        capture_output=True,
        timeout=5,
        check=False,
    )

    assert completed.returncode == 23, completed.stderr
    assert holder_marker.read_text(encoding="utf-8") == "held"
    assert gate.lock_path.exists()
    with gate._mutation_lock(timeout_seconds=2.0):
        current = gate.lock_path.read_text(encoding="utf-8").strip().split()
        assert len(current) == 3
        assert current[:2] == [socket.gethostname(), str(os.getpid())]
    assert not gate.lock_path.exists()


def test_lock_state_guard_serializes_recovery_with_owner_lifetime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    gate.lock_path.parent.mkdir(parents=True, exist_ok=True)
    gate.lock_path.write_text(f"{socket.gethostname()} {_dead_pid()} stale-nonce\n", encoding="utf-8")
    stale_probe_started = Event()
    finish_stale_probe = Event()
    owner_entered = Event()
    release_owner = Event()
    reclaim_finished = Event()
    original_probe = gate._is_reclaimable_stale_lock
    pause_once = True

    def pause_during_stale_probe(age_seconds: float) -> bool:
        nonlocal pause_once
        reclaimable = original_probe(age_seconds)
        if reclaimable and pause_once:
            pause_once = False
            stale_probe_started.set()
            assert finish_stale_probe.wait(timeout=5)
        return reclaimable

    monkeypatch.setattr(gate, "_is_reclaimable_stale_lock", pause_during_stale_probe)

    def hold_owner_lock() -> None:
        with gate._mutation_lock(timeout_seconds=2.0):
            owner_entered.set()
            assert release_owner.wait(timeout=5)

    def reclaim() -> bool:
        try:
            return gate._quarantine_stale_lock()
        finally:
            reclaim_finished.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        owner_future = pool.submit(hold_owner_lock)
        assert stale_probe_started.wait(timeout=5)
        reclaim_future = pool.submit(reclaim)
        try:
            assert not reclaim_finished.wait(timeout=0.1), "reclaimer bypassed the owner-held path guard"
            finish_stale_probe.set()
            assert owner_entered.wait(timeout=5)
            assert not reclaim_finished.wait(timeout=0.1), "guard was released before the owner lock ended"
        finally:
            finish_stale_probe.set()
            release_owner.set()
        owner_future.result(timeout=5)
        assert reclaim_future.result(timeout=5) is False
        assert reclaim_finished.is_set()
    assert not gate.lock_path.exists()


@pytest.mark.parametrize("replace_atomically", [False, True], ids=["same-inode", "new-inode"])
def test_reclaim_skips_quarantine_if_owner_changes_after_probe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    replace_atomically: bool,
) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    gate.lock_path.parent.mkdir(parents=True, exist_ok=True)
    stale_pid = f"{_dead_pid():020d}"
    live_pid = f"{os.getpid():020d}"
    stale_payload = f"{socket.gethostname()} {stale_pid} stale-nonce\n"
    live_payload = f"{socket.gethostname()} {live_pid} fresh-nonce\n"
    assert len(stale_payload) == len(live_payload)
    gate.lock_path.write_text(stale_payload, encoding="utf-8")
    _backdate(gate.lock_path)
    initial_stat = gate.lock_path.stat()
    original_probe = gate._is_reclaimable_stale_lock
    original_replace = vk_flood_control.os.replace
    quarantine_moves: list[tuple[Path, Path]] = []

    def replace_after_probe(age_seconds: float) -> bool:
        assert original_probe(age_seconds) is True
        if replace_atomically:
            replacement = gate.lock_path.with_name(f"{gate.lock_path.name}.replacement")
            replacement.write_text(live_payload, encoding="utf-8")
            os.utime(replacement, ns=(initial_stat.st_atime_ns, initial_stat.st_mtime_ns))
            original_replace(replacement, gate.lock_path)
        else:
            gate.lock_path.write_text(live_payload, encoding="utf-8")
            os.utime(gate.lock_path, ns=(initial_stat.st_atime_ns, initial_stat.st_mtime_ns))
        return True

    def record_quarantine_move(source: object, target: object) -> None:
        source_path, target_path = Path(source), Path(target)
        if source_path == gate.lock_path:
            quarantine_moves.append((source_path, target_path))
        original_replace(source, target)

    monkeypatch.setattr(gate, "_is_reclaimable_stale_lock", replace_after_probe)
    monkeypatch.setattr(vk_flood_control.os, "replace", record_quarantine_move)

    assert gate._quarantine_stale_lock() is False
    assert gate.lock_path.read_text(encoding="utf-8") == live_payload
    assert gate.lock_path.stat().st_mtime_ns == initial_stat.st_mtime_ns
    assert quarantine_moves == []
    assert not list(gate.lock_path.parent.glob(f"{gate.lock_path.name}.stale.*"))


@pytest.mark.parametrize("racing_writer", [False, True], ids=["restore", "no-overwrite"])
def test_reclaim_restores_changed_owner_without_overwriting_new_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    racing_writer: bool,
) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    gate.lock_path.parent.mkdir(parents=True, exist_ok=True)
    stale_pid = f"{_dead_pid():020d}"
    live_pid = f"{os.getpid():020d}"
    stale_payload = f"{socket.gethostname()} {stale_pid} stale-nonce\n"
    moved_payload = f"{socket.gethostname()} {stale_pid} moved-owner\n"
    later_payload = f"{socket.gethostname()} {live_pid} later-owner\n"
    assert len(stale_payload) == len(moved_payload) == len(later_payload)
    gate.lock_path.write_text(stale_payload, encoding="utf-8")
    _backdate(gate.lock_path)
    initial_stat = gate.lock_path.stat()
    original_replace = vk_flood_control.os.replace

    def race_during_replace(source: object, target: object) -> None:
        source_path = Path(source)
        if source_path == gate.lock_path:
            gate.lock_path.write_text(moved_payload, encoding="utf-8")
            os.utime(gate.lock_path, ns=(initial_stat.st_atime_ns, initial_stat.st_mtime_ns))
            original_replace(source, target)
            if racing_writer:
                gate.lock_path.write_text(later_payload, encoding="utf-8")
            return
        original_replace(source, target)

    monkeypatch.setattr(vk_flood_control.os, "replace", race_during_replace)

    if racing_writer:
        with pytest.raises(RuntimeError, match="path reappeared"):
            gate._quarantine_stale_lock()
        assert gate.lock_path.read_text(encoding="utf-8") == later_payload
        quarantines = list(gate.lock_path.parent.glob(f"{gate.lock_path.name}.stale.*"))
        assert len(quarantines) == 1
        assert quarantines[0].read_text(encoding="utf-8") == moved_payload
    else:
        assert gate._quarantine_stale_lock() is False
        assert gate.lock_path.read_text(encoding="utf-8") == moved_payload
        assert not list(gate.lock_path.parent.glob(f"{gate.lock_path.name}.stale.*"))


def test_legacy_two_field_lock_still_requires_proven_dead_pid(tmp_path: Path) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    gate.lock_path.parent.mkdir(parents=True, exist_ok=True)

    gate.lock_path.write_text(f"{os.getpid()} legacy-nonce\n", encoding="utf-8")
    assert gate._is_reclaimable_stale_lock(120.0) is False

    gate.lock_path.write_text(f"{_dead_pid()} legacy-nonce\n", encoding="utf-8")
    assert gate._is_reclaimable_stale_lock(120.0) is True


def test_foreign_host_lock_is_never_reclaimed(tmp_path: Path) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    gate.lock_path.parent.mkdir(parents=True, exist_ok=True)
    gate.lock_path.write_text(f"other-host {_dead_pid()} nonce\n", encoding="utf-8")

    assert gate._is_reclaimable_stale_lock(120.0) is False


def test_mutation_lock_refuses_to_enter_while_a_live_holder_exists(tmp_path: Path) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    entered: list[bool] = []

    with gate._mutation_lock(timeout_seconds=5.0):
        # Same PID (this thread) holds the lock; a second acquisition must wait,
        # not steal, even though the lock file is already older than the grace.
        _backdate(gate.lock_path)
        with pytest.raises(TimeoutError, match="Timed out waiting"):
            with gate._mutation_lock(timeout_seconds=0.2):
                entered.append(True)

    assert entered == []


def test_mutation_lock_reclaims_only_a_proven_dead_holder(tmp_path: Path) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    gate.lock_path.parent.mkdir(parents=True, exist_ok=True)
    gate.lock_path.write_text(f"{socket.gethostname()} {_dead_pid()} stale-nonce\n", encoding="utf-8")
    _backdate(gate.lock_path)

    with gate._mutation_lock(timeout_seconds=2.0):
        current = gate.lock_path.read_text(encoding="utf-8").strip().split()
        assert current[0] == socket.gethostname()
        assert current[1] == str(os.getpid())

    assert not gate.lock_path.exists()


def test_flood_gate_delegates_pid_liveness_to_the_lock_module(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The gate must reuse `_pid_is_running`; it must never probe PIDs itself.

    `tests/test_vk_lock.py::test_pid_dispatch_never_calls_os_kill_on_windows`
    proves that helper is Windows-safe. This test pins the delegation so a
    future edit cannot reintroduce a direct `os.kill` here.
    """
    dead = _dead_pid()
    observed: list[int] = []
    monkeypatch.setattr(
        "video_channel_manager.platforms.vk.lock._pid_is_running",
        lambda pid: observed.append(pid) or False,
    )

    def destructive_probe(pid: int, signal: int) -> None:
        raise AssertionError(f"os.kill({pid}, {signal}) must not be used by the flood gate")

    monkeypatch.setattr(vk_flood_control.os, "kill", destructive_probe)

    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    gate.lock_path.parent.mkdir(parents=True, exist_ok=True)
    gate.lock_path.write_text(f"{socket.gethostname()} {dead} nonce\n", encoding="utf-8")

    assert gate._is_reclaimable_stale_lock(120.0) is True
    assert observed == [dead]


def test_stale_lock_probe_reports_a_missing_lock_as_not_reclaimable(tmp_path: Path) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")

    assert gate._is_reclaimable_stale_lock(120.0) is False


def test_stale_lock_probe_reports_an_unreadable_lock_as_not_reclaimable(tmp_path: Path) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    gate.lock_path.parent.mkdir(parents=True, exist_ok=True)
    gate.lock_path.mkdir()

    try:
        assert gate._is_reclaimable_stale_lock(120.0) is False
    finally:
        gate.lock_path.rmdir()


def test_stale_lock_probe_uses_the_grace_period_only_for_unparseable_payloads(tmp_path: Path) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    gate.lock_path.parent.mkdir(parents=True, exist_ok=True)
    host = socket.gethostname()

    gate.lock_path.write_text(f"{host} not-a-pid nonce\n", encoding="utf-8")
    assert gate._is_reclaimable_stale_lock(1.0) is False
    assert gate._is_reclaimable_stale_lock(120.0) is True

    gate.lock_path.write_text("not-a-pid legacy-nonce\n", encoding="utf-8")
    assert gate._is_reclaimable_stale_lock(1.0) is False
    assert gate._is_reclaimable_stale_lock(120.0) is True

    gate.lock_path.write_text("corrupt\n", encoding="utf-8")
    assert gate._is_reclaimable_stale_lock(1.0) is False
    assert gate._is_reclaimable_stale_lock(120.0) is True

    gate.lock_path.write_text("\n", encoding="utf-8")
    assert gate._is_reclaimable_stale_lock(120.0) is True


def test_quarantine_stale_lock_tolerates_a_lock_that_vanishes(tmp_path: Path) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")

    gate._quarantine_stale_lock()


def test_quarantine_stale_lock_tolerates_an_unmovable_quarantine(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    gate.lock_path.parent.mkdir(parents=True, exist_ok=True)
    gate.lock_path.write_text(f"{socket.gethostname()} {_dead_pid()} stale-nonce\n", encoding="utf-8")

    def refused_replace(source: object, target: object) -> None:
        raise OSError(5, "simulated rename failure")

    monkeypatch.setattr(vk_flood_control.os, "replace", refused_replace)
    gate._quarantine_stale_lock()
    assert gate.lock_path.exists()


def test_quarantine_stale_lock_tolerates_an_unremovable_quarantine(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    gate.lock_path.parent.mkdir(parents=True, exist_ok=True)
    gate.lock_path.write_text(f"{socket.gethostname()} {_dead_pid()} stale-nonce\n", encoding="utf-8")

    def refused_unlink(self: Path, *args: object, **kwargs: object) -> None:
        raise OSError(5, "simulated unlink failure")

    monkeypatch.setattr(vk_flood_control.Path, "unlink", refused_unlink)
    gate._quarantine_stale_lock()
    assert not gate.lock_path.exists()


def test_mutation_lock_propagates_an_unexpected_open_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")

    def refused_open(path: object, flags: int, mode: int = 0o777) -> int:
        raise OSError(5, "simulated unexpected open failure")

    monkeypatch.setattr(vk_flood_control.os, "open", refused_open)
    with pytest.raises(OSError, match="simulated unexpected open failure"):
        with gate._mutation_lock(timeout_seconds=1.0):
            pass


def test_mutation_lock_releases_a_partially_written_descriptor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    original_write = vk_flood_control.os.write
    failed_descriptors: list[int] = []

    def refused_owner_write(descriptor: int, payload: bytes) -> int:
        if payload == b"\0":
            return original_write(descriptor, payload)
        failed_descriptors.append(descriptor)
        raise OSError(5, "simulated write failure")

    monkeypatch.setattr(vk_flood_control.os, "write", refused_owner_write)
    with pytest.raises(OSError, match="simulated write failure"):
        with gate._mutation_lock(timeout_seconds=1.0):
            pass
    assert len(failed_descriptors) == 1
    with pytest.raises(OSError):
        os.fstat(failed_descriptors[0])
    assert not gate.lock_path.exists()
    with gate._lock_state_guard(time.monotonic() + 1.0):
        assert not gate.lock_path.exists()


def test_mutation_lock_tolerates_a_lock_replaced_underneath(tmp_path: Path) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")

    with gate._mutation_lock(timeout_seconds=2.0):
        gate.lock_path.unlink()
        gate.lock_path.mkdir()

    gate.lock_path.rmdir()


def test_mutation_lock_waits_out_windows_contention_when_the_lock_vanishes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    gate.lock_path.parent.mkdir(parents=True, exist_ok=True)
    gate.lock_path.write_text("held\n", encoding="utf-8")
    original_open = vk_flood_control.os.open
    attempts = 0

    def flaky_open(path: object, flags: int, mode: int = 0o777) -> int:
        nonlocal attempts
        if Path(path) == gate.lock_path and attempts == 0:
            attempts += 1
            gate.lock_path.unlink()
            raise PermissionError(13, "simulated Windows O_EXCL contention", str(path))
        return original_open(path, flags, mode)

    monkeypatch.setattr(vk_flood_control.os, "open", flaky_open)
    monkeypatch.setattr(vk_flood_control, "_WINDOWS_LOCK_PERMISSION_IS_CONTENTION", True)
    monkeypatch.setattr(vk_flood_control.time, "sleep", lambda _seconds: None)

    with gate._mutation_lock(timeout_seconds=2.0):
        pass

    assert attempts == 1


def test_mutation_lock_refuses_to_wait_out_a_real_permission_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gate = VkFloodControlGate(tmp_path, "legendary-poet")
    gate.lock_path.parent.mkdir(parents=True, exist_ok=True)
    gate.lock_path.write_text("held\n", encoding="utf-8")
    original_open = vk_flood_control.os.open

    def denied_open(path: object, flags: int, mode: int = 0o777) -> int:
        if Path(path) == gate.lock_path:
            raise PermissionError(13, "simulated access denied", str(path))
        return original_open(path, flags, mode)

    monkeypatch.setattr(vk_flood_control.os, "open", denied_open)
    monkeypatch.setattr(vk_flood_control, "_WINDOWS_LOCK_PERMISSION_IS_CONTENTION", False)

    with pytest.raises(PermissionError, match="simulated access denied"):
        with gate._mutation_lock(timeout_seconds=1.0):
            pass
