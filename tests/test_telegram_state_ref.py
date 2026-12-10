from __future__ import annotations

import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from video_channel_manager.telegram_state_ref import (
    GitStateRef,
    StateRefConflict,
    StateRefError,
    StateRefUncertain,
)


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], stderr=subprocess.STDOUT).decode().strip()


@pytest.fixture
def repos(tmp_path: Path) -> tuple[Path, Path]:
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "--bare", str(remote))
    left = tmp_path / "left"
    git(tmp_path, "clone", str(remote), str(left))
    git(left, "config", "user.name", "VCM Test")
    git(left, "config", "user.email", "test@example.invalid")
    git(left, "checkout", "-b", "state/test")
    (left / "history.txt").write_bytes(b"existing history\n")
    git(left, "add", "history.txt")
    git(left, "commit", "-m", "seed")
    git(left, "push", "origin", "HEAD:refs/heads/state/test")
    right = tmp_path / "right"
    git(tmp_path, "clone", "--branch", "state/test", str(remote), str(right))
    git(right, "config", "user.name", "VCM Test")
    git(right, "config", "user.email", "test@example.invalid")
    return left, right


def test_atomic_multi_file_update_preserves_checkout_and_history(repos: tuple[Path, Path]) -> None:
    left, right = repos
    store = GitStateRef(left, "state/test")
    original_head = git(left, "rev-parse", "HEAD")
    first = store.snapshot()
    assert store.read_file(first, "writer/claim.json") is None
    updated = store.compare_and_swap(first, {"writer/claim.json": b"claim", "writer/receipt.json": b""})
    reader = GitStateRef(right, "state/test")
    current = reader.snapshot()
    assert current == updated
    assert reader.read_file(current, "writer/claim.json") == b"claim"
    assert reader.read_file(current, "writer/receipt.json") == b""
    assert reader.read_file(current, "history.txt") == b"existing history\n"
    assert git(left, "rev-parse", "HEAD") == original_head
    assert git(left, "status", "--porcelain") == ""
    assert git(right, "status", "--porcelain") == ""


def test_stale_snapshot_cannot_overwrite_winner(repos: tuple[Path, Path]) -> None:
    left, right = repos
    first = GitStateRef(left, "state/test")
    second = GitStateRef(right, "state/test")
    old = second.snapshot()
    winner = first.compare_and_swap(first.snapshot(), {"writer/claim.json": b"first"})
    with pytest.raises(StateRefConflict):
        second.compare_and_swap(old, {"writer/claim.json": b"second"})
    assert second.snapshot() == winner


@pytest.mark.parametrize("values", [(b"A", b"B"), (b"same", b"same")])
def test_real_concurrent_push_has_one_winner(repos: tuple[Path, Path], values: tuple[bytes, bytes]) -> None:
    left, right = repos
    barrier = Barrier(2)

    class RacingStore(GitStateRef):
        def _git(self, *args: str, data: bytes | None = None, env: dict[str, str] | None = None) -> bytes:
            if args[0] == "push":
                # Both candidates exist and passed the stale-tip check before either push.
                barrier.wait(timeout=15)
            return super()._git(*args, data=data, env=env)

    def claim(repo: Path, value: bytes) -> bool:
        store = RacingStore(repo, "state/test")
        snapshot = store.snapshot()
        try:
            store.compare_and_swap(snapshot, {"writer/claim.json": value})
        except (StateRefConflict, StateRefUncertain):
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(claim, left, values[0])
        b = pool.submit(claim, right, values[1])
        assert sum((a.result(), b.result())) == 1
    store = GitStateRef(left, "state/test")
    assert store.read_file(store.snapshot(), "writer/claim.json") in set(values)


@pytest.mark.parametrize("path", ["../bad", "/absolute", "a/.git/x", "a//b", "a/*", "a/../b"])
def test_invalid_paths_fail_closed(repos: tuple[Path, Path], path: str) -> None:
    store = GitStateRef(repos[0], "state/test")
    with pytest.raises(ValueError):
        store.compare_and_swap(store.snapshot(), {path: b"bad"})


def test_noop_and_nonstate_refs_rejected(repos: tuple[Path, Path]) -> None:
    with pytest.raises(ValueError):
        GitStateRef(repos[0], "main")
    store = GitStateRef(repos[0], "state/test")
    snapshot = store.snapshot()
    with pytest.raises(ValueError):
        store.compare_and_swap(snapshot, {"history.txt": b"existing history\n"})
    assert store.snapshot() == snapshot


def test_lost_readback_is_uncertain_not_retry(repos: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    store = GitStateRef(repos[0], "state/test")
    snapshot = store.snapshot()
    original_tip = store._remote_tip
    calls = 0

    def lose_readback() -> str:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise StateRefError("simulated lost readback")
        return original_tip()

    monkeypatch.setattr(store, "_remote_tip", lose_readback)
    with pytest.raises(StateRefUncertain) as exc:
        store.compare_and_swap(snapshot, {"writer/claim.json": b"intent"})
    reader = GitStateRef(repos[1], "state/test")
    current = reader.snapshot()
    assert current.tip == exc.value.candidate
    assert reader.read_file(current, "writer/claim.json") == b"intent"


def test_path_collision_preserves_existing_tree(repos: tuple[Path, Path]) -> None:
    store = GitStateRef(repos[0], "state/test")
    snapshot = store.snapshot()
    with pytest.raises(StateRefError):
        store.compare_and_swap(snapshot, {"history.txt/child": b"x"})
    with pytest.raises(ValueError):
        store.compare_and_swap(snapshot, {"a": b"x", "a/b": b"y"})
    assert store.snapshot() == snapshot
    assert store.read_file(snapshot, "history.txt") == b"existing history\n"
