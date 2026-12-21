"""Offline cross-lane quote-batch barrier for Charnock V4 sends."""

from __future__ import annotations

import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from video_channel_manager import lordchrist_charnock_quote_guard as guard
from video_channel_manager.lordchrist_quote_batch import QuoteBatchLedger
from video_channel_manager.telegram_models import LedgerEntry

ROOT = Path(__file__).resolve().parents[1]


def _ledger(state: str) -> QuoteBatchLedger:
    pub = "lordchrist-guard-fixture"
    entry_args: dict = {"publication_id": pub, "payload_sha256": "sha256:" + "1" * 64}
    if state in {"dispatching", "unknown"}:
        entry_args.update(
            state=state,
            provider_effect="may_exist",
            intent_id="fixture-intent",
            dispatch_mode="scheduled",
            scheduled_slot="morning",
            workflow_run_id="1",
            workflow_run_attempt="1",
            github_sha="1" * 40,
            github_workflow_sha="1" * 40,
            attempted_at_utc=datetime(2026, 12, 19, tzinfo=UTC),
            actual_chat_id=-1001295216957,
            actual_chat_username="lordchrist",
            bot_id=123,
            bot_username="fixture_bot",
        )
    entry = LedgerEntry(**entry_args)
    return QuoteBatchLedger(
        schema_name="video-channel-manager.telegram-quote-batch-ledger",
        schema_version=1,
        release_id="lordchrist-quote-v7-fixture",
        predecessor_queue_digest="sha256:" + "2" * 64,
        predecessor_ledger_sha256="sha256:" + "3" * 64,
        queue_digest="sha256:" + "4" * 64,
        entries={pub: entry},
    )


def _repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    state, origin = tmp_path / "state", tmp_path / "origin.git"
    state.mkdir()
    origin.mkdir()
    git = guard._state_git
    git(origin, "init", "--bare")
    git(state, "init")
    git(state, "config", "user.name", "Offline fixture")
    git(state, "config", "user.email", "fixture@example.test")
    git(state, "checkout", "-b", "state/lordchrist-telegram")
    (state / "fixture.txt").write_text("protected state")
    git(state, "add", "fixture.txt")
    git(state, "commit", "--no-gpg-sign", "-m", "offline state")
    git(state, "remote", "add", "origin", str(origin))
    git(state, "push", "origin", "HEAD:refs/heads/state/lordchrist-telegram")
    monkeypatch.setattr(
        guard,
        "_require_state_origin",
        lambda checkout: (
            None if git(checkout, "remote", "get-url", "origin") == str(origin) else pytest.fail("wrong fixture origin")
        ),
    )
    return state, origin


def _commit(state: Path, *, message: str = "fixture update") -> None:
    git = guard._state_git
    git(state, "add", "-A")
    git(state, "commit", "--no-gpg-sign", "-m", message)
    git(state, "push", "origin", "HEAD:refs/heads/state/lordchrist-telegram")


def _write_ledger(state: Path, state_name: str) -> Path:
    path = state / guard._LEDGER
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_ledger(state_name).model_dump_json(), encoding="utf-8")
    return path


def test_uninitialized_batch_is_safe_only_with_complete_clean_remote_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state, _origin = _repo(tmp_path, monkeypatch)
    before = guard._state_git(state, "rev-parse", "HEAD")
    guard.require_clear_quote_batch_for_charnock(state)
    assert guard._state_git(state, "rev-parse", "HEAD") == before
    original = guard._state_git

    def shallow(root, *args):
        if args == ("rev-parse", "--is-shallow-repository"):
            return "true"
        return original(root, *args)

    monkeypatch.setattr(guard, "_state_git", shallow)
    with pytest.raises(ValueError, match="complete protected history"):
        guard.require_clear_quote_batch_for_charnock(state)


@pytest.mark.parametrize("status", ["dispatching", "unknown"])
def test_uncertain_quote_effect_blocks_charnock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str) -> None:
    state, _origin = _repo(tmp_path, monkeypatch)
    _write_ledger(state, status)
    _commit(state)
    with pytest.raises(ValueError, match="unresolved quote batch effect"):
        guard.require_clear_quote_batch_for_charnock(state)


def test_pending_quote_batch_is_safe_but_deleted_history_is_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state, _origin = _repo(tmp_path, monkeypatch)
    path = _write_ledger(state, "pending")
    _commit(state)
    guard.require_clear_quote_batch_for_charnock(state)
    path.unlink()
    _commit(state)
    with pytest.raises(ValueError, match="existed in history"):
        guard.require_clear_quote_batch_for_charnock(state)


def test_malformed_redirected_dirty_or_stale_protected_state_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state, origin = _repo(tmp_path, monkeypatch)
    path = _write_ledger(state, "pending")
    _commit(state)
    path.write_text("malformed")
    with pytest.raises(ValueError, match="clean protected state"):
        guard.require_clear_quote_batch_for_charnock(state)
    _commit(state)
    with pytest.raises(ValueError, match="invalid protected quote batch"):
        guard.require_clear_quote_batch_for_charnock(state)
    path.unlink()
    target = tmp_path / "outside.json"
    target.write_text(_ledger("pending").model_dump_json())
    path.symlink_to(target)
    _commit(state)
    with pytest.raises(ValueError, match="redirected"):
        guard.require_clear_quote_batch_for_charnock(state)
    path.unlink()
    path.write_text(_ledger("pending").model_dump_json())
    _commit(state)
    other = tmp_path / "other"
    git = guard._state_git
    git(tmp_path, "clone", "--branch", "state/lordchrist-telegram", str(origin), str(other))
    git(other, "config", "user.name", "Offline competitor")
    git(other, "config", "user.email", "fixture@example.test")
    (other / "fixture.txt").write_text("advanced")
    _commit(other)
    with pytest.raises(ValueError, match="exact current remote"):
        guard.require_clear_quote_batch_for_charnock(state)


def test_charnock_barrier_is_enforced_inside_new_send_stages_only() -> None:
    shell = (ROOT / "scripts/lordchrist_charnock_reschedule.sh").read_text()
    source = (ROOT / "src/video_channel_manager/lordchrist_charnock_reschedule.py").read_text()
    reconcile = shell.split('if [[ "${RECOVERY_MODE:-send}" == "reconcile" ]]; then', 1)[1].split("\nfi\n", 1)[0]
    assert "stage reconcile" in reconcile and "exit 0" in reconcile and "--unshallow" not in reconcile
    assert shell.index("--unshallow") < shell.index("stage prepare") < shell.index("stage send")
    assert "owner_dispatch_contract(version)" in shell  # V4 dispatch contract was retained.
    assert source.index('if args.stage == "reconcile":') < source.index('if args.stage in {"prepare", "send"}:')
    assert source.index(
        "_require_quote_batch_barrier(args, ledger_path)", source.index('if args.stage == "send":')
    ) < source.index("sent = transport.post_json(")


@pytest.mark.parametrize("case", ["clear", "blocked_before", "blocked_after", "reconcile"])
def test_charnock_shell_mock_barrier_controls_send_without_blocking_recovery(tmp_path: Path, case: str) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls.log"
    counter = tmp_path / "counter"
    ledger = tmp_path / ".state/lordchrist/content/telegram/lordchrist/telegraph-v1/publication-ledger.json"
    ledger.parent.mkdir(parents=True)
    ledger.write_text("fixture")
    scripts = {
        "gh": "#!/bin/bash\necho 1111111111111111111111111111111111111111\n",
        "sleep": "#!/bin/bash\nexit 0\n",
        "git": r"""#!/bin/bash
args=" $* "
if [[ "$args" == *" diff --cached --quiet "* ]]; then exit 1; fi
if [[ "$args" == *" rev-parse --is-shallow-repository "* ]]; then echo false; exit 0; fi
if [[ "$args" == *" rev-parse HEAD "* ]]; then echo 1111111111111111111111111111111111111111; exit 0; fi
if [[ "$args" == *" ls-remote "* ]]; then printf '1111111111111111111111111111111111111111\trefs/heads/state/lordchrist-telegram\n'; exit 0; fi
exit 0
""",
        "python": r"""#!/bin/bash
if [[ "$1" == "-m" && "$2" == "video_channel_manager.lordchrist_charnock_reschedule" ]]; then
  if [[ "$3" == "prepare" || "$3" == "send" ]]; then
    n=0; [[ -f "$TEST_COUNTER" ]] && n=$(cat "$TEST_COUNTER"); n=$((n+1)); echo "$n" > "$TEST_COUNTER"
    echo "barrier-$n" >> "$TEST_LOG"
    [[ "$TEST_CASE" == "blocked_before" && "$n" == "1" ]] && exit 1
    [[ "$TEST_CASE" == "blocked_after" && "$n" == "2" ]] && exit 1
  fi
  echo "stage-$3" >> "$TEST_LOG"
fi
exit 0
""",
    }
    for name, text in scripts.items():
        path = bin_dir / name
        path.write_text(text)
        path.chmod(0o755)
    env = dict(
        os.environ,
        PATH=f"{bin_dir}:{os.environ['PATH']}",
        TEST_LOG=str(log),
        TEST_COUNTER=str(counter),
        TEST_CASE=case,
        GITHUB_RUN_ATTEMPT="1",
        GITHUB_REF="refs/heads/main",
        GITHUB_EVENT_NAME="schedule",
        GITHUB_REPOSITORY="FedorMilovanov/video-channel-manager",
        GITHUB_SHA="1" * 40,
        GITHUB_RUN_ID="123",
        PUBLICATION_ID="lordchrist-telegraph-charnock-11",
        LEDGER_PATH=str(ledger),
        RECOVERY_MODE="reconcile" if case == "reconcile" else "send",
        RECOVERY_READBACK_ONLY="false",
        EXPECTED_RECEIPT_SHA256="a" * 64,
    )
    result = subprocess.run(
        ["bash", str(ROOT / "scripts/lordchrist_charnock_reschedule.sh")],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    calls = log.read_text().splitlines()
    if case == "clear":
        assert result.returncode == 0 and calls == [
            "barrier-1",
            "stage-prepare",
            "barrier-2",
            "stage-send",
            "stage-verify",
        ]
    elif case == "blocked_before":
        assert result.returncode != 0 and calls == ["barrier-1"]
    elif case == "blocked_after":
        assert result.returncode != 0 and calls == ["barrier-1", "stage-prepare", "barrier-2"]
    else:
        assert result.returncode == 0 and calls == ["stage-reconcile"]


def test_deleted_batch_dispatch_history_cannot_be_mistaken_for_first_activation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state, _origin = _repo(tmp_path, monkeypatch)
    evidence = state / guard._EVIDENCE / "123-1" / "dispatch.json"
    evidence.parent.mkdir(parents=True)
    evidence.write_text("fixture")
    _commit(state)
    evidence.unlink()
    _commit(state)
    with pytest.raises(ValueError, match="existed in history"):
        guard.require_clear_quote_batch_for_charnock(state)


def test_remote_state_advance_during_barrier_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, _origin = _repo(tmp_path, monkeypatch)
    original = guard._state_git
    reads = 0

    def changing_remote(root, *args):
        nonlocal reads
        if args and args[0] == "ls-remote":
            reads += 1
            if reads == 2:
                return "f" * 40 + " refs/heads/state/lordchrist-telegram"
        return original(root, *args)

    monkeypatch.setattr(guard, "_state_git", changing_remote)
    with pytest.raises(ValueError, match="advanced while checking"):
        guard.require_clear_quote_batch_for_charnock(state)
    assert reads == 2


def test_unshallow_fetch_recovers_deleted_batch_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, origin = _repo(tmp_path, monkeypatch)
    path = _write_ledger(state, "pending")
    _commit(state)
    path.unlink()
    _commit(state)
    clone = tmp_path / "shallow"
    git = guard._state_git
    git(tmp_path, "clone", "--depth", "1", "--branch", "state/lordchrist-telegram", origin.as_uri(), str(clone))
    # Local file URL is confined to this test, never a production transport.
    monkeypatch.setattr(guard, "_require_state_origin", lambda _root: None)
    assert git(clone, "rev-parse", "--is-shallow-repository") == "true"
    with pytest.raises(ValueError, match="complete protected history"):
        guard.require_clear_quote_batch_for_charnock(clone)
    git(
        clone,
        "fetch",
        "--unshallow",
        "origin",
        "+refs/heads/state/lordchrist-telegram:refs/remotes/origin/state/lordchrist-telegram",
    )
    assert git(clone, "rev-parse", "--is-shallow-repository") == "false"
    with pytest.raises(ValueError, match="existed in history"):
        guard.require_clear_quote_batch_for_charnock(clone)


@pytest.mark.parametrize("stage", ["prepare", "send"])
@pytest.mark.parametrize("status", ["dispatching", "unknown"])
def test_direct_charnock_stage_checks_real_quote_state_before_effect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str, status: str
) -> None:
    import argparse
    from types import SimpleNamespace

    from video_channel_manager import lordchrist_charnock_reschedule as charnock

    state, _origin = _repo(tmp_path, monkeypatch)
    canonical = tmp_path / ".state/lordchrist"
    canonical.parent.mkdir(parents=True)
    state.rename(canonical)
    _write_ledger(canonical, status)
    ledger_path = canonical / "content/telegram/lordchrist/telegraph-v1/publication-ledger.json"
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    ledger_path.write_text("fixture")
    _commit(canonical)
    args = argparse.Namespace(stage=stage, repo_root=tmp_path, ledger=ledger_path, now=None, publication_id="fixture")
    monkeypatch.setattr(charnock, "_require_execution_context", lambda _args: None)
    monkeypatch.setattr(charnock, "_require_approved_recovery_trigger", lambda _args: None)
    monkeypatch.setattr(charnock, "_ledger", lambda _args: (ledger_path, {}))
    monkeypatch.setattr(charnock, "_select_due", lambda *_a, **_kw: ({}, None, SimpleNamespace(), {}))
    monkeypatch.setattr(charnock, "_proof_page", lambda *_a: pytest.fail("unexpected provider read"))
    monkeypatch.setattr(charnock, "save_ledger", lambda *_a: pytest.fail("unexpected state write"))
    with pytest.raises(ValueError, match="unresolved quote batch effect"):
        charnock.execute(args)


def test_charnock_direct_stage_rejects_noncanonical_ledger_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import argparse

    from video_channel_manager import lordchrist_charnock_reschedule as charnock

    args = argparse.Namespace(repo_root=tmp_path)
    monkeypatch.setattr(charnock, "require_clear_quote_batch_for_charnock", lambda *_: pytest.fail("not canonical"))
    with pytest.raises(RuntimeError, match="canonical protected state ledger"):
        charnock._require_quote_batch_barrier(args, tmp_path / "wrong-ledger.json")


def test_direct_receipt_reconciliation_remains_available_during_uncertain_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import argparse

    from video_channel_manager import lordchrist_charnock_reschedule as charnock

    args = argparse.Namespace(stage="reconcile", repo_root=tmp_path, now=None, publication_id="fixture")
    monkeypatch.setattr(charnock, "_require_execution_context", lambda _args: None)
    monkeypatch.setattr(charnock, "_require_approved_recovery_trigger", lambda _args: None)
    monkeypatch.setattr(charnock, "_ledger", lambda _args: (tmp_path / "ledger", {}))
    monkeypatch.setattr(charnock, "_reconcile_sent", lambda *_a, **_kw: {"stage": "verified"})
    monkeypatch.setattr(charnock, "_require_quote_batch_barrier", lambda *_: pytest.fail("must not block recovery"))
    assert charnock.execute(args) == {"stage": "verified"}


@pytest.mark.parametrize("status", ["pending", "dispatching", "unknown"])
def test_future_v9_effect_barrier_for_charnock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str) -> None:
    state, _ = _repo(tmp_path, monkeypatch)
    path = state / guard._V9_LEDGER
    path.parent.mkdir(parents=True, exist_ok=True)
    v9 = _ledger(status).model_copy(update={"release_id": "lordchrist-quote-v9-christmas-2026"})
    path.write_text(v9.model_dump_json(), encoding="utf-8")
    _commit(state)
    if status == "pending":
        guard.require_clear_quote_batch_for_charnock(state)
        path.unlink()
        _commit(state)
        with pytest.raises(ValueError, match="existed in history"):
            guard.require_clear_quote_batch_for_charnock(state)
    else:
        with pytest.raises(ValueError, match="unresolved quote batch effect blocks Charnock"):
            guard.require_clear_quote_batch_for_charnock(state)


def test_future_v9_wrong_identity_blocks_charnock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, _ = _repo(tmp_path, monkeypatch)
    path = state / guard._V9_LEDGER
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_ledger("pending").model_dump_json(), encoding="utf-8")
    _commit(state)
    with pytest.raises(ValueError, match="invalid protected quote batch v9 release identity"):
        guard.require_clear_quote_batch_for_charnock(state)


def test_missing_v9_ledger_with_dispatch_history_is_not_safe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, _ = _repo(tmp_path, monkeypatch)
    evidence = state / guard._V9_EVIDENCE / "fixture" / "dispatch.json"
    evidence.parent.mkdir(parents=True)
    evidence.write_text("{}", encoding="utf-8")
    _commit(state)
    with pytest.raises(ValueError, match="existed in history"):
        guard.require_clear_quote_batch_for_charnock(state)
