from __future__ import annotations

import copy
import json
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from tests.test_milovi_daily_postponed_wall import FakeWriter, _asset, _post
from tests.test_milovi_source_gap_guard import fixture as gap_fixture
from tests.test_vk_live_description_audit import _audit, _single_operation_plan, _video
from video_channel_manager.platforms.vk import (
    live_description_audit as lda,
    milovi_daily_postponed_wall as daily_wall,
    milovi_source_gap_guard as gap_guard,
    milovi_token_clip_rollout as clip_rollout,
)
from video_channel_manager.platforms.vk.milovi_rollout_sources import ROLL_OUT_IDS
from video_channel_manager.platforms.vk.upload_lifecycle import UploadStage
from video_channel_manager.platforms.vk.wall_safety import VkWallSurface

MOSCOW = ZoneInfo("Europe/Moscow")


def test_milovi_token_clip_rollout_journal_target_inventory_and_helpers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # _load_journal missing -> _new_journal; valid roundtrip; binding & order mismatches
    j_path = tmp_path / "journal.json"
    fresh = clip_rollout._load_journal(j_path)
    assert fresh["schema_name"] == clip_rollout.JOURNAL_SCHEMA

    j_path.write_text(json.dumps(fresh), encoding="utf-8")
    assert clip_rollout._load_journal(j_path)["canary_source_id"] == clip_rollout.CANARY_SOURCE_ID

    j_path.write_text("[]", encoding="utf-8")
    with pytest.raises(clip_rollout.MiloviTokenRolloutBlocked, match="not a JSON object"):
        clip_rollout._load_journal(j_path)

    bad_bind = {**fresh, "community_id": 999}
    j_path.write_text(json.dumps(bad_bind), encoding="utf-8")
    with pytest.raises(clip_rollout.MiloviTokenRolloutBlocked, match="binding mismatch"):
        clip_rollout._load_journal(j_path)

    bad_items = {**fresh, "items": {"only": {"status": "pending"}}}
    j_path.write_text(json.dumps(bad_items), encoding="utf-8")
    with pytest.raises(clip_rollout.MiloviTokenRolloutBlocked, match="allowlist/order differs"):
        clip_rollout._load_journal(j_path)

    with pytest.raises(clip_rollout.MiloviTokenRolloutBlocked, match="differ from exact Issue #323 order"):
        clip_rollout.validate_token_clip_media_facts({"wrong": (1080, 1920, 30.0)})

    # _prove_target & _resolve_account
    client_empty = SimpleNamespace(list_managed_communities=list, close=lambda: None)
    with pytest.raises(clip_rollout.MiloviTokenRolloutBlocked, match="does not prove management"):
        clip_rollout._prove_target(client_empty)  # type: ignore[arg-type]

    client_bad_screen = SimpleNamespace(
        list_managed_communities=lambda: [SimpleNamespace(community_id=68859909, screen_name="other_name")],
        close=lambda: None,
    )
    with pytest.raises(clip_rollout.MiloviTokenRolloutBlocked, match="unexpected screen_name"):
        clip_rollout._prove_target(client_bad_screen)  # type: ignore[arg-type]

    client_ok = SimpleNamespace(
        list_managed_communities=lambda: [SimpleNamespace(community_id=68859909, screen_name="milovi_cake")],
        close=lambda: None,
    )
    clip_rollout._prove_target(client_ok)  # type: ignore[arg-type]

    store = SimpleNamespace(
        list_accounts=lambda: [
            SimpleNamespace(alias="legendary-poet"),
            SimpleNamespace(alias="no-token"),
            SimpleNamespace(alias="bad-tok"),
            SimpleNamespace(alias="milovi-cake"),
        ],
        token_exists=lambda alias: alias != "no-token",
    )
    monkeypatch.setattr(
        clip_rollout,
        "VkApiClient",
        lambda **kw: client_ok if kw["account_alias"] == "milovi-cake" else client_empty,
    )
    alias, resolved_client = clip_rollout._resolve_account(store, "5.199")  # type: ignore[arg-type]
    assert alias == "milovi-cake"
    assert resolved_client is client_ok

    monkeypatch.setattr(clip_rollout, "VkApiClient", lambda **_kw: client_empty)
    with pytest.raises(clip_rollout.MiloviTokenRolloutBlocked, match="No nonquarantined VK user token"):
        clip_rollout._resolve_account(store, "5.199")  # type: ignore[arg-type]

    # _find_existing_clip branches
    asset = _asset()
    marker_desc = f"Источник: https://www.youtube.com/shorts/{asset.source_id}"
    for pkg, expected_or_err in [
        (
            SimpleNamespace(channel=SimpleNamespace(ref=SimpleNamespace(channel_id="999")), videos=[]),
            "another community",
        ),
        (
            SimpleNamespace(
                channel=SimpleNamespace(ref=SimpleNamespace(channel_id="68859909")),
                videos=[
                    SimpleNamespace(
                        description=marker_desc,
                        duration_seconds=30,
                        ref=SimpleNamespace(remote_id="-68859909_1"),
                        metadata={"vk_video_type": "short_video"},
                    ),
                    SimpleNamespace(
                        description=marker_desc,
                        duration_seconds=30,
                        ref=SimpleNamespace(remote_id="-68859909_2"),
                        metadata={"vk_video_type": "short_video"},
                    ),
                ],
            ),
            "Multiple VK objects",
        ),
        (
            SimpleNamespace(
                channel=SimpleNamespace(ref=SimpleNamespace(channel_id="68859909")),
                videos=[
                    SimpleNamespace(
                        description=marker_desc,
                        duration_seconds=30,
                        ref=SimpleNamespace(remote_id="-68859909_1"),
                        metadata={"vk_video_type": "video"},
                    )
                ],
            ),
            "ordinary VK video",
        ),
    ]:
        monkeypatch.setattr(
            clip_rollout,
            "VkInventoryService",
            lambda _c, _pkg=pkg: SimpleNamespace(build_audit_package=lambda _cid: _pkg),
        )
        with pytest.raises(clip_rollout.MiloviTokenRolloutBlocked, match=expected_or_err):
            clip_rollout._find_existing_clip(client_ok, asset)  # type: ignore[arg-type]

    pkg_none = SimpleNamespace(channel=SimpleNamespace(ref=SimpleNamespace(channel_id="68859909")), videos=[])
    monkeypatch.setattr(
        clip_rollout, "VkInventoryService", lambda _c: SimpleNamespace(build_audit_package=lambda _cid: pkg_none)
    )
    assert clip_rollout._find_existing_clip(client_ok, asset) is None  # type: ignore[arg-type]

    pkg_hit = SimpleNamespace(
        channel=SimpleNamespace(ref=SimpleNamespace(channel_id="68859909")),
        videos=[
            SimpleNamespace(
                description=marker_desc,
                duration_seconds=30,
                ref=SimpleNamespace(remote_id="-68859909_77"),
                metadata={"vk_video_type": "short_video"},
            )
        ],
    )
    monkeypatch.setattr(
        clip_rollout, "VkInventoryService", lambda _c: SimpleNamespace(build_audit_package=lambda _cid: pkg_hit)
    )
    assert clip_rollout._find_existing_clip(client_ok, asset) == "-68859909_77"  # type: ignore[arg-type]

    # _parse_remote_id, _has_provider_effect, _upload_remote_id
    assert clip_rollout._parse_remote_id("-68859909_77") == (-68859909, 77)
    with pytest.raises(clip_rollout.MiloviTokenRolloutBlocked, match="Invalid VK remote ID"):
        clip_rollout._parse_remote_id("invalid")
    with pytest.raises(clip_rollout.MiloviTokenRolloutBlocked, match="outside exact Milovi owner"):
        clip_rollout._parse_remote_id("-123_77")

    assert clip_rollout._has_provider_effect({"stage": UploadStage.RESERVED.value}) is True
    assert (
        clip_rollout._has_provider_effect(
            {"stage": UploadStage.RESERVATION_INTENT_COMMITTED.value, "reservation_dispatch_started_at": "ts"}
        )
        is True
    )
    assert clip_rollout._has_provider_effect({"stage": UploadStage.PLANNED.value}) is False
    assert clip_rollout._upload_remote_id({"reservation": {"remote_id": "-68859909_5"}}) == "-68859909_5"
    with pytest.raises(clip_rollout.MiloviTokenRolloutBlocked, match="lost exact reservation"):
        clip_rollout._upload_remote_id({"reservation": {}})


def test_milovi_source_gap_guard_error_categories_and_cli_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Exercise EXCLUDE_NAMED_CHARACTER_RIGHTS, EXCLUDE_NOT_CONFECTIONERY, PRIVATE_OR_UNLISTED_HOLD
    fx = gap_fixture()
    fx["youtube_owner"]["videos"].extend(
        [
            {"ref": {"channel_id": "UCMDnxfGZiBqcDzgUV1zjFpw", "remote_id": "ExclRight01"}, "privacy_status": "public"},
            {"ref": {"channel_id": "UCMDnxfGZiBqcDzgUV1zjFpw", "remote_id": "ExclTopic02"}, "privacy_status": "public"},
            {
                "ref": {"channel_id": "UCMDnxfGZiBqcDzgUV1zjFpw", "remote_id": "Unlisted003"},
                "privacy_status": "unlisted",
            },
        ]
    )
    fx["crosswalk"]["items"].extend(
        [
            {"youtube_id": "ExclRight01", "scope": "EXCLUDE_NAMED_CHARACTER_RIGHTS", "vk_id": None},
            {"youtube_id": "ExclTopic02", "scope": "EXCLUDE_NOT_CONFECTIONERY", "vk_id": None},
            {"youtube_id": "Unlisted003", "scope": "NOT_YET_PROVEN_PRESENT_REVIEW_UPLOAD", "vk_id": None},
        ]
    )
    fx["crosswalk"]["youtube_total"] = len(fx["crosswalk"]["items"])
    report = gap_guard.build_source_review(**fx)
    assert report["category_counts"]["EXCLUDED_RIGHTS"] == 1
    assert report["category_counts"]["EXCLUDED_OFF_TOPIC"] == 1
    assert report["category_counts"]["PRIVATE_OR_UNLISTED_HOLD"] == 1

    # Error guard branches
    bad_scope = copy.deepcopy(fx)
    bad_scope["crosswalk"]["items"][-1]["privacy_status"] = "public"
    bad_scope["youtube_owner"]["videos"][-1]["privacy_status"] = "public"
    bad_scope["crosswalk"]["items"][-1]["scope"] = "UNKNOWN_SCOPE"
    with pytest.raises(gap_guard.MiloviReviewEvidenceError, match="Unknown historical source scope"):
        gap_guard.build_source_review(**bad_scope)

    bad_dup_wall = copy.deepcopy(fx)
    bad_dup_wall["public_wall"]["duplicate_video_attachments_across_posts"] = {"-68859909_1": [1, 2]}
    with pytest.raises(gap_guard.MiloviReviewEvidenceError, match="Duplicate exact VK attachments"):
        gap_guard.build_source_review(**bad_dup_wall)

    bad_manual_id = copy.deepcopy(fx)
    bad_manual_id["accepted_manual"]["project_key"] = "wrong"
    with pytest.raises(gap_guard.MiloviReviewEvidenceError, match="adjudication identity mismatch"):
        gap_guard.build_source_review(**bad_manual_id)

    bad_zip = copy.deepcopy(fx)
    bad_zip["accepted_manual"]["input_evidence"]["gap_zip_sha256"] = "wrong"
    with pytest.raises(gap_guard.MiloviReviewEvidenceError, match="accepted ZIP pair"):
        gap_guard.build_source_review(**bad_zip)

    # CLI main() success (0) and overwrite refusal (2)
    arg_list: list[str] = ["prog"]
    key_to_cli = {
        "youtube_owner": "--youtube-owner",
        "crosswalk": "--crosswalk",
        "rights_terminal": "--rights-terminal",
        "accepted_manual": "--accepted-manual",
        "independent_visual": "--independent-visual",
        "public_wall": "--public-wall",
        "additional_visual": "--additional-visual",
    }
    for key, flag in key_to_cli.items():
        p = tmp_path / f"{key}.json"
        p.write_text(json.dumps(fx[key]), encoding="utf-8")
        arg_list.extend([flag, str(p)])
    out_file = tmp_path / "gap-report.json"
    arg_list.extend(["--output", str(out_file)])
    monkeypatch.setattr(sys, "argv", arg_list)
    assert gap_guard.main() == 0
    assert out_file.is_file()
    # Second run refuses to overwrite existing output -> exit code 2
    assert gap_guard.main() == 2


def test_live_description_audit_validation_guards_and_markdown_report() -> None:
    base_plan = _single_operation_plan()
    for patch, match in [
        ({"schema_name": "wrong"}, "Expected schema_name"),
        ({"schema_version": 99}, "Expected schema_version"),
        ({"policy_version": "wrong"}, "Expected policy_version"),
        ({"community_id": 0}, "positive integer"),
        ({"live_snapshot_id": "   "}, "live_snapshot_id is missing"),
        ({"operations": "bad"}, "operations must be a list"),
        ({"review_only": "bad"}, "review_only must be a list"),
        ({"already_safe": "bad"}, "already_safe must be a list"),
        ({"operations_count": 99}, "operations_count is 99"),
        ({"videos_checked": 99}, "videos_checked is 99"),
    ]:
        with pytest.raises(ValueError, match=match):
            lda.validate_live_description_cleanup_plan({**base_plan, **patch})

    # Operation field tampering guards
    for op_patch, match in [
        ({"owner_id": "bad"}, "identity fields are invalid"),
        ({"remote_id": "-235216998_999", "videos_checked": 1}, "inconsistent"),
        ({"before_description": 123}, "text fields are invalid"),
        ({"after_description": base_plan["operations"][0]["before_description"]}, "identical before/after"),  # type: ignore[index]
        ({"before_sha256": "sha256:bad"}, "before_sha256 is invalid"),
        ({"after_sha256": "sha256:bad"}, "after_sha256 is invalid"),
    ]:
        mut = copy.deepcopy(base_plan)
        assert isinstance(mut["operations"], list)
        mut["operations"][0].update(op_patch)
        if "remote_id" in op_patch:
            mut["coverage_remote_ids_sha256"] = lda._canonical_sha256([op_patch["remote_id"]])
        with pytest.raises(ValueError, match=match):
            lda.validate_live_description_cleanup_plan(mut)

    with pytest.raises(ValueError, match="Invalid VK video remote ID"):
        lda._parse_remote_id("no-underscore")
    with pytest.raises(ValueError, match="Invalid VK video remote ID"):
        lda._parse_remote_id("a_b")
    with pytest.raises(ValueError, match="community_id must be positive"):
        lda.build_live_description_cleanup_plan(_audit([]), community_id=0)
    dup_live = SimpleNamespace(
        snapshot_id="snap-dup",
        videos=[_video("-235216998_1", "A", "x"), _video("-235216998_1", "B", "y")],
    )
    with pytest.raises(ValueError, match="Duplicate VK video remote ID"):
        lda.build_live_description_cleanup_plan(dup_live, community_id=235216998)  # type: ignore[arg-type]

    # Full Markdown report with both operations and review_only issues
    rich_plan = lda.build_live_description_cleanup_plan(
        _audit(
            [
                _video("-235216998_1", "Операция", "Текст *курсив*."),
                _video("-235216998_2", "Проверка HTML", "Небезопасный <b>тег</b>."),
                _video("-999_3", "Чужой", "Описание"),
            ]
        ),
        community_id=235216998,
    )
    md = lda.render_live_description_report(rich_plan)
    assert "# Full live VK description audit" in md
    assert "# Human review only" in md
    assert "```diff" in md


def test_milovi_daily_postponed_wall_validation_and_conflict_guards(tmp_path: Path) -> None:
    now = datetime(2026, 8, 13, 12, 0, tzinfo=MOSCOW)
    with pytest.raises(ValueError, match="timezone-aware"):
        daily_wall.plan_daily_publish_slots(existing_postponed_publish_dates=[], now=datetime(2026, 8, 13, 12, 0))
    with pytest.raises(daily_wall.MiloviDailyWallBlocked, match="allowlist/order differs"):
        daily_wall.plan_daily_publish_slots(existing_postponed_publish_dates=[], source_ids=("wrong",), now=now)
    with pytest.raises(ValueError, match="outside the clock range"):
        daily_wall.plan_daily_publish_slots(existing_postponed_publish_dates=[], wall_hour=25, now=now)
    with pytest.raises(ValueError, match="cannot be negative"):
        daily_wall.plan_daily_publish_slots(existing_postponed_publish_dates=[], minimum_future_seconds=-1, now=now)

    for bad_rid in ("bad", "a_b", "-1_5", "-68859909_0"):
        with pytest.raises(daily_wall.MiloviDailyWallBlocked):
            daily_wall._parse_clip_remote_id(bad_rid)

    # Schedule file validation branches
    sched_path = tmp_path / "sched.json"
    writer = FakeWriter()
    slots = daily_wall.load_or_create_daily_schedule(sched_path, writer=writer, now=now)  # type: ignore[arg-type]
    assert len(slots) == 12
    base_sched: dict[str, Any] = json.loads(sched_path.read_text(encoding="utf-8"))

    for patch, match in [
        ({"schema_name": "wrong"}, "Unexpected Milovi daily wall schedule schema"),
        ({"project_key": "wrong"}, "project identity differs"),
        ({"community_id": 1}, "VK identity differs"),
        ({"timezone": "UTC"}, "timezone differs"),
        ({"wall_time": "10:00"}, "clock time differs"),
        ({"source_ids": ["x"]}, "allowlist/order differs"),
        ({"slots": {}}, "slots differ"),
        ({"slots": {**base_sched["slots"], ROLL_OUT_IDS[0]: 123}}, "slot is invalid"),
        ({"slots": {**base_sched["slots"], ROLL_OUT_IDS[0]: "not-iso"}}, "slot is invalid"),
        (
            {"slots": {**base_sched["slots"], ROLL_OUT_IDS[1]: base_sched["slots"][ROLL_OUT_IDS[0]]}},
            "more than one rollout post on a day",
        ),
    ]:
        with pytest.raises(daily_wall.MiloviDailyWallBlocked, match=match):
            daily_wall._validate_schedule_payload({**base_sched, **patch})

    sched_path.write_text("{broken", encoding="utf-8")
    with pytest.raises(daily_wall.MiloviDailyWallBlocked, match="unreadable"):
        daily_wall.load_or_create_daily_schedule(sched_path, writer=writer, now=now)  # type: ignore[arg-type]
    sched_path.write_text("[]", encoding="utf-8")
    with pytest.raises(daily_wall.MiloviDailyWallBlocked, match="not a JSON object"):
        daily_wall.load_or_create_daily_schedule(sched_path, writer=writer, now=now)  # type: ignore[arg-type]

    # ensure_postponed_wall_post conflict branches
    pub_at = slots[ROLL_OUT_IDS[0]]
    with pytest.raises(daily_wall.MiloviDailyWallBlocked, match="outside Issue #323 allowlist"):
        daily_wall.ensure_postponed_wall_post(
            writer=writer,  # type: ignore[arg-type]
            asset=_asset("NotAllowed1"),
            clip_remote_id="-68859909_10",
            publish_at=pub_at,
        )

    dup_writer = FakeWriter(
        [
            _post(
                remote_id="-68859909_1",
                surface=VkWallSurface.POSTPONED,
                publish_at=pub_at,
                attachment="video-68859909_10",
            ),
            _post(
                remote_id="-68859909_2",
                surface=VkWallSurface.POSTPONED,
                publish_at=pub_at,
                attachment="video-68859909_10",
            ),
        ]
    )
    with pytest.raises(daily_wall.MiloviDailyWallBlocked, match="multiple wall posts"):
        daily_wall.ensure_postponed_wall_post(
            writer=dup_writer,  # type: ignore[arg-type]
            asset=_asset(),
            clip_remote_id="-68859909_10",
            publish_at=pub_at,
        )

    pub_writer = FakeWriter(
        [
            _post(
                remote_id="-68859909_1",
                surface=VkWallSurface.PUBLISHED,
                publish_at=pub_at,
                attachment="video-68859909_10",
            )
        ]
    )
    with pytest.raises(daily_wall.MiloviDailyWallBlocked, match="published wall"):
        daily_wall.ensure_postponed_wall_post(
            writer=pub_writer,  # type: ignore[arg-type]
            asset=_asset(),
            clip_remote_id="-68859909_10",
            publish_at=pub_at,
        )
