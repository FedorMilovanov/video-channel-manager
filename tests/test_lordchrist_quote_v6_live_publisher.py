"""Regression contracts for new LordChrist quote-v6 owner-requested publication lane."""

from __future__ import annotations

import json
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import yaml

from scripts.lordchrist_quote_v6_publisher import (
    EXPECTED_DIGEST,
    FIRST_ID,
    RELEASE_PATH,
    STATE_LEDGER,
    guard_cross_track,
    make_rendered,
    release_and_queue,
    validate_schedule,
)
from video_channel_manager.telegram_models import TargetProof
from video_channel_manager.telegram_state import (
    initialize_ledger,
    prepare_next,
    strict_next_post,
)

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/lordchrist-quote-v6-publisher.yml"
OLD_WORKFLOW = ROOT / ".github/workflows/lordchrist-telegram-poster.yml"


def test_30_immutable_candidate_items_are_source_bound_not_promoted() -> None:
    queue = release_and_queue(ROOT)
    assert queue.candidate_digest == EXPECTED_DIGEST
    assert len(queue.posts) == 30
    assert queue.posts[0].publication_id == FIRST_ID
    assert queue.provider_writes_authorized is False
    assert queue.release_state == "provider_inert_candidate"
    assert len({post.publication_id for post in queue.posts}) == 30


@pytest.mark.parametrize("index", range(30))
def test_exact_html_plain_text_and_entities_roundtrip(index: int) -> None:
    post = release_and_queue(ROOT).posts[index]
    html_text, plain, entities = make_rendered(post)
    assert html_text == post.html_text
    assert plain == post.text
    assert len(plain.encode("utf-16-le")) // 2 <= 4096
    if post.presentation_style == "legacy_blockquote":
        assert {entity.type for entity in entities} == {"blockquote", "italic"}
    elif post.presentation_style == "editorial_l1_v3":
        body = post.html_text.rpartition("\n<i>")[0]
        expected = {"blockquote", "italic"}
        if "<b>" in body:
            expected.add("bold")
        assert {entity.type for entity in entities} == expected
    else:
        body = post.html_text.rpartition("\n<i>")[0]
        expected = {"italic"}
        if "<b>" in body:
            expected.add("bold")
        assert {entity.type for entity in entities} == expected


def test_release_does_not_mutate_old_queue_or_editorial_evidence() -> None:
    queue = release_and_queue(ROOT)
    import json

    raw = json.loads((ROOT / RELEASE_PATH).read_text(encoding="utf-8"))
    assert raw["candidate_digest"] == queue.digest
    assert raw["quote_v4_replay_authorized"] is False
    assert raw["new_state_ledger_relative_path"] == STATE_LEDGER.as_posix()
    old = OLD_WORKFLOW.read_text(encoding="utf-8")
    assert "false &&" in old.split("\n  publish-next:\n", 1)[1].split("\n    runs-on:", 1)[0]
    assert '- cron: "0 7 * * *"' not in old
    assert '- cron: "0 18 * * 2,5,0"' not in old


def test_first_v6_entry_requires_exact_manual_canary() -> None:
    queue = release_and_queue(ROOT)
    ledger = initialize_ledger(queue)
    post, reason = strict_next_post(queue, ledger)
    assert post is not None and post.publication_id == FIRST_ID
    assert reason == "next pending publication"
    proof = TargetProof(
        schema_name="video-channel-manager.telegram-target-proof",
        schema_version=2,
        bot_id=8716602202,
        bot_username="preaching_mp3_bot",
        chat_id=-1001295216957,
        chat_username="lordchrist",
        chat_title="Господь Бог - Сила Моя",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=datetime(2026, 11, 6, 8, 0, tzinfo=UTC),
    )
    result = prepare_next(
        queue,
        ledger,
        run_id="42",
        run_attempt="1",
        github_sha="a" * 40,
        github_workflow_sha="a" * 40,
        mode="scheduled",
        scheduled_slot="morning",
        target=proof,
        now=datetime(2026, 11, 6, 8, 1, tzinfo=UTC),
    )
    assert result.envelope is None
    assert "manual canary" in result.reason
    manual = prepare_next(
        queue,
        ledger,
        run_id="42",
        run_attempt="1",
        github_sha="a" * 40,
        github_workflow_sha="a" * 40,
        mode="manual",
        expected_publication_id=FIRST_ID,
        target=proof,
        now=datetime(2026, 11, 6, 8, 1, tzinfo=UTC),
    )
    assert manual.envelope is not None
    assert ledger.entries[FIRST_ID].state == "dispatching"
    assert ledger.entries[FIRST_ID].provider_effect == "may_exist"
    assert strict_next_post(queue, ledger)[0] is None


def test_scheduled_start_has_no_early_send_or_backfill(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    moscow = ZoneInfo("Europe/Moscow")
    with pytest.raises(ValueError, match="before"):
        validate_schedule("scheduled", datetime(2026, 11, 7, 10, 0, tzinfo=moscow))
    validate_schedule("scheduled", datetime(2026, 11, 8, 10, 0, tzinfo=moscow))
    validate_schedule("scheduled", datetime(2026, 11, 8, 12, 59, tzinfo=moscow))
    # The observed Nov 8 GitHub event arrived seven hours after the cron.
    validate_schedule("scheduled", datetime(2026, 11, 8, 17, 3, tzinfo=moscow))
    validate_schedule("scheduled", datetime(2026, 11, 8, 20, 59, tzinfo=moscow))
    with pytest.raises(ValueError, match="not due"):
        validate_schedule("scheduled", datetime(2026, 11, 8, 9, 59, tzinfo=moscow))
    with pytest.raises(ValueError, match="late"):
        validate_schedule("scheduled", datetime(2026, 11, 8, 21, 0, tzinfo=moscow))
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")
    with pytest.raises(ValueError, match="re-run"):
        validate_schedule("scheduled", datetime(2026, 11, 8, 10, 0, tzinfo=moscow))


def test_delayed_fallback_does_not_prepare_a_second_quote_same_day() -> None:
    queue = release_and_queue(ROOT)
    ledger = initialize_ledger(queue)
    first = ledger.entries[queue.posts[0].publication_id]
    first.state = "published"
    first.provider_effect = "verified"
    first.dispatch_mode = "manual"
    first.published_at_utc = datetime(2026, 11, 6, 3, 50, tzinfo=UTC)
    first.message_id = 1604
    first.actual_chat_id = -1001295216957
    first.bot_id = 8716602202
    first.bot_username = "preaching_mp3_bot"

    second = ledger.entries[queue.posts[1].publication_id]
    second.state = "published"
    second.provider_effect = "verified"
    second.dispatch_mode = "scheduled"
    second.scheduled_slot = "morning"
    second.published_at_utc = datetime(2026, 11, 8, 14, 3, tzinfo=UTC)
    second.message_id = 1605

    proof = TargetProof(
        schema_name="video-channel-manager.telegram-target-proof",
        schema_version=2,
        bot_id=8716602202,
        bot_username="preaching_mp3_bot",
        chat_id=-1001295216957,
        chat_username="lordchrist",
        chat_title="Господь Бог - Сила Моя",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=datetime(2026, 11, 8, 14, 19, tzinfo=UTC),
    )
    result = prepare_next(
        queue,
        ledger,
        run_id="delayed-fallback-123",
        run_attempt="1",
        github_sha="a" * 40,
        github_workflow_sha="a" * 40,
        mode="scheduled",
        scheduled_slot="morning",
        target=proof,
        now=datetime(2026, 11, 8, 14, 20, tzinfo=UTC),
    )
    assert result.envelope is None
    assert "already verified" in result.reason
    assert ledger.entries[queue.posts[2].publication_id].state == "pending"
    assert ledger.entries[queue.posts[2].publication_id].provider_effect == "impossible"


def test_shared_writer_lock_and_state_first_send_last() -> None:
    workflow = WORKFLOW.read_text(encoding="utf-8")
    assert "group: lordchrist-telegram-publisher" in workflow
    assert "cancel-in-progress: false" in workflow
    assert "queue: max" in workflow
    assert 'cron: "7 1 * * *"' in workflow
    assert 'cron: "37 3 * * *"' in workflow
    assert 'cron: "13 5 * * *"' in workflow
    assert 'cron: "0 7 * * *"' in workflow
    assert 'cron: "23 7 * * *"' in workflow
    assert 'cron: "0 10 * * *"' in workflow
    assert 'cron: "0 12 * * *"' in workflow
    assert "::notice title=lordchrist-quote-v6-prepare::" in workflow
    assert "::warning title=lordchrist-quote-v6-hold::" in workflow
    assert "GITHUB_WORKFLOW_SHA" in workflow
    assert "telegram_github_quality_gate" in workflow
    assert "Persist immutable pre-send intent" in workflow
    assert "Send exactly one v6 message" in workflow
    assert workflow.index("Persist immutable pre-send intent") < workflow.index("Send exactly one v6 message")
    assert workflow.index("Send exactly one v6 message") < workflow.index("Persist verified publication")
    assert "quote-v6-publication-ledger.json" in workflow
    assert "lordchrist-ryle-religion-cost" in workflow
    assert "PUBLISH:$V6_PUBLICATION_ID" in workflow
    assert "actions/upload-artifact@" in workflow
    assert "if: ${{ !cancelled() && steps.send.outputs.result != '' }}" in workflow


def test_v6_guard_uses_all_historical_provider_effect_tracks() -> None:
    # The real state branch is checked out only in Actions; no accidental state
    # writes or provider credentials are needed in the normal test environment.
    import inspect

    source = inspect.getsource(guard_cross_track)
    assert "require_no_cross_track_unresolved_effects" in source
    assert "archived-old-queues/verified-30-posts.json" in source
    assert "LORDCHRIST_PREDECESSOR_QUEUE_PATH" in source


def test_no_external_user_interface_automation() -> None:
    source = (ROOT / "scripts/lordchrist_quote_v6_publisher.py").read_text(encoding="utf-8")
    assert all(
        forbidden not in source
        for forbidden in ("pyautogui", "SetForegroundWindow", "keybd_event", "win32clipboard", "ImageGrab")
    )


def _prepared_v6_fault_fixture(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Produce immutable, stateful pre-send evidence without any provider request."""
    import scripts.lordchrist_quote_v6_publisher as publisher
    from video_channel_manager.telegram_state import save_ledger

    queue = release_and_queue(ROOT)
    ledger = initialize_ledger(queue)
    attempt_at = datetime(2026, 11, 6, 8, 1, tzinfo=UTC)
    proof = TargetProof(
        schema_name="video-channel-manager.telegram-target-proof",
        schema_version=2,
        bot_id=8716602202,
        bot_username="preaching_mp3_bot",
        chat_id=-1001295216957,
        chat_username="lordchrist",
        chat_title="Господь Бог - Сила Моя",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=attempt_at,
    )
    prepared = prepare_next(
        queue,
        ledger,
        run_id="777",
        run_attempt="1",
        github_sha="b" * 40,
        github_workflow_sha="b" * 40,
        mode="manual",
        target=proof,
        expected_publication_id=FIRST_ID,
        now=attempt_at,
        remote_claim_required=True,
    )
    assert prepared.envelope is not None
    ledger_path = tmp_path / publisher.STATE_PATH / publisher.STATE_LEDGER
    save_ledger(ledger_path, ledger)
    # Real isolated protected Git ref, not a mock successful CAS.
    state_root = tmp_path / publisher.STATE_PATH
    origin = tmp_path / "offline-v6-state.git"
    origin.mkdir()
    git = publisher._state_git
    git(origin, "init", "--bare")
    git(state_root, "init")
    git(state_root, "config", "user.name", "Offline fixture")
    git(state_root, "config", "user.email", "fixture@example.test")
    git(state_root, "checkout", "-b", "state/lordchrist-telegram")
    dispatch = state_root / "content/telegram/lordchrist/dispatches/v6/777-1/dispatch.json"
    dispatch.parent.mkdir(parents=True, exist_ok=True)
    dispatch.write_text(prepared.envelope.model_dump_json(indent=2), encoding="utf-8")
    git(state_root, "add", "--", publisher.STATE_LEDGER.as_posix(), dispatch.relative_to(state_root).as_posix())
    git(state_root, "commit", "--no-gpg-sign", "-m", "Exact offline v6 intent")
    git(state_root, "remote", "add", "origin", str(origin))
    git(state_root, "push", "origin", "state/lordchrist-telegram")

    def verify_offline_origin(checkout):
        assert Path(git(checkout, "remote", "get-url", "origin")).resolve() == origin.resolve()

    monkeypatch.setattr(publisher, "_require_state_origin", verify_offline_origin)
    monkeypatch.setattr(publisher, "dispatch_release_and_queue", lambda _root: queue)
    monkeypatch.setattr(publisher, "guard_cross_track", lambda _root: None)
    monkeypatch.setattr(publisher, "require_semantic_approval", lambda *_args: None)
    monkeypatch.setattr(publisher, "load_dispatch", lambda _path: prepared.envelope)
    monkeypatch.setattr(publisher, "utc_now", lambda: attempt_at + timedelta(minutes=1))
    monkeypatch.setenv("LORDCHRIST_TELEGRAM_BOT_TOKEN", "fixture-token-not-a-real-credential")
    return publisher, queue, ledger_path, prepared.envelope


def test_quote_v6_fault_before_dispatch_rejects_unverified_intent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """No request is attempted when the immutable intent text differs."""
    publisher, queue, ledger_path, envelope = _prepared_v6_fault_fixture(monkeypatch, tmp_path)
    import video_channel_manager.telegram_state as state

    monkeypatch.setattr(publisher, "load_dispatch", lambda _path: envelope.model_copy(update={"text": "tampered"}))
    calls: list[str] = []
    monkeypatch.setattr(publisher, "_api_call", lambda *args, **kwargs: calls.append("send"))
    with pytest.raises(ValueError, match="text differs"):
        publisher.send(tmp_path)
    assert calls == []
    durable = state.load_ledger(ledger_path, queue)
    assert durable.entries[FIRST_ID].state == "dispatching"
    assert strict_next_post(queue, durable)[0] is None


def test_quote_v6_fault_after_dispatch_before_response_is_unknown_without_replay(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Lost response causes one send and a durable may_exist blocker."""
    publisher, queue, ledger_path, _envelope = _prepared_v6_fault_fixture(monkeypatch, tmp_path)
    import video_channel_manager.telegram_state as state
    from video_channel_manager.telegram_transport import TelegramApiError

    count = 0

    def lost_response(*args, **kwargs):
        nonlocal count
        count += 1
        raise TelegramApiError("response lost", provider_effect="may_exist")

    monkeypatch.setattr(publisher, "_api_call", lost_response)
    assert publisher.send(tmp_path) == 6
    assert count == 1
    durable = state.load_ledger(ledger_path, queue)
    entry = durable.entries[FIRST_ID]
    assert (entry.state, entry.provider_effect) == ("unknown", "may_exist")
    assert strict_next_post(queue, durable)[0] is None


def test_quote_v6_fault_after_response_before_commit_cannot_replay(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """If disk commit fails after provider response, persisted intent blocks replay."""
    publisher, queue, ledger_path, _envelope = _prepared_v6_fault_fixture(monkeypatch, tmp_path)
    import video_channel_manager.telegram_state as state

    first = queue.posts[0]
    _, plain, entities = make_rendered(first)
    count = 0

    def one_reply(*args, **kwargs):
        nonlocal count
        count += 1
        return {
            "chat": {"id": -1001295216957, "username": "lordchrist", "type": "channel"},
            "text": plain,
            "entities": [entity.model_dump(mode="json") for entity in entities],
            "message_id": 99123,
        }

    monkeypatch.setattr(publisher, "_api_call", one_reply)
    monkeypatch.setattr(publisher, "save_ledger", lambda *_args: (_ for _ in ()).throw(OSError("disk unavailable")))
    with pytest.raises(OSError, match="disk unavailable"):
        publisher.send(tmp_path)
    assert count == 1
    durable = state.load_ledger(ledger_path, queue)
    with pytest.raises(ValueError, match="already claimed"):
        publisher.send(tmp_path)
    assert count == 1
    assert durable.entries[FIRST_ID].state == "dispatching"
    assert durable.entries[FIRST_ID].provider_effect == "may_exist"
    assert strict_next_post(queue, durable)[0] is None


RETIRED_MUTATIONS = (
    "initialize",
    "migrate-restyle",
    "migrate-editorial-v2",
    "migrate-editorial-v3",
    "migrate-editorial-v4",
    "migrate-editorial-v5",
)


def test_workflow_dispatch_menu_matches_the_live_allowlist() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    # PyYAML resolves the unquoted YAML 1.1 key `on` to True.
    triggers = workflow.get("on", workflow.get(True))
    options = triggers["workflow_dispatch"]["inputs"]["action"]["options"]
    assert options == [
        "initialize-batch",
        "append-batch",
        "publish-batch",
        "migrate-attribution-spacing-v6",
        "skip-blocked",
        "publish",
    ]

    text = WORKFLOW.read_text(encoding="utf-8")
    for action in RETIRED_MUTATIONS:
        assert action not in options
        assert f'if [[ "$V6_ACTION" == "{action}" ]]; then' not in text
    assert "Initialize exactly one separate v6 ledger" not in text
    assert "Persist new independent v6 ledger before canary" not in text
    assert (
        'if [[ "$V6_ACTION" != "publish" && "$V6_ACTION" != "migrate-attribution-spacing-v6" && "$V6_ACTION" != "skip-blocked" ]]; then'
        in text
    )


@pytest.mark.parametrize(
    "command",
    ("init", "migrate", "migrate-editorial", "migrate-editorial-v3", "migrate-editorial-v4", "migrate-editorial-v5"),
)
def test_cli_refuses_retired_mutations_without_touching_state(monkeypatch, command: str) -> None:
    import sys

    from scripts import lordchrist_quote_v6_publisher as publisher

    writes: list[object] = []
    monkeypatch.setattr(publisher, "save_ledger", lambda *args, **kwargs: writes.append(args))
    monkeypatch.setattr(sys, "argv", ["publisher", command])
    with pytest.raises(ValueError, match="retired on the advanced production ledger"):
        publisher.main()
    assert writes == []


@pytest.mark.parametrize("successor", [False, True])
def test_dispatch_selects_only_exact_ledger_revision(tmp_path, monkeypatch, successor):
    from scripts import lordchrist_quote_v6_publisher as publisher
    from video_channel_manager.telegram_state import load_ledger, save_ledger

    queue = publisher.active_release_and_queue(ROOT) if successor else publisher.release_and_queue(ROOT)
    path = tmp_path / publisher.STATE_PATH / publisher.STATE_LEDGER
    save_ledger(path, initialize_ledger(queue))
    before = path.read_bytes()

    def select(_root):
        return queue

    def unexpected(_root):
        pytest.fail("No alternate runtime fallback")

    monkeypatch.setattr(publisher, "release_and_queue", unexpected if successor else select)
    monkeypatch.setattr(publisher, "active_release_and_queue", select if successor else unexpected)
    selected = publisher.dispatch_release_and_queue(tmp_path)
    assert selected == queue
    assert load_ledger(path, selected).queue_digest == queue.digest
    assert path.read_bytes() == before


def test_dispatch_rejects_unknown_ledger_digest_without_fallback(tmp_path, monkeypatch):
    from scripts import lordchrist_quote_v6_publisher as publisher
    from video_channel_manager.telegram_state import save_ledger

    ledger = initialize_ledger(publisher.release_and_queue(ROOT))
    ledger.queue_digest = "sha256:" + "0" * 64
    path = tmp_path / publisher.STATE_PATH / publisher.STATE_LEDGER
    save_ledger(path, ledger)
    before = path.read_bytes()
    monkeypatch.setattr(publisher, "release_and_queue", lambda *_: pytest.fail("Unexpected predecessor"))
    monkeypatch.setattr(publisher, "active_release_and_queue", lambda *_: pytest.fail("Unexpected successor"))
    with pytest.raises(ValueError, match="unrecognized quote-v6 protected ledger digest"):
        publisher.dispatch_release_and_queue(tmp_path)
    assert path.read_bytes() == before


def test_dispatch_missing_ledger_never_initializes_state(tmp_path):
    from scripts import lordchrist_quote_v6_publisher as publisher

    with pytest.raises(ValueError, match="production state must never be auto-initialized"):
        publisher.dispatch_release_and_queue(tmp_path)
    assert not (tmp_path / publisher.STATE_PATH).exists()


def test_v6_remote_claim_survives_crash_and_fresh_checkout(monkeypatch, tmp_path):
    publisher, queue, ledger_path, _envelope = _prepared_v6_fault_fixture(monkeypatch, tmp_path)
    from video_channel_manager.telegram_state import load_ledger

    calls = []

    class SimulatedCrash(BaseException):
        pass

    def accepted_then_crash(*args, **kwargs):
        calls.append(1)
        raise SimulatedCrash

    monkeypatch.setattr(publisher, "_api_call", accepted_then_crash)
    with pytest.raises(SimulatedCrash):
        publisher.send(tmp_path)
    assert calls == [1]
    fresh = tmp_path / "fresh"
    state_root = fresh / publisher.STATE_PATH
    state_root.parent.mkdir(parents=True)
    publisher._state_git(
        tmp_path,
        "clone",
        "--branch",
        "state/lordchrist-telegram",
        str(tmp_path / "offline-v6-state.git"),
        str(state_root),
    )
    assert load_ledger(state_root / publisher.STATE_LEDGER, queue) == load_ledger(ledger_path, queue)
    with pytest.raises(ValueError, match="already claimed"):
        publisher.send(fresh)
    assert calls == [1]
    assert not (fresh / ".runtime/lordchrist-v6-outcome.json").exists()


def test_v6_legacy_intent_is_recovery_only(monkeypatch, tmp_path):
    publisher, queue, ledger_path, envelope = _prepared_v6_fault_fixture(monkeypatch, tmp_path)
    from video_channel_manager.telegram_state import load_ledger

    ledger = load_ledger(ledger_path, queue)
    old = envelope.model_copy(update={"intent_id": "a" * 32})
    with pytest.raises(ValueError, match="legacy quote-v6 intent is recovery-only"):
        publisher._consume_v6_intent(tmp_path, queue, ledger, old)


def test_v6_slow_claim_does_not_extend_lease(tmp_path, monkeypatch):
    publisher, _, _, envelope = _prepared_v6_fault_fixture(monkeypatch, tmp_path)
    clock = iter([envelope.prepared_at_utc, envelope.prepared_at_utc + timedelta(minutes=16)])
    monkeypatch.setattr(publisher, "utc_now", lambda: next(clock))
    monkeypatch.setattr(publisher, "_api_call", lambda *a, **k: pytest.fail("expired POST"))
    with pytest.raises(ValueError, match="expired before provider call"):
        publisher.send(tmp_path)
    assert (tmp_path / publisher.STATE_PATH / "content/telegram/lordchrist/dispatches/v6/777-1/claim.json").is_file()


def test_v6_strict_blocker_is_not_a_green_noop(monkeypatch, tmp_path):
    publisher, _, _, _ = _prepared_v6_fault_fixture(monkeypatch, tmp_path)
    with pytest.raises(ValueError, match=r"strict queue blocked.*dispatching"):
        publisher.prepare(tmp_path, mode="scheduled", expected_id=None)


def test_scheduled_admission_is_read_only_and_writer_rechecks_quality_without_wait() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert "concurrency" not in workflow
    admission = workflow["jobs"]["scheduled-admission"]
    writer = workflow["jobs"]["quote-v6"]
    assert admission["permissions"] == {"contents": "read", "actions": "read", "pull-requests": "read"}
    assert admission["concurrency"] == {
        "group": "lordchrist-quote-v6-admission-${{ github.run_id }}",
        "cancel-in-progress": False,
    }
    assert "LORDCHRIST_TELEGRAM_BOT_TOKEN" not in str(admission)
    assert writer["needs"] == "scheduled-admission"
    assert "needs.scheduled-admission.outputs.requires_writer == 'true'" in writer["if"]
    assert "needs.scheduled-admission.result == 'success'" in writer["if"]
    assert "needs.scheduled-admission.result == 'skipped'" in writer["if"]
    assert writer["concurrency"] == {
        "group": "lordchrist-telegram-publisher",
        "cancel-in-progress": False,
        "queue": "max",
    }
    assert any(step.get("if") == "steps.admission.outputs.requires_writer == 'true'" for step in admission["steps"])
    gates = [step["run"] for step in writer["steps"] if "telegram_github_quality_gate" in step.get("run", "")]
    assert len(gates) == 2
    assert all("--wait-seconds 0" in gate for gate in gates)
    persist = next(step for step in writer["steps"] if step.get("name", "").startswith("Persist verified publication"))
    assert persist["if"] == "${{ !cancelled() && steps.send.outputs.result != '' }}"


@pytest.mark.parametrize(
    ("hour", "pending", "closed", "required", "status"),
    [
        (9, True, False, False, "closed"),
        (10, False, False, False, "blocked"),
        (11, True, True, False, "closed"),
        (10, True, False, True, "eligible"),
        (21, True, False, False, "expired"),
    ],
)
def test_read_only_admission_executes_without_provider_or_state_write(
    tmp_path, monkeypatch, capsys, hour, pending, closed, required, status
) -> None:
    from scripts import lordchrist_quote_v6_publisher as publisher

    # These cases exercise the legacy V6 branch, independent of a live batch release.
    monkeypatch.setattr(publisher, "preview_batch_schedule", lambda *_a, **_kw: {"status": "inactive"})

    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    step = next(s for s in workflow["jobs"]["scheduled-admission"]["steps"] if s.get("id") == "admission")
    script = step["run"].split("python - <<'PY'\n", 1)[1].split("\nPY", 1)[0]
    import runpy
    from types import SimpleNamespace

    monkeypatch.setattr(publisher, "blocking_publication_id", lambda *_: None)
    admission_script = tmp_path / "scheduled_admission.py"
    admission_script.write_text(script, encoding="utf-8")
    output = tmp_path / "output"
    summary = tmp_path / "summary"
    now = datetime(2026, 12, 12, hour, tzinfo=publisher.MOSCOW)
    queue, ledger = object(), SimpleNamespace(entries={i: SimpleNamespace(state="pending") for i in range(8)})
    post = SimpleNamespace(publication_id="lordchrist-quote-test")
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    monkeypatch.setattr(publisher, "dispatch_release_and_queue", lambda _: queue)
    monkeypatch.setattr(publisher, "load_ledger", lambda *_: ledger)
    monkeypatch.setattr(publisher, "guard_cross_track", lambda _: None)
    monkeypatch.setattr(publisher, "utc_now", lambda: now)
    monkeypatch.setattr(
        publisher,
        "strict_next_post",
        lambda *_: (
            (post, "pending") if pending else (None, "strict queue blocked by lordchrist-quote-test in state unknown")
        ),
    )
    monkeypatch.setattr(publisher, "daily_slot_closed_reason", lambda *_, **__: "already verified" if closed else None)
    monkeypatch.setattr(publisher, "target_from_provider", lambda: pytest.fail("admission contacted provider"))
    monkeypatch.setattr(publisher, "save_ledger", lambda *_: pytest.fail("admission modified state"))
    if status == "blocked":
        with pytest.raises(ValueError, match="reconcile without replay"):
            runpy.run_path(str(admission_script))
        assert output.read_text() == "requires_writer=false\n"
    elif status == "expired":
        with pytest.raises(ValueError, match="too late"):
            runpy.run_path(str(admission_script))
        assert not output.exists()
    else:
        runpy.run_path(str(admission_script))
        prefix = "deadline=2026-12-12T21:00:00+03:00\n" if required else ""
        assert output.read_text(encoding="utf-8") == prefix + f"requires_writer={str(required).lower()}\n"
    detail = summary.read_text(encoding="utf-8")
    assert f"Quote V6 admission: {status}:" in detail
    assert "lordchrist-quote-test" in detail
    assert ("::warning::" in capsys.readouterr().out) == (status in {"blocked", "expired"})


def _record_v6_rejection(monkeypatch, tmp_path, code=400, **extras):
    import httpx

    publisher, queue, path, _ = _prepared_v6_fault_fixture(monkeypatch, tmp_path)
    calls = []

    def reject(_client, url, **kwargs):
        calls.append(1)
        return httpx.Response(code, json={"ok": False, "error_code": code, **extras})

    monkeypatch.setattr(httpx.Client, "post", reject)
    assert publisher.send(tmp_path) == 6
    assert calls == [1]
    state = tmp_path / publisher.STATE_PATH
    outcome = state / "content/telegram/lordchrist/dispatches/v6/777-1/outcome.json"
    outcome.write_bytes((tmp_path / ".runtime/lordchrist-v6-outcome.json").read_bytes())
    publisher._state_git(state, "add", ".")
    publisher._state_git(state, "commit", "-m", "Offline rejection and ledger")
    return publisher, queue, path, outcome


def test_resolve_blocked_clears_a_terminal_entry_and_lets_the_queue_advance(monkeypatch, tmp_path):
    publisher, queue, ledger_path, _ = _record_v6_rejection(monkeypatch, tmp_path)
    ledger = publisher.load_ledger(ledger_path, queue)
    assert strict_next_post(queue, ledger) == (
        None,
        f"strict queue blocked by {FIRST_ID} in state failed",
    )

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "v6",
            "resolve-blocked",
            "--root",
            str(tmp_path),
            "--publication-id",
            FIRST_ID,
            "--reason",
            "operator reviewed the exact 400 response and chose isolation",
            "--resolved-by",
            "operator:test",
        ],
    )
    assert publisher.main() == 0
    resolved = publisher.load_ledger(ledger_path, queue)
    assert resolved.entries[FIRST_ID].resolved_by == "operator:test"
    assert resolved.entries[FIRST_ID].state == "skipped"
    assert resolved.entries[FIRST_ID].provider_effect == "impossible"
    post, _reason = strict_next_post(queue, resolved)
    assert post is not None, "the queue must advance past a resolved terminal entry"
    before = ledger_path.read_bytes()
    with pytest.raises(ValueError, match="terminal entry"):
        _skip_terminal(publisher, tmp_path)
    assert ledger_path.read_bytes() == before


def test_resolve_blocked_refuses_everything_that_is_not_a_proven_no_effect(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The unblock must never become a way to skip an item that might have been sent."""
    publisher, queue, ledger_path, _envelope = _prepared_v6_fault_fixture(monkeypatch, tmp_path)
    ledger = publisher.load_ledger(ledger_path, queue)
    assert ledger.entries[FIRST_ID].state == "dispatching"
    ledger.entries[FIRST_ID].state = "pending"
    ledger.entries[FIRST_ID].provider_effect = "impossible"
    ledger.entries[FIRST_ID].intent_id = None
    publisher.save_ledger(ledger_path, ledger)

    with pytest.raises(ValueError, match="requires a terminal entry"):
        publisher.resolve_blocked_item(
            tmp_path,
            publication_id=FIRST_ID,
            reason="should be refused while the entry is still pending",
            resolved_by="operator:test",
        )

    with pytest.raises(ValueError, match="unknown publication_id"):
        publisher.resolve_blocked_item(
            tmp_path,
            publication_id="no-such-card",
            reason="should be refused for an id that does not exist",
            resolved_by="operator:test",
        )

    # An unresolved provider effect must stay blocking: skipping it could hide a real message.
    ledger = publisher.load_ledger(ledger_path, queue)
    entry = ledger.entries[FIRST_ID]
    entry.state = "unknown"
    entry.provider_effect = "may_exist"
    entry.intent_id = "protected-git-v1-" + "c" * 32
    entry.dispatch_mode = "manual"
    entry.workflow_run_id = "778"
    entry.workflow_run_attempt = "1"
    entry.attempted_at_utc = publisher.utc_now()
    entry.github_sha = "b" * 40
    entry.github_workflow_sha = "b" * 40
    entry.actual_chat_id = -1001295216957
    entry.actual_chat_username = "lordchrist"
    entry.bot_id = 8716602202
    entry.bot_username = "preaching_mp3_bot"
    publisher.save_ledger(ledger_path, ledger)

    before = ledger_path.read_bytes()
    with pytest.raises(TypeError, match="resolution"):
        publisher.resolve_blocked_item(
            tmp_path,
            publication_id=FIRST_ID,
            reason="unknown cannot be requeued",
            resolved_by="test",
            resolution="confirmed_absent",
        )
    with pytest.raises(ValueError, match="requires a terminal entry"):
        publisher.resolve_blocked_item(
            tmp_path,
            publication_id=FIRST_ID,
            reason="must not skip an entry whose message may exist",
            resolved_by="operator:test",
        )
    assert ledger_path.read_bytes() == before


def _skip_terminal(publisher, root, pid=FIRST_ID):
    publisher.resolve_blocked_item(
        root, publication_id=pid, reason="reviewed terminal rejection in offline test", resolved_by="test:operator"
    )


@pytest.mark.parametrize(
    "code,extras,expected_retryable",
    [
        # A 429 without explicit delay evidence is not retryable.
        (429, {}, False),
        # Only a valid provider retry_after makes this rejection retryable.
        (429, {"parameters": {"retry_after": 7}}, True),
        # A 4xx carrying an unparseable retry_after is not an unambiguous rejection.
        (400, {"parameters": {"retry_after": "invalid"}}, False),
    ],
)
def test_resolver_rejects_transient_or_unclassified_response(monkeypatch, tmp_path, code, extras, expected_retryable):
    publisher, queue, path, outcome = _record_v6_rejection(monkeypatch, tmp_path, code, **extras)
    before = path.read_bytes()
    rejection = json.loads(outcome.read_bytes())["rejection"]
    assert rejection["retryable"] is expected_retryable
    with pytest.raises(ValueError, match="non-retryable"):
        _skip_terminal(publisher, tmp_path)
    with pytest.raises(ValueError, match="pending publication"):
        publisher.skip_rights_blocked_item(
            tmp_path, publication_id=FIRST_ID, reason="cannot bypass the terminal blocker", resolved_by="test"
        )
    assert path.read_bytes() == before
    assert strict_next_post(queue, publisher.load_ledger(path, queue))[0] is None


def test_resolver_refuses_malformed_or_unbound_committed_evidence(monkeypatch, tmp_path):
    p, _, path, outcome = _record_v6_rejection(monkeypatch, tmp_path)
    raw = outcome.read_bytes()
    original = json.loads(raw)
    state = tmp_path / p.STATE_PATH
    before = path.read_bytes()
    for payload in [
        raw.replace(b"{", b'{"state":"unknown",', 1),
        *[
            json.dumps({**original, **change}).encode()
            for change in (
                {"intent_id": "other"},
                {"run_id": "778"},
                {"publication_id": "other"},
                {"message_id": 12},
                {"rejection": None},
                {"rejection": {**original["rejection"], "code": 400.0}},
                {"rejection": {**original["rejection"], "retryable": 0}},
            )
        ],
    ]:
        outcome.write_bytes(payload)
        p._state_git(state, "commit", "-am", "Changed fixture evidence")
        outcome.write_bytes(raw)  # valid working copy cannot substitute for committed evidence
        with pytest.raises(ValueError, match=r"duplicate|non-retryable"):
            _skip_terminal(p, tmp_path)
        assert path.read_bytes() == before


def test_resolver_requires_explicit_identity_and_exact_blocker(monkeypatch, tmp_path):
    p, q, path, _ = _prepared_v6_fault_fixture(monkeypatch, tmp_path)
    ledger = p.load_ledger(path, q)
    second = q.posts[1].publication_id
    entry = ledger.entries[second]
    entry.state = "failed"
    entry.provider_effect = "confirmed_absent"
    p.save_ledger(path, ledger)
    before = path.read_bytes()
    with pytest.raises(ValueError, match="strict blocker"):
        _skip_terminal(p, tmp_path, second)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "v6",
            "resolve-blocked",
            "--root",
            str(tmp_path),
            "--publication-id",
            second,
            "--reason",
            "not the current blocker here",
        ],
    )
    with pytest.raises(ValueError, match="resolved-by"):
        p.main()
    assert before == path.read_bytes()
    fresh = initialize_ledger(q)
    assert p.blocking_publication_id(q, fresh) is None
    fresh.entries[second] = entry
    assert p.blocking_publication_id(q, fresh) is None
    monkeypatch.setattr("video_channel_manager.telegram_state._requires_editorial_author_rotation", lambda *_: True)
    assert p.blocking_publication_id(q, fresh) == second
    assert second in strict_next_post(q, fresh)[1]
    for item in fresh.entries.values():
        item.state = "skipped"
    assert p.blocking_publication_id(q, fresh) is None


@pytest.mark.parametrize(("remaining", "blocked"), [(8, False), (7, False), (1, False), (0, False), (0, True)])
def test_v6_inventory_warning_never_requests_a_writer_for_a_closed_slot(
    monkeypatch, tmp_path, capsys, remaining, blocked
):
    from scripts import lordchrist_quote_v6_publisher as publisher

    # These cases exercise the legacy V6 branch, independent of a live batch release.
    monkeypatch.setattr(publisher, "preview_batch_schedule", lambda *_a, **_kw: {"status": "inactive"})
    import runpy

    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    step = next(s for s in workflow["jobs"]["scheduled-admission"]["steps"] if s.get("id") == "admission")
    script = tmp_path / "admission.py"
    script.write_text(step["run"].split("python - <<'PY'\n", 1)[1].split("\nPY", 1)[0], encoding="utf-8")
    queue = publisher.release_and_queue(ROOT)
    ledger = initialize_ledger(queue)
    for index, entry in enumerate(ledger.entries.values()):
        if index >= remaining:
            entry.state = "skipped"
    if blocked:
        ledger.entries[FIRST_ID].state = "failed"
        ledger.entries[FIRST_ID].provider_effect = "confirmed_absent"
    before = ledger.model_dump_json()
    output, summary = tmp_path / "output", tmp_path / "summary"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr(publisher, "dispatch_release_and_queue", lambda _: queue)
    monkeypatch.setattr(publisher, "load_ledger", lambda *_: ledger)
    monkeypatch.setattr(publisher, "guard_cross_track", lambda _: None)
    monkeypatch.setattr(publisher, "utc_now", lambda: datetime(2026, 12, 13, 9, tzinfo=publisher.MOSCOW))
    monkeypatch.setattr(publisher, "target_from_provider", lambda: pytest.fail("unexpected provider"))
    monkeypatch.setattr(publisher, "save_ledger", lambda *_: pytest.fail("unexpected write"))
    if blocked:
        with pytest.raises(ValueError, match="reconcile without replay"):
            runpy.run_path(str(script))
    else:
        runpy.run_path(str(script))
    assert output.read_text() == "requires_writer=false\n"
    assert ledger.model_dump_json() == before
    report = summary.read_text(encoding="utf-8")
    warnings = capsys.readouterr().out.count("::warning::")
    assert warnings == int(remaining <= 7)
    assert ("admission: blocked:" in report) == blocked
    assert ("admission: complete:" in report) == (remaining == 0 and not blocked)
    assert ("admission: low:" in report) == (0 < remaining <= 7)
    assert ("scheduled_slot_not_open_yet" in report) == (remaining > 0)
    if remaining <= 7 and not blocked:
        assert f"{remaining} pending" in report and "reviewed successor" in report


def test_dispatch_rejects_repeated_queue_digest_instead_of_taking_the_last(tmp_path):
    """A duplicated queue_digest must fail closed, not silently pick a release gate.

    `queue_digest` decides which queue the publisher branches on. Plain json decoding
    keeps the last value, so an appended duplicate would switch the gate with no
    validation error. The loader must reject the bytes instead, which is why it decodes
    with `object_pairs_hook=unique_json_object` rather than `model_validate_json`.
    """
    from scripts import lordchrist_quote_v6_publisher as publisher
    from video_channel_manager.telegram_state import save_ledger

    # Build a genuinely valid ledger, then duplicate only the gating key.
    ledger = initialize_ledger(publisher.release_and_queue(ROOT))
    path = tmp_path / publisher.STATE_PATH / publisher.STATE_LEDGER
    save_ledger(path, ledger)
    valid = path.read_bytes()
    assert b'"queue_digest"' in valid

    (occurrence,) = [m.start() for m in re.finditer(b'"queue_digest"', valid)]
    end = valid.index(b",", occurrence) if b"," in valid[occurrence:] else valid.index(b"}", occurrence)
    original = valid[occurrence:end]
    duplicate = b'"queue_digest": "sha256:' + b"0" * 64 + b'"'
    tampered = valid[:occurrence] + duplicate + b"," + original + valid[end:]
    assert tampered.count(b'"queue_digest"') == 2
    path.write_bytes(tampered)

    # Decoding must fail on the bytes. If it does not, the duplicate is silently
    # resolved to the last value and the loader goes on to select a release gate,
    # which raises something else entirely further down.
    with pytest.raises(ValueError, match="duplicate JSON key: queue_digest"):
        publisher.dispatch_release_and_queue(tmp_path)

    assert path.read_bytes() == tampered


@pytest.mark.parametrize("code", [400, 401, 403, 404])
def test_resolver_clears_every_client_rejection_that_transport_marks_failed(monkeypatch, tmp_path, code):
    """Transport puts every non-429 4xx into `failed`, so all of them must be resolvable.

    Pinning this to 400 left an operator with a `403 bot was blocked` entry permanently
    wedged: the command that exists to clear terminal entries refused it, and no other
    path accepts a terminal state.
    """
    publisher, queue, path, _outcome = _record_v6_rejection(monkeypatch, tmp_path, code)
    assert publisher.load_ledger(path, queue).entries[FIRST_ID].state == "failed"
    _skip_terminal(publisher, tmp_path)
    ledger = publisher.load_ledger(path, queue)
    assert ledger.entries[FIRST_ID].state == "skipped"
    # Clearing the blocker must advance the queue to the next post, not leave it stuck.
    following = strict_next_post(queue, ledger)[0]
    assert following is not None and following.publication_id != FIRST_ID


def test_resolver_refuses_a_rejection_that_carries_a_retry_after(monkeypatch, tmp_path):
    """A retry_after on the outcome means timing evidence exists; that is ambiguous."""
    publisher, _queue, path, outcome = _record_v6_rejection(monkeypatch, tmp_path, 403)
    raw = json.loads(outcome.read_bytes())
    raw["rejection"]["retry_after_seconds"] = 12
    outcome.write_bytes(json.dumps(raw).encode())
    # The resolver reads the committed blob, not the worktree, so the tampered
    # evidence has to be committed for this to be the case under test.
    state = tmp_path / publisher.STATE_PATH
    publisher._state_git(state, "add", ".")
    publisher._state_git(state, "commit", "-m", "Ambiguous rejection with retry_after")
    before = path.read_bytes()
    with pytest.raises(ValueError, match="non-retryable client rejection"):
        _skip_terminal(publisher, tmp_path)
    assert path.read_bytes() == before


def test_existing_v6_writer_mock_success_persists_one_receipt_to_offline_state(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Baseline for the existing V6 writer; this is not successor-batch integration."""
    from video_channel_manager.telegram_state import daily_slot_closed_reason, load_ledger

    publisher, queue, ledger_path, envelope = _prepared_v6_fault_fixture(monkeypatch, tmp_path)
    html, plain, entities = make_rendered(queue.posts[0])
    calls = []

    def mock_send(_client, **kwargs):
        calls.append(kwargs)
        assert kwargs["method"] == "sendMessage"
        assert kwargs["payload"]["text"] == html
        return {
            "chat": {"id": -1001295216957, "username": "lordchrist", "type": "channel"},
            "text": plain,
            "entities": [entity.model_dump(mode="json") for entity in entities],
            "message_id": 99123,
        }

    monkeypatch.setattr(publisher, "_api_call", mock_send)
    assert publisher.send(tmp_path) == 0
    assert len(calls) == 1
    ledger = load_ledger(ledger_path, queue)
    entry = ledger.entries[envelope.publication_id]
    assert (entry.state, entry.provider_effect, entry.message_id) == ("published", "verified", 99123)
    assert daily_slot_closed_reason(ledger, mode="manual", scheduled_slot=None, now=publisher.utc_now()) is not None
    outcome = json.loads((tmp_path / ".runtime/lordchrist-v6-outcome.json").read_text(encoding="utf-8"))
    assert (outcome["publication_id"], outcome["message_id"]) == (envelope.publication_id, 99123)

    # Mirror the workflow's protected-state receipt commit to the isolated bare remote.
    state_root = tmp_path / publisher.STATE_PATH
    evidence = Path("content/telegram/lordchrist/dispatches/v6/777-1")
    (state_root / evidence / "outcome.json").write_text(json.dumps(outcome), encoding="utf-8")
    git = publisher._state_git
    git(state_root, "add", "--", publisher.STATE_LEDGER.as_posix(), (evidence / "outcome.json").as_posix())
    git(state_root, "commit", "--no-gpg-sign", "-m", "Record offline receipt")
    git(state_root, "push", "origin", "HEAD:state/lordchrist-telegram")
    remote = git(state_root, "ls-remote", "origin", "refs/heads/state/lordchrist-telegram").split()[0]
    receipt = json.loads(git(state_root, "show", f"{remote}:{publisher.STATE_LEDGER.as_posix()}"))
    assert receipt["entries"][envelope.publication_id]["message_id"] == 99123
    assert json.loads(git(state_root, "show", f"{remote}:{(evidence / 'outcome.json').as_posix()}")) == outcome


def test_existing_v6_writer_mock_revoked_admission_never_sends(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Baseline only: the V6 gate is checked again before the provider adapter."""
    from scripts.lordchrist_quote_v6_semantic_gate import SemanticApprovalHold

    publisher, _queue, _ledger_path, _envelope = _prepared_v6_fault_fixture(monkeypatch, tmp_path)
    calls = []

    def deny(*_args):
        raise SemanticApprovalHold("offline fixture: approval revoked")

    monkeypatch.setattr(publisher, "require_semantic_approval", deny)
    monkeypatch.setattr(publisher, "_api_call", lambda *args, **kwargs: calls.append(kwargs))
    with pytest.raises(SemanticApprovalHold, match="revoked"):
        publisher.send(tmp_path)
    assert calls == []
    assert not (tmp_path / publisher.STATE_PATH / "content/telegram/lordchrist/dispatches/v6/777-1/claim.json").exists()


def test_existing_v6_writer_mock_unknown_cannot_be_sent_twice(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from video_channel_manager.telegram_state import load_ledger
    from video_channel_manager.telegram_transport import TelegramApiError

    publisher, queue, ledger_path, _envelope = _prepared_v6_fault_fixture(monkeypatch, tmp_path)
    calls = []

    def unknown(*args, **kwargs):
        calls.append(kwargs)
        raise TelegramApiError("offline response lost", provider_effect="may_exist")

    monkeypatch.setattr(publisher, "_api_call", unknown)
    assert publisher.send(tmp_path) == 6
    assert len(calls) == 1
    entry = load_ledger(ledger_path, queue).entries[FIRST_ID]
    assert (entry.state, entry.provider_effect) == ("unknown", "may_exist")
    with pytest.raises(ValueError):
        publisher.send(tmp_path)
    assert len(calls) == 1
