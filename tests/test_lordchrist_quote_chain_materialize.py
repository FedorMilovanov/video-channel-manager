"""Chained v10-v12 publisher wiring and offline activation materialization guards."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import lordchrist_quote_v6_publisher as publisher
from scripts.lordchrist_quote_chain_materialize import materialize
from video_channel_manager.lordchrist_quote_batch import QuoteBatchLedger, QuoteBatchPost
from video_channel_manager.telegram_evidence import unique_json_object
from video_channel_manager.telegram_models import LedgerEntry

ROOT = Path(__file__).resolve().parents[1]


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_json_object)


@pytest.mark.parametrize(
    ("proposal_path", "expected_ids", "expected_first"),
    [
        (publisher.V11_PROPOSAL_PATH, publisher.V11_EXPECTED_RESEARCH_IDS, "lordchrist-christmas-a04"),
        (publisher.V12_PROPOSAL_PATH, publisher.V12_EXPECTED_RESEARCH_IDS, "lordchrist-redemption-a07"),
    ],
)
def test_proposal_derived_queue_posts_match_verified_intakes(
    proposal_path: Path, expected_ids: tuple[str, ...], expected_first: str
) -> None:
    proposal = _load(ROOT / proposal_path)
    derived = publisher.proposal_derived_queue_posts(ROOT, proposal)
    posts = tuple(QuoteBatchPost.model_validate(item) for item in derived)
    assert tuple(post.research_id for post in posts) == expected_ids
    assert posts[0].publication_id == expected_first
    assert all(post.format_code == "А" for post in posts)
    assert publisher.proposal_derived_slots(proposal) == [
        {"scheduled_on": post["scheduled_on"], "slot": post["slot"], "publication_id": post["publication_id"]}
        for post in proposal["posts"]
    ]


def test_proposal_derivation_rejects_tampered_post() -> None:
    proposal = _load(ROOT / publisher.V11_PROPOSAL_PATH)
    proposal["posts"][0]["html_text"] = "tampered"
    with pytest.raises(ValueError, match="differs from its exact intake entry"):
        publisher.proposal_derived_queue_posts(ROOT, proposal)


def test_chain_wiring_covers_v11_v12() -> None:
    assert publisher._chain_ancestor_count(publisher._V11_INTENT_TRACK) == 5
    assert publisher._chain_ancestor_count(publisher._V12_INTENT_TRACK) == 6
    assert publisher._chain_ancestor_count(publisher._V13_INTENT_TRACK) == 7
    assert publisher._V11_INTENT_TRACK in publisher._CHAINED_TRACKS
    assert publisher._V12_INTENT_TRACK in publisher._CHAINED_TRACKS
    assert publisher._V13_INTENT_TRACK in publisher._CHAINED_TRACKS
    v12_inputs = publisher._tracked_release_inputs_for(publisher._V12_INTENT_TRACK)
    assert publisher.V11_PROPOSAL_PATH in v12_inputs
    assert publisher.V11_ACTIVATION_PATH in v12_inputs
    assert publisher.V10_CANDIDATE_PATH in v12_inputs
    v13_inputs = publisher._tracked_release_inputs_for(publisher._V13_INTENT_TRACK)
    assert publisher.V12_PROPOSAL_PATH in v13_inputs
    assert publisher.V12_ACTIVATION_PATH in v13_inputs
    assert publisher.V13_PROPOSAL_PATH in v13_inputs
    v11_inputs = publisher._tracked_release_inputs_for(publisher._V11_INTENT_TRACK)
    assert publisher.V11_PROPOSAL_PATH in v11_inputs
    assert publisher.V12_PROPOSAL_PATH not in v11_inputs


def test_absent_v11_v12_activation_is_inactive_not_error() -> None:
    if (ROOT / publisher.V11_ACTIVATION_PATH).exists():
        pytest.skip("v11 activation already materialized")
    assert publisher.load_v11_release_context(ROOT) is None
    if (ROOT / publisher.V12_ACTIVATION_PATH).exists():
        pytest.skip("v12 activation already materialized")
    assert publisher.load_v12_release_context(ROOT) is None
    if (ROOT / publisher.V13_ACTIVATION_PATH).exists():
        pytest.skip("v13 activation already materialized")
    assert publisher.load_v13_release_context(ROOT) is None


def _pending_v9_ledger_bytes() -> bytes:
    v9 = publisher.load_v9_release_context(ROOT)
    assert v9 is not None
    ledger = QuoteBatchLedger(
        schema_name="video-channel-manager.telegram-quote-batch-ledger",
        schema_version=1,
        release_id=v9.queue.release_id,
        predecessor_queue_digest=v9.queue.predecessor_queue_digest,
        predecessor_ledger_sha256=v9.queue.predecessor_ledger_sha256,
        queue_digest=v9.queue.digest,
        entries={
            post.publication_id: LedgerEntry(
                publication_id=post.publication_id,
                payload_sha256=post.payload_sha256,
                state="pending",
                provider_effect="not_dispatched",
            )
            for post in v9.queue.posts
        },
    )
    return (json.dumps(ledger.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n").encode()


def _terminal_v9_ledger_bytes() -> bytes:
    v9 = publisher.load_v9_release_context(ROOT)
    assert v9 is not None
    ledger = QuoteBatchLedger(
        schema_name="video-channel-manager.telegram-quote-batch-ledger",
        schema_version=1,
        release_id=v9.queue.release_id,
        predecessor_queue_digest=v9.queue.predecessor_queue_digest,
        predecessor_ledger_sha256=v9.queue.predecessor_ledger_sha256,
        queue_digest=v9.queue.digest,
        entries={
            post.publication_id: LedgerEntry(
                publication_id=post.publication_id,
                payload_sha256=post.payload_sha256,
                state="skipped",
                provider_effect="impossible",
            )
            for post in v9.queue.posts
        },
    )
    return (json.dumps(ledger.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n").encode()


def _copy_source(root: Path, relative: str) -> None:
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes((ROOT / relative).read_bytes())


def test_successor_preparation_and_state_triple_fallback(tmp_path: Path) -> None:
    root = tmp_path / "root"
    channel = "content/telegram/lordchrist"
    for relative in (
        f"{channel}/quote-batch-activation.json",
        f"{channel}/quote-batch-queue.json",
        f"{channel}/quote-batch-review.json",
        f"{channel}/quote-batch-v8-activation.json",
        f"{channel}/quote-batch-v8-queue.json",
        f"{channel}/quote-batch-v8-review.json",
        f"{channel}/quote-batch-v8-candidate.json",
        f"{channel}/quote-batch-v9-activation.json",
        f"{channel}/quote-batch-v9-queue.json",
        f"{channel}/quote-batch-v9-review.json",
        f"{channel}/quote-batch-v9-candidate.json",
        f"{channel}/quote-batch-v10-candidate.json",
        "content/research/lordchrist-golden-quotes-20261217/christmas-first-edition-review/a18-continuous-alternative.json",
        "content/research/lordchrist-golden-quotes-20261217/christmas-first-edition-review/a33-continuous-alternative.json",
    ):
        _copy_source(root, relative)
    state_root = root / publisher.STATE_PATH
    ledger_rel = publisher.V9_STATE_LEDGER.as_posix()
    state_ledger = state_root / ledger_rel
    state_ledger.parent.mkdir(parents=True, exist_ok=True)
    state_ledger.write_bytes(_pending_v9_ledger_bytes())
    assert publisher.successor_preparation(root) is None
    terminal = _terminal_v9_ledger_bytes()
    state_ledger.write_bytes(terminal)
    preparation = publisher.successor_preparation(root)
    assert preparation is not None
    assert preparation["track"] == "v10"
    assert preparation["predecessor_skipped_count"] == 6
    assert preparation["predecessor_ledger_path"] == ledger_rel
    result = materialize(root, "v10", predecessor_ledger_bytes=terminal, accepted_at="2026-12-30T18:00:00Z")
    for relative, data in result["files"].items():
        target = state_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    loaded = publisher.load_v10_release_context(root)
    assert loaded is not None
    assert loaded.queue.digest == result["queue_digest"]
    target = publisher._load_active_batch_target(root)
    assert target is not None and target[0] is publisher._V10_INTENT_TRACK
    assert publisher.successor_preparation(root) is None
    state_queue = state_root / publisher.V10_QUEUE_PATH
    tampered = json.loads(state_queue.read_text(), object_pairs_hook=unique_json_object)
    tampered["posts"][0]["html_text"] = "tampered"
    state_queue.write_text(json.dumps(tampered, ensure_ascii=False, indent=2) + "\n")
    with pytest.raises(ValueError):
        publisher.load_v10_release_context(root)


def test_quote_workflow_prepares_successor_in_writer_lock() -> None:
    text = (ROOT / ".github/workflows/lordchrist-quote-v6-publisher.yml").read_text(encoding="utf-8")
    assert "publisher.successor_preparation(root)" in text
    assert "writer_kind=prepare-successor" in text
    assert "successor_track: ${{ steps.admission.outputs.successor_track }}" in text
    assert "Materialize terminal successor activation into protected state (no send)" in text
    assert "python -m scripts.lordchrist_quote_chain_materialize" in text
    assert text.count("needs.scheduled-admission.outputs.writer_kind != 'prepare-successor'") >= 2
    assert "group: lordchrist-telegram-publisher" in text


def test_materialize_v10_refuses_nonterminal_predecessor() -> None:
    with pytest.raises(ValueError, match="not terminal"):
        materialize(
            ROOT,
            "v10",
            predecessor_ledger_bytes=_pending_v9_ledger_bytes(),
            accepted_at="2026-12-26T00:00:00Z",
        )


def test_materialize_refuses_wrong_predecessor_and_unknown_track() -> None:
    with pytest.raises(ValueError, match="unsupported track"):
        materialize(ROOT, "v99", predecessor_ledger_bytes=b"{}", accepted_at="2026-12-26T00:00:00Z")
    # v13 is supported but refuses while the v12 predecessor activation is absent.
    with pytest.raises(ValueError, match="v13 materialization requires intact predecessor"):
        materialize(ROOT, "v13", predecessor_ledger_bytes=b"{}", accepted_at="2026-12-26T00:00:00Z")
    wrong = json.loads(_pending_v9_ledger_bytes())
    wrong["queue_digest"] = "sha256:" + "0" * 64
    with pytest.raises(ValueError):
        materialize(
            ROOT,
            "v10",
            predecessor_ledger_bytes=(json.dumps(wrong) + "\n").encode(),
            accepted_at="2026-12-26T00:00:00Z",
        )


def test_materialize_append_preserves_existing_queue_and_reviews(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime

    from test_lordchrist_quote_v8_publisher import _setup_workspace

    from scripts import lordchrist_quote_chain_materialize as mat

    ws, _state_root, v6_queue, v6, raw6, v7_queue, v7, raw7, v8_queue = _setup_workspace(tmp_path, activate_v8=True)
    # Append ancestors end at the old queue's predecessor (v7): the reviewed
    # preview binds the new queue to the last ancestor's terminal proof, and
    # the old queue itself is covered by the pending-ledger order checks.
    ancestors = (
        (v6_queue, v6, raw6),
        (v7_queue, v7, raw7),
    )
    monkeypatch.setattr(publisher, "_load_chain_ancestors", lambda *_args: ancestors)
    monkeypatch.setitem(mat._TRACKS["v10"], "loader", publisher.load_v8_release_context)

    proposal = _load(ROOT / publisher.V11_PROPOSAL_PATH)
    appendix_row = {
        **proposal["posts"][0],
        "sequence": len(v8_queue.posts) + 1,
        "scheduled_on": "2026-12-24",
        "slot": "evening",
    }
    _copy_source(ws, appendix_row["intake_path"])
    pending = publisher._pending_batch_ledger(v8_queue)
    ledger_bytes = (json.dumps(pending.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n").encode()

    result = mat.materialize_append(
        ws,
        "v10",
        ledger_bytes=ledger_bytes,
        appendix_proposal={"posts": [appendix_row]},
        accepted_at="2026-12-28T00:00:00Z",
        now=datetime(2026, 12, 28, tzinfo=UTC),
    )
    assert result["appended_count"] == 1
    assert result["release_id"] == v8_queue.release_id
    new_ledger = QuoteBatchLedger.model_validate(
        json.loads(result["files"]["appended_ledger"], object_pairs_hook=unique_json_object)
    )
    assert len(new_ledger.entries) == len(v8_queue.posts) + 1
    assert all(
        new_ledger.entries[post.publication_id] == pending.entries[post.publication_id] for post in v8_queue.posts
    )
    activation = json.loads(result["files"][publisher.V10_ACTIVATION_PATH.as_posix()])
    assert activation["queue_digest"] == result["queue_digest"]

    bad_row = {**appendix_row, "sequence": len(v8_queue.posts) + 2}
    with pytest.raises(ValueError, match="sequences must continue"):
        mat.materialize_append(
            ws,
            "v10",
            ledger_bytes=ledger_bytes,
            appendix_proposal={"posts": [bad_row]},
            accepted_at="2026-12-28T00:00:00Z",
            now=datetime(2026, 12, 28, tzinfo=UTC),
        )


def _terminal_batch_ledger(queue, *, first_message_id: int = 2100) -> QuoteBatchLedger:
    from datetime import UTC, datetime

    pending = publisher._pending_batch_ledger(queue)
    entries = {}
    for index, post in enumerate(queue.posts):
        message_id = first_message_id + index
        entries[post.publication_id] = LedgerEntry(
            publication_id=post.publication_id,
            payload_sha256=post.payload_sha256,
            state="published",
            provider_effect="verified",
            intent_id=f"protected-git-v1-synthetic{index:020d}",
            dispatch_mode="scheduled",
            scheduled_slot="morning" if index % 2 == 0 else "evening",
            workflow_run_id="50800000001",
            workflow_run_attempt="1",
            github_sha="a" * 40,
            github_workflow_sha="a" * 40,
            attempted_at_utc=datetime(2026, 12, 20, 7, 5, 0, tzinfo=UTC),
            published_at_utc=datetime(2026, 12, 20, 7, 5, 10, tzinfo=UTC),
            message_id=message_id,
            message_url=f"https://t.me/lordchrist/{message_id}",
            actual_chat_id=publisher.EXPECTED_CHAT_ID,
            actual_chat_username="lordchrist",
            bot_id=publisher.EXPECTED_BOT_ID,
            bot_username=publisher.EXPECTED_BOT_USERNAME,
        )
    return pending.model_copy(update={"entries": entries})


def test_publisher_append_batch_transitions_protected_ledger_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end offline: materializer append -> publisher atomic ledger transition."""
    from datetime import UTC, datetime

    from test_lordchrist_quote_v8_publisher import _git, _setup_workspace

    from scripts import lordchrist_quote_chain_materialize as mat
    from video_channel_manager.lordchrist_quote_batch import (
        sha256_prefixed,
        verify_predecessor_terminal,
    )

    ws, state_root, v6_queue, _v6l, _v6b, _v7q, _v7l, _v7b, v8_queue = _setup_workspace(tmp_path, activate_v8=True)
    # The synthetic workspace carries only v7/v8 release files; the v6 native
    # queue derivation is already covered by the v8 publisher tests.
    monkeypatch.setattr(publisher, "dispatch_release_and_queue", lambda _root: v6_queue)
    # Cross-track guard has its own contract tests; stub the barrier call here
    # so this test isolates the append transition itself.
    monkeypatch.setattr(publisher, "guard_cross_track", lambda *_a, **_k: None)

    git = _git

    # Terminal synthetic v8 in protected state; rebound real v9 triple on ws.
    v8_terminal = _terminal_batch_ledger(v8_queue)
    v8_bytes = (v8_terminal.model_dump_json(indent=2) + "\n").encode("utf-8")
    (state_root / publisher.V8_STATE_LEDGER).parent.mkdir(parents=True, exist_ok=True)
    (state_root / publisher.V8_STATE_LEDGER).write_bytes(v8_bytes)
    git(state_root, "add", "-A")
    git(state_root, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-m", "synthetic terminal v8")
    git(state_root, "push", "origin", "state/lordchrist-telegram")
    v8_proof = verify_predecessor_terminal(v8_queue, v8_terminal, raw_ledger_bytes=v8_bytes)

    real_v9 = publisher.load_v9_release_context(ROOT)
    assert real_v9 is not None
    old_queue = real_v9.queue.model_copy(
        update={
            "predecessor_queue_digest": v8_proof.predecessor_queue_digest,
            "predecessor_ledger_sha256": v8_proof.predecessor_ledger_sha256,
        }
    )
    old_review = _load(ROOT / publisher.V9_REVIEW_PATH)
    old_review["queue_digest"] = old_queue.digest
    old_review["calendar"]["queue_digest"] = old_queue.digest
    old_review_bytes = (json.dumps(old_review, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    old_activation = _load(ROOT / publisher.V9_ACTIVATION_PATH)
    old_activation["queue_digest"] = old_queue.digest
    old_activation["review_sha256"] = sha256_prefixed(old_review_bytes)
    _copy_source(ws, publisher.V9_CANDIDATE_PATH.as_posix())
    # Rebind the staged candidate to the synthetic v8 predecessor digest.
    candidate_doc = _load(ws / publisher.V9_CANDIDATE_PATH)
    candidate_doc["predecessor_queue_digest"] = v8_queue.digest
    (ws / publisher.V9_CANDIDATE_PATH).write_text(
        json.dumps(candidate_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    for rel_path, data in (
        (publisher.V9_QUEUE_PATH, old_queue.model_dump_json(indent=2) + "\n"),
        (publisher.V9_REVIEW_PATH, old_review_bytes.decode("utf-8")),
        (publisher.V9_ACTIVATION_PATH, json.dumps(old_activation, ensure_ascii=False, indent=2) + "\n"),
    ):
        target = ws / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(data, encoding="utf-8")

    old_pending = publisher._pending_batch_ledger(old_queue)
    old_bytes = (old_pending.model_dump_json(indent=2) + "\n").encode("utf-8")
    (state_root / publisher.V9_STATE_LEDGER).write_bytes(old_bytes)
    git(state_root, "add", "-A")
    git(state_root, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-m", "synthetic pending v9")
    git(state_root, "push", "origin", "state/lordchrist-telegram")
    base = git(state_root, "rev-parse", "HEAD")

    # Offline append materialization for the v9 track (monkeypatched spec).
    monkeypatch.setitem(
        mat._TRACKS,
        "v9",
        {
            "release_id": publisher.V9_RELEASE_ID,
            "expected_ids": publisher.V9_EXPECTED_RESEARCH_IDS,
            "queue_path": publisher.V9_QUEUE_PATH,
            "review_path": publisher.V9_REVIEW_PATH,
            "activation_path": publisher.V9_ACTIVATION_PATH,
            "predecessor_loader": publisher.load_v8_release_context,
            "loader": publisher.load_v9_release_context,
        },
    )
    proposal = _load(ROOT / publisher.V11_PROPOSAL_PATH)
    appendix_rows = []
    for offset, (scheduled_on, slot) in enumerate((("2026-12-31", "morning"), ("2026-12-31", "evening"))):
        appendix_rows.append(
            {
                **proposal["posts"][offset],
                "sequence": len(old_queue.posts) + offset + 1,
                "scheduled_on": scheduled_on,
                "slot": slot,
            }
        )
        _copy_source(ws, appendix_rows[-1]["intake_path"])
    appended = mat.materialize_append(
        ws,
        "v9",
        ledger_bytes=old_bytes,
        appendix_proposal={"posts": appendix_rows},
        accepted_at="2026-12-28T00:00:00Z",
        now=datetime(2026, 12, 28, tzinfo=UTC),
    )
    assert appended["appended_count"] == 2
    for rel_path in (publisher.V9_QUEUE_PATH, publisher.V9_REVIEW_PATH, publisher.V9_ACTIVATION_PATH):
        (ws / rel_path).write_bytes(appended["files"][rel_path.as_posix()])
    context = publisher.load_v9_release_context(ws)
    assert context is not None and context.queue.digest == appended["queue_digest"]

    # Offline GitHub/main fakes mirroring the initialize-batch test pattern.
    origin = tmp_path / "remote.git"
    test_sha = "b" * 40
    real_state_git = publisher._state_git

    def source_git(path, *command):
        if Path(path) == ws:
            if command[:3] == ("ls-files", "-v", "--"):
                return f"H {command[3]}"
            return {
                ("rev-parse", "--show-toplevel"): str(ws),
                ("rev-parse", "HEAD"): test_sha,
                ("status", "--porcelain=v1", "--untracked-files=no"): "",
            }[command]
        return real_state_git(path, *command)

    monkeypatch.setattr(publisher, "_state_git", source_git)
    monkeypatch.setattr(
        publisher,
        "_require_state_origin",
        lambda checkout: (
            (_ for _ in ()).throw(AssertionError("bad origin"))
            if git(checkout, "remote", "get-url", "origin") != str(origin)
            else None
        ),
    )
    quality_calls: list[dict] = []
    monkeypatch.setattr(publisher, "require_successful_quality_run", lambda **kw: quality_calls.append(kw) or {})
    for key, value in {
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_ACTOR": "FedorMilovanov",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_REPOSITORY": "FedorMilovanov/video-channel-manager",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_WORKFLOW_REF": "FedorMilovanov/video-channel-manager/.github/workflows/lordchrist-quote-v6-publisher.yml@refs/heads/main",
        "GITHUB_SHA": test_sha,
        "GITHUB_WORKFLOW_SHA": test_sha,
    }.items():
        monkeypatch.setenv(key, value)

    confirm = (
        f"APPEND-BATCH:{context.queue.digest}:{sha256_prefixed(context.review_bytes)}:"
        f"{sha256_prefixed(old_bytes)}:{base}"
    )
    result = publisher.append_batch_ledger(ws, confirm=confirm, github_get=lambda *_a: {}, github_token="offline")
    head = result["state_commit"]
    assert result["appended"] and result["previous_posts"] == len(old_queue.posts)
    assert result["total_posts"] == len(old_queue.posts) + 2
    assert git(state_root, "ls-remote", "origin", "refs/heads/state/lordchrist-telegram").split()[0] == head
    assert git(state_root, "rev-list", "--parents", "-n", "1", head).split() == [head, base]
    assert git(state_root, "diff-tree", "--no-commit-id", "--name-only", "-r", head).splitlines() == [
        publisher.V9_STATE_LEDGER.as_posix()
    ]
    saved = QuoteBatchLedger.model_validate_json((state_root / publisher.V9_STATE_LEDGER).read_text(encoding="utf-8"))
    expected_ledger = QuoteBatchLedger.model_validate_json(appended["files"]["appended_ledger"].decode("utf-8"))
    assert saved == expected_ledger
    assert all(saved.entries[pid] == entry for pid, entry in old_pending.entries.items())
    assert len(quality_calls) == 2

    # One-shot: the transition cannot be replayed against the appended ledger.
    replay_confirm = (
        f"APPEND-BATCH:{context.queue.digest}:{sha256_prefixed(context.review_bytes)}:"
        f"{sha256_prefixed((state_root / publisher.V9_STATE_LEDGER).read_bytes())}:{head}"
    )
    with pytest.raises(ValueError, match="non-empty existing prefix"):
        publisher.append_batch_ledger(ws, confirm=replay_confirm, github_get=lambda *_a: {}, github_token="offline")
