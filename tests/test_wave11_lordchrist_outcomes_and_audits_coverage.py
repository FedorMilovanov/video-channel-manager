from __future__ import annotations

import copy
import json
import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from tests.test_lordchrist_provider_outcome import _prepared_fixture
from video_channel_manager import (
    lordchrist_cross_track_effect_guard as effect_guard,
    telegram_lordchrist_outcome as lc_outcome,
    telegram_quote_presentation_migration as pres_mig,
    telegram_quote_source_audit as src_audit,
)
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_multichannel_state import GenericLedgerEntry, GenericPublicationLedger

ROOT = Path(__file__).resolve().parents[1]
CONTENT = ROOT / "content/telegram/lordchrist"
PROFILE_PATH = ROOT / "content/telegram/channels/lordchrist.json"


def test_lordchrist_provider_outcome_all_mismatch_and_loader_guards(tmp_path: Path) -> None:
    queue, policy, live_ledger, envelope, rendered, now = _prepared_fixture()
    persisted_intent = live_ledger.model_copy(deep=True)

    entry = live_ledger.entries[envelope.publication_id]
    entry.state = "published"
    entry.provider_effect = "verified"
    entry.message_id = 1555
    entry.message_url = "https://t.me/lordchrist/1555"
    entry.published_at_utc = now + timedelta(seconds=3)
    entry.last_error = None

    outcome = lc_outcome.capture_lordchrist_provider_outcome(queue, envelope, rendered, policy, entry)
    base_dump = outcome.model_dump(mode="json")

    # Model validator guards
    for entry_patch, match in [
        ({"publication_id": "lordchrist-other-pub"}, "entry publication differs"),
        ({"payload_sha256": "sha256:" + "0" * 64}, "source payload differs"),
        ({"workflow_run_id": "999999"}, "run id differs"),
        ({"workflow_run_attempt": "2"}, "run attempt differs"),
        ({"github_sha": "c" * 40}, "GitHub provenance differs"),
        (
            {
                "state": "dispatching",
                "provider_effect": "may_exist",
                "message_id": None,
                "message_url": None,
                "published_at_utc": None,
            },
            "completed provider attempt",
        ),
    ]:
        mut = copy.deepcopy(base_dump)
        mut["entry"].update(entry_patch)
        with pytest.raises(ValidationError, match=match):
            lc_outcome.LordchristProviderOutcome.model_validate(mut)

    # verify_lordchrist_persisted_evidence guards
    with pytest.raises(ValueError, match="rendered publication differs"):
        lc_outcome.verify_lordchrist_persisted_evidence(
            queue, persisted_intent, envelope, rendered.model_copy(update={"publication_id": "lordchrist-other"})
        )
    with pytest.raises(ValueError, match="rendered source payload differs"):
        lc_outcome.verify_lordchrist_persisted_evidence(
            queue,
            persisted_intent,
            envelope,
            rendered.model_copy(update={"source_payload_sha256": "sha256:" + "0" * 64}),
        )

    # _require_outcome_matches_dispatch guards
    for out_patch, match in [
        ({"queue_digest": "sha256:" + "0" * 64}, "queue digest differs"),
        ({"dispatch_intent_id": "x" * 20}, "intent differs"),
        ({"provider_payload_sha256": "sha256:" + "0" * 64}, "provider payload differs"),
        ({"presentation_policy_id": "other-pol"}, "presentation policy differs"),
        ({"presentation_policy_sha256": "sha256:" + "0" * 64}, "presentation digest differs"),
    ]:
        bad_out = outcome.model_copy(update=out_patch)
        with pytest.raises(ValueError, match=match):
            lc_outcome._require_outcome_matches_dispatch(bad_out, envelope, rendered)

    for entry_field_patch, match in [
        ({"dispatch_mode": "scheduled"}, "dispatch mode differs"),
        ({"attempted_at_utc": now + timedelta(minutes=5)}, "attempted timestamp differs"),
        ({"actual_chat_id": -100999}, "channel id differs"),
        ({"actual_chat_username": "wrong"}, "channel username differs"),
        ({"bot_id": 999}, "bot id differs"),
        ({"bot_username": "wrong_bot"}, "bot username differs"),
    ]:
        bad_entry = outcome.entry.model_copy(update=entry_field_patch)
        bad_out2 = outcome.model_copy(update={"entry": bad_entry})
        with pytest.raises(ValueError, match=match):
            lc_outcome._require_outcome_matches_dispatch(bad_out2, envelope, rendered)

    # load_lordchrist_provider_outcome roundtrip & error
    out_path = tmp_path / "outcome.json"
    with pytest.raises(ValueError, match="invalid Lordchrist provider outcome"):
        lc_outcome.load_lordchrist_provider_outcome(out_path)
    out_path.write_text(outcome.model_dump_json(), encoding="utf-8")
    assert lc_outcome.load_lordchrist_provider_outcome(out_path).publication_id == outcome.publication_id


def test_quote_presentation_migration_validators_validate_migration_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    mig_v1_path = CONTENT / "successor-depth-presentation-migration-v1.json"
    mig_v2_path = CONTENT / "successor-depth-presentation-migration-v2.json"
    v1_raw = json.loads(mig_v1_path.read_text(encoding="utf-8"))
    v2_raw = json.loads(mig_v2_path.read_text(encoding="utf-8"))

    # Validator error branches
    with pytest.raises(ValidationError, match="sealed depth-v2 release identity"):
        pres_mig.QuotePresentationMigration.model_validate({**v1_raw, "queue_digest": "sha256:" + "0" * 64})
    with pytest.raises(ValidationError, match="must change the presentation policy digest"):
        pres_mig.QuotePresentationMigration.model_validate({**v1_raw, "to_policy_sha256": v1_raw["from_policy_sha256"]})
    with pytest.raises(ValidationError, match="sealed depth-v3 restore release identity"):
        pres_mig.QuotePresentationMigrationV2.model_validate({**v2_raw, "queue_digest": "sha256:" + "0" * 64})
    with pytest.raises(ValidationError, match="must change the presentation policy digest"):
        pres_mig.QuotePresentationMigrationV2.model_validate(
            {**v2_raw, "to_policy_sha256": v2_raw["from_policy_sha256"]}
        )

    # load_migration & load_ledger errors
    bad_mig = tmp_path / "bad_mig.json"
    bad_mig.write_text(json.dumps({"schema_version": 99}), encoding="utf-8")
    with pytest.raises(ValueError, match="unsupported quote presentation migration schema version"):
        pres_mig.load_migration(bad_mig)
    with pytest.raises(ValueError, match="invalid LordChrist publication ledger"):
        pres_mig.load_ledger(tmp_path / "missing-ledger.json")

    # validate_migration mismatch & happy path + CLI main()
    with pytest.raises(ValueError, match="source presentation identity differs"):
        pres_mig.validate_migration(
            migration_path=mig_v2_path,
            from_policy_path=CONTENT / "presentation-policy-v3.json",
            to_policy_path=CONTENT / "presentation-policy-v5.json",
            ledger_path=tmp_path / "unused.json",
            candidate_path=CONTENT / "successor-quotes-v1.json",
            translation_ledger_path=CONTENT / "successor-translation-ledger-v1.json",
            integrity_amendment_path=CONTENT / "successor-integrity-amendments-v1.json",
        )
    with pytest.raises(ValueError, match="target presentation identity differs"):
        pres_mig.validate_migration(
            migration_path=mig_v2_path,
            from_policy_path=CONTENT / "presentation-policy-v4.json",
            to_policy_path=CONTENT / "presentation-policy-v3.json",
            ledger_path=tmp_path / "unused.json",
            candidate_path=CONTENT / "successor-quotes-v1.json",
            translation_ledger_path=CONTENT / "successor-translation-ledger-v1.json",
            integrity_amendment_path=CONTENT / "successor-integrity-amendments-v1.json",
        )

    monkeypatch.setattr(
        pres_mig,
        "load_ledger",
        lambda _p: SimpleNamespace(queue_digest=v2_raw["queue_digest"]),
    )
    monkeypatch.setattr(pres_mig, "validate_quote_progress", lambda *_a, **_kw: 17)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "prog",
            "--migration",
            str(mig_v2_path),
            "--from-policy",
            str(CONTENT / "presentation-policy-v4.json"),
            "--to-policy",
            str(CONTENT / "presentation-policy-v5.json"),
            "--ledger",
            str(tmp_path / "led.json"),
            "--candidate",
            str(CONTENT / "successor-quotes-v1.json"),
            "--translation-ledger",
            str(CONTENT / "successor-translation-ledger-v1.json"),
            "--integrity-amendment",
            str(CONTENT / "successor-integrity-amendments-v1.json"),
        ],
    )
    assert pres_mig.main() == 0
    assert '"published_verified": 17' in capsys.readouterr().out


def test_cross_track_effect_guard_optional_ledgers_and_track_name_validation(tmp_path: Path) -> None:
    profile = load_channel_profile(PROFILE_PATH)
    with pytest.raises(ValueError, match="non-empty and whitespace-free"):
        effect_guard.require_no_unresolved_provider_effects_across_tracks(tracks={"bad track": ()})

    # Optional research ledger validation branches
    assert effect_guard.load_optional_research_ledger(tmp_path / "absent.json", profile=profile) is None
    bad_file = tmp_path / "bad.json"
    bad_file.write_text("{broken", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid Lordchrist research ledger"):
        effect_guard.load_optional_research_ledger(bad_file, profile=profile)

    gen_ledger = GenericPublicationLedger(
        schema_name="video-channel-manager.telegram-generic-publication-ledger",
        schema_version=1,
        release_digest="sha256:" + "a" * 64,
        release_id="lordchrist-research-test-v1",
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        entries={
            "lordchrist-research-1": GenericLedgerEntry(
                publication_id="lordchrist-research-1",
                provider_payload_sha256="sha256:" + "b" * 64,
            )
        },
    )
    gen_dump = gen_ledger.model_dump(mode="json")
    for patch, match in [
        ({"project_key": "milovi-cake"}, "project differs"),
        ({"channel_username": "@otherchan"}, "channel differs"),
        ({"profile_sha256": "sha256:" + "0" * 64}, "profile digest differs"),
    ]:
        p = tmp_path / "res.json"
        p.write_text(json.dumps({**gen_dump, **patch}), encoding="utf-8")
        with pytest.raises(ValueError, match=match):
            effect_guard.load_optional_research_ledger(p, profile=profile)
    ok_res = tmp_path / "res_ok.json"
    ok_res.write_text(json.dumps(gen_dump), encoding="utf-8")
    assert effect_guard.load_optional_research_ledger(ok_res, profile=profile) is not None

    # Optional successor & depth ledger validation branches
    assert effect_guard.load_optional_successor_ledger(tmp_path / "absent.json", profile=profile) is None
    with pytest.raises(ValueError, match="invalid Lordchrist successor ledger"):
        effect_guard.load_optional_successor_ledger(bad_file, profile=profile)
    with pytest.raises(ValueError, match="invalid LordChrist depth-v2 ledger"):
        effect_guard.load_optional_depth_ledger(bad_file, profile=profile)


def test_quote_source_audit_url_canonical_equivalents_and_cli_main(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for bad_url, match in [
        ("http://example.org/a", "public HTTPS URL"),
        ("https://localhost.local/a", "local host"),
        ("https://127.0.0.1/a", "private/reserved"),
    ]:
        with pytest.raises(ValueError, match=match):
            src_audit._require_public_https(bad_url)

    note = "Official print endpoint serving the exact identical historical treatise text."
    for eq_kwargs, match in [
        (
            {
                "url": "https://ccel.org/a",
                "canonical_url": "https://ccel.org/a",
                "kind": "trailing_slash",
                "note": note,
            },
            "must differ",
        ),
        (
            {
                "url": "https://ccel.org/a",
                "canonical_url": "https://ccel.org/b",
                "kind": "trailing_slash",
                "note": note,
            },
            "normalize to the same page",
        ),
        (
            {
                "url": "https://www.ccel.org/a/",
                "canonical_url": "https://ccel.org/a",
                "kind": "official_print_or_view_endpoint",
                "note": note,
            },
            "differ by path",
        ),
    ]:
        with pytest.raises(ValidationError, match=match):
            src_audit.CanonicalEquivalent(**eq_kwargs)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="invalid LordChrist quote source web audit"):
        src_audit.load_source_web_audit(tmp_path / "missing.json")

    audit_path = CONTENT / "quote-source-web-audit-v2.json"
    raw = json.loads(audit_path.read_text(encoding="utf-8"))
    for patch, match in [
        ({"research_pages": [raw["research_pages"][0], raw["research_pages"][0]]}, "must be unique"),
        ({"queue_digest": "sha256:" + "0" * 64}, "exact depth-v2 release identity"),
        ({"future_sequences_reviewed": [16, 17]}, r"16\.\.60"),
        ({"research_pages_reviewed": 999}, "differs from its URL inventory"),
    ]:
        with pytest.raises(ValidationError, match=match):
            src_audit.QuoteSourceWebAudit.model_validate({**raw, **patch})

    # CLI main() against real committed artifacts (read-only, zero network)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "prog",
            str(audit_path),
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
        ],
    )
    assert src_audit.main() == 0
    assert '"future_sequences_reviewed": 45' in capsys.readouterr().out
