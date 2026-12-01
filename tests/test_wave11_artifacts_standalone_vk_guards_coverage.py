from __future__ import annotations

import copy
import hashlib
import io
import json
import sys
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from tests.test_milovi_provider_outcome_recovery import (
    ATTEMPT,
    HEAD_SHA,
    NOW,
    PUBLICATION_ID,
    RUN_ID,
    _artifacts,
    _dispatch,
    _jobs,
    _run,
)
from tests.test_vk_wall_wave import _build_source_bundle, _policy
from video_channel_manager import (
    telegram_milovi_outcome_artifact as mil_art,
    telegram_quote_standalone_review as sr,
)
from video_channel_manager.platforms.vk import flood_control as vk_fc, wall_wave as ww
from video_channel_manager.platforms.vk.store import VkTokenStore
from video_channel_manager.telegram_quote_depth import build_depth_v3_runtime_queue

ROOT = Path(__file__).resolve().parents[1]
CONTENT = ROOT / "content/telegram/lordchrist"


def test_milovi_outcome_artifact_all_prove_and_archive_validation_branches() -> None:
    disp = _dispatch()
    # Run-level guards
    for r_patch, match in [
        ({"run_attempt": "bad"}, "run attempt differs"),
        ({"head_branch": "dev"}, "not executed from main"),
        ({"status": "in_progress"}, "not completed"),
        ({"head_sha": "f" * 40}, "head SHA differs"),
    ]:
        with pytest.raises(ValueError, match=match):
            mil_art.prove_provider_outcome_artifact(
                run_payload={**_run(), **r_patch},
                jobs_payload=_jobs(),
                artifacts_payload=_artifacts(),
                dispatch=disp,
                source_run_id=RUN_ID,
                source_run_attempt=ATTEMPT,
                requested_publication_id=PUBLICATION_ID,
                now=NOW,
            )

    # Dispatch-level guards
    for d_patch, match in [
        ({"project_key": "other-proj"}, "exact Milovi Cake"),
        ({"workflow_run_id": "999"}, "run id differs"),
        ({"workflow_run_attempt": "9"}, "run attempt differs"),
        ({"publication_id": "milovi-feed-other"}, "publication differs"),
    ]:
        with pytest.raises(ValueError, match=match):
            mil_art.prove_provider_outcome_artifact(
                run_payload=_run(),
                jobs_payload=_jobs(),
                artifacts_payload=_artifacts(),
                dispatch=disp.model_copy(update=d_patch),
                source_run_id=RUN_ID,
                source_run_attempt=ATTEMPT,
                requested_publication_id=PUBLICATION_ID,
                now=NOW,
            )

    # Step conclusions & naive timestamp
    for step_idx, match in [
        (0, "durable intent step"),
        (1, "provider send step"),
        (2, "outcome artifact was not archived"),
    ]:
        j = copy.deepcopy(_jobs())
        j["jobs"][0]["steps"][step_idx]["conclusion"] = "failure"
        with pytest.raises(ValueError, match=match):
            mil_art.prove_provider_outcome_artifact(
                run_payload=_run(),
                jobs_payload=j,
                artifacts_payload=_artifacts(),
                dispatch=disp,
                source_run_id=RUN_ID,
                source_run_attempt=ATTEMPT,
                requested_publication_id=PUBLICATION_ID,
                now=NOW,
            )

    with pytest.raises(ValueError, match="timezone-aware"):
        mil_art.prove_provider_outcome_artifact(
            run_payload=_run(),
            jobs_payload=_jobs(),
            artifacts_payload=_artifacts(),
            dispatch=disp,
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            requested_publication_id=PUBLICATION_ID,
            now=datetime(2026, 9, 6, 12, 0),
        )

    # Artifacts list & metadata guards
    with pytest.raises(ValueError, match="no artifacts list"):
        mil_art.prove_provider_outcome_artifact(
            run_payload=_run(),
            jobs_payload=_jobs(),
            artifacts_payload={"artifacts": "bad"},
            dispatch=disp,
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            requested_publication_id=PUBLICATION_ID,
            now=NOW,
        )
    with pytest.raises(ValueError, match="exactly one archived"):
        mil_art.prove_provider_outcome_artifact(
            run_payload=_run(),
            jobs_payload=_jobs(),
            artifacts_payload={"artifacts": []},
            dispatch=disp,
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            requested_publication_id=PUBLICATION_ID,
            now=NOW,
        )
    for a_patch, match in [
        ({"expired": True}, "has expired"),
        ({"id": "bad"}, "metadata is invalid"),
        ({"size_in_bytes": 0}, "metadata is invalid"),
        ({"digest": "bad"}, "no exact sha256"),
        ({"workflow_run": None}, "no workflow-run provenance"),
        ({"workflow_run": {"id": 123, "head_sha": HEAD_SHA}}, "workflow run id differs"),
        ({"workflow_run": {"id": int(RUN_ID), "head_sha": "f" * 40}}, "artifact head SHA differs"),
    ]:
        arts = copy.deepcopy(_artifacts())
        arts["artifacts"][0].update(a_patch)
        with pytest.raises(ValueError, match=match):
            mil_art.prove_provider_outcome_artifact(
                run_payload=_run(),
                jobs_payload=_jobs(),
                artifacts_payload=arts,
                dispatch=disp,
                source_run_id=RUN_ID,
                source_run_attempt=ATTEMPT,
                requested_publication_id=PUBLICATION_ID,
                now=NOW,
            )

    # verify_provider_outcome_archive guards
    base_proof = mil_art.prove_provider_outcome_artifact(
        run_payload=_run(),
        jobs_payload=_jobs(),
        artifacts_payload=_artifacts(),
        dispatch=disp,
        source_run_id=RUN_ID,
        source_run_attempt=ATTEMPT,
        requested_publication_id=PUBLICATION_ID,
        now=NOW,
    )
    with pytest.raises(ValueError, match="size differs"):
        mil_art.verify_provider_outcome_archive(b"short", base_proof)

    def _zip_proof(raw: bytes) -> Any:
        return base_proof.model_copy(
            update={"artifact_size_in_bytes": len(raw), "artifact_digest": "sha256:" + hashlib.sha256(raw).hexdigest()}
        )

    with pytest.raises(ValueError, match="not a valid ZIP"):
        mil_art.verify_provider_outcome_archive(b"not-a-zip", _zip_proof(b"not-a-zip"))

    for files_dict, match in [
        ({}, "exactly one file"),
        ({"wrong.json": b"{}"}, "unexpected file path"),
        ({mil_art.OUTCOME_FILENAME: b""}, "invalid size"),
        ({mil_art.OUTCOME_FILENAME: b"{bad-json"}, "valid outcome JSON"),
    ]:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for name, content in files_dict.items():
                zf.writestr(name, content)
        raw_z = buf.getvalue()
        with pytest.raises(ValueError, match=match):
            mil_art.verify_provider_outcome_archive(raw_z, _zip_proof(raw_z))


def test_quote_standalone_review_validators_cross_checks_and_cli_main(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    v1_path = CONTENT / "quote-standalone-review-v1.json"
    v2_path = CONTENT / "quote-standalone-review-v2.json"
    v1_raw = json.loads(v1_path.read_text(encoding="utf-8"))
    v2_raw = json.loads(v2_path.read_text(encoding="utf-8"))

    # Entry & Suffix validator error branches
    entry0 = copy.deepcopy(v1_raw["entries"][0])
    for e_patch, match in [
        ({"source_url": "https://localhost/a"}, "public HTTPS"),
        ({"reviewer_note": "   short   " + " " * 60}, "editorial justification"),
        ({"opening": "title_resolved_anaphora", "title_context_reference": None}, "exact reviewed visible title"),
        ({"opening": "self_contained", "title_context_reference": "Title"}, "must not claim a title-context"),
        ({"attribution_line": "Автор «Незакрытая"}, "balanced quotation marks"),
    ]:
        with pytest.raises(ValidationError, match=match):
            sr.ReviewedStandaloneEntry.model_validate({**entry0, **e_patch})

    with pytest.raises(ValidationError, match="exact depth-v2 release identity"):
        sr.ReviewedStandaloneSuffix.model_validate({**v1_raw, "queue_digest": "sha256:" + "0" * 64})
    with pytest.raises(ValidationError, match=r"16\.\.60"):
        sr.ReviewedStandaloneSuffix.model_validate({**v1_raw, "entries": v1_raw["entries"][:2]})

    with pytest.raises(ValidationError, match="exact depth-v3 restore release identity"):
        sr.ReviewedStandaloneSuffixV2.model_validate({**v2_raw, "queue_digest": "sha256:" + "0" * 64})
    with pytest.raises(ValidationError, match=r"18\.\.60"):
        sr.ReviewedStandaloneSuffixV2.model_validate({**v2_raw, "entries": v2_raw["entries"][:2]})

    with pytest.raises(ValueError, match="invalid LordChrist quote standalone review"):
        sr.load_standalone_review(tmp_path / "missing.json")

    # Near-duplicate quotations detector
    dups = sr.near_duplicate_quotations(
        {
            "a": "Господь хранит верных рабов Своих посреди скорби мира сего всегда.",
            "b": "Господь хранит верных рабов Своих посреди скорби мира сего.",
            "c": "оно и я",  # no >3-char tokens
        }
    )
    assert len(dups) == 1 and dups[0][:2] == ("a", "b")

    # assert_reviewed_standalone_suffix mismatch paths
    reviewed_v2 = sr.load_standalone_review(v2_path)
    queue_v3 = build_depth_v3_runtime_queue(
        candidate_path=CONTENT / "successor-quotes-v1.json",
        translation_ledger_path=CONTENT / "successor-translation-ledger-v1.json",
        integrity_amendment_path=CONTENT / "successor-integrity-amendments-v1.json",
    )
    with pytest.raises(ValueError, match="exact pending runtime suffix"):
        sr.assert_reviewed_standalone_suffix(reviewed_v2, queue_v3.posts[:-1], published_boundary=17)
    with pytest.raises(ValueError, match="missing pending publication"):
        sr.assert_reviewed_standalone_suffix(reviewed_v2, queue_v3.posts, published_boundary=10)

    # CLI main() against committed v2 standalone review
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "prog",
            str(v2_path),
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
            "--published-boundary",
            "17",
        ],
    )
    assert sr.main() == 0
    assert '"reviewed_pending_entries": 43' in capsys.readouterr().out


def test_vk_wall_wave_policy_and_bundle_validation_guards(tmp_path: Path) -> None:
    base = _policy()
    for p_patch, match in [
        ({"schema_name": "other"}, "policy schema"),
        ({"schema_version": 99}, "policy version"),
        ({"community_id": 0}, "positive integer"),
        ({"decision_set_id": "other"}, "decision set"),
        ({"policy_sha256": "sha256:" + "0" * 64}, "self-digest"),
    ]:
        with pytest.raises(ValueError, match=match):
            ww.validate_wall_wave_policy({**base, **p_patch})

    def _mut_op(op_patch: dict[str, Any], *, summary_patch: dict[str, Any] | None = None) -> dict[str, Any]:
        pol = copy.deepcopy(base)
        pol["operations"][0].update(op_patch)
        if summary_patch:
            pol["summary"].update(summary_patch)
        pol["policy_sha256"] = ww.calculate_wall_wave_policy_sha256(pol)
        return pol

    for op_patch, match in [
        ({"operation_id": ""}, "Incomplete VK wall wave"),
        ({"video_id": "-999_1"}, "targets another VK community"),
        ({"attachment": "video-1_2"}, "Attachment does not match"),
        ({"mode": "immediate"}, "approved postponed unposted"),
        ({"publish_date": 0}, "Invalid publish_date"),
        ({"publish_at": "2026-08-01T12:00:00"}, "publish_at and publish_date differ"),
        ({"message_sha256": "sha256:" + "0" * 64}, "Message SHA differs"),
        ({"required_url": "https://absent.example/x"}, "required_url is absent"),
    ]:
        with pytest.raises(ValueError, match=match):
            ww.validate_wall_wave_policy(_mut_op(op_patch))

    with pytest.raises(ValueError, match="summary does not match"):
        ww.validate_wall_wave_policy(_mut_op({}, summary_patch={"immediate_posts": 1}))

    # _json_object & verify_source_audit_bundle outer guards
    with pytest.raises(ValueError, match="Cannot decode JSON"):
        ww._json_object(b"{bad", name="t.json")
    with pytest.raises(ValueError, match="JSON root must be an object"):
        ww._json_object(b"[]", name="t.json")

    pol_b = copy.deepcopy(base)
    bundle = _build_source_bundle(tmp_path, pol_b)
    renamed = tmp_path / "wrong-name.zip"
    renamed.write_bytes(bundle.read_bytes())
    with pytest.raises(ValueError, match="filename differs"):
        ww.verify_source_audit_bundle(renamed, pol_b)


def test_vk_flood_control_entry_and_corrupt_state_guards(tmp_path: Path) -> None:
    ts = "2026-08-01T12:00:00+00:00"
    for method, raw, match in [
        ("   ", {"first_observed_at": ts, "last_observed_at": ts, "occurrences": 1}, "cannot be blank"),
        ("wall.get", {"first_observed_at": "not-iso", "last_observed_at": ts, "occurrences": 1}, "ISO-8601"),
        (
            "wall.get",
            {"first_observed_at": "2026-08-01T12:00:00", "last_observed_at": ts, "occurrences": 1},
            "timezone-aware",
        ),
        ("wall.get", {"first_observed_at": ts, "last_observed_at": ts, "occurrences": True}, "positive exact integer"),
    ]:
        with pytest.raises(ValueError, match=match):
            vk_fc.VkFloodControlEntry.from_mapping(method, raw)

    with pytest.raises(ValueError, match="account alias cannot be blank"):
        vk_fc.VkFloodControlGate(tmp_path, "   ")

    gate = vk_fc.VkFloodControlGate(tmp_path, "milovi-cake")
    for method_fn in (gate.get, gate.record, gate.clear):
        with pytest.raises(ValueError, match="method cannot be blank"):
            method_fn("  ")

    gate.path.parent.mkdir(parents=True, exist_ok=True)
    for bad_text, match in [
        ("{broken", "Cannot read VK flood-control state"),
        ("[]", "must be a JSON object"),
        (json.dumps({"schema_name": "other"}), "state schema"),
        (json.dumps({"schema_name": vk_fc.VK_FLOOD_CONTROL_SCHEMA, "schema_version": 9}), "state version"),
        (
            json.dumps({"schema_name": vk_fc.VK_FLOOD_CONTROL_SCHEMA, "schema_version": 1, "account_alias": "other"}),
            "another account alias",
        ),
        (
            json.dumps(
                {
                    "schema_name": vk_fc.VK_FLOOD_CONTROL_SCHEMA,
                    "schema_version": 1,
                    "account_alias": "milovi-cake",
                    "methods": [],
                }
            ),
            "methods must be an object",
        ),
        (
            json.dumps(
                {
                    "schema_name": vk_fc.VK_FLOOD_CONTROL_SCHEMA,
                    "schema_version": 1,
                    "account_alias": "milovi-cake",
                    "methods": {"wall.get": "not-map"},
                }
            ),
            "method entry is invalid",
        ),
    ]:
        gate.path.write_text(bad_text, encoding="utf-8")
        with pytest.raises(ValueError, match=match):
            gate.list_open()

    # VkCredentialFloodControl fallback when alias is not yet in token store
    cred_fc = vk_fc.VkCredentialFloodControl(VkTokenStore(tmp_path / "store"), "unregistered-alias")
    for fn in (cred_fc.get, cred_fc.record, cred_fc.clear):
        with pytest.raises(ValueError, match="cannot be blank"):
            fn("   ")
    assert cred_fc.get("wall.get") is None
    rec = cred_fc.record("wall.get")
    assert rec.occurrences == 1
    assert [e.method for e in cred_fc.list_open()] == ["wall.get"]
    assert cred_fc.clear("wall.get") is True
