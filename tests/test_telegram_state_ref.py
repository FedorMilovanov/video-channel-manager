from __future__ import annotations

import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from collections.abc import Mapping
from datetime import date
from video_channel_manager.telegram_state_ref import StateSnapshot
from video_channel_manager.telegram_writer_claims import AlreadyAttempted, TelegramWriterClaims, WriterBusy, WriterClaim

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


def begin_claim(writer: TelegramWriterClaims, publication_id: str = "post-one", content: str = "a") -> WriterClaim:
    return writer.begin(
        project_key="test-channel",
        bot_id=123,
        publication_id=publication_id,
        content_sha256="sha256:" + content * 64,
        payload_sha256="sha256:" + "b" * 64,
        runtime_sha="c" * 40,
        dispatch_mode="scheduled",
        publication_date=date(2026, 12, 10),
    )


def test_writer_busy_no_wait_and_verified_history(repos: tuple[Path, Path]) -> None:
    a = TelegramWriterClaims(GitStateRef(repos[0], "state/test"), -100123)
    b = TelegramWriterClaims(GitStateRef(repos[1], "state/test"), -100123)
    claim = begin_claim(a)
    with pytest.raises(WriterBusy):
        begin_claim(b, "post-two", "c")
    receipt = a.finish(claim, state="verified", evidence_sha256="sha256:" + "d" * 64, message_id=42)
    assert receipt.message_id == 42
    with pytest.raises(AlreadyAttempted):
        begin_claim(b, "post-one", "c")
    with pytest.raises(AlreadyAttempted):
        begin_claim(b, "different-id", "a")
    next_claim = begin_claim(b, "post-two", "c")
    assert next_claim.attempt_id != claim.attempt_id
    with pytest.raises(StateRefError):
        a.finish(claim, state="unknown", evidence_sha256="sha256:" + "e" * 64)


def test_unknown_blocks_every_writer_until_reconciliation(repos: tuple[Path, Path]) -> None:
    a = TelegramWriterClaims(GitStateRef(repos[0], "state/test"), -100123)
    b = TelegramWriterClaims(GitStateRef(repos[1], "state/test"), -100123)
    claim = begin_claim(a)
    a.finish(claim, state="unknown", evidence_sha256="sha256:" + "d" * 64)
    with pytest.raises(AlreadyAttempted):
        begin_claim(b, "post-one")
    with pytest.raises(AlreadyAttempted):
        begin_claim(b, "different-id", "a")
    with pytest.raises(WriterBusy):
        begin_claim(b, "new-id", "c")
    with pytest.raises(WriterBusy):
        b.require_idle()


def test_invalid_receipt_leaves_active_claim(repos: tuple[Path, Path]) -> None:
    a = TelegramWriterClaims(GitStateRef(repos[0], "state/test"), -100123)
    b = TelegramWriterClaims(GitStateRef(repos[1], "state/test"), -100123)
    claim = begin_claim(a)
    with pytest.raises(ValueError):
        a.finish(claim, state="verified", evidence_sha256="sha256:" + "d" * 64)
    with pytest.raises(WriterBusy):
        begin_claim(b, "post-two", "c")
    with pytest.raises(StateRefError):
        a.finish(
            claim.model_copy(update={"attempt_id": "f" * 32}), state="unknown", evidence_sha256="sha256:" + "d" * 64
        )


def test_lost_claim_acknowledgement_never_returns_ownership(
    repos: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    store = GitStateRef(repos[0], "state/test")
    writer = TelegramWriterClaims(store, -100123)
    original = store.compare_and_swap

    def lose_ack(snapshot: StateSnapshot, files: Mapping[str, bytes]) -> StateSnapshot:
        result = original(snapshot, files)
        raise StateRefUncertain(result.tip)

    monkeypatch.setattr(store, "compare_and_swap", lose_ack)
    with pytest.raises(StateRefUncertain):
        begin_claim(writer)
    other = TelegramWriterClaims(GitStateRef(repos[1], "state/test"), -100123)
    with pytest.raises(AlreadyAttempted):
        begin_claim(other)
    with pytest.raises(WriterBusy):
        begin_claim(other, "different", "c")


def test_corrupt_active_state_blocks_new_attempt(repos: tuple[Path, Path]) -> None:
    store = GitStateRef(repos[0], "state/test")
    store.compare_and_swap(store.snapshot(), {"telegram-writer/v1/100123/active.json": b"{}"})
    with pytest.raises(ValueError):
        begin_claim(TelegramWriterClaims(store, -100123))


def test_two_chat_targets_do_not_share_active_slot(repos: tuple[Path, Path]) -> None:
    store = GitStateRef(repos[0], "state/test")
    first = begin_claim(TelegramWriterClaims(store, -100123))
    second = begin_claim(TelegramWriterClaims(store, -100456))
    assert first.chat_id != second.chat_id


def test_writer_claim_and_external_state_change_are_one_atomic_transaction(
    repos: tuple[Path, Path],
) -> None:
    left, right = repos
    store = GitStateRef(left, "state/test")
    writer = TelegramWriterClaims(store, -100123)
    original = store.snapshot()
    assert store.read_file(original, "ledger.json") is None
    newline = bytes([10])

    claim = writer.begin(
        project_key="test-channel",
        bot_id=123,
        publication_id="post-atomic",
        content_sha256="sha256:" + "a" * 64,
        payload_sha256="sha256:" + "b" * 64,
        runtime_sha="c" * 40,
        dispatch_mode="manual",
        publication_date=date(2026, 12, 10),
        attempt_id="1" * 32,
        expected_files={"ledger.json": None},
        extra_files={"ledger.json": b"dispatching" + newline},
    )
    reader = GitStateRef(right, "state/test")
    current = reader.snapshot()
    assert reader.read_file(current, "ledger.json") == b"dispatching" + newline
    assert TelegramWriterClaims(reader, -100123).read_record(claim).state == "dispatching"

    terminal = writer.finish(
        claim,
        state="verified",
        evidence_sha256="sha256:" + "d" * 64,
        message_id=43,
        expected_files={"ledger.json": b"dispatching" + newline, "receipts/1.json": None},
        extra_files={"ledger.json": b"published" + newline, "receipts/1.json": b"receipt" + newline},
    )
    current = reader.snapshot()
    assert reader.read_file(current, "ledger.json") == b"published" + newline
    assert reader.read_file(current, "receipts/1.json") == b"receipt" + newline
    assert (
        reader.read_file(current, "telegram-writer/v1/100123/active.json")
        == terminal.model_dump_json().encode("utf-8") + newline
    )


def test_writer_claim_rejects_stale_expected_state_without_claiming(repos: tuple[Path, Path]) -> None:
    left, right = repos
    a = GitStateRef(left, "state/test")
    b = GitStateRef(right, "state/test")
    b.compare_and_swap(b.snapshot(), {"ledger.json": b"newer"})
    writer = TelegramWriterClaims(a, -100123)
    with pytest.raises(StateRefConflict):
        writer.begin(
            project_key="test-channel",
            bot_id=123,
            publication_id="post-stale",
            content_sha256="sha256:" + "a" * 64,
            payload_sha256="sha256:" + "b" * 64,
            runtime_sha="c" * 40,
            dispatch_mode="manual",
            publication_date=date(2026, 12, 10),
            expected_files={"ledger.json": None},
            extra_files={"ledger.json": b"stale"},
        )
    assert writer.active_record() is None


def test_verified_manual_claim_closes_same_day_manual_and_scheduled_writes(
    repos: tuple[Path, Path],
) -> None:
    from datetime import date

    writer = TelegramWriterClaims(GitStateRef(repos[0], "state/test"), -100123)
    claim = writer.begin(
        project_key="test-channel",
        bot_id=123,
        publication_id="manual-post",
        content_sha256="sha256:" + "a" * 64,
        payload_sha256="sha256:" + "b" * 64,
        runtime_sha="c" * 40,
        dispatch_mode="manual",
        publication_date=date(2026, 12, 10),
    )
    writer.finish(claim, state="verified", evidence_sha256="sha256:" + "d" * 64, message_id=10)

    with pytest.raises(WriterBusy, match="manual channel slot"):
        writer.begin(
            project_key="test-channel",
            bot_id=123,
            publication_id="scheduled-same-day",
            content_sha256="sha256:" + "e" * 64,
            payload_sha256="sha256:" + "f" * 64,
            runtime_sha="c" * 40,
            dispatch_mode="scheduled",
            publication_date=date(2026, 12, 10),
        )
    with pytest.raises(WriterBusy, match="manual channel slot"):
        writer.begin(
            project_key="test-channel",
            bot_id=123,
            publication_id="manual-same-day",
            content_sha256="sha256:" + "1" * 64,
            payload_sha256="sha256:" + "2" * 64,
            runtime_sha="c" * 40,
            dispatch_mode="manual",
            publication_date=date(2026, 12, 10),
        )

    next_day = writer.begin(
        project_key="test-channel",
        bot_id=123,
        publication_id="scheduled-next-day",
        content_sha256="sha256:" + "3" * 64,
        payload_sha256="sha256:" + "4" * 64,
        runtime_sha="c" * 40,
        dispatch_mode="scheduled",
        publication_date=date(2026, 12, 11),
    )
    assert next_day.publication_date == date(2026, 12, 11)


@pytest.mark.parametrize(
    "path",
    [
        "telegram-writer/v1/100123/active.json",
        "telegram-writer/v1/100456/identity/protected.json",
        "TELEGRAM-WRITER/v1/100456/content/protected.json",
        "telegram-writer/v1/100123/attempts/" + "f" * 32 + ".json",
    ],
)
def test_extra_state_cannot_replace_any_reserved_writer_history(repos: tuple[Path, Path], path: str) -> None:
    store = GitStateRef(repos[0], "state/test")
    writer = TelegramWriterClaims(store, -100123)
    before = store.snapshot()
    with pytest.raises(ValueError, match="reserved writer history"):
        writer.begin(
            project_key="test-channel",
            bot_id=123,
            publication_id="post-extra",
            content_sha256="sha256:" + "a" * 64,
            payload_sha256="sha256:" + "b" * 64,
            runtime_sha="c" * 40,
            dispatch_mode="scheduled",
            publication_date=date(2026, 12, 10),
            attempt_id="1" * 32,
            expected_files={path: None},
            extra_files={path: b"bad"},
        )
    assert store.snapshot() == before


def test_extra_state_requires_expected_prior_value(repos: tuple[Path, Path]) -> None:
    store = GitStateRef(repos[0], "state/test")
    writer = TelegramWriterClaims(store, -100123)
    before = store.snapshot()
    with pytest.raises(ValueError, match="prior-value expectation"):
        writer.begin(
            project_key="test-channel",
            bot_id=123,
            publication_id="post-extra",
            content_sha256="sha256:" + "a" * 64,
            payload_sha256="sha256:" + "b" * 64,
            runtime_sha="c" * 40,
            dispatch_mode="scheduled",
            publication_date=date(2026, 12, 10),
            extra_files={"history.txt": b"bad"},
        )
    assert store.snapshot() == before
    claim = begin_claim(writer)
    with pytest.raises(ValueError, match="prior-value expectation"):
        writer.finish(
            claim,
            state="verified",
            evidence_sha256="sha256:" + "d" * 64,
            message_id=42,
            extra_files={"history.txt": b"bad"},
        )
    assert writer.read_record(claim).state == "dispatching"


def test_atomic_commit_uses_service_identity_without_git_config(
    repos: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from video_channel_manager.telegram_state_ref import STATE_COMMIT_EMAIL, STATE_COMMIT_NAME

    left, right = repos
    git(left, "config", "--unset", "user.name")
    git(left, "config", "--unset", "user.email")
    empty = tmp_path / "empty-git-config"
    empty.write_bytes(b"")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(empty))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for key in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "EMAIL"):
        monkeypatch.delenv(key, raising=False)

    store = GitStateRef(left, "state/test")
    result = store.compare_and_swap(store.snapshot(), {"writer/identity-proof.json": b"proof"})
    expected = f"{STATE_COMMIT_NAME} <{STATE_COMMIT_EMAIL}>"
    assert git(left, "show", "-s", "--format=%an <%ae>", result.tip) == expected
    assert git(left, "show", "-s", "--format=%cn <%ce>", result.tip) == expected
    reader = GitStateRef(right, "state/test")
    assert reader.snapshot() == result
    assert reader.read_file(result, "writer/identity-proof.json") == b"proof"


def test_atomic_commit_does_not_inherit_other_process_identity(
    repos: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from video_channel_manager.telegram_state_ref import STATE_COMMIT_EMAIL, STATE_COMMIT_NAME

    left, _ = repos
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Unrelated operator")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "operator@example.invalid")
    store = GitStateRef(left, "state/test")
    result = store.compare_and_swap(store.snapshot(), {"writer/identity-proof.json": b"proof"})
    expected = f"{STATE_COMMIT_NAME} <{STATE_COMMIT_EMAIL}>"
    assert git(left, "show", "-s", "--format=%an <%ae>", result.tip) == expected
    assert git(left, "show", "-s", "--format=%cn <%ce>", result.tip) == expected
    assert git(left, "config", "--local", "user.name") == "VCM Test"


def test_workflow_and_immediate_share_one_channel_admission(repos: tuple[Path, Path]) -> None:
    from video_channel_manager.telegram_writer_claims import TelegramChannelAdmission

    first = GitStateRef(repos[0], "state/test")
    second = GitStateRef(repos[1], "state/test")
    workflow = TelegramChannelAdmission(first, -100123)
    direct = TelegramWriterClaims(second, -100123)
    owner = "workflow:123:1:publish"
    runtime = "a" * 40
    record = workflow.acquire_workflow(owner, runtime)
    assert record.released_at is None
    with pytest.raises(WriterBusy):
        begin_claim(direct)
    with pytest.raises(WriterBusy):
        direct.require_idle()
    with pytest.raises(StateRefError):
        workflow.release_workflow("workflow:124:1:publish", runtime)
    with pytest.raises(StateRefError):
        workflow.release_workflow(owner, "b" * 40)
    workflow.require_held(owner, runtime)
    assert workflow.release_workflow(owner, runtime).released_at is not None

    claim = begin_claim(direct)
    direct.admission.require_held(f"publication:{claim.attempt_id}", claim.runtime_sha)
    with pytest.raises(WriterBusy):
        workflow.acquire_workflow(owner, runtime)
    with pytest.raises(ValueError):
        workflow.release_workflow(f"publication:{claim.attempt_id}", claim.runtime_sha)
    direct.finish(claim, state="verified", evidence_sha256="sha256:" + "d" * 64, message_id=42)
    workflow.require_idle()
    assert workflow.acquire_workflow("workflow:125:1:publish", runtime).released_at is None


def test_unknown_direct_outcome_retains_workflow_admission(repos: tuple[Path, Path]) -> None:
    from video_channel_manager.telegram_writer_claims import TelegramChannelAdmission

    direct = TelegramWriterClaims(GitStateRef(repos[0], "state/test"), -100123)
    workflow = TelegramChannelAdmission(GitStateRef(repos[1], "state/test"), -100123)
    claim = begin_claim(direct)
    direct.finish(claim, state="unknown", evidence_sha256="sha256:" + "d" * 64)
    with pytest.raises(WriterBusy):
        workflow.acquire_workflow("workflow:123:1:publish", "a" * 40)
    direct.admission.require_held(f"publication:{claim.attempt_id}", claim.runtime_sha)
    with pytest.raises(ValueError):
        workflow.release_workflow(f"publication:{claim.attempt_id}", claim.runtime_sha)


def test_confirmed_absent_direct_outcome_releases_workflow_admission(repos: tuple[Path, Path]) -> None:
    from video_channel_manager.telegram_writer_claims import TelegramChannelAdmission

    direct = TelegramWriterClaims(GitStateRef(repos[0], "state/test"), -100123)
    workflow = TelegramChannelAdmission(GitStateRef(repos[1], "state/test"), -100123)
    claim = begin_claim(direct)
    direct.finish(claim, state="not_dispatched", evidence_sha256="sha256:" + "d" * 64)
    workflow.require_idle()
    workflow.acquire_workflow("workflow:123:1:publish", "a" * 40)


def test_admission_cannot_be_overwritten_by_extra_state_files(repos: tuple[Path, Path]) -> None:
    from video_channel_manager.telegram_writer_claims import TelegramChannelAdmission

    direct = TelegramWriterClaims(GitStateRef(repos[0], "state/test"), -100123)
    workflow = TelegramChannelAdmission(GitStateRef(repos[1], "state/test"), -100123)
    path = workflow.path
    with pytest.raises(ValueError, match="reserved"):
        direct.begin(
            project_key="lord-god-strength",
            bot_id=123,
            publication_id="post-extra",
            content_sha256="sha256:" + "a" * 64,
            payload_sha256="sha256:" + "b" * 64,
            runtime_sha="c" * 40,
            dispatch_mode="manual",
            publication_date=date(2026, 12, 10),
            expected_files={path: None},
            extra_files={path: b"bad"},
        )
    workflow.require_idle()
