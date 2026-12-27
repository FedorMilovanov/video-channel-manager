from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from video_channel_manager.lordchrist_cross_track_effect_guard import (
    require_no_cross_track_unresolved_effects,
    require_no_unresolved_provider_effects,
    unresolved_provider_effect_ids,
)
from video_channel_manager.telegram_presentation import load_presentation_policy

ROOT = Path(__file__).resolve().parents[1]
LEGACY_CLI = ROOT / "src/video_channel_manager/telegram_cli.py"


def test_sealed_successor_release_json_has_byte_preserving_lf_checkout() -> None:
    # Byte-bound Git blob/digest gates must see the exact committed LF bytes
    # even when the operator's Windows Git has core.autocrlf=true.
    attributes = set((ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines())
    for name in (
        "quote-depth-audit-v1.json",
        "quote-depth-replacements-v1.json",
        "successor-translation-ledger-v1.json",
    ):
        assert f"content/telegram/lordchrist/{name} text eol=lf" in attributes


@dataclass(frozen=True)
class Entry:
    publication_id: str
    state: str
    provider_effect: str


def test_unresolved_effect_detection_is_symmetric() -> None:
    safe = Entry("safe", "published", "verified")
    legacy_unknown = Entry("legacy-unknown", "dispatching", "may_exist")
    research_unknown = Entry("research-unknown", "dispatching", "may_exist")

    assert unresolved_provider_effect_ids([safe]) == ()
    assert unresolved_provider_effect_ids([safe, legacy_unknown]) == ("legacy-unknown",)

    with pytest.raises(ValueError, match=r"legacy=legacy-unknown"):
        require_no_unresolved_provider_effects(
            legacy_entries=[legacy_unknown],
            research_entries=[safe],
        )
    with pytest.raises(ValueError, match=r"research=research-unknown"):
        require_no_unresolved_provider_effects(
            legacy_entries=[safe],
            research_entries=[research_unknown],
        )


def test_confirmed_absent_and_pending_states_do_not_false_block() -> None:
    entries = [
        Entry("pending", "pending", "impossible"),
        Entry("retry", "pending", "confirmed_absent"),
        Entry("published", "published", "verified"),
    ]
    result = require_no_unresolved_provider_effects(legacy_entries=entries, research_entries=entries)
    assert result == {"legacy": (), "research": ()}


def test_legacy_validate_and_preflight_guard_before_provider_access() -> None:
    source = LEGACY_CLI.read_text(encoding="utf-8")
    validate = source.index('if args.command == "validate":')
    validate_guard = source.index("cross_track = _cross_track_guard", validate)
    preflight = source.index('if args.command == "preflight":')
    preflight_guard = source.index("_cross_track_guard(args.queue, args.ledger)", preflight)
    provider = source.index("proof = preflight_target", preflight)
    resolve = source.index('if args.command == "resolve":')
    assert validate < validate_guard < preflight < preflight_guard < provider < resolve
    assert "_cross_track_guard" not in source[resolve:]


def _depth_runtime_queue_path(tmp_path: Path) -> Path:
    from video_channel_manager.telegram_quote_depth import build_depth_runtime_queue

    content = ROOT / "content/telegram/lordchrist"
    queue = build_depth_runtime_queue(
        candidate_path=content / "successor-quotes-v1.json",
        translation_ledger_path=content / "successor-translation-ledger-v1.json",
        integrity_amendment_path=content / "successor-integrity-amendments-v1.json",
    )
    path = tmp_path / "lordchrist-successor-depth-v2-runtime-queue.json"
    path.write_text(queue.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return path


def test_generated_successor_queue_requires_an_exact_predecessor_binding(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A generated successor queue must never be read as the legacy predecessor track."""

    monkeypatch.delenv("LORDCHRIST_PREDECESSOR_QUEUE_PATH", raising=False)
    monkeypatch.delenv("LORDCHRIST_PREDECESSOR_LEDGER_PATH", raising=False)
    active_queue = _depth_runtime_queue_path(tmp_path)

    with pytest.raises(ValueError, match="bind LORDCHRIST_PREDECESSOR_QUEUE_PATH"):
        require_no_cross_track_unresolved_effects(
            profile_path=ROOT / "content/telegram/channels/lordchrist.json",
            legacy_queue_path=active_queue,
            legacy_ledger_path=tmp_path / "successor-depth-v2-publication-ledger.json",
            research_ledger_path=tmp_path / "research-v2/publication-ledger.json",
        )


def test_bound_predecessor_track_inspects_a_generated_successor_active_queue(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With the exact binding, the barrier still checks the successor track."""

    from datetime import UTC, datetime

    from video_channel_manager.telegram_models import LedgerEntry
    from video_channel_manager.telegram_quote_runtime import build_successor_runtime_queue
    from video_channel_manager.telegram_state import initialize_ledger, load_queue

    content = ROOT / "content/telegram/lordchrist"
    predecessor = load_queue(content / "verified-30-posts.json")
    predecessor_ledger_path = tmp_path / "publication-ledger.json"
    predecessor_ledger_path.write_text(
        initialize_ledger(predecessor).model_dump_json(indent=2) + "\n", encoding="utf-8"
    )

    policy = load_presentation_policy(content / "presentation-policy.json")
    successor = build_successor_runtime_queue(
        candidate_path=content / "successor-quotes-v1.json",
        translation_ledger_path=content / "successor-translation-ledger-v1.json",
        integrity_amendment_path=content / "successor-integrity-amendments-v1.json",
        release_path=content / "successor-release-v2.json",
        activation_path=content / "successor-activation-v1.json",
        expected_chat_id=-1001295216957,
        expected_bot_id=8716602202,
        expected_bot_username="preaching_mp3_bot",
        presentation_policy_id=policy.policy_id,
        presentation_policy_sha256=policy.digest,
    )
    successor_ledger = initialize_ledger(successor)  # type: ignore[arg-type]
    post = successor.posts[0]
    successor_ledger.entries[post.publication_id] = LedgerEntry(
        publication_id=post.publication_id,
        payload_sha256=post.payload_sha256,
        state="dispatching",
        provider_effect="may_exist",
        intent_id="e" * 32,
        dispatch_mode="scheduled",
        scheduled_slot="morning",
        workflow_run_id="42",
        workflow_run_attempt="1",
        github_sha="e" * 40,
        github_workflow_sha="f" * 40,
        attempted_at_utc=datetime(2026, 9, 10, 8, 0, tzinfo=UTC),
        actual_chat_id=-1001295216957,
        actual_chat_username="lordchrist",
        bot_id=8716602202,
        bot_username="preaching_mp3_bot",
    )
    successor_ledger_path = tmp_path / "successor-publication-ledger.json"
    successor_ledger_path.write_text(successor_ledger.model_dump_json(indent=2) + "\n", encoding="utf-8")

    active_queue_path = tmp_path / "active-successor-runtime-queue.json"
    active_queue_path.write_text(successor.model_dump_json(indent=2) + "\n", encoding="utf-8")
    monkeypatch.setenv("LORDCHRIST_PREDECESSOR_QUEUE_PATH", str(content / "verified-30-posts.json"))
    monkeypatch.setenv("LORDCHRIST_PREDECESSOR_LEDGER_PATH", str(predecessor_ledger_path))

    with pytest.raises(ValueError, match=r"successor=.*lordchrist-successor-"):
        require_no_cross_track_unresolved_effects(
            profile_path=ROOT / "content/telegram/channels/lordchrist.json",
            legacy_queue_path=active_queue_path,
            legacy_ledger_path=successor_ledger_path,
            research_ledger_path=tmp_path / "research-v2/publication-ledger.json",
        )


@pytest.mark.parametrize("state", ["pending", "dispatching", "unknown"])
def test_v9_effects_participate_in_cross_track_barrier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    from test_lordchrist_charnock_quote_guard import _ledger

    from video_channel_manager.telegram_state import initialize_ledger, load_queue

    monkeypatch.delenv("LORDCHRIST_PREDECESSOR_QUEUE_PATH", raising=False)
    monkeypatch.delenv("LORDCHRIST_PREDECESSOR_LEDGER_PATH", raising=False)
    queue_path = ROOT / "content/telegram/lordchrist/verified-30-posts.json"
    legacy_path = tmp_path / "publication-ledger.json"
    legacy_path.write_text(initialize_ledger(load_queue(queue_path)).model_dump_json(), encoding="utf-8")
    v9_path = tmp_path / "quote-batch-v9-publication-ledger.json"
    v9 = _ledger(state).model_copy(update={"release_id": "lordchrist-quote-v9-christmas-2026"})
    v9_path.write_text(v9.model_dump_json(), encoding="utf-8")
    args = {
        "profile_path": ROOT / "content/telegram/channels/lordchrist.json",
        "legacy_queue_path": queue_path,
        "legacy_ledger_path": legacy_path,
        "research_ledger_path": tmp_path / "research-v2/publication-ledger.json",
    }
    if state == "pending":
        result = require_no_cross_track_unresolved_effects(**args)
        assert result["quote_batch_v9_ledger_present"] is True
        assert result["quote_batch_v9_unresolved"] == []
    else:
        with pytest.raises(ValueError, match="quote_batch_v9=lordchrist-guard-fixture"):
            require_no_cross_track_unresolved_effects(**args)
    # Selecting a witness path without an exact intent never bypasses the barrier.
    with pytest.raises(ValueError, match="v9 batch effect witness requires its exact intent"):
        require_no_cross_track_unresolved_effects(**args, own_quote_batch_ledger_filename=v9_path.name)


def test_v9_malformed_or_wrong_identity_never_counts_as_absent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from test_lordchrist_charnock_quote_guard import _ledger

    from video_channel_manager.telegram_state import initialize_ledger, load_queue

    monkeypatch.delenv("LORDCHRIST_PREDECESSOR_QUEUE_PATH", raising=False)
    monkeypatch.delenv("LORDCHRIST_PREDECESSOR_LEDGER_PATH", raising=False)
    queue_path = ROOT / "content/telegram/lordchrist/verified-30-posts.json"
    legacy_path = tmp_path / "publication-ledger.json"
    legacy_path.write_text(initialize_ledger(load_queue(queue_path)).model_dump_json(), encoding="utf-8")
    v9_path = tmp_path / "quote-batch-v9-publication-ledger.json"
    args = {
        "profile_path": ROOT / "content/telegram/channels/lordchrist.json",
        "legacy_queue_path": queue_path,
        "legacy_ledger_path": legacy_path,
        "research_ledger_path": tmp_path / "research-v2/publication-ledger.json",
    }
    v9_path.write_text(_ledger("pending").model_dump_json(), encoding="utf-8")
    with pytest.raises(ValueError, match="unexpected release identity"):
        require_no_cross_track_unresolved_effects(**args)
    v9_path.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid quote batch ledger"):
        require_no_cross_track_unresolved_effects(**args)


@pytest.mark.parametrize("state", ["pending", "dispatching", "unknown"])
def test_v10_effects_participate_in_cross_track_barrier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    from test_lordchrist_charnock_quote_guard import _ledger

    from video_channel_manager.telegram_state import initialize_ledger, load_queue

    monkeypatch.delenv("LORDCHRIST_PREDECESSOR_QUEUE_PATH", raising=False)
    monkeypatch.delenv("LORDCHRIST_PREDECESSOR_LEDGER_PATH", raising=False)
    queue_path = ROOT / "content/telegram/lordchrist/verified-30-posts.json"
    legacy_path = tmp_path / "publication-ledger.json"
    legacy_path.write_text(initialize_ledger(load_queue(queue_path)).model_dump_json(), encoding="utf-8")
    v10_path = tmp_path / "quote-batch-v10-publication-ledger.json"
    v10 = _ledger(state).model_copy(update={"release_id": "lordchrist-quote-v10-christmas-2026"})
    v10_path.write_text(v10.model_dump_json(), encoding="utf-8")
    args = {
        "profile_path": ROOT / "content/telegram/channels/lordchrist.json",
        "legacy_queue_path": queue_path,
        "legacy_ledger_path": legacy_path,
        "research_ledger_path": tmp_path / "research-v2/publication-ledger.json",
    }
    if state == "pending":
        result = require_no_cross_track_unresolved_effects(**args)
        assert result["quote_batch_v10_ledger_present"] is True
        assert result["quote_batch_v10_unresolved"] == []
    else:
        with pytest.raises(ValueError, match="quote_batch_v10=lordchrist-guard-fixture"):
            require_no_cross_track_unresolved_effects(**args)
    # Selecting a witness path without an exact intent never bypasses the barrier.
    with pytest.raises(ValueError, match="v10 batch effect witness requires its exact intent"):
        require_no_cross_track_unresolved_effects(**args, own_quote_batch_ledger_filename=v10_path.name)


@pytest.mark.parametrize(
    ("version", "release_id"),
    [
        ("v11", "lordchrist-quote-v11-christmas-2026"),
        ("v12", "lordchrist-quote-v12-christmas-2027"),
        ("v13", "lordchrist-quote-v13-christmas-2027"),
    ],
)
def test_v11_v12_effect_witness_requires_exact_intent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str, release_id: str
) -> None:
    from test_lordchrist_charnock_quote_guard import _ledger

    from video_channel_manager.telegram_state import initialize_ledger, load_queue

    monkeypatch.delenv("LORDCHRIST_PREDECESSOR_QUEUE_PATH", raising=False)
    monkeypatch.delenv("LORDCHRIST_PREDECESSOR_LEDGER_PATH", raising=False)
    queue_path = ROOT / "content/telegram/lordchrist/verified-30-posts.json"
    legacy_path = tmp_path / "publication-ledger.json"
    legacy_path.write_text(initialize_ledger(load_queue(queue_path)).model_dump_json(), encoding="utf-8")
    batch_path = tmp_path / f"quote-batch-{version}-publication-ledger.json"
    batch = _ledger("pending").model_copy(update={"release_id": release_id})
    batch_path.write_text(batch.model_dump_json(), encoding="utf-8")
    args = {
        "profile_path": ROOT / "content/telegram/channels/lordchrist.json",
        "legacy_queue_path": queue_path,
        "legacy_ledger_path": legacy_path,
        "research_ledger_path": tmp_path / "research-v2/publication-ledger.json",
    }
    with pytest.raises(ValueError, match=f"{version} batch effect witness requires its exact intent"):
        require_no_cross_track_unresolved_effects(**args, own_quote_batch_ledger_filename=batch_path.name)


def test_v10_malformed_or_wrong_identity_never_counts_as_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_lordchrist_charnock_quote_guard import _ledger

    from video_channel_manager.telegram_state import initialize_ledger, load_queue

    monkeypatch.delenv("LORDCHRIST_PREDECESSOR_QUEUE_PATH", raising=False)
    monkeypatch.delenv("LORDCHRIST_PREDECESSOR_LEDGER_PATH", raising=False)
    queue_path = ROOT / "content/telegram/lordchrist/verified-30-posts.json"
    legacy_path = tmp_path / "publication-ledger.json"
    legacy_path.write_text(initialize_ledger(load_queue(queue_path)).model_dump_json(), encoding="utf-8")
    v10_path = tmp_path / "quote-batch-v10-publication-ledger.json"
    args = {
        "profile_path": ROOT / "content/telegram/channels/lordchrist.json",
        "legacy_queue_path": queue_path,
        "legacy_ledger_path": legacy_path,
        "research_ledger_path": tmp_path / "research-v2/publication-ledger.json",
    }
    v10_path.write_text(_ledger("pending").model_dump_json(), encoding="utf-8")
    with pytest.raises(ValueError, match="unexpected release identity"):
        require_no_cross_track_unresolved_effects(**args)
    v10_path.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid quote batch ledger"):
        require_no_cross_track_unresolved_effects(**args)
