"""Offline V9 preparation is fail-closed and never proves real publication."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_lordchrist_quote_batch import _published_entry
from test_lordchrist_quote_v8_publisher import _setup_workspace

from scripts.lordchrist_quote_v9_prepare import prepare_v9_offline
from video_channel_manager.lordchrist_quote_batch import LedgerEntry, QuoteBatchLedger

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def simulated_inputs(tmp_path: Path) -> dict:
    """All receipts here are fabricated in memory for tests only."""
    _, _, v6_queue, v6, raw6, v7_queue, v7, raw7, v8_queue = _setup_workspace(tmp_path)
    entries = {}
    for i, post in enumerate(v8_queue.posts, 1):
        entry = _published_entry(
            post.publication_id, when_utc=datetime(2026, 12, 24, 7, tzinfo=UTC), message_id=3000 + i
        )
        entry.payload_sha256 = post.payload_sha256
        entries[post.publication_id] = entry
    v8 = QuoteBatchLedger(
        schema_name="video-channel-manager.telegram-quote-batch-ledger",
        schema_version=1,
        release_id=v8_queue.release_id,
        predecessor_queue_digest=v8_queue.predecessor_queue_digest,
        predecessor_ledger_sha256=v8_queue.predecessor_ledger_sha256,
        queue_digest=v8_queue.digest,
        entries=entries,
    )
    candidate = json.loads(
        (ROOT / "content/telegram/lordchrist/quote-batch-v9-candidate.json").read_text(encoding="utf-8")
    )
    # This binding is synthetic because the test V6/V7 snapshots are synthetic.
    candidate["predecessor_queue_digest"] = v8_queue.digest
    # The live candidate calendar was shifted +4 days at activation and A25 was
    # later moved to the first morning slot (re-verification 2026-12-26). These
    # synthetic-chain tests pin their clocks to the original 2026-12-24 first
    # evening, so remap the fixture copy onto the original staged pattern.
    staged_pattern = [
        ("2026-12-24", "evening"),
        ("2026-12-25", "morning"),
        ("2026-12-25", "midday"),
        ("2026-12-25", "evening"),
        ("2026-12-26", "morning"),
        ("2026-12-26", "evening"),
    ]
    assert len(candidate["calendar_slots"]) == len(staged_pattern)
    for slot, (scheduled_on, slot_name) in zip(candidate["calendar_slots"], staged_pattern, strict=True):
        slot["scheduled_on"] = scheduled_on
        slot["slot"] = slot_name
    return {
        "candidate": candidate,
        "v6_queue": v6_queue,
        "v6_ledger": v6,
        "v6_bytes": raw6,
        "v7_queue": v7_queue,
        "v7_ledger": v7,
        "v7_bytes": raw7,
        "v8_queue": v8_queue,
        "v8_ledger": v8,
        "v8_bytes": (v8.model_dump_json(indent=2) + "\n").encode(),
    }


def test_complete_simulated_chain_produces_only_inert_exact_candidate(simulated_inputs: dict) -> None:
    result = prepare_v9_offline(**simulated_inputs)
    assert result["status"] == "offline_candidate_only_not_authorization"
    assert result["provider_writes_authorized"] is result["snapshot_provenance_verified"] is False
    assert result["v8_published_verified_count"] == 6
    assert result["v8_skipped_count"] == 0
    assert result["queue"]["posts"] == simulated_inputs["candidate"]["posts"]
    assert result["calendar"]["slots"] == simulated_inputs["candidate"]["calendar_slots"]


@pytest.mark.parametrize("state", ["pending", "skipped"])
def test_v8_pending_or_skipped_does_not_satisfy_six_verified(simulated_inputs: dict, state: str) -> None:
    ledger = simulated_inputs["v8_ledger"]
    post = simulated_inputs["v8_queue"].posts[-1]
    ledger.entries[post.publication_id] = LedgerEntry(
        publication_id=post.publication_id,
        payload_sha256=post.payload_sha256,
        state=state,
        provider_effect="impossible",
    )
    simulated_inputs["v8_bytes"] = ledger.model_dump_json().encode()
    with pytest.raises(ValueError, match=r"not terminal|required upstream publication lacks"):
        prepare_v9_offline(**simulated_inputs)


@pytest.mark.parametrize("field", ["release_authorized", "provider_writes_authorized"])
def test_candidate_cannot_promote_itself(simulated_inputs: dict, field: str) -> None:
    simulated_inputs["candidate"][field] = True
    with pytest.raises(ValueError, match="V9 candidate"):
        prepare_v9_offline(**simulated_inputs)


def test_stale_raw_snapshot_is_rejected(simulated_inputs: dict) -> None:
    simulated_inputs["v8_ledger"].entries[next(iter(simulated_inputs["v8_ledger"].entries))].payload_sha256 = (
        "sha256:" + "f" * 64
    )
    with pytest.raises(ValueError, match="bytes do not match"):
        prepare_v9_offline(**simulated_inputs)


def test_candidate_replay_and_calendar_drift_are_rejected(simulated_inputs: dict) -> None:
    candidate = simulated_inputs["candidate"]
    original = candidate["posts"][0]["source_span_sha256"]
    candidate["posts"][0]["source_span_sha256"] = simulated_inputs["v8_queue"].posts[0].source_span_sha256
    with pytest.raises(ValueError, match=r"replay|duplicate"):
        prepare_v9_offline(**simulated_inputs)
    candidate["posts"][0]["source_span_sha256"] = original
    candidate["calendar_slots"][0]["publication_id"] = candidate["calendar_slots"][1]["publication_id"]
    with pytest.raises(ValueError, match="calendar"):
        prepare_v9_offline(**simulated_inputs)


def test_v9_candidate_research_order_cannot_drift(simulated_inputs: dict) -> None:
    posts = simulated_inputs["candidate"]["posts"]
    posts[0]["research_id"] = "A03"
    with pytest.raises(ValueError, match="exact six research IDs"):
        prepare_v9_offline(**simulated_inputs)


@pytest.mark.parametrize("terminal", [False, True])
def test_cli_is_read_only_and_reports_only_after_terminal_chain(
    simulated_inputs: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
    terminal: bool,
) -> None:
    from types import SimpleNamespace

    from scripts import lordchrist_quote_v9_prepare as cli

    candidate_path = tmp_path / "content/telegram/lordchrist/quote-batch-v9-candidate.json"
    candidate_path.parent.mkdir(parents=True)
    candidate_path.write_text(json.dumps(simulated_inputs["candidate"], ensure_ascii=False), encoding="utf-8")
    if not terminal:
        ledger = simulated_inputs["v8_ledger"]
        post = simulated_inputs["v8_queue"].posts[-1]
        ledger.entries[post.publication_id] = LedgerEntry(
            publication_id=post.publication_id, payload_sha256=post.payload_sha256
        )
        simulated_inputs["v8_bytes"] = ledger.model_dump_json().encode()
    ledger_files = []
    for name in ("v6", "v7", "v8"):
        path = tmp_path / f"{name}.json"
        path.write_bytes(simulated_inputs[f"{name}_bytes"])
        ledger_files.append(path)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    monkeypatch.setattr(
        cli.publisher, "load_batch_release_context", lambda _root: SimpleNamespace(queue=simulated_inputs["v7_queue"])
    )
    monkeypatch.setattr(
        cli.publisher, "load_v8_release_context", lambda _root: SimpleNamespace(queue=simulated_inputs["v8_queue"])
    )
    monkeypatch.setattr(cli.publisher, "active_release_and_queue", lambda _root: simulated_inputs["v6_queue"])
    monkeypatch.setattr(cli.publisher, "release_and_queue", lambda _root: simulated_inputs["v6_queue"])
    monkeypatch.setattr(
        "sys.argv",
        [
            "prepare",
            "--root",
            str(tmp_path),
            "--v6-ledger",
            str(ledger_files[0]),
            "--v7-ledger",
            str(ledger_files[1]),
            "--v8-ledger",
            str(ledger_files[2]),
        ],
    )
    if terminal:
        cli.main()
        result = json.loads(capsys.readouterr().out)
        assert result["status"] == "offline_candidate_only_not_authorization"
        assert result["snapshot_provenance_verified"] is False
    else:
        with pytest.raises(ValueError, match="not terminal"):
            cli.main()
        assert capsys.readouterr().out == ""
    assert {p: p.read_bytes() for p in before} == before
    assert {p for p in tmp_path.rglob("*") if p.is_file()} == set(before)


def test_v9_writer_guard_checks_three_ancestors_without_dispatch(simulated_inputs: dict) -> None:
    from scripts import lordchrist_quote_v6_publisher as publisher
    from video_channel_manager.lordchrist_quote_batch import QuoteBatchQueue

    staged = prepare_v9_offline(**simulated_inputs)
    queue = QuoteBatchQueue.model_validate(staged["queue"])
    ledger = publisher._pending_batch_ledger(queue)
    proof = publisher.verify_v9_chain_no_replay(
        queue,
        ledger,
        v6_queue=simulated_inputs["v6_queue"],
        v6_ledger=simulated_inputs["v6_ledger"],
        raw_v6=simulated_inputs["v6_bytes"],
        v7_queue=simulated_inputs["v7_queue"],
        v7_ledger=simulated_inputs["v7_ledger"],
        raw_v7=simulated_inputs["v7_bytes"],
        v8_queue=simulated_inputs["v8_queue"],
        v8_ledger=simulated_inputs["v8_ledger"],
        raw_v8=simulated_inputs["v8_bytes"],
    )
    assert len(proof.ancestor_proofs) == 3
    assert proof.ancestor_proofs[-1].published_count == 6
    assert all(entry.state == "pending" for entry in ledger.entries.values())

    bad_v8 = simulated_inputs["v8_queue"].model_copy(update={"release_id": "lordchrist-quote-v8-other"})
    with pytest.raises(ValueError, match="exact v8 and v9 releases"):
        publisher.verify_v9_chain_no_replay(
            queue,
            ledger,
            v6_queue=simulated_inputs["v6_queue"],
            v6_ledger=simulated_inputs["v6_ledger"],
            raw_v6=simulated_inputs["v6_bytes"],
            v7_queue=simulated_inputs["v7_queue"],
            v7_ledger=simulated_inputs["v7_ledger"],
            raw_v7=simulated_inputs["v7_bytes"],
            v8_queue=bad_v8,
            v8_ledger=simulated_inputs["v8_ledger"],
            raw_v8=simulated_inputs["v8_bytes"],
        )


def _v9_budget_fixture(simulated_inputs: dict, *, v7_today: str) -> tuple:
    """Create a continuous synthetic chain; no fixture receipt is a real publication."""
    from scripts import lordchrist_quote_v6_publisher as publisher
    from video_channel_manager.lordchrist_quote_batch import QuoteBatchCalendar, QuoteBatchQueue, sha256_prefixed

    if v7_today != "none":
        v7 = simulated_inputs["v7_ledger"]
        post = simulated_inputs["v7_queue"].posts[-1]
        entry = _published_entry(
            post.publication_id,
            when_utc=datetime(2026, 12, 24, 6, tzinfo=UTC),
            mode="manual" if v7_today == "manual" else "scheduled",
            slot=None if v7_today == "manual" else "evening",
            message_id=1663,
        )
        entry.payload_sha256 = post.payload_sha256
        v7.entries[post.publication_id] = entry
        simulated_inputs["v7_bytes"] = (v7.model_dump_json(indent=2) + "\n").encode()
        v8_queue = simulated_inputs["v8_queue"].model_copy(
            update={"predecessor_ledger_sha256": sha256_prefixed(simulated_inputs["v7_bytes"])}
        )
        v8 = simulated_inputs["v8_ledger"]
        v8.predecessor_ledger_sha256 = v8_queue.predecessor_ledger_sha256
        v8.queue_digest = v8_queue.digest
        simulated_inputs["v8_queue"] = v8_queue
        simulated_inputs["candidate"]["predecessor_queue_digest"] = v8_queue.digest
    v8 = simulated_inputs["v8_ledger"]
    for i, post in enumerate(simulated_inputs["v8_queue"].posts):
        day = (22, 22, 23, 23, 23, 24)[i]
        receipt = _published_entry(
            post.publication_id, when_utc=datetime(2026, 12, day, 7, tzinfo=UTC), message_id=3001 + i
        )
        receipt.payload_sha256 = post.payload_sha256
        v8.entries[post.publication_id] = receipt
    simulated_inputs["v8_bytes"] = (v8.model_dump_json(indent=2) + "\n").encode()
    staged = prepare_v9_offline(**simulated_inputs)
    queue = QuoteBatchQueue.model_validate(staged["queue"])
    calendar = QuoteBatchCalendar.model_validate(staged["calendar"])
    ledger = publisher._pending_batch_ledger(queue)
    ancestors = tuple(
        (simulated_inputs[f"v{n}_queue"], simulated_inputs[f"v{n}_ledger"], simulated_inputs[f"v{n}_bytes"])
        for n in (6, 7, 8)
    )
    required = (
        *publisher.V8_REQUIRED_PREDECESSOR_PUBLICATIONS,
        *(p.publication_id for p in simulated_inputs["v8_queue"].posts),
    )
    return calendar, queue, ledger, ancestors, required


@pytest.mark.parametrize("v7_today", ["none", "manual", "scheduled"])
def test_v9_chained_budget_includes_older_v7_receipts(simulated_inputs: dict, v7_today: str) -> None:
    from video_channel_manager.lordchrist_quote_batch import preview_chained_batch_next

    calendar, queue, ledger, ancestors, required = _v9_budget_fixture(simulated_inputs, v7_today=v7_today)
    selection = preview_chained_batch_next(
        calendar,
        queue,
        ledger,
        ancestors=ancestors,
        required_verified_publications=required,
        now=datetime(2026, 12, 24, 17, 15, tzinfo=UTC),
    )
    if v7_today != "none":
        assert selection.publication_id is None
        if v7_today == "manual":
            assert "manual quote publication already verified" in selection.reason
        else:
            assert "scheduled quote slot evening is already verified" in selection.reason
    else:
        assert selection.publication_id == "lordchrist-christmas-a25"
        assert selection.advisory_only is True


def test_v9_chained_budget_rejects_missing_or_stale_ancestors(simulated_inputs: dict) -> None:
    from video_channel_manager.lordchrist_quote_batch import preview_chained_batch_next

    calendar, queue, ledger, ancestors, required = _v9_budget_fixture(simulated_inputs, v7_today="none")
    common = {"required_verified_publications": required, "now": datetime(2026, 12, 24, 17, 15, tzinfo=UTC)}
    with pytest.raises(ValueError, match="root legacy release"):
        preview_chained_batch_next(calendar, queue, ledger, ancestors=ancestors[1:], **common)
    stale = list(ancestors)
    ancestor_queue, ancestor_ledger, raw = stale[1]
    stale[1] = (ancestor_queue, ancestor_ledger, raw + b" ")
    with pytest.raises(ValueError, match="upstream quote chain linkage is broken"):
        preview_chained_batch_next(calendar, queue, ledger, ancestors=stale, **common)


@pytest.mark.parametrize(
    "response_kind", ["verified", "missing", "reused_v7", "tampered_v6", "tampered_v7", "tampered_v8"]
)
def test_v9_intent_persistence_and_claim_only_on_exact_ancestor_snapshots(
    simulated_inputs: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, response_kind: str
) -> None:
    """All receipts and the bare Git remote here are synthetic test fixtures."""
    from test_lordchrist_quote_batch import _prepared_batch_fixture

    from scripts import lordchrist_quote_v6_publisher as publisher
    from video_channel_manager.lordchrist_quote_batch import QuoteBatchQueue
    from video_channel_manager.telegram_models import LedgerEntry

    staged = prepare_v9_offline(**simulated_inputs)
    queue = QuoteBatchQueue.model_validate(staged["queue"])
    before = publisher._pending_batch_ledger(queue)
    generic_queue, generic_ledger, generic_args = _prepared_batch_fixture()
    template, generic_prepared = publisher.prepare_batch_intent_preview(generic_queue, generic_ledger, **generic_args)
    post = queue.posts[0]
    _, plain, _ = publisher.make_rendered_batch(post)
    envelope = template.model_copy(
        update={
            "queue_digest": queue.digest,
            "publication_id": post.publication_id,
            "sequence": post.sequence,
            "payload_sha256": post.payload_sha256,
            "text": plain,
        }
    )
    entry_data = generic_prepared.entries[template.publication_id].model_dump(mode="json")
    entry_data.update(publication_id=post.publication_id, payload_sha256=post.payload_sha256)
    prepared = before.model_copy(deep=True)
    prepared.entries[post.publication_id] = LedgerEntry.model_validate(entry_data)
    publisher._validate_batch_intent(queue, prepared, envelope)
    ws = tmp_path / "ws"
    state = ws / publisher.STATE_PATH
    git = publisher._state_git
    (state / publisher.V8_STATE_LEDGER).write_bytes(simulated_inputs["v8_bytes"])
    (state / publisher.V9_STATE_LEDGER).write_text(before.model_dump_json(indent=2) + "\n", encoding="utf-8")
    git(state, "add", "-A")
    git(state, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-m", "synthetic v9 pending")
    git(state, "push", "origin", "state/lordchrist-telegram")
    monkeypatch.setattr(
        publisher,
        "_require_state_origin",
        lambda root: (
            None
            if git(root, "remote", "get-url", "origin") == str(tmp_path / "remote.git")
            else pytest.fail("wrong origin")
        ),
    )
    monkeypatch.setattr(publisher, "_api_call", lambda *a, **k: pytest.fail("provider access forbidden"))
    monkeypatch.setattr(publisher, "_telegram_send_client", lambda: pytest.fail("provider access forbidden"))
    ancestors = tuple(
        (simulated_inputs[f"v{n}_queue"], simulated_inputs[f"v{n}_ledger"], simulated_inputs[f"v{n}_bytes"])
        for n in (6, 7, 8)
    )
    kwargs = {"predecessor_ledger_bytes": simulated_inputs["v8_bytes"], "track": publisher._V9_INTENT_TRACK}
    base = git(state, "rev-parse", "HEAD")
    with pytest.raises(ValueError, match="requires exact v6, v7 and v8"):
        publisher._persist_batch_intent(ws, queue, before, prepared, envelope, **kwargs)
    wrong = list(ancestors)
    q, ancestor, raw = wrong[1]
    wrong[1] = (q, ancestor, raw + b" ")
    with pytest.raises(ValueError, match="upstream quote chain linkage is broken"):
        publisher._persist_batch_intent(ws, queue, before, prepared, envelope, **kwargs, v9_ancestors=wrong)
    assert git(state, "rev-parse", "HEAD") == base
    assert git(state, "status", "--porcelain=v1", "--untracked-files=all") == ""
    # Even semantically identical but different committed bytes must stop before intent.
    v7_path = state / publisher.BATCH_STATE_LEDGER
    v7_path.write_bytes(simulated_inputs["v7_bytes"] + b" ")
    git(state, "add", "-A")
    git(state, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-m", "changed v7 bytes")
    git(state, "push", "origin", "state/lordchrist-telegram")
    changed_head = git(state, "rev-parse", "HEAD")
    with pytest.raises(ValueError, match="differs from exact committed ledgers"):
        publisher._persist_batch_intent(ws, queue, before, prepared, envelope, **kwargs, v9_ancestors=ancestors)
    assert git(state, "rev-parse", "HEAD") == changed_head
    v7_path.write_bytes(simulated_inputs["v7_bytes"])
    git(state, "add", "-A")
    git(state, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-m", "restore synthetic v7")
    git(state, "push", "origin", "state/lordchrist-telegram")
    publisher._persist_batch_intent(ws, queue, before, prepared, envelope, **kwargs, v9_ancestors=ancestors)
    for name, path in (
        ("v6", publisher.STATE_LEDGER),
        ("v7", publisher.BATCH_STATE_LEDGER),
        ("v8", publisher.V8_STATE_LEDGER),
    ):
        assert (state / path).read_bytes() == simulated_inputs[f"{name}_bytes"]
    if response_kind.startswith("tampered_"):
        version = response_kind.removeprefix("tampered_")
        path = {"v6": publisher.STATE_LEDGER, "v7": publisher.BATCH_STATE_LEDGER, "v8": publisher.V8_STATE_LEDGER}[
            version
        ]
        (state / path).write_bytes(simulated_inputs[f"{version}_bytes"] + b" ")
        git(state, "add", "-A")
        git(state, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-m", "changed committed ancestor")
        git(state, "push", "origin", "state/lordchrist-telegram")
    _, rendered, entities = publisher.make_rendered_batch(post)
    message_id = (
        999999
        if response_kind == "verified" or response_kind.startswith("tampered_")
        else next(entry.message_id for entry in ancestors[1][1].entries.values() if entry.message_id is not None)
    )
    response = (
        None
        if response_kind == "missing"
        else {
            "chat": {"id": publisher.EXPECTED_CHAT_ID, "username": "lordchrist", "type": "channel"},
            "text": rendered,
            "entities": [entity.model_dump(mode="json") for entity in entities],
            "message_id": message_id,
        }
    )
    outcome_args = dict(
        predecessor_queue=ancestors[2][0],
        predecessor_ledger=ancestors[2][1],
        predecessor_ledger_bytes=ancestors[2][2],
        root_ledger=ancestors[0][1],
        root_ledger_bytes=ancestors[0][2],
        v9_ancestors=ancestors,
        message=response,
        observed_at=envelope.prepared_at_utc,
        track=publisher._V9_INTENT_TRACK,
    )
    with pytest.raises(ValueError, match="tracked exact state and claim"):
        publisher._persist_batch_provider_outcome(ws, queue, prepared, envelope, **outcome_args)
    with pytest.raises(ValueError, match="requires exact v6, v7 and v8"):
        publisher._consume_batch_intent(ws, queue, prepared, envelope, track=publisher._V9_INTENT_TRACK)
    claim_kwargs = {"track": publisher._V9_INTENT_TRACK, "v9_ancestors": ancestors}
    if response_kind.startswith("tampered_"):
        with pytest.raises(ValueError, match="differs from exact tracked ancestor ledgers"):
            publisher._consume_batch_intent(ws, queue, prepared, envelope, **claim_kwargs)
        assert not (state / publisher.V9_DISPATCH_DIR / "777-1/claim.json").exists()
        # Simulate an independently consumed claim to check the outcome barrier too.
        from video_channel_manager.telegram_dispatch_claim import consume_dispatch_claim

        consume_dispatch_claim(
            state,
            "state/lordchrist-telegram",
            state / publisher.V9_DISPATCH_DIR / "777-1/claim.json",
            envelope.model_dump_json(),
            git(state, "rev-parse", "HEAD"),
            git,
        )
    else:
        stale_claim = list(ancestors)
        q, ledger, raw = stale_claim[1]
        stale_claim[1] = (q, ledger, raw + b" ")
        with pytest.raises(ValueError, match="upstream quote chain linkage is broken"):
            publisher._consume_batch_intent(
                ws, queue, prepared, envelope, **dict(claim_kwargs, v9_ancestors=stale_claim)
            )
        publisher._consume_batch_intent(ws, queue, prepared, envelope, **claim_kwargs)
        with pytest.raises(ValueError, match="already claimed"):
            publisher._consume_batch_intent(ws, queue, prepared, envelope, **claim_kwargs)
    assert (state / publisher.V9_DISPATCH_DIR / "777-1/claim.json").is_file()
    claim_head = git(state, "rev-parse", "HEAD")
    if response_kind.startswith("tampered_"):
        with pytest.raises(ValueError, match="differs from exact committed ledgers"):
            publisher._persist_batch_provider_outcome(ws, queue, prepared, envelope, **outcome_args)
        assert git(state, "rev-parse", "HEAD") == claim_head
        assert not (state / publisher.V9_DISPATCH_DIR / "777-1/outcome.json").exists()
        return
    # A modified lease is never accepted, even if it still parses as JSON.
    from video_channel_manager.telegram_dispatch_claim import claim_lease_path

    lease = claim_lease_path(state / publisher.V9_DISPATCH_DIR / "777-1/claim.json")
    lease_bytes = lease.read_bytes()
    lease.write_bytes(lease_bytes + b" ")
    with pytest.raises(ValueError, match="clean protected checkout"):
        publisher._persist_batch_provider_outcome(ws, queue, prepared, envelope, **outcome_args)
    lease.write_bytes(lease_bytes)
    assert git(state, "rev-parse", "HEAD") == claim_head
    # Bad snapshots cannot modify the committed claim or its exact parent state.
    stale = list(ancestors)
    q, ledger, raw = stale[1]
    stale[1] = (q, ledger, raw + b" ")
    with pytest.raises(ValueError, match="upstream quote chain linkage is broken"):
        publisher._persist_batch_provider_outcome(
            ws, queue, prepared, envelope, **dict(outcome_args, v9_ancestors=stale)
        )
    assert git(state, "rev-parse", "HEAD") == claim_head
    result = publisher._persist_batch_provider_outcome(ws, queue, prepared, envelope, **outcome_args)
    expected_state = "published" if response_kind == "verified" else "unknown"
    assert result["state"] == expected_state
    assert result["provider_effect"] == ("verified" if response_kind == "verified" else "may_exist")
    outcome_path = state / publisher.V9_DISPATCH_DIR / "777-1/outcome.json"
    assert json.loads(outcome_path.read_text(encoding="utf-8"))["state"] == expected_state
    committed = git(state, "rev-parse", "HEAD")
    assert git(state, "rev-list", "--parents", "-n", "1", committed).split() == [committed, claim_head]
    for name, path in (
        ("v6", publisher.STATE_LEDGER),
        ("v7", publisher.BATCH_STATE_LEDGER),
        ("v8", publisher.V8_STATE_LEDGER),
    ):
        assert (state / path).read_bytes() == simulated_inputs[f"{name}_bytes"]
    with pytest.raises(ValueError, match="already exists"):
        publisher._persist_batch_provider_outcome(ws, queue, prepared, envelope, **outcome_args)
    # The v9 track is canonical for the live writer since v9 activation; a
    # claim alone still never grants send authorization (see send-primitive tests).
    assert publisher._require_canonical_batch_track(publisher._V9_INTENT_TRACK) == publisher._V9_INTENT_TRACK
    assert publisher._require_canonical_batch_track(publisher._V10_INTENT_TRACK) == publisher._V10_INTENT_TRACK


def test_v9_advisory_outcome_checks_all_ancestors_and_reused_message_ids(simulated_inputs: dict) -> None:
    """Synthetic responses only: this helper neither sends nor persists anything."""
    from test_lordchrist_quote_batch import _prepared_batch_fixture

    from scripts import lordchrist_quote_v6_publisher as publisher
    from video_channel_manager.lordchrist_quote_batch import QuoteBatchQueue

    queue = QuoteBatchQueue.model_validate(prepare_v9_offline(**simulated_inputs)["queue"])
    pending = publisher._pending_batch_ledger(queue)
    generic_q, generic_l, args = _prepared_batch_fixture()
    template, draft = publisher.prepare_batch_intent_preview(generic_q, generic_l, **args)
    post = queue.posts[0]
    _, plain, entities = publisher.make_rendered_batch(post)
    envelope = template.model_copy(
        update={
            "queue_digest": queue.digest,
            "publication_id": post.publication_id,
            "sequence": post.sequence,
            "payload_sha256": post.payload_sha256,
            "text": plain,
        }
    )
    fields = draft.entries[template.publication_id].model_dump(mode="json")
    fields.update(publication_id=post.publication_id, payload_sha256=post.payload_sha256)
    pending.entries[post.publication_id] = LedgerEntry.model_validate(fields)
    ancestors = tuple(
        (simulated_inputs[f"v{n}_queue"], simulated_inputs[f"v{n}_ledger"], simulated_inputs[f"v{n}_bytes"])
        for n in (6, 7, 8)
    )
    common = dict(
        predecessor_queue=ancestors[2][0],
        predecessor_ledger=ancestors[2][1],
        predecessor_ledger_bytes=ancestors[2][2],
        root_ledger=ancestors[0][1],
        root_ledger_bytes=ancestors[0][2],
        observed_at=envelope.prepared_at_utc,
    )
    response = {
        "chat": {"id": publisher.EXPECTED_CHAT_ID, "username": "lordchrist", "type": "channel"},
        "text": plain,
        "entities": [e.model_dump(mode="json") for e in entities],
        "message_id": 999999,
    }
    original = pending.model_dump_json()
    with pytest.raises(ValueError, match="requires exact v6, v7 and v8"):
        publisher._prepare_batch_provider_outcome(queue, pending, envelope, message=response, **common)
    stale = list(ancestors)
    q, ledger, raw = stale[1]
    stale[1] = (q, ledger, raw + b" ")
    with pytest.raises(ValueError, match="upstream quote chain linkage is broken"):
        publisher._prepare_batch_provider_outcome(
            queue, pending, envelope, message=response, v9_ancestors=stale, **common
        )
    updated, outcome = publisher._prepare_batch_provider_outcome(
        queue, pending, envelope, message=response, v9_ancestors=ancestors, **common
    )
    assert outcome["state"] == "published" and outcome["provider_effect"] == "verified"
    assert updated.entries[post.publication_id].message_id == 999999
    for _, ancestor, _ in ancestors:
        reused = next(e.message_id for e in ancestor.entries.values() if e.message_id is not None)
        _, result = publisher._prepare_batch_provider_outcome(
            queue, pending, envelope, message=dict(response, message_id=reused), v9_ancestors=ancestors, **common
        )
        assert result["state"] == "unknown" and result["provider_effect"] == "may_exist"
    _, timeout = publisher._prepare_batch_provider_outcome(
        queue, pending, envelope, message=None, v9_ancestors=ancestors, **common
    )
    assert timeout["state"] == "unknown" and timeout["provider_effect"] == "may_exist"
    assert pending.model_dump_json() == original


@pytest.mark.parametrize("v7_today", ["none", "manual", "scheduled"])
def test_v9_scheduled_intent_preview_includes_all_history_and_never_sends(
    simulated_inputs: dict, monkeypatch: pytest.MonkeyPatch, v7_today: str
) -> None:
    from test_lordchrist_quote_v8_publisher import _make_target_proof

    from scripts import lordchrist_quote_v6_publisher as publisher

    calendar, queue, ledger, ancestors, _ = _v9_budget_fixture(simulated_inputs, v7_today=v7_today)
    before = ledger.model_dump_json()
    originals = [item[1].model_dump_json() for item in ancestors]
    review = json.dumps({"release_id": queue.release_id, "calendar": calendar.model_dump(mode="json")}).encode()
    admissions = []
    monkeypatch.setattr(publisher, "require_successor_item_admission", lambda item, **kw: admissions.append((item, kw)))
    monkeypatch.setattr(publisher, "_telegram_send_client", lambda: pytest.fail("provider access forbidden"))
    now = datetime(2026, 12, 24, 17, 15, tzinfo=UTC)
    args = dict(
        ancestors=ancestors,
        item={"fixture": True},
        review_path="fixture.json",
        review_bytes=review,
        github_get=lambda *a, **k: pytest.fail("network access forbidden"),
        github_token="fixture",
        target=_make_target_proof(now),
        now=now,
        scheduled_slot="evening",
        run_id="777",
        run_attempt="1",
        github_sha="b" * 40,
        github_workflow_sha="b" * 40,
    )
    if v7_today != "none":
        with pytest.raises(ValueError, match="v9 preview blocked"):
            publisher.prepare_v9_scheduled_intent_preview(queue, ledger, calendar, **args)
        assert admissions == []
    else:
        envelope, prepared = publisher.prepare_v9_scheduled_intent_preview(queue, ledger, calendar, **args)
        assert envelope.publication_id == "lordchrist-christmas-a25"
        assert prepared.entries[envelope.publication_id].state == "dispatching"
        assert prepared.entries[envelope.publication_id].provider_effect == "may_exist"
        assert admissions[0][1]["expected_post"] == queue.posts[0]
        assert admissions[0][1]["review_bytes"] == review
        for key, value in prepared.entries.items():
            if key != envelope.publication_id:
                assert value == ledger.entries[key]
        with pytest.raises(ValueError, match="slot does not match"):
            publisher.prepare_v9_scheduled_intent_preview(
                queue, ledger, calendar, **dict(args, scheduled_slot="morning")
            )
        with pytest.raises(ValueError, match="review register lacks"):
            publisher.prepare_v9_scheduled_intent_preview(queue, ledger, calendar, **dict(args, review_bytes=b"{}"))
        with pytest.raises(ValueError, match="requires exact v6, v7 and v8"):
            publisher.prepare_v9_scheduled_intent_preview(
                queue, ledger, calendar, **dict(args, ancestors=ancestors[1:])
            )
        stale = list(ancestors)
        q, ancestor_ledger, raw = stale[1]
        stale[1] = (q, ancestor_ledger, raw + b" ")
        with pytest.raises(ValueError, match="upstream quote chain linkage is broken"):
            publisher.prepare_v9_scheduled_intent_preview(queue, ledger, calendar, **dict(args, ancestors=stale))
        with pytest.raises(ValueError, match="re-run forbidden"):
            publisher.prepare_v9_scheduled_intent_preview(queue, ledger, calendar, **dict(args, run_attempt="2"))
        wrong_target = args["target"].model_copy(update={"chat_id": -1009999999999})
        with pytest.raises(ValueError, match="target differs"):
            publisher.prepare_v9_scheduled_intent_preview(queue, ledger, calendar, **dict(args, target=wrong_target))

        def reject_admission(*_args, **_kwargs):
            raise ValueError("synthetic admission denied")

        monkeypatch.setattr(publisher, "require_successor_item_admission", reject_admission)
        with pytest.raises(ValueError, match="synthetic admission denied"):
            publisher.prepare_v9_scheduled_intent_preview(queue, ledger, calendar, **args)
    assert ledger.model_dump_json() == before
    assert [item[1].model_dump_json() for item in ancestors] == originals


@pytest.mark.parametrize(
    "case",
    [
        "verified",
        "timeout",
        "cross_track_hold",
        "ancestor_drift_after_claim",
        "quality_after_claim",
        "admission_after_claim",
    ],
)
def test_v9_send_primitive_is_one_claimed_attempt_with_fresh_complete_gates(
    simulated_inputs: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """Only synthetic local Git and a fake provider are used; live routing stays disabled."""
    from contextlib import nullcontext

    from test_lordchrist_quote_v8_publisher import _make_target_proof

    from scripts import lordchrist_quote_v6_publisher as publisher

    calendar, queue, before, ancestors, _ = _v9_budget_fixture(simulated_inputs, v7_today="none")
    now = datetime(2026, 12, 24, 17, 15, tzinfo=UTC)
    review = json.dumps({"release_id": queue.release_id, "calendar": calendar.model_dump(mode="json")}).encode()
    monkeypatch.setattr(publisher, "require_successor_item_admission", lambda *_a, **_kw: None)
    monkeypatch.setattr(publisher, "utc_now", lambda: now)
    envelope, prepared = publisher.prepare_v9_scheduled_intent_preview(
        queue,
        before,
        calendar,
        ancestors=ancestors,
        item={"fixture": True},
        review_path="fixture.json",
        review_bytes=review,
        github_get=lambda *_: pytest.fail("network forbidden"),
        github_token="fixture",
        target=_make_target_proof(now),
        now=now,
        scheduled_slot="evening",
        run_id="777",
        run_attempt="1",
        github_sha="b" * 40,
        github_workflow_sha="b" * 40,
    )
    root = tmp_path / "ws"
    state = root / publisher.STATE_PATH
    git = publisher._state_git
    (state / publisher.V8_STATE_LEDGER).write_bytes(ancestors[2][2])
    (state / publisher.V9_STATE_LEDGER).write_text(before.model_dump_json(indent=2) + "\n", encoding="utf-8")
    git(state, "add", "-A")
    git(state, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-m", "synthetic v9 pending")
    git(state, "push", "origin", "state/lordchrist-telegram")
    monkeypatch.setattr(
        publisher,
        "_require_state_origin",
        lambda path: (
            None
            if git(path, "remote", "get-url", "origin") == str(tmp_path / "remote.git")
            else pytest.fail("wrong origin")
        ),
    )
    publisher._persist_batch_intent(
        root,
        queue,
        before,
        prepared,
        envelope,
        predecessor_ledger_bytes=ancestors[2][2],
        track=publisher._V9_INTENT_TRACK,
        v9_ancestors=ancestors,
    )
    for key, value in {
        "GITHUB_EVENT_NAME": "schedule",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_RUN_ID": "777",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_SHA": "b" * 40,
        "GITHUB_WORKFLOW_SHA": "b" * 40,
        "GITHUB_REPOSITORY": "FedorMilovanov/video-channel-manager",
        "LORDCHRIST_TELEGRAM_BOT_TOKEN": "fixture",
        "BATCH_TRIGGER_SCHEDULE": next(iter(publisher.CANONICAL_BATCH_SCHEDULE_CRONS)),
    }.items():
        monkeypatch.setenv(key, value)
    gates, provider_calls = [], []

    def admission(*_args, **_kwargs):
        gates.append("admission")
        if case == "admission_after_claim" and gates.count("admission") == 2:
            raise ValueError("synthetic admission hold")

    def quality(**_kwargs):
        gates.append("quality")
        if case == "quality_after_claim" and gates.count("quality") == 2:
            raise ValueError("synthetic quality hold")

    def cross_track(*_args, **kwargs):
        claimed = kwargs.get("require_quote_batch_claim", False)
        gates.append("cross-after" if claimed else "cross-before")
        if case == "cross_track_hold":
            raise ValueError("synthetic cross-track hold")
        if case == "ancestor_drift_after_claim" and claimed:
            path = state / publisher.BATCH_STATE_LEDGER
            path.write_bytes(path.read_bytes() + b" ")

    def fake_provider(*_args, **_kwargs):
        provider_calls.append("send")
        if case == "timeout":
            raise TimeoutError("synthetic timeout")
        _, plain, entities = publisher.make_rendered_batch(queue.posts[0])
        return {
            "chat": {"id": publisher.EXPECTED_CHAT_ID, "username": "lordchrist", "type": "channel"},
            "message_id": 999999,
            "text": plain,
            "entities": [e.model_dump(mode="json") for e in entities],
        }

    monkeypatch.setattr(publisher, "require_successor_item_admission", admission)
    monkeypatch.setattr(publisher, "require_successful_quality_run", quality)
    monkeypatch.setattr(publisher, "guard_cross_track", cross_track)
    monkeypatch.setattr(publisher, "require_resolved_charnock_reissues", lambda *_: gates.append("charnock"))
    monkeypatch.setattr(publisher, "_telegram_send_client", lambda: nullcontext(object()))
    monkeypatch.setattr(publisher, "_api_call", fake_provider)
    args = dict(
        calendar=calendar,
        predecessor_queue=ancestors[2][0],
        predecessor_ledger=ancestors[2][1],
        predecessor_ledger_bytes=ancestors[2][2],
        item={"fixture": True},
        review_path="fixture.json",
        review_bytes=review,
        github_get=lambda *_: pytest.fail("network forbidden"),
        github_token="fixture",
        track=publisher._V9_INTENT_TRACK,
        root_queue=ancestors[0][0],
        root_ledger=ancestors[0][1],
        root_ledger_bytes=ancestors[0][2],
        v9_ancestors=ancestors,
    )
    claim = state / publisher.V9_DISPATCH_DIR / "777-1/claim.json"
    if case in {"cross_track_hold", "ancestor_drift_after_claim", "quality_after_claim", "admission_after_claim"}:
        with pytest.raises(ValueError, match=r"synthetic|exact protected ancestors"):
            publisher._send_committed_batch(root, queue, prepared, envelope, **args)
        assert provider_calls == []
        assert claim.exists() is (case != "cross_track_hold")
        assert not claim.with_name("outcome.json").exists()
    else:
        result = publisher._send_committed_batch(root, queue, prepared, envelope, **args)
        assert provider_calls == ["send"] and claim.is_file()
        assert result["state"] == ("published" if case == "verified" else "unknown")
        assert result["provider_effect"] == ("verified" if case == "verified" else "may_exist")
        assert gates.count("admission") == gates.count("quality") == 2
        assert gates.count("cross-before") == gates.count("cross-after") == 1
        with pytest.raises(ValueError):
            publisher._send_committed_batch(root, queue, prepared, envelope, **args)
        assert provider_calls == ["send"]


def _reviewed_append_fixture(simulated_inputs: dict) -> tuple:
    from scripts import lordchrist_quote_v6_publisher as publisher
    from video_channel_manager.lordchrist_quote_batch import QuoteBatchCalendar, QuoteBatchQueue

    result = prepare_v9_offline(**simulated_inputs)
    queue = QuoteBatchQueue.model_validate(result["queue"])
    old_queue = queue.model_copy(update={"posts": queue.posts[:4]})
    review = json.loads((ROOT / "content/telegram/lordchrist/quote-batch-v9-review.json").read_text(encoding="utf-8"))
    slots = review["calendar"]["slots"]
    new_calendar = QuoteBatchCalendar.model_validate({**review["calendar"], "queue_digest": queue.digest})
    old_calendar = QuoteBatchCalendar.model_validate(
        {**review["calendar"], "queue_digest": old_queue.digest, "slots": slots[:4]}
    )
    old_review = {
        **review,
        "calendar": old_calendar.model_dump(mode="json"),
        "queue_digest": old_queue.digest,
        "items": json.loads(json.dumps(review["items"][:4])),
    }
    new_review = {**review, "queue_digest": queue.digest, "calendar": new_calendar.model_dump(mode="json")}
    ancestors = tuple(
        (simulated_inputs[f"{name}_queue"], simulated_inputs[f"{name}_ledger"], simulated_inputs[f"{name}_bytes"])
        for name in ("v6", "v7", "v8")
    )
    return (
        old_queue,
        old_calendar,
        publisher._pending_batch_ledger(old_queue),
        old_review,
        queue,
        new_calendar,
        new_review,
        ancestors,
    )


def _reviewed_append(fixture: tuple) -> QuoteBatchLedger:
    from video_channel_manager.lordchrist_quote_batch import preview_reviewed_quote_batch_append

    old, old_calendar, ledger, old_review, new, new_calendar, new_review, ancestors = fixture
    return preview_reviewed_quote_batch_append(
        old,
        old_calendar,
        ledger,
        json.dumps(old_review, ensure_ascii=False).encode(),
        new,
        new_calendar,
        json.dumps(new_review, ensure_ascii=False).encode(),
        ancestors=ancestors,
        now=datetime(2026, 12, 28, tzinfo=UTC),
    )


def test_reviewed_append_uses_full_real_review_and_synthetic_ancestor_chain(simulated_inputs: dict) -> None:
    fixture = _reviewed_append_fixture(simulated_inputs)
    old, _calendar, ledger, _review, new, _new_calendar, _new_review, _ancestors = fixture
    original = ledger.model_dump(mode="json")
    result = _reviewed_append(fixture)
    assert ledger.model_dump(mode="json") == original
    assert result.queue_digest == new.digest and len(result.entries) == 6
    assert all(result.entries[p.publication_id] == ledger.entries[p.publication_id] for p in old.posts)


def test_reviewed_append_rejects_changed_evidence_and_unadmitted_item(simulated_inputs: dict) -> None:
    fixture = _reviewed_append_fixture(simulated_inputs)
    fixture[6]["items"][0]["reader_thesis"] = "changed prior review"
    with pytest.raises(ValueError, match="existing editorial evidence"):
        _reviewed_append(fixture)
    fixture = _reviewed_append_fixture(simulated_inputs)
    fixture[6]["items"][-1]["admitted"] = False
    with pytest.raises(ValueError, match="admission is open"):
        _reviewed_append(fixture)


def test_reviewed_append_rejects_ancestor_drift_and_missing_coverage(simulated_inputs: dict) -> None:
    fixture = _reviewed_append_fixture(simulated_inputs)
    fixture[6]["items"].pop()
    with pytest.raises(ValueError, match="editorial evidence or review identity"):
        _reviewed_append(fixture)
    fixture = list(_reviewed_append_fixture(simulated_inputs))
    queue, ledger, raw = fixture[7][-1]
    fixture[7] = (*fixture[7][:-1], (queue, ledger, raw + b" "))
    with pytest.raises(ValueError, match=r"binding|bytes|predecessor"):
        _reviewed_append(tuple(fixture))


def test_reviewed_append_rejects_stale_review_digest(simulated_inputs: dict) -> None:
    fixture = _reviewed_append_fixture(simulated_inputs)
    fixture[6]["queue_digest"] = fixture[0].digest
    with pytest.raises(ValueError, match="editorial evidence or review identity"):
        _reviewed_append(fixture)
