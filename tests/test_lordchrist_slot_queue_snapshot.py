"""Offline cross-version checks. No production state or credentials needed."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from test_lordchrist_quote_batch import _make_batch_ledger, _make_terminal_v6_ledger
from test_lordchrist_quote_chain_materialize import _terminal_batch_ledger

from scripts import lordchrist_slot_watch as watch
from scripts import lordchrist_telegraph_backlog as backlog
from video_channel_manager.lordchrist_queue_snapshot import (
    DIRECTORY,
    QuoteBatchQueue,
    batch_path,
    quote_snapshots,
    sha256_prefixed,
)

V6 = DIRECTORY / "quote-v6-publication-ledger.json"
HEAD = batch_path(9, "publication-ledger")
SHA = "a" * 40
NOW = datetime(2027, 1, 1, tzinfo=UTC)


@pytest.fixture
def chain(tmp_path):
    (tmp_path / DIRECTORY).mkdir(parents=True)
    _, old = _make_terminal_v6_ledger()
    previous = old.model_dump_json().encode()
    files = {V6: previous}
    for v in (7, 8, 9):

        def doc(part, version=v):
            return json.loads((watch.ROOT / batch_path(version, part)).read_bytes())

        q = doc("queue")
        q.update(predecessor_ledger_sha256=sha256_prefixed(previous), predecessor_queue_digest=old.queue_digest)
        queue = QuoteBatchQueue.model_validate(q)
        review = doc("review")
        review["queue_digest"] = review["calendar"]["queue_digest"] = queue.digest
        activation = doc("activation")
        activation.update(review_sha256=sha256_prefixed(json.dumps(review).encode()), queue_digest=queue.digest)
        for part, data in [("queue", q), ("review", review), ("activation", activation)]:
            path = batch_path(v, part)
            raw = json.dumps(data).encode()
            if v < 9:
                (tmp_path / path).write_bytes(raw)
            else:
                files[path] = raw
        old = _terminal_batch_ledger(queue, first_message_id=v * 1000)
        if v == 9:
            pending = _make_batch_ledger(queue)
            for post in queue.posts[1:]:
                old.entries[post.publication_id] = pending.entries[post.publication_id]
        previous = old.model_dump_json().encode()
        files[batch_path(v, "publication-ledger")] = previous
    return files


def test_watch_and_report_use_same_verified_protected_successor(chain, tmp_path, monkeypatch):
    def get(path):
        assert SHA in path
        if path.startswith("git/trees/"):
            return json.dumps(
                {"truncated": False, "tree": [dict(path=p.as_posix(), mode="100644", type="blob") for p in chain]}
            )
        assert path.startswith("contents/") and path.endswith("?ref=" + SHA)
        return chain[watch.Path(path[9:].split("?")[0])].decode()

    def git(args, **opts):
        assert opts["cwd"] == tmp_path
        if args[1] == "ls-tree":
            assert args[3] == SHA
            return "".join(f"100644 blob {SHA}\t{p.as_posix()}\0" for p in chain).encode()
        assert args[1] == "show" and args[2].startswith(SHA + ":")
        return chain[watch.Path(args[2].split(":", 1)[1])]

    monkeypatch.setattr(watch, "ROOT", tmp_path)
    monkeypatch.setattr(watch, "_get", get)
    monkeypatch.setattr(backlog.subprocess, "check_output", git)
    slots = quote_snapshots(tmp_path, chain, chain.__getitem__)
    assert [s.activation_source for s in slots] == ["main", "main", "protected_state"]
    slot = watch._batch_slot(SHA, NOW)
    assert slot["publication_id"] == slots[-1].queue.posts[1].publication_id
    assert slot["stock"]["remaining"] == 5
    with pytest.raises(ValueError, match="future receipt"):
        watch._batch_slot(SHA, datetime(2026, 1, 1, tzinfo=UTC))
    lanes = backlog._quote_lanes(tmp_path, SHA, NOW.date())
    assert [lanes[f"quote_v{v}"]["published"] for v in (7, 8, 9)] == [2, 6, 1]
    assert lanes["quote_v9"]["pending"] == 5
    assert lanes["quote_v10"] == {"source_status": "not_activated"}
    del chain[HEAD]
    monkeypatch.setattr(watch, "_created_runs", lambda *_a: [])
    latest = watch.observe("quote", SHA, NOW)
    assert latest["reason"] == "activation_without_ledger"
    assert latest["stock"] == {"status": "unknown"}
    waiting = backlog._quote_lanes(tmp_path, SHA, NOW.date())["quote_v9"]
    assert waiting["planned_count"] == 6 and "pending" not in waiting
    del chain[batch_path(8, "publication-ledger")]
    assert watch.observe("quote", SHA, NOW)["status"] == "unknown"
    assert backlog._quote_lanes(tmp_path, SHA, NOW.date())["quote_v7"]["source_status"] == "quote_chain_unresolved"


@pytest.mark.parametrize("runs, risk", [([], "no_creation"), ([41], "run_unconfirmed"), (None, "coverage_unknown")])
def test_first_window_without_ledger_tracks_runs_but_never_invents_stock(chain, tmp_path, monkeypatch, runs, risk):
    del chain[HEAD]
    monkeypatch.setattr(watch, "ROOT", tmp_path)
    monkeypatch.setattr(watch, "_state_files", lambda _sha: set(chain))
    monkeypatch.setattr(watch, "_get", lambda path: chain[watch.Path(path[9:].split("?")[0])].decode())
    batch = quote_snapshots(tmp_path, chain, chain.__getitem__)[-1]
    first, following = batch.queue.posts[:2]
    start, end = batch.windows()[first.publication_id]
    calls = []

    def history(lane, opens, deadline, now):
        calls.append((lane, opens, deadline))
        if runs is None:
            raise ValueError("partial response")
        return runs

    monkeypatch.setattr(watch, "_created_runs", history)
    early = watch.observe("quote", SHA, start + watch.GRACE - timedelta(seconds=1))
    assert early["status"] == "unknown" and "coverage" not in early and not calls
    assert early["planned_count"] == 6 and early["window_closed"] is False
    due = watch.observe("quote", SHA, start + watch.GRACE)
    assert due["publication_id"] == first.publication_id and due["last_hour_risk"] == risk
    assert due["status"] == "unknown" and watch.incomplete(due)
    assert due["stock"] == {"status": "unknown"} and "next_planned" not in due
    assert calls == [("quote", start, end)]
    elapsed = watch.observe("quote", SHA, end)
    assert elapsed["status"] == "unknown" and elapsed["window_closed"] is True
    assert "last_hour_risk" not in elapsed and elapsed["publication_id"] == first.publication_id
    assert elapsed["next_planned"]["publication_id"] == following.publication_id
    assert elapsed["next_planned"]["opens"] == batch.windows()[following.publication_id][0].isoformat()
    assert HEAD not in chain


@pytest.mark.parametrize(
    "damage",
    [
        "foreign",
        "release",
        "digest",
        "payload",
        "coverage",
        "receipt",
        "duplicate",
        "schema",
        "gap",
        "review",
        "orphan",
        "shadow",
        "unsupported",
        "missing",
        "predecessor",
    ],
)
def test_snapshot_does_not_fall_back_to_drained_history(chain, tmp_path, damage):
    doc = json.loads(chain[HEAD])
    entry = next(iter(doc["entries"].values()))
    if damage == "foreign":
        doc["channel_username"] = "another"
    elif damage == "release":
        doc["release_id"] = "lordchrist-quote-v8-christmas-2026"
    elif damage == "digest":
        doc["queue_digest"] = "sha256:" + "0" * 64
    elif damage == "payload":
        entry["payload_sha256"] = "sha256:" + "0" * 64
    elif damage == "receipt":
        entry["bot_id"] = 123
    elif damage == "coverage":
        doc["entries"].popitem()
    elif damage == "duplicate":
        chain[HEAD] = b'{"schema_version":1,' + chain[HEAD][1:]
    elif damage == "schema":
        doc["schema_version"] = True
    elif damage == "gap":
        (tmp_path / batch_path(8, "activation")).unlink()
    elif damage == "review":
        chain[batch_path(9, "review")] += b" "
    elif damage == "orphan":
        del chain[batch_path(9, "activation")]
    elif damage == "shadow":
        chain[batch_path(7, "activation")] = b"{}"
    elif damage == "unsupported":
        chain[batch_path(14, "activation")] = b"{}"
    elif damage == "missing":
        (tmp_path / batch_path(8, "queue")).unlink()
    elif damage == "predecessor":
        chain[V6] += b" "
    if damage != "duplicate":
        chain[HEAD] = json.dumps(doc).encode()
    with pytest.raises(ValueError):
        quote_snapshots(tmp_path, chain, chain.__getitem__)
