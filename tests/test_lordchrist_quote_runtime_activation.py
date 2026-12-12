from __future__ import annotations

import json
from pathlib import Path

import pytest

from video_channel_manager.telegram_presentation import load_presentation_policy
from video_channel_manager.telegram_quote_depth import DEPTH_QUEUE_DIGEST, DEPTH_V3_QUEUE_DIGEST
from video_channel_manager.telegram_quote_runtime_activation import load_runtime_activation
from video_channel_manager.telegram_quote_source_audit import load_source_web_audit

ROOT = Path(__file__).resolve().parents[1]
CONTENT = ROOT / "content/telegram/lordchrist"
ACTIVATION_PATH = CONTENT / "successor-depth-runtime-activation-v4.json"
V5_ACTIVATION_PATH = CONTENT / "successor-depth-runtime-activation-v5.json"


def test_v4_runtime_activation_is_exact_provider_inert_15_45_checkpoint() -> None:
    activation = load_runtime_activation(ACTIVATION_PATH)
    policy = load_presentation_policy(CONTENT / "presentation-policy-v4.json")

    assert activation.release_id == "lordchrist-successor-depth-v2"
    assert activation.queue_digest == DEPTH_QUEUE_DIGEST
    assert activation.sealed_handoff_published_prefix == 14
    assert activation.required_published_prefix == 15
    assert activation.required_pending_suffix == 45
    assert activation.schema_version == 2
    assert activation.progress_policy == "verified_prefix"
    assert (
        activation.published_history_sha256 == "sha256:970aeef63ee15ee319a550324ab75bb76ca1efba357292f538ee49dcb1ef5283"
    )
    assert activation.presentation_policy_id == policy.policy_id == "lordchrist-quote-v4"
    assert activation.presentation_policy_sha256 == policy.digest
    assert activation.provider_writes_authorized is True


def test_v4_runtime_activation_points_only_to_reviewed_migration_and_source_evidence() -> None:
    activation = load_runtime_activation(ACTIVATION_PATH)
    audit = load_source_web_audit(CONTENT / activation.source_web_audit)
    probe = json.loads((CONTENT / activation.source_live_probe).read_text(encoding="utf-8"))

    assert activation.presentation_migration == "successor-depth-presentation-migration-v1.json"
    assert audit.queue_digest == activation.queue_digest
    assert audit.future_sequences_reviewed == tuple(range(16, 61))
    assert audit.research_pages_reviewed == 99
    assert probe["queue_digest"] == activation.queue_digest
    assert probe["urls_attempted"] == audit.research_pages_reviewed == 99
    assert probe["schema_version"] == 2
    assert probe["classification_counts"]["retrieved"] == probe["urls_fetched_successfully"]
    assert probe["urls_fetched_successfully"] >= 50
    assert probe["urls_fetched_successfully"] + probe["fetch_failures"] == probe["urls_attempted"]
    assert probe["urls_attempted"] == len(probe["results"])
    outcomes = {entry["outcome"] for entry in probe["results"]}
    assert outcomes <= {
        "retrieved",
        "transport_failure",
        "bot_protection",
        "stale_url_relocated",
        "not_found",
        "insufficient_evidence",
    }


def test_runtime_activation_rejects_write_authorization_in_preflight_artifact(tmp_path: Path) -> None:
    payload = json.loads(ACTIVATION_PATH.read_text(encoding="utf-8"))
    payload["required_published_prefix"] = 16
    payload["required_pending_suffix"] = 45
    invalid = tmp_path / "invalid-runtime-activation.json"
    invalid.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="cover all 60"):
        load_runtime_activation(invalid)


def test_v5_runtime_activation_is_exact_17_43_quote_first_checkpoint() -> None:
    activation = load_runtime_activation(V5_ACTIVATION_PATH)
    policy = load_presentation_policy(CONTENT / "presentation-policy-v5.json")

    assert activation.release_id == "lordchrist-successor-depth-v3"
    assert activation.queue_digest == DEPTH_V3_QUEUE_DIGEST
    assert activation.sealed_handoff_published_prefix == 14
    assert activation.required_published_prefix == 17
    assert activation.required_pending_suffix == 43
    assert activation.schema_version == 3
    assert activation.progress_policy == "verified_prefix"
    assert (
        activation.published_history_sha256 == "sha256:2d08a58b30803d3db2b6c5a75b0a844d0aac144598da9f7fb8212431a0d9fd35"
    )
    assert activation.presentation_policy_id == policy.policy_id == "lordchrist-quote-v5"
    assert activation.presentation_policy_sha256 == policy.digest
    assert activation.presentation_migration == "successor-depth-presentation-migration-v2.json"
    assert activation.provider_writes_authorized is True


def test_v5_runtime_activation_cannot_move_behind_the_v4_boundary(tmp_path: Path) -> None:
    payload = json.loads(V5_ACTIVATION_PATH.read_text(encoding="utf-8"))
    payload["required_published_prefix"] = 15
    payload["required_pending_suffix"] = 45
    invalid = tmp_path / "invalid-v5-runtime-activation.json"
    invalid.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="schema-v3 activation requires"):
        load_runtime_activation(invalid)


def test_v5_runtime_activation_cannot_reuse_the_v4_era_migration() -> None:
    activation = load_runtime_activation(V5_ACTIVATION_PATH)

    assert activation.presentation_migration != "successor-depth-presentation-migration-v1.json"
    legacy = load_runtime_activation(ACTIVATION_PATH)
    assert legacy.presentation_policy_id == "lordchrist-quote-v4"
    assert legacy.schema_version == 2


def test_runtime_activation_cli_v5_checkpoint_and_probe_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    from datetime import UTC, datetime, timedelta
    from video_channel_manager.telegram_models import LedgerEntry, TelegramLedger
    from video_channel_manager.telegram_presentation import render_post
    from video_channel_manager.telegram_quote_depth import build_depth_v3_runtime_queue
    from video_channel_manager.telegram_quote_progress import published_history_digest
    from video_channel_manager.telegram_quote_runtime_activation import (
        _validate_live_probe,
        main,
        validate_runtime_checkpoint,
    )

    bad = tmp_path / "bad.json"
    bad.write_text("{not-json", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid LordChrist runtime activation"):
        load_runtime_activation(bad)
    with pytest.raises(ValueError, match="invalid LordChrist quote source live probe"):
        _validate_live_probe(bad, audit_page_count=99)

    probe_base = json.loads((CONTENT / "quote-source-live-probe-v2.json").read_text(encoding="utf-8"))
    for patch, match in [
        ({"schema_name": "other"}, "schema identity"),
        ({"schema_version": 99}, "schema version"),
        ({"release_id": "other"}, "exact depth-v2 release identity"),
        ({"web_audit_file": "other.json"}, "reviewed web-audit inventory"),
        ({"urls_attempted": 50}, "URL count differs"),
        ({"fetch_failures": 999}, "accounting is inconsistent"),
        ({"failure_semantics": "broken"}, "retrieval-failure semantics"),
        ({"results": []}, "one entry per reviewed URL"),
    ]:
        p = tmp_path / "probe-mut.json"
        p.write_text(json.dumps({**probe_base, **patch}), encoding="utf-8")
        with pytest.raises(ValueError, match=match):
            _validate_live_probe(p, audit_page_count=99)

    # Schema v1 branch in _validate_live_probe
    v1_probe = {
        "schema_name": "video-channel-manager.telegram-quote-source-live-probe",
        "schema_version": 1,
        "release_id": probe_base["release_id"],
        "queue_digest": probe_base["queue_digest"],
        "web_audit_file": "quote-source-web-audit-v2.json",
        "urls_attempted": 99,
        "urls_fetched_successfully": 95,
        "fetch_failures": 4,
        "failed_urls": [f"https://example.org/{i}" for i in range(4)],
        "failure_semantics": probe_base["failure_semantics"],
    }
    v1_path = tmp_path / "probe-v1.json"
    v1_path.write_text(json.dumps(v1_probe), encoding="utf-8")
    assert _validate_live_probe(v1_path, audit_page_count=99)["succeeded"] == 95

    v1_bad = {**v1_probe, "failed_urls": ["https://example.org/dup", "https://example.org/dup"]}
    v1_bad_path = tmp_path / "probe-v1-bad.json"
    v1_bad_path.write_text(json.dumps(v1_bad), encoding="utf-8")
    with pytest.raises(ValueError, match="failure inventory is inconsistent"):
        _validate_live_probe(v1_bad_path, audit_page_count=99)

    # Build v5 (schema_version=3) ledger with 17 published posts + v4 dispatch evidence for 15..16
    queue = build_depth_v3_runtime_queue(
        candidate_path=CONTENT / "successor-quotes-v1.json",
        translation_ledger_path=CONTENT / "successor-translation-ledger-v1.json",
        integrity_amendment_path=CONTENT / "successor-integrity-amendments-v1.json",
    )
    attempted = datetime(2026, 9, 19, 10, 56, 0, tzinfo=UTC)
    entries: dict[str, LedgerEntry] = {}
    for index, post in enumerate(queue.posts):
        if index < 17:
            entries[post.publication_id] = LedgerEntry(
                publication_id=post.publication_id,
                payload_sha256=post.payload_sha256,
                state="published",
                provider_effect="verified",
                intent_id=f"{index:031x}a",
                dispatch_mode="scheduled",
                scheduled_slot="morning",
                workflow_run_id=str(37120208117 + index),
                workflow_run_attempt="1",
                github_sha="b" * 40,
                github_workflow_sha="b" * 40,
                attempted_at_utc=attempted,
                published_at_utc=attempted + timedelta(seconds=4),
                message_id=1534 + index,
                message_url=f"https://t.me/lordchrist/{1534 + index}",
                actual_chat_id=-1001295216957,
                actual_chat_username="lordchrist",
                bot_id=8716602202,
                bot_username="preaching_mp3_bot",
            )
        else:
            entries[post.publication_id] = LedgerEntry(
                publication_id=post.publication_id,
                payload_sha256=post.payload_sha256,
            )
    ledger = TelegramLedger(
        schema_name="video-channel-manager.telegram-publication-ledger",
        schema_version=3,
        project_key="lord-god-strength",
        channel_username="@lordchrist",
        queue_digest=queue.digest,
        entries=entries,
    )
    ledger_path = tmp_path / "v5-ledger.json"
    ledger_path.write_text(ledger.model_dump_json(indent=2) + "\n", encoding="utf-8")

    act_payload = json.loads(V5_ACTIVATION_PATH.read_text(encoding="utf-8"))
    act_payload["published_history_sha256"] = published_history_digest(ledger, 17)
    act_path = tmp_path / V5_ACTIVATION_PATH.name
    act_path.write_text(json.dumps(act_payload, indent=2) + "\n", encoding="utf-8")

    v4_pol = load_presentation_policy(CONTENT / "presentation-policy-v4.json")
    for post in queue.posts[15:17]:
        entry = ledger.entries[post.publication_id]
        ev = tmp_path / "dispatches" / f"{entry.workflow_run_id}-{entry.workflow_run_attempt}" / "rendered.json"
        ev.parent.mkdir(parents=True, exist_ok=True)
        ev.write_text(render_post(post, v4_pol).model_dump_json(indent=2) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="requires the immutable quote-v4 policy path"):
        validate_runtime_checkpoint(
            activation_path=act_path,
            presentation_policy_path=CONTENT / "presentation-policy-v5.json",
            v3_policy_path=CONTENT / "presentation-policy-v3.json",
            v4_policy_path=None,
            migration_path=CONTENT / "successor-depth-presentation-migration-v2.json",
            source_web_audit_path=CONTENT / "quote-source-web-audit-v2.json",
            source_live_probe_path=CONTENT / "quote-source-live-probe-v2.json",
            ledger_path=ledger_path,
            candidate_path=CONTENT / "successor-quotes-v1.json",
            translation_ledger_path=CONTENT / "successor-translation-ledger-v1.json",
            integrity_amendment_path=CONTENT / "successor-integrity-amendments-v1.json",
            depth_audit_path=CONTENT / "quote-depth-audit-v1.json",
            replacements_path=CONTENT / "quote-depth-replacements-v1.json",
        )

    out_path = tmp_path / "checkpoint-out.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_quote_runtime_activation",
            "--activation",
            str(act_path),
            "--presentation-policy",
            str(CONTENT / "presentation-policy-v5.json"),
            "--v3-policy",
            str(CONTENT / "presentation-policy-v3.json"),
            "--v4-policy",
            str(CONTENT / "presentation-policy-v4.json"),
            "--migration",
            str(CONTENT / "successor-depth-presentation-migration-v2.json"),
            "--source-web-audit",
            str(CONTENT / "quote-source-web-audit-v2.json"),
            "--source-live-probe",
            str(CONTENT / "quote-source-live-probe-v2.json"),
            "--ledger",
            str(ledger_path),
            "--candidate",
            str(CONTENT / "successor-quotes-v1.json"),
            "--translation-ledger",
            str(CONTENT / "successor-translation-ledger-v1.json"),
            "--integrity-amendment",
            str(CONTENT / "successor-integrity-amendments-v1.json"),
            "--depth-audit",
            str(CONTENT / "quote-depth-audit-v1.json"),
            "--replacements",
            str(CONTENT / "quote-depth-replacements-v1.json"),
            "--output",
            str(out_path),
        ],
    )
    assert main() == 0
    saved = json.loads(out_path.read_text(encoding="utf-8"))
    assert saved["published_verified"] == 17
    assert saved["pending_pristine"] == 43
    assert saved["provider_writes_authorized"] is False
    assert saved["historical_provider_writes_authorized"] is True
    monkeypatch.setattr(sys, "argv", [*sys.argv, "--require-provider-writes"])
    with pytest.raises(ValueError, match="successor depth runtime is retired"):
        main()
