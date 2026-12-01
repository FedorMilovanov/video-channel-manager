from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from video_channel_manager.telegram_historical_production import (
    EDITORIAL_APPROVED_BY_FIELD,
    EDITORIAL_APPROVED_FIELD,
    TRANSPORT_VERIFIED_FIELD,
    approve_canary,
    decide_scheduled,
    load_release,
    new_ledger,
)

ROOT = Path(__file__).resolve().parents[1]
RELEASE_PATH = ROOT / "content/telegram/lordchrist/historical-editorial/v1/production-release-2026-09-cycle-02.json"


def _transport_verified_v2_ledger():
    release, queue, _registry, _profile_path, aux = load_release(RELEASE_PATH, ROOT)
    planned = tuple(aux["planned_dates"])
    ledger = new_ledger(release, queue, planned)
    canary_id = str(release["canary_publication_id"])
    ledger["entries"][canary_id].update(
        {
            "state": "published",
            "provider_effect": "verified",
            "dispatch_mode": "manual_canary",
            "published_at_utc": "2026-09-07T13:41:36+00:00",
            "message_id": 4242,
            "message_url": "https://t.me/lordchrist/4242",
        }
    )
    ledger[TRANSPORT_VERIFIED_FIELD] = "2026-09-07T13:41:36+00:00"
    return release, queue, planned, ledger


def test_transport_verified_canary_does_not_arm_schedule_before_editorial_approval() -> None:
    release, queue, planned, ledger = _transport_verified_v2_ledger()

    assert ledger["canary_verified_at_utc"] is None
    assert ledger[EDITORIAL_APPROVED_FIELD] is None
    decision = decide_scheduled(
        ROOT,
        release,
        ledger,
        tuple(post.publication_id for post in queue.posts),
        planned,
        now=datetime.fromisoformat("2026-09-14T19:20:00+03:00"),
    )
    assert decision.active is False
    assert decision.reason == "canary_not_verified"


def test_exact_provider_free_editorial_approval_arms_first_recurring_slot_without_backfill() -> None:
    release, queue, planned, ledger = _transport_verified_v2_ledger()

    approved = approve_canary(
        ledger,
        release,
        expected_message_id=4242,
        approved_by="owner-review",
        now=datetime.fromisoformat("2026-09-08T12:00:00+00:00"),
    )
    assert approved[EDITORIAL_APPROVED_FIELD] == "2026-09-08T12:00:00+00:00"
    assert approved[EDITORIAL_APPROVED_BY_FIELD] == "owner-review"
    assert approved["canary_verified_at_utc"] == approved[EDITORIAL_APPROVED_FIELD]

    decision = decide_scheduled(
        ROOT,
        release,
        approved,
        tuple(post.publication_id for post in queue.posts),
        planned,
        now=datetime.fromisoformat("2026-09-14T19:20:00+03:00"),
    )
    assert decision.active is True
    assert decision.publication_id == release["recurring_publication_ids"][0]
    assert decision.publication_id == "lordchrist-history-bunyan-bedford-prison-v2"
    assert decision.reason == "active_exact_historical_slot"


def test_editorial_approval_rejects_message_id_not_in_durable_provider_evidence() -> None:
    release, _queue, _planned, ledger = _transport_verified_v2_ledger()

    with pytest.raises(ValueError, match="message id differs"):
        approve_canary(
            ledger,
            release,
            expected_message_id=9999,
            approved_by="owner-review",
        )


def test_historical_editorial_core_models_fail_closed_validation_guards() -> None:
    from datetime import date
    from pydantic import ValidationError
    import video_channel_manager.telegram_historical_editorial_core as hec

    for bad_url, msg in (
        ("http://example.org/doc", "public HTTPS"),
        ("https://user:pass@example.org/doc", "credential-bearing"),
        ("https://localhost/doc", "local historical source hosts"),
        ("https://intranethost/doc", "single-label"),
        ("https://127.0.0.1/doc", "non-global"),
    ):
        with pytest.raises(ValueError, match=msg):
            hec._public_https(bad_url)

    base_src = {
        "source_id": "src-primary-01",
        "title": "Primary Archive Document",
        "publisher": "Archive Press",
        "url": "https://example.org/doc-1",
        "evidence_type": "primary",
        "grade": "A",
        "evidence_role": "official_archive",
        "checked_on": date(2026, 9, 1),
        "topic_tags": ("reformation",),
        "independence_group": "grp-alpha",
    }
    with pytest.raises(ValidationError, match="must expose primary evidence"):
        hec.HistoricalSource(
            **{**base_src, "evidence_role": "institutional_collection", "evidence_type": "institutional"}
        )  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="topic_tags must be unique"):
        hec.HistoricalSource(**{**base_src, "topic_tags": ("tag1", "tag1")})  # type: ignore[arg-type]

    frag = "Exact historical quote text."
    frag_sha = hec.sha256_text(frag)
    base_claim = {
        "claim_id": "claim-001",
        "claim_text": "A verified historical claim with at least twenty characters.",
        "claim_kind": "historical",
        "certainty": "exact",
        "voice": "historical_fact",
        "source_ids": ("src-primary-01",),
    }
    for c_patch, msg in (
        ({"source_ids": ("src-primary-01", "src-primary-01")}, "source_ids must be unique"),
        ({"direct_quote": True}, "exact certainty and an exact locator"),
        ({"direct_quote": True, "locator": "p. 12"}, "immutable quoted fragment proof"),
        (
            {
                "direct_quote": True,
                "locator": "p. 12",
                "quoted_fragment_source_id": "src-other-02",
                "quoted_fragment": frag,
                "quoted_fragment_sha256": frag_sha,
            },
            "must be one of claim source_ids",
        ),
        (
            {
                "direct_quote": True,
                "locator": "p. 12",
                "quoted_fragment_source_id": "src-primary-01",
                "quoted_fragment": frag,
                "quoted_fragment_sha256": frag_sha,
                "voice": "editorial_evaluation",
            },
            "cannot masquerade as a direct historical quotation",
        ),
        ({"locator": "p. 12"}, "reserved for direct quotations"),
        (
            {"voice": "editorial_evaluation", "controversy_side": "side_a"},
            "separate from controversy participant evidence",
        ),
        ({"controversy_side": "side_a", "voice": "historical_fact"}, "must be participant_position"),
        ({"claim_kind": "numeric", "certainty": "interpretation"}, "cannot use interpretation certainty"),
    ):
        with pytest.raises(ValidationError, match=msg):
            hec.HistoricalClaim(**{**base_claim, **c_patch})  # type: ignore[arg-type]

    with pytest.raises(ValidationError, match="compact visible text"):
        hec.HistoricalSection(section_id="sec-01", heading="Heading", paragraphs=("   ",))

    for p_claims, msg in (
        ((), "requires 1..8 claim ids"),
        (("claim-01", "claim-01"), "paragraph claim bindings must be unique"),
        (("bad-01",), "must use historical claim ids"),
    ):
        with pytest.raises(ValidationError, match=msg):
            hec.HistoricalSectionClaimBinding(section_id="sec-01", paragraph_claim_ids=(p_claims,))

    sec_a = hec.HistoricalSectionClaimBinding(section_id="sec-01", paragraph_claim_ids=(("claim-01",),))
    sec_b = hec.HistoricalSectionClaimBinding(section_id="sec-02", paragraph_claim_ids=(("claim-02",),))
    with pytest.raises(ValidationError, match="rendered prose claim bindings must be unique"):
        hec.HistoricalProseClaimBindings(
            title_claim_ids=("claim-01", "claim-01"),
            lead_claim_ids=("claim-01",),
            evidence_boundary_claim_ids=("claim-01",),
            sections=(sec_a, sec_b),
        )
    with pytest.raises(ValidationError, match="prose binding section ids must be unique"):
        hec.HistoricalProseClaimBindings(
            title_claim_ids=("claim-01",),
            lead_claim_ids=("claim-01",),
            evidence_boundary_claim_ids=("claim-01",),
            sections=(sec_a, sec_a),
        )
