"""Composable, idempotent pending-payload rebinding for the quote-v6 ledger.

The historical migrations required an exact published/pending split and an exact
ledger snapshot, so one successful publication permanently invalidated them.  The
rebind contract only requires exact publication-id coverage, immutable verified
history and never-attempted targets.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from scripts import lordchrist_quote_v6_publisher as publisher
from video_channel_manager.telegram_models import LedgerEntry, TelegramLedger
from video_channel_manager.telegram_state import initialize_ledger, load_ledger, save_ledger

ROOT = Path(__file__).resolve().parents[1]


def _confirm(queue, path: Path) -> str:
    return f"REBIND:{queue.digest}:sha256:{hashlib.sha256(path.read_bytes()).hexdigest()}"


def _publish(
    entry: LedgerEntry, *, publication_id: str, payload_sha256: str, message_id: int, index: int
) -> LedgerEntry:
    attempted = datetime(2026, 12, 1, 7, 0, tzinfo=UTC) + timedelta(seconds=index)
    return LedgerEntry(
        publication_id=publication_id,
        payload_sha256=payload_sha256,
        state="published",
        provider_effect="verified",
        intent_id=f"rebind-fixture-intent-{index:02d}",
        dispatch_mode="scheduled",
        scheduled_slot="morning",
        workflow_run_id=f"rebind-fixture-run-{index:02d}",
        workflow_run_attempt="1",
        github_sha="a" * 40,
        github_workflow_sha="b" * 40,
        attempted_at_utc=attempted,
        published_at_utc=attempted + timedelta(seconds=1),
        message_id=message_id,
        message_url=f"https://t.me/lordchrist/{message_id}",
        actual_chat_id=-1001295216957,
        actual_chat_username="lordchrist",
        bot_id=8716602202,
        bot_username="preaching_mp3_bot",
    )


def _ledger_at_current_shape() -> TelegramLedger:
    """Mirror the real protected ledger: 24 published / 6 pending, v6 candidate."""

    previous = publisher.release_and_queue(ROOT)
    candidate = publisher.active_release_and_queue(ROOT)
    by_id = {post.publication_id: post for post in candidate.posts}
    ledger = initialize_ledger(previous)
    published_ids = sorted(set(candidate.post_ids) - set(publisher.SPACING_V6_IDS))
    assert len(published_ids) == 23
    for index, publication_id in enumerate(published_ids):
        ledger.entries[publication_id] = _publish(
            ledger.entries[publication_id],
            publication_id=publication_id,
            payload_sha256=by_id[publication_id].payload_sha256,
            message_id=1600 + index,
            index=index,
        )
    return TelegramLedger.model_validate(ledger.model_dump(mode="json"))


@pytest.fixture
def patched(monkeypatch: pytest.MonkeyPatch):
    candidate = publisher.active_release_and_queue(ROOT)
    monkeypatch.setattr(publisher, "active_release_and_queue", lambda _root: candidate)
    monkeypatch.setattr(publisher, "guard_cross_track", lambda _root: None)
    monkeypatch.setattr(publisher, "_api_call", lambda *_args, **_kwargs: pytest.fail("rebind called Telegram"))
    monkeypatch.setattr(publisher, "target_from_provider", lambda: pytest.fail("rebind called Telegram preflight"))
    return publisher


def test_rebind_is_composable_across_changing_published_pending_split(tmp_path, patched, capsys):
    candidate = patched.active_release_and_queue(ROOT)
    ledger = _ledger_at_current_shape()
    path = tmp_path / patched.STATE_PATH / patched.STATE_LEDGER
    save_ledger(path, ledger)
    before = ledger.model_copy(deep=True)

    targets = tuple(sorted(publisher.SPACING_V6_IDS))
    result = patched.rebind_pending_payloads(tmp_path, pending_ids=targets, confirm=_confirm(candidate, path))

    after = load_ledger(path, candidate)
    assert result["pending_payload_rebound"] == len(targets)
    assert result["digest_rebound"] is True
    assert result["provider_send"] is False
    assert after.queue_digest == candidate.digest
    for publication_id in targets:
        assert after.entries[publication_id].payload_sha256 == candidate.post_by_id[publication_id].payload_sha256
        assert after.entries[publication_id].model_dump(exclude={"payload_sha256"}) == before.entries[
            publication_id
        ].model_dump(exclude={"payload_sha256"})
    for publication_id, entry in before.entries.items():
        if publication_id in targets:
            continue
        assert after.entries[publication_id].model_dump(mode="json") == entry.model_dump(mode="json")

    saved = path.read_bytes()
    repeat = patched.rebind_pending_payloads(tmp_path, pending_ids=targets, confirm=_confirm(candidate, path))
    assert repeat["rebound"] is False
    assert repeat["pending_payload_rebound"] == 0
    assert path.read_bytes() == saved
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["kind"] == "composable-pending-rebind"


def test_rebind_refuses_a_subset_that_would_desync_the_candidate_digest(tmp_path, patched):
    """A partial rebind would leave pending payloads behind a candidate digest."""

    candidate = patched.active_release_and_queue(ROOT)
    ledger = _ledger_at_current_shape()
    path = tmp_path / patched.STATE_PATH / patched.STATE_LEDGER
    save_ledger(path, ledger)
    targets = tuple(sorted(publisher.SPACING_V6_IDS))[:2]
    saved = path.read_bytes()

    with pytest.raises(ValueError, match="must cover every pending card"):
        patched.rebind_pending_payloads(tmp_path, pending_ids=targets, confirm=_confirm(candidate, path))
    assert path.read_bytes() == saved


@pytest.mark.parametrize("contamination", ["attempt", "published", "unknown", "history"])
def test_rebind_fails_closed_on_unsafe_targets(tmp_path, patched, contamination):
    candidate = patched.active_release_and_queue(ROOT)
    ledger = _ledger_at_current_shape()
    targets = tuple(sorted(publisher.SPACING_V6_IDS))
    target = targets[0]
    if contamination == "attempt":
        ledger.entries[target] = ledger.entries[target].model_copy(update={"provider_effect": "not_dispatched"})
        match = "attempt evidence"
    elif contamination == "published":
        ledger.entries[target] = _publish(
            ledger.entries[target],
            publication_id=target,
            payload_sha256=candidate.post_by_id[target].payload_sha256,
            message_id=19999,
            index=99,
        )
        match = "not pending"
    elif contamination == "unknown":
        ledger.entries["lordchrist-not-in-candidate"] = ledger.entries[target].model_copy(
            update={"publication_id": "lordchrist-not-in-candidate"}
        )
        match = "coverage differs"
    else:
        victim = sorted(set(candidate.post_ids) - set(targets))[0]
        ledger.entries[victim] = ledger.entries[victim].model_copy(update={"payload_sha256": "sha256:" + "0" * 64})
        match = "preserve the exact verified history"
    path = tmp_path / patched.STATE_PATH / patched.STATE_LEDGER
    save_ledger(path, ledger)
    saved = path.read_bytes()

    with pytest.raises(ValueError, match=match):
        patched.rebind_pending_payloads(tmp_path, pending_ids=targets, confirm=_confirm(candidate, path))
    assert path.read_bytes() == saved


def test_rebind_requires_exact_candidate_and_snapshot_binding(tmp_path, patched):
    candidate = patched.active_release_and_queue(ROOT)
    ledger = _ledger_at_current_shape()
    path = tmp_path / patched.STATE_PATH / patched.STATE_LEDGER
    save_ledger(path, ledger)
    targets = tuple(sorted(publisher.SPACING_V6_IDS))
    saved = path.read_bytes()

    with pytest.raises(ValueError, match="confirmation required"):
        patched.rebind_pending_payloads(tmp_path, pending_ids=targets, confirm="REBIND:wrong")
    with pytest.raises(ValueError, match="at least one exact pending"):
        patched.rebind_pending_payloads(tmp_path, pending_ids=(), confirm=_confirm(candidate, path))
    assert path.read_bytes() == saved


def test_cli_requires_exactly_one_target_selection(tmp_path, patched, monkeypatch):
    monkeypatch.setattr(patched, "active_release_and_queue", lambda _root: patched.active_release_and_queue(ROOT))
    monkeypatch.setattr(
        "sys.argv",
        ["publisher", "rebind-pending", "--all-pending", "--pending-id", "x", "--confirm", "REBIND:x"],
    )
    with pytest.raises(ValueError, match="exactly one of"):
        patched.main()


def test_composable_rebind_is_reachable_from_the_publisher_workflow() -> None:
    """The composable rebinder must be an operator-reachable action, not dead code."""

    import yaml

    root = Path(__file__).resolve().parents[1]
    workflow = yaml.safe_load(
        (root / ".github/workflows/lordchrist-quote-v6-publisher.yml").read_text(encoding="utf-8")
    )
    options = workflow[True]["workflow_dispatch"]["inputs"]["action"]["options"]
    assert "rebind-pending" in options

    text = (root / ".github/workflows/lordchrist-quote-v6-publisher.yml").read_text(encoding="utf-8")
    assert 'if [[ "$V6_ACTION" == "rebind-pending" ]]; then' in text
    assert '[[ "$V6_CONFIRM" =~ ^REBIND:sha256:[0-9a-f]{64}:sha256:[0-9a-f]{64}$ ]]' in text
    assert 'echo "migration_command=rebind-pending" >> "$GITHUB_OUTPUT"' in text
    assert 'echo "migration_args=--all-pending" >> "$GITHUB_OUTPUT"' in text
    assert 'echo "rebind=true" >> "$GITHUB_OUTPUT"' in text
    # Owner-only, first attempt, and the same no-send guard as the legacy path.
    assert (
        '[[ "$GITHUB_EVENT_NAME" == "workflow_dispatch" && "$GITHUB_ACTOR" == "FedorMilovanov" && "$GITHUB_RUN_ATTEMPT" == "1" ]] || exit 2'
        in text
    )
    assert "steps.invocation.outputs.rebind == 'true'" in text
    assert (
        "LORDCHRIST_TELEGRAM_BOT_TOKEN"
        not in text.split("Guarded composable rebind or legacy migration of pending payloads (no send)", 1)[1].split(
            "Persist checked queue rebind", 1
        )[0]
    )
