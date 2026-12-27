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
    assert publisher._V11_INTENT_TRACK in publisher._CHAINED_TRACKS
    assert publisher._V12_INTENT_TRACK in publisher._CHAINED_TRACKS
    v12_inputs = publisher._tracked_release_inputs_for(publisher._V12_INTENT_TRACK)
    assert publisher.V11_PROPOSAL_PATH in v12_inputs
    assert publisher.V11_ACTIVATION_PATH in v12_inputs
    assert publisher.V10_CANDIDATE_PATH in v12_inputs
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
