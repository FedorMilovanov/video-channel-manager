from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from video_channel_manager.telegram_dispatch_claim import (
    _DispatchClaimCreation,
    _consume_dispatch_claim_creation,
    _discard_dispatch_claim_creation,
    claim_lease_document,
    claim_lease_path,
    consume_dispatch_claim,
    _consume_dispatch_claim_with_creation,
    describe_claim,
    dispatch_state_paths,
    verify_committed_dispatch_claim,
    verify_unclaimed_pre_send_intent,
)

BRANCH = "state/test-telegram"
CLAIM = Path("content/telegram/test/.ledger.json.dispatch-claims/exact.json")
ENVELOPE = '{"intent_id":"same-intent"}'


def git(root: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=15, check=False)
    if result.returncode:
        raise ValueError(f"Git {args[0]} failed")
    return result.stdout.strip()


def consume(root, branch, claim, envelope, runner):
    return consume_dispatch_claim(root, branch, claim, envelope, git(root, "rev-parse", "HEAD"), runner)


@pytest.fixture
def repository(tmp_path):
    origin = tmp_path / "origin.git"
    origin.mkdir()
    git(origin, "init", "--bare")
    seed = tmp_path / "seed"
    seed.mkdir()
    git(seed, "init")
    git(seed, "config", "user.name", "Offline fixture")
    git(seed, "config", "user.email", "fixture@example.test")
    git(seed, "checkout", "-b", BRANCH)
    (seed / "ledger.json").write_text("dispatching\n", encoding="utf-8")
    git(seed, "add", "ledger.json")
    git(seed, "commit", "--no-gpg-sign", "-m", "intent")
    git(seed, "remote", "add", "origin", str(origin))
    git(seed, "push", "origin", BRANCH)

    def clone(name):
        target = tmp_path / name
        git(tmp_path, "clone", "--branch", BRANCH, str(origin), str(target))
        return target.resolve()

    return clone


def test_fresh_clone_and_stale_clone_cannot_consume_existing_claim(repository):
    first, stale = repository("first"), repository("stale")
    claimed = consume(first, BRANCH, first / CLAIM, ENVELOPE, git)
    assert git(first, "rev-parse", "HEAD") == claimed
    fresh = repository("fresh")
    assert (fresh / CLAIM).read_text(encoding="utf-8").strip() == ENVELOPE
    with pytest.raises(ValueError, match="already claimed"):
        consume(fresh, BRANCH, fresh / CLAIM, ENVELOPE, git)
    with pytest.raises(ValueError, match="exact current remote state"):
        consume(stale, BRANCH, stale / CLAIM, ENVELOPE, git)


def test_existing_claim_cannot_be_registered_through_private_creation_transaction(repository):
    root = repository("first")
    consume(root, BRANCH, root / CLAIM, ENVELOPE, git)
    # A witness of an already committed claim is not a new transaction.  The
    # private creation path must use the real Git transaction and fail before
    # returning any capability, even when called directly.
    with pytest.raises(ValueError, match="already claimed"):
        _consume_dispatch_claim_with_creation(root, BRANCH, root / CLAIM, ENVELOPE, git(root, "rev-parse", "HEAD"), git)


def test_private_creation_ignores_a_simulated_git_callback(repository):
    root = repository("first")

    def simulated_git(_root: Path, *_args: str) -> str:
        return "a" * 40

    creation = _consume_dispatch_claim_with_creation(
        root, BRANCH, root / CLAIM, ENVELOPE, git(root, "rev-parse", "HEAD"), simulated_git
    )
    assert creation.commit == git(root, "rev-parse", "HEAD")
    assert creation.commit != "a" * 40
    _discard_dispatch_claim_creation(creation)


def test_forged_claim_creation_is_not_accepted_in_the_same_process():
    forged = _DispatchClaimCreation(
        commit="a" * 40,
        envelope_sha256=hashlib.sha256(ENVELOPE.encode("utf-8")).hexdigest(),
        _token="forged-not-registered",
    )
    with pytest.raises(ValueError, match="unknown or already consumed"):
        _consume_dispatch_claim_creation(forged, forged.envelope_sha256)


def test_claim_creation_capability_is_transaction_bound_and_one_shot(repository):
    root = repository("first")
    creation = _consume_dispatch_claim_with_creation(
        root, BRANCH, root / CLAIM, ENVELOPE, git(root, "rev-parse", "HEAD"), git
    )
    commit = git(root, "rev-parse", "HEAD")
    envelope_sha256 = hashlib.sha256(ENVELOPE.encode("utf-8")).hexdigest()
    assert _consume_dispatch_claim_creation(creation, envelope_sha256) == commit
    with pytest.raises(ValueError, match="unknown or already consumed"):
        _consume_dispatch_claim_creation(creation, envelope_sha256)


def test_claim_creation_capability_mismatch_is_consumed_and_fail_closed(repository):
    root = repository("first")
    creation = _consume_dispatch_claim_with_creation(
        root, BRANCH, root / CLAIM, ENVELOPE, git(root, "rev-parse", "HEAD"), git
    )
    with pytest.raises(ValueError, match="does not match"):
        _consume_dispatch_claim_creation(creation, "0" * 64)
    with pytest.raises(ValueError, match="unknown or already consumed"):
        _consume_dispatch_claim_creation(creation, hashlib.sha256(ENVELOPE.encode("utf-8")).hexdigest())


def test_unused_claim_creation_can_be_revoked_without_authorizing_send(repository):
    root = repository("first")
    creation = _consume_dispatch_claim_with_creation(
        root, BRANCH, root / CLAIM, ENVELOPE, git(root, "rev-parse", "HEAD"), git
    )
    _discard_dispatch_claim_creation(creation)
    with pytest.raises(ValueError, match="unknown or already consumed"):
        _consume_dispatch_claim_creation(creation, hashlib.sha256(ENVELOPE.encode("utf-8")).hexdigest())


def test_claim_creation_does_not_survive_process_restart(repository):
    root = repository("first")
    creation = _consume_dispatch_claim_with_creation(
        root, BRANCH, root / CLAIM, ENVELOPE, git(root, "rev-parse", "HEAD"), git
    )
    envelope_sha256 = hashlib.sha256(ENVELOPE.encode("utf-8")).hexdigest()
    program = (
        "import sys\n"
        "from video_channel_manager.telegram_dispatch_claim import "
        "_DispatchClaimCreation, _consume_dispatch_claim_creation\n"
        "creation = _DispatchClaimCreation(sys.argv[1], sys.argv[2], sys.argv[3])\n"
        "try:\n"
        "    _consume_dispatch_claim_creation(creation, sys.argv[2])\n"
        "except ValueError as exc:\n"
        "    assert 'unknown or already consumed' in str(exc)\n"
        "else:\n"
        "    raise AssertionError('creation survived process restart')\n"
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    try:
        result = subprocess.run(
            [sys.executable, "-c", program, creation.commit, envelope_sha256, creation._token],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
            env=env,
        )
    finally:
        _discard_dispatch_claim_creation(creation)
    assert result.returncode == 0, result.stderr


def test_two_clean_clones_racing_for_one_claim_have_one_winner(repository):
    roots = [repository("a"), repository("b")]
    barrier = Barrier(2)

    def racing_git(root, *args):
        if args[0] == "push":
            barrier.wait(timeout=10)
        return git(root, *args)

    def attempt(root):
        try:
            return consume(root, BRANCH, root / CLAIM, ENVELOPE, racing_git)
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = list(pool.map(attempt, roots))
    assert sum(value is not None for value in winners) == 1
    assert git(roots[0], "rev-parse", "HEAD") != git(roots[1], "rev-parse", "HEAD")
    fresh = repository("fresh")
    assert git(fresh, "rev-parse", "HEAD") in winners
    with pytest.raises(ValueError, match="already claimed"):
        consume(fresh, BRANCH, fresh / CLAIM, ENVELOPE, git)


def test_lost_push_witness_does_not_authorize_reentry(repository):
    root = repository("first")

    def interrupted_git(directory, *args):
        result = git(directory, *args)
        if args[0] == "push":
            raise ValueError("simulated lost push response")
        return result

    with pytest.raises(ValueError, match="lost push response"):
        consume(root, BRANCH, root / CLAIM, ENVELOPE, interrupted_git)
    fresh = repository("fresh")
    with pytest.raises(ValueError, match="already claimed"):
        consume(fresh, BRANCH, fresh / CLAIM, ENVELOPE, git)


def test_dirty_checkout_cannot_claim(repository):
    root = repository("first")
    (root / "ledger.json").write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="must be clean"):
        consume(root, BRANCH, root / CLAIM, ENVELOPE, git)
    assert not (root / CLAIM).exists()


def test_validated_base_cannot_change_before_claim(repository):
    root = repository("first")
    with pytest.raises(ValueError, match="changed after intent validation"):
        consume_dispatch_claim(root, BRANCH, root / CLAIM, ENVELOPE, "0" * 40, git)
    assert not (root / CLAIM).exists()


@pytest.mark.parametrize(
    ("project", "branch", "release", "publication", "ledger", "evidence"),
    [
        (
            "lord-god-strength",
            "state/lordchrist-telegram",
            "lordchrist-quiz-series-04-v1",
            "quiz",
            "lordchrist/quiz/lordchrist-quiz-series-04-ledger.json",
            "lordchrist/quiz-series-dispatches",
        ),
        (
            "lord-god-strength",
            "state/lordchrist-telegram",
            "lordchrist-quiz-series-04-v2",
            "quiz",
            "lordchrist/quiz/lordchrist-quiz-series-04-ledger.json",
            "lordchrist/quiz-series-dispatches",
        ),
        (
            "lord-god-strength",
            "state/lordchrist-telegram",
            "lordchrist-quiz-series-05-v1",
            "lordchrist-quiz-s05-test-01",
            "lordchrist/quiz/lordchrist-quiz-series-05-ledger.json",
            "lordchrist/quiz-series-dispatches",
        ),
        (
            "lord-god-strength",
            "state/lordchrist-telegram",
            "lordchrist-quiz-series-05-v2",
            "lordchrist-quiz-s05-test-01",
            "lordchrist/quiz/lordchrist-quiz-series-05-ledger.json",
            "lordchrist/quiz-series-dispatches",
        ),
        (
            "lord-god-strength",
            "state/lordchrist-telegram",
            "lordchrist-quiz-series-99-v1",
            "lordchrist-quiz-s99-test-01",
            "lordchrist/quiz/lordchrist-quiz-series-99-ledger.json",
            "lordchrist/quiz-series-dispatches",
        ),
        (
            "lord-god-strength",
            "state/lordchrist-telegram",
            "lordchrist-shorts-v1-20261106",
            "short",
            "lordchrist/shorts-v1-publication-ledger.json",
            "lordchrist/dispatches/shorts-v1",
        ),
        (
            "lord-god-strength",
            "state/lordchrist-telegram",
            "lordchrist-shorts-v2-20261106",
            "short",
            "lordchrist/shorts-v2-publication-ledger.json",
            "lordchrist/dispatches/shorts-v2",
        ),
        (
            "svodka",
            "state/svodka-telegram",
            "svodka-release",
            "post",
            "svodka/publication-ledger.json",
            "svodka/dispatches",
        ),
        (
            "milovi-cake",
            "state/milovi-cake-telegram",
            "milovi-feed-20261121-002",
            "milovi-feed-20261121-002",
            "milovi-cake/feed/milovi-feed-20261121-002.json",
            "milovi-cake/feed-dispatches",
        ),
        (
            "legendary-poet",
            "state/legendary-poet-telegram",
            "legendary-poet-borodino-mamluks-quiz-20261209",
            "quiz",
            "legendary-poet/quiz-releases/legendary-poet-borodino-mamluks-quiz-20261209/ledger.json",
            "legendary-poet/quiz-releases/legendary-poet-borodino-mamluks-quiz-20261209/dispatches",
        ),
        (
            "lord-god-strength",
            "state/lordchrist-telegram",
            "hymns-cycle-2027-01-christmas-v1",
            "hymnsforgod-silent-night-1818",
            "hymnsforgod/cycle-2027-01-redated-v3/ledger.json",
            "hymnsforgod/cycle-2027-01-redated-v3/dispatches",
        ),
    ],
)
def test_paths_bind_existing_lane(project, branch, release, publication, ledger, evidence):
    assert dispatch_state_paths(project, branch, release, publication, "777", "1") == (
        Path("content/telegram") / ledger,
        Path("content/telegram") / evidence / "777-1",
    )


@pytest.mark.parametrize(
    ("release", "publication", "ledger"),
    [
        (
            "lordchrist-quiz-series-05-v1",
            "lordchrist-quiz-s05-matthew1-missing-kings",
            "lordchrist/quiz/lordchrist-quiz-series-05-ledger.json",
        ),
        (
            "lordchrist-quiz-series-05-v2",
            "lordchrist-quiz-s05-matthew1-missing-kings",
            "lordchrist/quiz/lordchrist-quiz-series-05-ledger.json",
        ),
        (
            "lordchrist-quiz-series-06-v1",
            "lordchrist-quiz-s06-solomon-temple-date",
            "lordchrist/quiz/lordchrist-quiz-series-06-ledger.json",
        ),
        (
            "lordchrist-quiz-series-07-v1",
            "lordchrist-quiz-s07-paul-areopagus-altar",
            "lordchrist/quiz/lordchrist-quiz-series-07-ledger.json",
        ),
        (
            "lordchrist-quiz-series-99-v1",
            "lordchrist-quiz-s99-test-01",
            "lordchrist/quiz/lordchrist-quiz-series-99-ledger.json",
        ),
    ],
)
def test_paths_bind_future_quiz_series_05_to_99(release, publication, ledger):
    assert dispatch_state_paths(
        "lord-god-strength",
        "state/lordchrist-telegram",
        release,
        publication,
        "777",
        "1",
    ) == (
        Path("content/telegram") / ledger,
        Path("content/telegram") / "lordchrist/quiz-series-dispatches" / "777-1",
    )


@pytest.mark.parametrize(
    ("project", "branch", "release", "publication", "run", "attempt"),
    [
        ("svodka", "state/wrong", "svodka-release", "post", "777", "1"),
        ("svodka", "state/svodka-telegram", "svodka-release", "post", "../777", "1"),
        ("svodka", "state/svodka-telegram", "svodka-release", "post", "0", "1"),
        ("svodka", "state/svodka-telegram", "svodka-release", "post", "777", "01"),
        ("milovi-cake", "state/milovi-cake-telegram", "milovi-feed-123", "milovi-feed-123", "777", "1"),
        ("milovi-cake", "state/milovi-cake-telegram", "milovi-feed-../x", "milovi-feed-../x", "777", "1"),
        ("lord-god-strength", "state/lordchrist-telegram", "retired-release", "post", "777", "1"),
        (
            "lord-god-strength",
            "state/lordchrist-telegram",
            "lordchrist-quiz-series-03-v1",
            "lordchrist-quiz-s03-test",
            "777",
            "1",
        ),
        (
            "lord-god-strength",
            "state/lordchrist-telegram",
            "lordchrist-quiz-series-05-v2",
            "lordchrist-quiz-s06-test",
            "777",
            "1",
        ),
        (
            "lord-god-strength",
            "state/lordchrist-telegram",
            "lordchrist-quiz-series-05-v3",
            "lordchrist-quiz-s05-test",
            "777",
            "1",
        ),
        (
            "lord-god-strength",
            "state/lordchrist-telegram",
            "lordchrist-quiz-series-05-v1/../x",
            "lordchrist-quiz-s05-test",
            "777",
            "1",
        ),
        (
            "lord-god-strength",
            "state/lordchrist-telegram",
            "lordchrist-quiz-series-05-v1",
            "lordchrist-quiz-../x",
            "777",
            "1",
        ),
        (
            "lord-god-strength",
            "state/lordchrist-telegram",
            "lordchrist-quiz-series-05-v1",
            "lordchrist-quiz-s06-test",
            "777",
            "1",
        ),
        (
            "lord-god-strength",
            "state/lordchrist-telegram",
            "lordchrist-quiz-series-05-v1",
            "lordchrist-quiz-other",
            "777",
            "1",
        ),
        ("lord-god-strength", "state/wrong", "lordchrist-quiz-series-05-v1", "lordchrist-quiz-s05-test", "777", "1"),
    ],
)
def test_paths_reject_unreviewed_state(project, branch, release, publication, run, attempt):
    with pytest.raises(ValueError):
        dispatch_state_paths(project, branch, release, publication, run, attempt)


def test_skipped_send_recovery_and_claim_cannot_both_win(repository):
    sender, recovery = repository("sender"), repository("recovery")
    git(recovery, "config", "user.name", "Offline fixture")
    git(recovery, "config", "user.email", "fixture@example.test")
    barrier = Barrier(2)

    def racing_git(root, *args):
        if args[0] == "push":
            barrier.wait(timeout=10)
        return git(root, *args)

    def send():
        try:
            consume(sender, BRANCH, sender / CLAIM, ENVELOPE, racing_git)
        except ValueError:
            return False
        return True

    def reconcile():
        assert not (recovery / CLAIM).exists()
        (recovery / "ledger.json").write_text("pending\n", encoding="utf-8")
        git(recovery, "add", "ledger.json")
        git(recovery, "commit", "--no-gpg-sign", "-m", "Proven skipped send")
        try:
            racing_git(recovery, "push", "--no-force", "origin", f"HEAD:refs/heads/{BRANCH}")
        except ValueError:
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        sent = pool.submit(send)
        recovered = pool.submit(reconcile)
        assert sent.result() != recovered.result()
    fresh = repository("fresh")
    if sent.result():
        assert (fresh / CLAIM).is_file()
        assert (fresh / "ledger.json").read_text(encoding="utf-8").strip() == "dispatching"
    else:
        assert not (fresh / CLAIM).exists()
        assert (fresh / "ledger.json").read_text(encoding="utf-8").strip() == "pending"


def test_outcome_without_claim_is_recovery_only(repository):
    root = repository("outcome-only")
    result = (root / CLAIM).with_name("outcome.json")
    result.parent.mkdir(parents=True)
    result.write_text("{}")
    git(root, "add", result.relative_to(root).as_posix())
    git(root, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-m", "existing outcome")
    git(root, "push", "origin", BRANCH)
    with pytest.raises(ValueError, match="outcome already recorded"):
        consume(root, BRANCH, root / CLAIM, ENVELOPE, git)
    assert not (root / CLAIM).exists()


def _reaped_child_pid() -> int:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait(timeout=15)
    return child.pid


def _write_lease(claim: Path, envelope: str, *, pid: int) -> Path:
    lease = claim_lease_path(claim)
    document = claim_lease_document(envelope)
    document["pid"] = pid
    lease.parent.mkdir(parents=True, exist_ok=True)
    lease.write_text(json.dumps(document, sort_keys=True) + "\n", encoding="utf-8")
    return lease


def test_consume_records_a_lease_that_diagnoses_a_live_claim(repository):
    root = repository("first")
    claim = root / CLAIM
    consume(root, BRANCH, claim, ENVELOPE, git)

    report = describe_claim(claim, ENVELOPE, resolve_pid=True)

    assert report["claim_present"] is True
    assert report["claim_matches_envelope"] is True
    assert report["outcome_present"] is False
    assert report["lease_present"] is True
    assert report["lease_matches_envelope"] is True
    assert report["claim_pid"] == os.getpid()
    assert report["claim_pid_alive"] is True
    assert report["verdict"] == "live_claim"
    assert report["resend_permitted"] is False


def test_exact_claim_lease_commit_is_accepted_as_a_durable_witness(repository):
    root = repository("first")
    claim = root / CLAIM
    consume(root, BRANCH, claim, ENVELOPE, git)
    head = git(root, "rev-parse", "HEAD")

    assert verify_committed_dispatch_claim(root, claim, ENVELOPE, head, git) == head
    assert git(root, "diff-tree", "--no-commit-id", "--name-only", "-r", head).splitlines() == sorted(
        (CLAIM.as_posix(), claim_lease_path(claim).relative_to(root).as_posix())
    )


def test_claim_witness_rejects_a_path_escape_and_stale_head(repository):
    root = repository("first")
    with pytest.raises(ValueError, match="outside its protected checkout"):
        verify_committed_dispatch_claim(root, root.parent / "outside.json", ENVELOPE, "0" * 40, git)

    claim = root / CLAIM
    consume(root, BRANCH, claim, ENVELOPE, git)
    with pytest.raises(ValueError, match="HEAD changed"):
        verify_committed_dispatch_claim(root, claim, ENVELOPE, "0" * 40, git)


def test_claim_witness_rejects_a_commit_with_an_unrelated_change(repository):
    root = repository("first")
    claim = root / CLAIM
    consume(root, BRANCH, claim, ENVELOPE, git)
    (root / "unexpected.txt").write_text("not part of the claim transaction\n", encoding="utf-8")
    git(root, "add", "unexpected.txt")
    git(
        root,
        "-c",
        "user.name=fixture",
        "-c",
        "user.email=fixture@example.test",
        "commit",
        "--no-gpg-sign",
        "-m",
        "unrelated protected-state update",
    )
    head = git(root, "rev-parse", "HEAD")

    with pytest.raises(ValueError, match="not the exact claim-and-lease commit"):
        verify_committed_dispatch_claim(root, claim, ENVELOPE, head, git)


def test_claim_lease_witness_rejects_a_mismatched_envelope_digest(repository):
    root = repository("first")
    claim = root / CLAIM
    lease = claim_lease_path(claim)
    claim.parent.mkdir(parents=True, exist_ok=True)
    claim.write_text(ENVELOPE + "\n", encoding="utf-8")
    document = claim_lease_document(ENVELOPE)
    document["envelope_sha256"] = "sha256:" + "0" * 64
    lease.write_text(json.dumps(document, sort_keys=True) + "\n", encoding="utf-8")
    git(root, "add", "--", CLAIM.as_posix(), lease.relative_to(root).as_posix())
    git(
        root,
        "-c",
        "user.name=fixture",
        "-c",
        "user.email=fixture@example.test",
        "commit",
        "--no-gpg-sign",
        "-m",
        "claim with mismatched lease",
    )
    head = git(root, "rev-parse", "HEAD")

    with pytest.raises(ValueError, match="lease does not match its exact envelope"):
        verify_committed_dispatch_claim(root, claim, ENVELOPE, head, git)


def test_describe_claim_reports_a_proven_dead_holder_without_resend(repository):
    root = repository("first")
    claim = root / CLAIM
    claim.parent.mkdir(parents=True, exist_ok=True)
    claim.write_text(ENVELOPE + "\n", encoding="utf-8")
    _write_lease(claim, ENVELOPE, pid=_reaped_child_pid())

    unresolved = describe_claim(claim, ENVELOPE)
    assert unresolved["verdict"] == "claim_holder_unresolved"
    assert unresolved["claim_pid_alive"] is None

    resolved = describe_claim(claim, ENVELOPE, resolve_pid=True)
    assert resolved["verdict"] == "stale_claim_proven_dead_holder"
    assert resolved["claim_pid_alive"] is False
    assert resolved["resend_permitted"] is False


def test_describe_claim_reports_recorded_outcome(repository):
    root = repository("first")
    claim = root / CLAIM
    claim.parent.mkdir(parents=True, exist_ok=True)
    claim.write_text(ENVELOPE + "\n", encoding="utf-8")
    _write_lease(claim, ENVELOPE, pid=_reaped_child_pid())
    claim.with_name("outcome.json").write_text("{}\n", encoding="utf-8")

    report = describe_claim(claim, ENVELOPE, resolve_pid=True)

    assert report["outcome_present"] is True
    assert report["verdict"] == "outcome_recorded"
    assert report["resend_permitted"] is False


def test_lease_for_another_envelope_is_not_trusted(repository):
    root = repository("first")
    claim = root / CLAIM
    claim.parent.mkdir(parents=True, exist_ok=True)
    claim.write_text(ENVELOPE + "\n", encoding="utf-8")
    _write_lease(claim, '{"intent_id":"different-intent"}', pid=os.getpid())

    report = describe_claim(claim, ENVELOPE, resolve_pid=True)

    assert report["lease_matches_envelope"] is False
    assert report["claim_pid_alive"] is None
    assert report["verdict"] == "lease_untrusted"


def test_describe_claim_never_resolves_pid_from_a_mismatched_lease(repository, monkeypatch):
    root = repository("first")
    claim = root / CLAIM
    claim.parent.mkdir(parents=True, exist_ok=True)
    claim.write_text(ENVELOPE + "\n", encoding="utf-8")
    lease = _write_lease(claim, ENVELOPE, pid=_reaped_child_pid())
    document = json.loads(lease.read_text(encoding="utf-8"))
    document["envelope_sha256"] = "sha256:" + "0" * 64
    lease.write_text(json.dumps(document), encoding="utf-8")

    def forbidden_pid_probe(_pid):
        raise AssertionError("untrusted lease PID must never be resolved")

    monkeypatch.setattr("video_channel_manager.platforms.vk.lock._pid_is_running", forbidden_pid_probe)
    report = describe_claim(claim, ENVELOPE, resolve_pid=True)

    assert report["lease_matches_envelope"] is False
    assert report["claim_pid_alive"] is None
    assert report["verdict"] == "lease_untrusted"
    assert report["resend_permitted"] is False


def test_describe_claim_never_resolves_a_remote_host_pid(repository, monkeypatch):
    root = repository("first")
    claim = root / CLAIM
    claim.parent.mkdir(parents=True, exist_ok=True)
    claim.write_text(ENVELOPE + "\n", encoding="utf-8")
    lease = _write_lease(claim, ENVELOPE, pid=_reaped_child_pid())
    document = json.loads(lease.read_text(encoding="utf-8"))
    document["hostname"] = "different-runner.invalid"
    lease.write_text(json.dumps(document), encoding="utf-8")

    def forbidden_pid_probe(_pid):
        raise AssertionError("remote host PID must never be resolved locally")

    monkeypatch.setattr("video_channel_manager.platforms.vk.lock._pid_is_running", forbidden_pid_probe)
    report = describe_claim(claim, ENVELOPE, resolve_pid=True)

    assert report["lease_matches_envelope"] is True
    assert report["holder_hostname"] == "different-runner.invalid"
    assert report["claim_pid_alive"] is None
    assert report["verdict"] == "holder_remote_host"
    assert report["resend_permitted"] is False


def test_legacy_lease_without_hostname_remains_unresolved(repository):
    root = repository("first")
    claim = root / CLAIM
    claim.parent.mkdir(parents=True, exist_ok=True)
    claim.write_text(ENVELOPE + "\n", encoding="utf-8")
    lease = _write_lease(claim, ENVELOPE, pid=_reaped_child_pid())
    document = json.loads(lease.read_text(encoding="utf-8"))
    document["schema_version"] = 1
    document.pop("hostname")
    lease.write_text(json.dumps(document), encoding="utf-8")

    report = describe_claim(claim, ENVELOPE, resolve_pid=True)

    assert report["lease_matches_envelope"] is True
    assert report["claim_pid_alive"] is None
    assert report["verdict"] == "holder_host_unresolved"
    assert report["resend_permitted"] is False


def test_describe_claim_does_not_resolve_pid_when_claim_content_differs(repository, monkeypatch):
    root = repository("first")
    claim = root / CLAIM
    claim.parent.mkdir(parents=True, exist_ok=True)
    claim.write_text('{"intent_id":"tampered"}\n', encoding="utf-8")
    _write_lease(claim, ENVELOPE, pid=_reaped_child_pid())

    def forbidden_pid_probe(_pid):
        raise AssertionError("mismatched claim PID must never be resolved")

    monkeypatch.setattr("video_channel_manager.platforms.vk.lock._pid_is_running", forbidden_pid_probe)
    report = describe_claim(claim, ENVELOPE, resolve_pid=True)

    assert report["claim_matches_envelope"] is False
    assert report["claim_pid_alive"] is None
    assert report["verdict"] == "claim_mismatch"
    assert report["resend_permitted"] is False


def test_orphan_lease_blocks_a_new_claim(repository):
    root = repository("first")
    claim = root / CLAIM
    claim.parent.mkdir(parents=True, exist_ok=True)
    lease = _write_lease(claim, ENVELOPE, pid=_reaped_child_pid())
    git(root, "add", "--", lease.relative_to(root).as_posix())
    git(
        root,
        "-c",
        "user.name=fixture",
        "-c",
        "user.email=fixture@example.test",
        "commit",
        "--no-gpg-sign",
        "-m",
        "orphan lease",
    )
    git(root, "push", "origin", BRANCH)

    with pytest.raises(ValueError, match="lease already exists"):
        consume(root, BRANCH, claim, ENVELOPE, git)
    assert not claim.exists()


def test_describe_claim_reports_an_absent_claim(tmp_path: Path) -> None:
    report = describe_claim(tmp_path / "absent.json", ENVELOPE)

    assert report["verdict"] == "no_claim"
    assert report["claim_present"] is False
    assert report["resend_permitted"] is False


def test_describe_claim_ignores_an_unreadable_lease(repository) -> None:
    root = repository("first")
    consume(root, BRANCH, root / CLAIM, ENVELOPE, git)
    claim_lease_path(root / CLAIM).write_text("{not json", encoding="utf-8")

    report = describe_claim(root / CLAIM, ENVELOPE, resolve_pid=True)

    assert report["lease_present"] is False
    assert report["verdict"] == "claim_without_lease"
    assert report["resend_permitted"] is False


def test_missing_remote_ref_is_rejected(repository) -> None:
    root = repository("first")

    def blind(directory, *args):
        if args[0] == "ls-remote":
            return ""
        return git(directory, *args)

    with pytest.raises(ValueError, match="remote ref is missing or ambiguous"):
        consume(root, BRANCH, root / CLAIM, ENVELOPE, blind)


def test_claim_path_must_be_an_exact_json_path(repository) -> None:
    root = repository("first")

    with pytest.raises(ValueError, match="redirected or invalid"):
        consume(root, BRANCH, root / "claim.txt", ENVELOPE, git)


def test_lease_path_must_not_be_redirected(repository) -> None:
    root = repository("first")
    claim = root / CLAIM
    claim.parent.mkdir(parents=True, exist_ok=True)
    claim_lease_path(claim).symlink_to(root / "target.json")

    with pytest.raises(ValueError, match="lease path is redirected or invalid"):
        consume(root, BRANCH, claim, ENVELOPE, git)


def test_a_claim_rewritten_before_the_commit_is_refused(repository) -> None:
    """The post-commit readback must catch a claim tampered after it was written."""
    root = repository("first")
    claim = root / CLAIM

    def tampering_runner(directory, *args):
        if args[0] == "add":
            claim.write_text('{"intent_id":"tampered"}', encoding="utf-8")
        return git(directory, *args)

    with pytest.raises(ValueError, match="committed dispatch claim differs from exact envelope"):
        consume(root, BRANCH, claim, ENVELOPE, tampering_runner)


def test_a_lease_rewritten_before_the_commit_is_refused(repository) -> None:
    """The post-commit readback must catch a lease tampered after it was written."""
    root = repository("first")
    claim = root / CLAIM

    def tampering_runner(directory, *args):
        if args[0] == "add":
            claim_lease_path(claim).write_text('{"tampered": true}\n', encoding="utf-8")
        return git(directory, *args)

    with pytest.raises(ValueError, match="lease differs from the recorded claimant"):
        consume(root, BRANCH, claim, ENVELOPE, tampering_runner)


def _commit_unclaimed_intent(root: Path, evidence_rel: Path, files: dict[str, str]) -> str:
    git(root, "config", "user.name", "Offline fixture")
    git(root, "config", "user.email", "fixture@example.test")
    evidence_dir = root / evidence_rel
    evidence_dir.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (evidence_dir / name).write_text(content, encoding="utf-8")
    git(root, "add", "--", evidence_rel.as_posix())
    git(root, "commit", "--no-gpg-sign", "-m", "record unclaimed intent")
    git(root, "push", "origin", BRANCH)
    return git(root, "rev-parse", "HEAD")


def test_verify_unclaimed_pre_send_intent_accepts_exact_dispatch_and_optional_target_proof(repository) -> None:
    root = repository("clean")
    evidence_rel = Path("content/telegram/test/dispatches/10-1")
    sha = _commit_unclaimed_intent(
        root,
        evidence_rel,
        {"dispatch.json": ENVELOPE + "\n", "target-proof.json": "{}\n"},
    )
    assert (
        verify_unclaimed_pre_send_intent(
            root,
            BRANCH,
            root / evidence_rel,
            sha,
            git,
            allowed_evidence_files=frozenset({"dispatch.json", "target-proof.json"}),
        )
        == sha
    )
    with pytest.raises(ValueError, match="unexpected evidence files"):
        verify_unclaimed_pre_send_intent(root, BRANCH, root / evidence_rel, sha, git)


def test_verify_unclaimed_pre_send_intent_rejects_boundary_tampering_and_concurrency(
    repository, tmp_path: Path
) -> None:
    root = repository("primary")
    competitor = repository("competitor")
    evidence_rel = Path("content/telegram/test/dispatches/20-1")
    sha = _commit_unclaimed_intent(root, evidence_rel, {"dispatch.json": ENVELOPE + "\n"})
    evidence_dir = root / evidence_rel

    with pytest.raises(ValueError, match="outside its protected checkout"):
        verify_unclaimed_pre_send_intent(root, BRANCH, tmp_path / "outside", sha, git)

    link_dir = root / "content/telegram/test/dispatches/link"
    link_dir.symlink_to(evidence_dir)
    with pytest.raises(ValueError, match="redirected or invalid"):
        verify_unclaimed_pre_send_intent(root, BRANCH, link_dir, sha, git)
    link_dir.unlink()

    with pytest.raises(ValueError, match="40-character hex"):
        verify_unclaimed_pre_send_intent(root, BRANCH, evidence_dir, "not-a-sha", git)

    (evidence_dir / "claim.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="already exists"):
        verify_unclaimed_pre_send_intent(root, BRANCH, evidence_dir, sha, git)
    (evidence_dir / "claim.json").unlink()

    (evidence_dir / "stray.tmp").write_text("stray", encoding="utf-8")
    with pytest.raises(ValueError, match="dirty protected state checkout"):
        verify_unclaimed_pre_send_intent(root, BRANCH, evidence_dir, sha, git)
    (evidence_dir / "stray.tmp").unlink()

    with pytest.raises(ValueError, match="HEAD differs"):
        verify_unclaimed_pre_send_intent(root, BRANCH, evidence_dir, "a" * 40, git)

    # Simulate concurrent remote advance on competitor clone.
    git(competitor, "config", "user.name", "Offline fixture")
    git(competitor, "config", "user.email", "fixture@example.test")
    git(competitor, "pull", "--ff-only", "origin", BRANCH)
    (competitor / "concurrent.txt").write_text("concurrent\n", encoding="utf-8")
    git(competitor, "add", "concurrent.txt")
    git(competitor, "commit", "--no-gpg-sign", "-m", "concurrent advance")
    git(competitor, "push", "origin", BRANCH)
    with pytest.raises(ValueError, match="remote changed"):
        verify_unclaimed_pre_send_intent(root, BRANCH, evidence_dir, sha, git)


@pytest.mark.parametrize("forbidden", ["claim.json", "claim.meta.json", "outcome.json"])
def test_verify_unclaimed_pre_send_intent_rejects_committed_or_missing_dispatch(repository, forbidden: str) -> None:
    root = repository("committed-forbidden")
    evidence_rel = Path("content/telegram/test/dispatches/30-1")
    sha = _commit_unclaimed_intent(
        root,
        evidence_rel,
        {"dispatch.json": ENVELOPE + "\n", forbidden: "{}\n"},
    )
    with pytest.raises(ValueError, match=r"already exists|blocks pre-send"):
        verify_unclaimed_pre_send_intent(
            root,
            BRANCH,
            root / evidence_rel,
            sha,
            git,
            allowed_evidence_files=frozenset({"dispatch.json", forbidden}),
        )

    root2 = repository("missing-dispatch")
    evidence_rel2 = Path("content/telegram/test/dispatches/31-1")
    sha2 = _commit_unclaimed_intent(root2, evidence_rel2, {"target-proof.json": "{}\n"})
    with pytest.raises(ValueError, match=r"committed dispatch\.json is missing"):
        verify_unclaimed_pre_send_intent(
            root2,
            BRANCH,
            root2 / evidence_rel2,
            sha2,
            git,
            allowed_evidence_files=frozenset({"dispatch.json", "target-proof.json"}),
        )
