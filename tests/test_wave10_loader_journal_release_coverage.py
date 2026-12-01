from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from video_channel_manager import svodka_rich_loader as svodka_loader
from video_channel_manager.platforms.vk import milovi_issue323_promotion_journal as prom_journal
from video_channel_manager.platforms.vk.milovi_issue323_promotion_preflight import (
    PromotionDispatchStatus,
)
from video_channel_manager.platforms.vk.milovi_issue323_promotion_spec import (
    PromotionField,
)
from video_channel_manager.platforms.vk.milovi_rollout_sources import ROLL_OUT_IDS
from video_channel_manager.youtube_release_execution import (
    build_release_provider,
    execute_child,
    execute_next,
    reconcile,
)
from video_channel_manager.youtube_release_plan import (
    ABSENCE_EVIDENCE_SCHEMA,
    ABSENCE_EVIDENCE_VERSION,
    build_release_plan,
    validate_absence_evidence,
)
from video_channel_manager.youtube_release_state import (
    build_release_state,
    mark_existing_target_absent,
    prepare_child,
    transition_child,
)
from video_channel_manager.youtube_stable_state import write_json_atomic
from video_channel_manager.youtube_upload_plan import (
    UploadPlanError,
    build_intent,
    journal_path,
    planned_journal,
)

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_SVODKA_ARTICLE = ROOT / "content/telegram/svodka/rich-v1/articles/svodka-rich-venus-day-longer-than-year.json"


def test_svodka_rich_loader_html_schema_block_source_and_manifest_guards(tmp_path: Path) -> None:
    # Inline HTML parser validation branches
    assert svodka_loader._parse_inline_html('See <a href="https://example.org">link</a>')
    assert svodka_loader._parse_inline_html("<b>bold</b> and <i>italic</i>")
    for bad_html, match in [
        ("<span>bad</span>", "unsupported editorial HTML tag"),
        ("<b><i>nested</i></b>", "nested editorial HTML"),
        ("<a>missing href</a>", "requires href"),
        ("text</u>", "unsupported editorial HTML closing tag"),
        ("text</b>", "unmatched editorial HTML closing tag"),
        ("<b>text</i>", "mismatched editorial HTML closing tag"),
        ("<strong>bold</strong>", "mismatched editorial HTML closing tag"),
        ("<em>italic</em>", "mismatched editorial HTML closing tag"),
        ("<b>unclosed", "unclosed editorial HTML"),
    ]:
        with pytest.raises(svodka_loader.SvodkaRichLoadError, match=match):
            svodka_loader._parse_inline_html(bad_html)

    # JSON & schema guards
    bad_file = tmp_path / "bad.json"
    bad_file.write_text("{broken", encoding="utf-8")
    with pytest.raises(svodka_loader.SvodkaRichLoadError, match="cannot read"):
        svodka_loader.load_svodka_rich_article(bad_file)

    arr_file = tmp_path / "arr.json"
    arr_file.write_text("[]", encoding="utf-8")
    with pytest.raises(svodka_loader.SvodkaRichLoadError, match="not a JSON object"):
        svodka_loader.load_svodka_rich_article(arr_file)

    base = json.loads(SAMPLE_SVODKA_ARTICLE.read_text(encoding="utf-8"))
    for patch, match in [
        ({"schema_name": "other"}, "unexpected schema_name"),
        ({"schema_version": 99}, "unexpected schema_version"),
        ({"project_key": "other"}, "unexpected project_key"),
        ({"provider_writes_authorized": True}, "must not authorize"),
        ({"premium_emoji_dependency": True}, "must not depend"),
        ({"article_id": "BAD_ID"}, "invalid article_id"),
        ({"title": "   "}, "no title"),
        ({"sections": []}, "no sections"),
        ({"sections": ["bad"]}, "section must be an object"),
        ({"sections": [{"heading": "H"}]}, "no section_id"),
        ({"sections": [{"section_id": "s1", "blocks": "bad"}]}, "has no blocks"),
        ({"sections": [{"section_id": "s1", "blocks": ["bad"]}]}, "block must be an object"),
        ({"sections": [{"section_id": "s1", "blocks": [{"type": "paragraph", "html": ""}]}]}, "no visible text"),
        ({"sections": [{"section_id": "s1", "blocks": [{"type": "quote", "html": ""}]}]}, "no visible text"),
        ({"sections": [{"section_id": "s1", "blocks": [{"type": "list", "items": []}]}]}, "no items"),
        ({"sections": [{"section_id": "s1", "blocks": [{"type": "list", "items": ["   "]}]}]}, "empty item"),
        ({"sections": [{"section_id": "s1", "blocks": [{"type": "unknown"}]}]}, "unsupported rich-v1 block type"),
        ({"footer": {"tagline": "ok", "hashtags": ["bad"]}}, "invalid footer hashtag"),
        ({"footer": {"tagline": "", "hashtags": ["#ok"]}}, "non-empty tagline"),
        ({"footer": {"tagline": "ok", "hashtags": "bad"}}, "hashtags list"),
        ({"sources": ["bad"]}, "source must be an object"),
        ({"sources": [{"source_id": "s"}]}, "requires source_id, label and url"),
        (
            {"sources": [{"source_id": "s1", "label": "L", "url": "https://example.org", "verified_on": "not-date"}]},
            "invalid verified_on",
        ),
        ({"media_slots": ["bad"]}, "media slot must be an object"),
        ({"media_slots": [{"slot_id": ""}]}, "has no slot_id"),
        ({"predecessor": {"publication_id": "only"}}, "predecessor is invalid"),
    ]:
        mutated = copy.deepcopy(base)
        mutated.update(patch)
        target = tmp_path / "mut.json"
        target.write_text(json.dumps(mutated), encoding="utf-8")
        with pytest.raises(svodka_loader.SvodkaRichLoadError, match=match):
            svodka_loader.load_svodka_rich_article(target)

    # Ordered list + quote + media_slots + verified_on happy path
    rich_mut = copy.deepcopy(base)
    rich_mut["sections"][0]["blocks"].extend(
        [
            {"type": "quote", "html": "<i>Точная цитата</i>", "attribution": "Автор"},
            {"type": "list", "items": ["Первый шаг", "Второй шаг"], "ordered": True},
        ]
    )
    rich_mut["media_slots"] = [{"slot_id": "slot-hero", "placement": {"after": "lead"}, "depicts": "Diagram"}]
    rich_mut["sources"] = [
        {"source_id": "src-nasa", "label": "NASA", "url": "https://nasa.gov/venus", "verified_on": "2026-08-01"}
    ]
    rich_file = tmp_path / "rich_ok.json"
    rich_file.write_text(json.dumps(rich_mut), encoding="utf-8")
    loaded_doc = svodka_loader.load_svodka_rich_article(rich_file)
    assert len(loaded_doc.media_slots) == 1
    assert loaded_doc.sources[0].verified_on is not None

    # Manifest error guards
    bad_man = tmp_path / "man.json"
    bad_man.write_text(json.dumps({"schema_name": "wrong"}), encoding="utf-8")
    with pytest.raises(svodka_loader.SvodkaRichLoadError, match="unexpected schema_name"):
        svodka_loader.load_svodka_rich_manifest(bad_man)
    with pytest.raises(svodka_loader.SvodkaRichLoadError, match="no mappings list"):
        svodka_loader.svodka_rich_manifest_mappings({"mappings": "bad"})
    assert svodka_loader.svodka_rich_manifest_mappings(
        {"mappings": ["skip", {"old_publication_id": "old-1", "rich_article_id": "new-1"}]}
    ) == {"old-1": "new-1"}


def test_promotion_journal_validation_mapping_and_load_guards(tmp_path: Path) -> None:
    from tests.test_milovi_issue323_promotion_journal import _spec

    # Digest & remote_id validators
    for bad_digest in ("bad", "sha256:" + "z" * 64):
        with pytest.raises(ValueError, match="exact sha256: digest"):
            prom_journal._require_digest(bad_digest, label="d")
    for bad_rid in ("no-sep", "a_b", "0_1", "-10_0"):
        with pytest.raises(ValueError, match="exact VK owner_id_item_id"):
            prom_journal._require_remote_id(bad_rid, label="r")

    # Pending operation cannot retain intent; non-pending requires intent
    with pytest.raises(ValueError, match="must not retain intent binding"):
        prom_journal.PromotionJournalOperation(
            source_id=ROLL_OUT_IDS[0],
            field=PromotionField.CLIP_DESCRIPTION,
            status=PromotionDispatchStatus.PENDING,
            intent_remote_id="-68859909_1",
        )
    with pytest.raises(ValueError, match="requires exact confirmed intent binding"):
        prom_journal.PromotionJournalOperation(
            source_id=ROLL_OUT_IDS[0],
            field=PromotionField.CLIP_DESCRIPTION,
            status=PromotionDispatchStatus.EDIT_INTENT,
        )

    ops = tuple(
        prom_journal.PromotionJournalOperation(source_id=sid, field=f, status=PromotionDispatchStatus.PENDING)
        for sid in ROLL_OUT_IDS
        for f in PromotionField
    )
    sha_a = "sha256:" + "a" * 64
    sha_b = "sha256:" + "b" * 64
    with pytest.raises(ValueError, match="created_at is required"):
        prom_journal.PromotionJournal(
            spec_digest=sha_a, baseline_observation_digest=sha_b, created_at="   ", operations=ops
        )
    with pytest.raises(ValueError, match="duplicate"):
        prom_journal.PromotionJournal(
            spec_digest=sha_a,
            baseline_observation_digest=sha_b,
            created_at="2026-11-01T00:00:00Z",
            operations=(*ops, ops[0]),
        )
    with pytest.raises(ValueError, match="exact 12x2 field set"):
        prom_journal.PromotionJournal(
            spec_digest=sha_a,
            baseline_observation_digest=sha_b,
            created_at="2026-11-01T00:00:00Z",
            operations=ops[:-1],
        )

    journal = prom_journal.PromotionJournal(
        spec_digest=sha_a,
        baseline_observation_digest=sha_b,
        created_at="2026-11-01T00:00:00Z",
        operations=ops,
    )
    valid_map = journal.as_dict()
    assert prom_journal.promotion_journal_from_mapping(valid_map).digest == journal.digest

    # File roundtrip & load errors
    jfile = tmp_path / "prom.json"
    jfile.write_text(json.dumps(valid_map), encoding="utf-8")
    assert prom_journal.load_promotion_journal(jfile).digest == journal.digest

    with pytest.raises(ValueError, match="unreadable"):
        prom_journal.load_promotion_journal(tmp_path / "missing.json")
    arr_j = tmp_path / "arr.json"
    arr_j.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="root must be an object"):
        prom_journal.load_promotion_journal(arr_j)

    for mut, match in [
        ({"extra_key": 1}, "unknown keys"),
        ({"schema_name": "wrong"}, "schema_name mismatch"),
        ({"schema_version": 999}, "schema_version mismatch"),
        ({"provider_mutation_authorized": True}, "never persist provider mutation"),
        ({"spec_digest": 123}, "spec_digest must be a string"),
        ({"baseline_observation_digest": 123}, "baseline_observation_digest must be a string"),
        ({"created_at": 123}, "created_at must be a string"),
        ({"operations": "bad"}, "operations must be a list"),
    ]:
        bad = {**valid_map, **mut}
        with pytest.raises(ValueError, match=match):
            prom_journal.promotion_journal_from_mapping(bad)

    bad_op_list = copy.deepcopy(valid_map)
    assert isinstance(bad_op_list["operations"], list)
    bad_op_list["operations"][0] = "not-obj"
    with pytest.raises(ValueError, match="operation 0 must be an object"):
        prom_journal.promotion_journal_from_mapping(bad_op_list)

    bad_op_status = copy.deepcopy(valid_map)
    assert isinstance(bad_op_status["operations"], list)
    bad_op_status["operations"][0]["status"] = "bogus"
    with pytest.raises(ValueError, match="unknown field/status"):
        prom_journal.promotion_journal_from_mapping(bad_op_status)

    spec = _spec()
    with pytest.raises(ValueError, match="different reviewed PromotionSpec"):
        prom_journal.preflight_with_promotion_journal(
            spec=spec,
            observation=SimpleNamespace(),
            journal=journal,  # type: ignore[arg-type]
        )


def test_youtube_release_execution_guards_auxiliary_and_reconcile_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # build_release_provider wiring
    monkeypatch.setattr(
        "video_channel_manager.config.get_settings",
        lambda: SimpleNamespace(youtube_client_secret_file=tmp_path / "cs.json", data_dir=tmp_path / "d"),
    )
    monkeypatch.setattr(
        "video_channel_manager.platforms.youtube.InstalledClientConfig.from_file",
        lambda _p: SimpleNamespace(client_id="id", client_secret="sec"),
    )
    monkeypatch.setattr(
        "video_channel_manager.youtube_release_execution.YouTubeReleaseProvider",
        SimpleNamespace,
    )
    prov: Any = build_release_provider("legendary-poet")
    assert prov.account_alias == "legendary-poet"

    # Build a release plan + journal fixture
    media = tmp_path / "rel.mp4"
    media.write_bytes(b"guarded-release-bytes")
    media_sha = "sha256:" + hashlib.sha256(media.read_bytes()).hexdigest()
    spec = {
        "schema_name": "video-manager.youtube-video-upload-spec",
        "schema_version": "2.0",
        "project_key": "legendary-poet",
        "account_alias": "legendary-poet",
        "target_channel_id": "UC-78ys2S3cQ3lpqgXfo-SvQ",
        "expected_media_sha256": media_sha,
        "title": "Poem Release",
        "description": "Exact release",
        "tags": ["Есенин"],
        "privacy_status": "private",
        "contains_synthetic_media": False,
        "self_declared_made_for_kids": False,
    }
    intent = build_intent(spec, media, created_at="2026-08-10T12:00:00+00:00")
    plan = build_release_plan(intent, playlist_ids=["PLabc123"], final_privacy_status="public")
    plan_path = tmp_path / "plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    data_dir = tmp_path / "state"
    stable = journal_path(data_dir, plan["upload_key_sha256"])

    absence = {
        "schema_name": ABSENCE_EVIDENCE_SCHEMA,
        "schema_version": ABSENCE_EVIDENCE_VERSION,
        "project_key": plan["project_key"],
        "account_alias": plan["account_alias"],
        "target_channel_id": plan["target_channel_id"],
        "upload_key_sha256": plan["upload_key_sha256"],
        "media_sha256": plan["media"]["sha256"],
        "provider_effect": "confirmed_absent",
        "provider_writes_performed": 0,
        "reviewed_by": "FedorMilovanov",
        "reviewed_at": "2026-08-10T12:10:00+00:00",
    }
    absence_sha = validate_absence_evidence(absence, plan=plan)
    release = mark_existing_target_absent(
        build_release_state(
            upload_key_sha256=plan["upload_key_sha256"],
            release_plan_sha256=plan["release_plan_sha256"],
            playlist_ids=["PLabc123"],
        ),
        evidence=absence,
    )
    journal = planned_journal(intent)
    journal["release"] = release
    journal["release_plan_sha256"] = plan["release_plan_sha256"]
    journal["release_absence_evidence_sha256"] = absence_sha
    write_json_atomic(stable, journal)

    # execute_next requires --execute
    with pytest.raises(UploadPlanError, match="explicit --execute"):
        execute_next(argparse.Namespace(execute=False, plan=plan_path, approval=tmp_path / "a.json", data_dir=data_dir))

    # Unsupported child raises UploadPlanError
    journal["remote_video_id"] = "vid12345678"
    with pytest.raises(UploadPlanError, match="Unsupported release child"):
        execute_child(
            child_id="bogus-child",
            plan=plan,
            journal=journal,
            release=release,
            stable_journal=stable,
            provider=SimpleNamespace(),  # type: ignore[arg-type]
        )

    # Reconcile with 0 ambiguous children fails closed
    with pytest.raises(UploadPlanError, match="Expected exactly one unresolved"):
        reconcile(argparse.Namespace(plan=plan_path, data_dir=data_dir))

    def _verify_until(state: dict[str, Any], target_child_id: str) -> dict[str, Any]:
        out = copy.deepcopy(state)
        for child in list(out["children"]):
            cid = str(child["child_id"])
            if cid == target_child_id:
                break
            if cid == "existing-target":
                continue
            if child["provider_effect"] != "verified":
                out = prepare_child(out, child_id=cid, payload={"step": cid})
                out = transition_child(
                    out,
                    child_id=cid,
                    provider_effect="verified",
                    remote_id="vid12345678",
                    evidence={"verified_by": "test"},
                )
        return out

    # Reconcile playlist:<id> child when playlist_contains_video is True
    rel_pl = _verify_until(release, "playlist:PLabc123")
    rel_pl = prepare_child(
        rel_pl, child_id="playlist:PLabc123", payload={"video_id": "vid12345678", "playlist_id": "PLabc123"}
    )
    rel_pl = transition_child(rel_pl, child_id="playlist:PLabc123", provider_effect="may_exist")
    journal["release"] = rel_pl
    write_json_atomic(stable, journal)

    closed: list[bool] = []
    fake_prov = SimpleNamespace(
        playlist_contains_video=lambda pl, vid: pl == "PLabc123" and vid == "vid12345678",
        close=lambda: closed.append(True),
    )
    assert (
        reconcile(
            argparse.Namespace(plan=plan_path, data_dir=data_dir),
            provider_builder=lambda _alias: fake_prov,  # type: ignore[return-value]
        )
        == 0
    )
    assert closed == [True]

    # Reconcile non-auto-reconcilable child (thumbnail) fails closed
    rel_th = _verify_until(release, "thumbnail")
    rel_th = prepare_child(rel_th, child_id="thumbnail", payload={"video_id": "vid12345678"})
    rel_th = transition_child(rel_th, child_id="thumbnail", provider_effect="may_exist")
    journal["release"] = rel_th
    write_json_atomic(stable, journal)
    with pytest.raises(UploadPlanError, match="cannot be safely auto-reconciled"):
        reconcile(
            argparse.Namespace(plan=plan_path, data_dir=data_dir),
            provider_builder=lambda _alias: fake_prov,  # type: ignore[return-value]
        )
