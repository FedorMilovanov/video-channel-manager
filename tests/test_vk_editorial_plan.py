from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from video_channel_manager.application.catalog_identity import (
    CatalogIdentityEvidence,
    calculate_catalog_identity_digest,
)
from video_channel_manager.domain.enums import PlatformName
from video_channel_manager.domain.models import RemoteRef
from video_channel_manager.editorial.content import parse_content_record
from video_channel_manager.platforms.vk.catalog import (
    VK_CATALOG_PLAN_SCHEMA,
    VK_CATALOG_PLAN_VERSION,
    calculate_vk_catalog_plan_sha256,
    text_sha256,
    validate_vk_catalog_plan,
)
from video_channel_manager.platforms.vk.editorial_plan import apply_editorial_records_to_vk_catalog_plan

_SOURCE_CHANNEL_ID = "UC-78ys2S3cQ3lpqgXfo-SvQ"
_TARGET_COMMUNITY_ID = 235216998
_TARGET_VIDEO_ID = "-235216998_456"


def _record():
    path = Path(__file__).resolve().parents[1] / "content" / "editorial" / "examples" / "tyutchev-night-sea.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    return parse_content_record(payload)


def _catalog_identity() -> CatalogIdentityEvidence:
    provisional = CatalogIdentityEvidence(
        project_key="legendary-poet",
        source_snapshot_id="source-snapshot",
        target_snapshot_id="target-snapshot",
        source_channel=RemoteRef(
            platform=PlatformName.YOUTUBE,
            channel_id=_SOURCE_CHANNEL_ID,
            remote_id=_SOURCE_CHANNEL_ID,
        ),
        target_channel=RemoteRef(
            platform=PlatformName.VK,
            channel_id=str(_TARGET_COMMUNITY_ID),
            remote_id=str(_TARGET_COMMUNITY_ID),
        ),
        digest="0" * 64,
    )
    return provisional.model_copy(update={"digest": calculate_catalog_identity_digest(provisional)})


def _catalog_plan() -> dict[str, object]:
    before_title = "Старое название"
    after_title = "Новое название"
    before_description = "Старое описание"
    after_description = "Временное описание"
    identity = _catalog_identity()
    plan: dict[str, object] = {
        "schema_name": VK_CATALOG_PLAN_SCHEMA,
        "schema_version": VK_CATALOG_PLAN_VERSION,
        "policy_version": "vk-catalog-structured-v1",
        "generated_at": "2026-07-25T20:30:00+00:00",
        "project_key": "legendary-poet",
        "source_snapshot_id": "source-snapshot",
        "target_snapshot_id": "target-snapshot",
        "source_channel_id": _SOURCE_CHANNEL_ID,
        "target_community_id": _TARGET_COMMUNITY_ID,
        "target_video_ids_sha256": "sha256:inventory",
        "initial_catalog_state_sha256": "sha256:state",
        "reviewed_mappings": {"RQIlUvFf1KQ": _TARGET_VIDEO_ID},
        "resolved_video_mappings": {"RQIlUvFf1KQ": _TARGET_VIDEO_ID},
        "reviewed_collection_mappings": {},
        "approved_collection_creates": [],
        "catalog_identity": identity.model_dump(mode="json"),
        "catalog_identity_sha256": identity.digest,
        "album_operations": [],
        "placement_operations": [],
        "text_operations": [
            {
                "operation_id": f"video-text:update:{_TARGET_VIDEO_ID}",
                "source_video_id": "RQIlUvFf1KQ",
                "target_video_id": _TARGET_VIDEO_ID,
                "before_title": before_title,
                "after_title": after_title,
                "before_description": before_description,
                "after_description": after_description,
                "before_title_sha256": text_sha256(before_title),
                "after_title_sha256": text_sha256(after_title),
                "before_description_sha256": text_sha256(before_description),
                "after_description_sha256": text_sha256(after_description),
                "publication_policy_version": "legacy",
                "project_key": "legendary-poet",
            }
        ],
        "review_only": [],
        "summary": {
            "resolved_video_mappings": 1,
            "resolved_collection_mappings": 0,
            "albums_to_create": 0,
            "collection_conflicts": 0,
            "placements_to_add": 0,
            "video_texts_to_update": 1,
            "review_only": 0,
            "total_operations": 1,
        },
    }
    plan["plan_sha256"] = calculate_vk_catalog_plan_sha256(plan)
    return plan


def test_vk_catalog_plan_reuses_guards_and_gets_canonical_description() -> None:
    original = _catalog_plan()
    adapted = apply_editorial_records_to_vk_catalog_plan(original, [_record()], require_all_text_operations=True)
    validate_vk_catalog_plan(adapted)
    original_op = original["text_operations"][0]  # type: ignore[index]
    adapted_op = adapted["text_operations"][0]  # type: ignore[index]
    assert adapted_op["before_description"] == original_op["before_description"]
    assert adapted_op["before_description_sha256"] == original_op["before_description_sha256"]
    assert "*" not in adapted_op["after_description"]
    assert "Сообщество проекта в VK: https://vk.com/thelegendarypoet" in adapted_op["after_description"]
    assert adapted_op["editorial_variation_key"] == "tyutchev-night-sea-two-editions-nice-v3"
    assert adapted_op["editorial_reviewed_at"] == "2026-07-25T20:22:00+00:00"
    assert adapted["plan_sha256"] != original["plan_sha256"]


def test_vk_catalog_plan_rejects_draft_unreviewed_or_malformed_review() -> None:
    record = _record()
    draft = replace(record, status="draft", reviewed_at=None)
    with pytest.raises(ValueError, match="timezone-aware review"):
        apply_editorial_records_to_vk_catalog_plan(_catalog_plan(), [draft])

    unreviewed = replace(record, reviewed_at=None)
    with pytest.raises(ValueError, match="timezone-aware review"):
        apply_editorial_records_to_vk_catalog_plan(_catalog_plan(), [unreviewed])

    malformed = replace(record, reviewed_at="yesterday")
    with pytest.raises(ValueError, match="timezone-aware review"):
        apply_editorial_records_to_vk_catalog_plan(_catalog_plan(), [malformed])

    naive = replace(record, reviewed_at="2026-07-25T20:22:00")
    with pytest.raises(ValueError, match="timezone-aware review"):
        apply_editorial_records_to_vk_catalog_plan(_catalog_plan(), [naive])


def test_content_plan_validate_and_adapt_vk_catalog_cli_commands(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from video_channel_manager.cli.app import app
    from video_channel_manager.editorial.content_plan import build_content_plan, make_content_operation
    from video_channel_manager.platforms.youtube.renderers import YouTubeCommentRenderer

    runner = CliRunner()
    record = _record()
    rendered = YouTubeCommentRenderer().render(record)
    op = make_content_operation(record=record, rendered=rendered, target_id="RQIlUvFf1KQ", action="create")
    signed_plan = build_content_plan(
        source_snapshot="snapshot/comments-20260725.json",
        source_snapshot_sha256="sha256:" + "a" * 64,
        source_snapshot_generated_at="2026-07-25T20:30:00+00:00",
        operations=[op],
    )
    signed_path = tmp_path / "signed-content-plan.json"
    signed_path.write_text(json.dumps(signed_plan, ensure_ascii=False, indent=2), encoding="utf-8")

    ok = runner.invoke(app, ["content", "plan", "validate", str(signed_path)])
    assert ok.exit_code == 0, ok.stdout

    tampered_path = tmp_path / "tampered.json"
    tampered = dict(signed_plan)
    tampered["plan_sha256"] = "sha256:" + "0" * 64
    tampered_path.write_text(json.dumps(tampered, ensure_ascii=False, indent=2), encoding="utf-8")
    assert runner.invoke(app, ["content", "plan", "validate", str(tampered_path)]).exit_code == 2

    not_json_path = tmp_path / "broken.json"
    not_json_path.write_text("{broken", encoding="utf-8")
    assert runner.invoke(app, ["content", "plan", "validate", str(not_json_path)]).exit_code == 2

    vk_plan_path = tmp_path / "vk-catalog.json"
    vk_plan_path.write_text(json.dumps(_catalog_plan(), ensure_ascii=False, indent=2), encoding="utf-8")
    adapted_out = tmp_path / "adapted-vk.json"
    record_file = Path(__file__).resolve().parents[1] / "content" / "editorial" / "examples" / "tyutchev-night-sea.json"
    adapt_res = runner.invoke(
        app,
        [
            "content",
            "plan",
            "adapt-vk-catalog",
            str(vk_plan_path),
            "--input",
            str(record_file),
            "--output",
            str(adapted_out),
            "--require-all",
        ],
    )
    assert adapt_res.exit_code == 0, adapt_res.stdout
    validate_vk_catalog_plan(json.loads(adapted_out.read_text(encoding="utf-8")))

    assert (
        runner.invoke(
            app,
            [
                "content",
                "plan",
                "adapt-vk-catalog",
                str(not_json_path),
                "--input",
                str(record_file),
                "--output",
                str(tmp_path / "unused.json"),
            ],
        ).exit_code
        == 2
    )
