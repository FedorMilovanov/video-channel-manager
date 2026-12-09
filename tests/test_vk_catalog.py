from __future__ import annotations

from copy import deepcopy

import pytest

from video_channel_manager.domain.enums import ChannelKind, CollectionKind, PlatformName
from video_channel_manager.domain.models import (
    ChannelRecord,
    CollectionMembership,
    CollectionRecord,
    RemoteRef,
    VideoRecord,
)
from video_channel_manager.exchange.audit_package import AuditPackage
from video_channel_manager.platforms.vk.catalog import (
    build_vk_catalog_plan,
    calculate_vk_catalog_plan_sha256,
    target_video_ids_sha256,
    validate_vk_catalog_plan,
)


def _ref(platform: PlatformName, channel_id: str, remote_id: str) -> RemoteRef:
    return RemoteRef(platform=platform, channel_id=channel_id, remote_id=remote_id)


def _video(
    platform: PlatformName,
    channel_id: str,
    remote_id: str,
    title: str,
    description: str,
    duration: int = 240,
) -> VideoRecord:
    return VideoRecord(
        ref=_ref(platform, channel_id, remote_id),
        title=title,
        description=description,
        duration_seconds=duration,
        privacy_status="public",
        revision=f"sha256:{remote_id}",
    )


def _audit(
    platform: PlatformName,
    channel_id: str,
    videos: list[VideoRecord],
    *,
    collection_id: str | None = None,
    collection_title: str | None = None,
    member_ids: list[str] | None = None,
) -> AuditPackage:
    kind = ChannelKind.VIDEO_CHANNEL if platform == PlatformName.YOUTUBE else ChannelKind.COMMUNITY
    collections: list[CollectionRecord] = []
    memberships: list[CollectionMembership] = []
    if collection_id and collection_title:
        collection_kind = CollectionKind.PLAYLIST if platform == PlatformName.YOUTUBE else CollectionKind.VIDEO_ALBUM
        collection_ref = _ref(platform, channel_id, collection_id)
        collections.append(
            CollectionRecord(
                ref=collection_ref,
                title=collection_title,
                kind=collection_kind,
                revision=f"sha256:{collection_id}",
            )
        )
        for position, video_id in enumerate(member_ids or []):
            memberships.append(
                CollectionMembership(
                    collection_ref=collection_ref,
                    video_ref=_ref(platform, channel_id, video_id),
                    position=position,
                )
            )
    return AuditPackage(
        channel=ChannelRecord(
            ref=_ref(platform, channel_id, channel_id),
            title=channel_id,
            kind=kind,
        ),
        videos=videos,
        collections=collections,
        memberships=memberships,
    )


def test_catalog_plan_builds_only_explicitly_approved_album_and_placement() -> None:
    source = _audit(
        PlatformName.YOUTUBE,
        "youtube-channel",
        [_video(PlatformName.YOUTUBE, "youtube-channel", "yt-1", "Берёза — Сергей Есенин", "О стихотворении.")],
        collection_id="playlist-esenin",
        collection_title="Сергей Есенин",
        member_ids=["yt-1"],
    )
    target = _audit(
        PlatformName.VK,
        "235216998",
        [_video(PlatformName.VK, "235216998", "-235216998_1", "Береза — Сергей Есенин", "Старое описание")],
    )

    plan = build_vk_catalog_plan(
        source,
        target,
        reviewed_mappings={"yt-1": "-235216998_1"},
        approved_collection_creates={"playlist-esenin"},
    )

    assert plan["schema_version"] == 3
    assert plan["project_key"] == "legendary-poet"
    assert plan["summary"] == {
        "resolved_video_mappings": 1,
        "resolved_collection_mappings": 0,
        "albums_to_create": 1,
        "collection_conflicts": 0,
        "placements_to_add": 1,
        "video_texts_to_update": 1,
        "review_only": 0,
        "total_operations": 3,
    }
    assert plan["approved_collection_creates"] == ["playlist-esenin"]
    assert plan["album_operations"][0]["title"] == "Сергей Есенин"
    assert plan["placement_operations"][0]["target_video_id"] == "-235216998_1"
    assert plan["album_operations"][0]["catalog_identity_digest"] == plan["catalog_identity_sha256"]
    assert plan["placement_operations"][0]["catalog_identity_digest"] == plan["catalog_identity_sha256"]
    assert plan["text_operations"][0]["project_key"] == "legendary-poet"
    assert plan["text_operations"][0]["after_title"].endswith("⚡")
    assert plan["text_operations"][0]["after_description"].count("https://thelegendarypoet.ru/") == 1
    assert "gospod-bog.ru" not in plan["text_operations"][0]["after_description"]
    assert plan["target_video_ids_sha256"] == target_video_ids_sha256(target)
    validate_vk_catalog_plan(plan)


def test_unapproved_collection_creation_produces_no_album_or_placement() -> None:
    source = _audit(
        PlatformName.YOUTUBE,
        "youtube-channel",
        [_video(PlatformName.YOUTUBE, "youtube-channel", "yt-1", "Берёза — Сергей Есенин", "О стихотворении.")],
        collection_id="playlist-esenin",
        collection_title="Сергей Есенин",
        member_ids=["yt-1"],
    )
    target = _audit(
        PlatformName.VK,
        "235216998",
        [_video(PlatformName.VK, "235216998", "-235216998_1", "Береза — Сергей Есенин", "Старое описание")],
    )

    plan = build_vk_catalog_plan(source, target)

    assert plan["album_operations"] == []
    assert plan["placement_operations"] == []
    assert plan["summary"]["collection_conflicts"] == 1
    assert any(
        item["kind"] == "collection_identity_conflict" and item["reason"] == "creation_not_approved"
        for item in plan["review_only"]
    )


def test_lord_god_catalog_never_receives_poet_branding() -> None:
    source_channel = "UCeSJsC6go2c9pdJCuUI1BYA"
    source = _audit(
        PlatformName.YOUTUBE,
        source_channel,
        [_video(PlatformName.YOUTUBE, source_channel, "yt-1", "Послание к Римлянам", "Разбор текста.")],
    )
    target = _audit(
        PlatformName.VK,
        "60805374",
        [_video(PlatformName.VK, "60805374", "-60805374_1", "Старый заголовок", "Старое описание")],
    )

    plan = build_vk_catalog_plan(source, target, reviewed_mappings={"yt-1": "-60805374_1"})
    operation = plan["text_operations"][0]

    assert plan["project_key"] == "lord-god-strength"
    assert operation["project_key"] == "lord-god-strength"
    assert operation["after_title"] == "Послание к Римлянам"
    assert "https://gospod-bog.ru/" in operation["after_description"]
    assert "The Legendary Poet" not in operation["after_description"]
    assert "thelegendarypoet.ru" not in operation["after_description"]
    assert not operation["after_title"].endswith("⚡")


def test_catalog_plan_rejects_cross_project_provider_targets() -> None:
    source_channel = "UC-78ys2S3cQ3lpqgXfo-SvQ"
    source = _audit(
        PlatformName.YOUTUBE,
        source_channel,
        [_video(PlatformName.YOUTUBE, source_channel, "yt-1", "Поэтический материал", "Описание")],
    )
    target = _audit(
        PlatformName.VK,
        "60805374",
        [_video(PlatformName.VK, "60805374", "-60805374_1", "Старое", "Старое")],
    )

    with pytest.raises(ValueError, match="unknown or conflicting"):
        build_vk_catalog_plan(source, target, reviewed_mappings={"yt-1": "-60805374_1"})


def test_catalog_plan_rejects_unknown_project_identity() -> None:
    source = _audit(
        PlatformName.YOUTUBE,
        "unknown-youtube-channel",
        [_video(PlatformName.YOUTUBE, "unknown-youtube-channel", "yt-1", "Материал", "Описание")],
    )
    target = _audit(
        PlatformName.VK,
        "999999999",
        [_video(PlatformName.VK, "999999999", "-999999999_1", "Старое", "Старое")],
    )

    with pytest.raises(ValueError, match="unknown or conflicting"):
        build_vk_catalog_plan(source, target, reviewed_mappings={"yt-1": "-999999999_1"})


def test_catalog_plan_preserves_reviewed_existing_album_and_membership() -> None:
    source = _audit(
        PlatformName.YOUTUBE,
        "youtube-channel",
        [_video(PlatformName.YOUTUBE, "youtube-channel", "yt-1", "Берёза — Сергей Есенин", "О стихотворении.")],
        collection_id="playlist-esenin",
        collection_title="Сергей Есенин",
        member_ids=["yt-1"],
    )
    target = _audit(
        PlatformName.VK,
        "235216998",
        [_video(PlatformName.VK, "235216998", "-235216998_1", "Береза — Сергей Есенин", "Старое описание")],
        collection_id="77",
        collection_title="Сергей Есенин",
        member_ids=["-235216998_1"],
    )

    plan = build_vk_catalog_plan(
        source,
        target,
        reviewed_mappings={"yt-1": "-235216998_1"},
        reviewed_collection_mappings={"playlist-esenin": "77"},
    )

    assert plan["reviewed_collection_mappings"] == {"playlist-esenin": "77"}
    assert plan["album_operations"] == []
    assert plan["placement_operations"] == []
    assert plan["summary"]["resolved_collection_mappings"] == 1
    assert plan["summary"]["collection_conflicts"] == 0
    assert plan["summary"]["video_texts_to_update"] == 1


def test_same_title_album_without_reviewed_id_is_conflict_not_authority() -> None:
    source = _audit(
        PlatformName.YOUTUBE,
        "youtube-channel",
        [_video(PlatformName.YOUTUBE, "youtube-channel", "yt-1", "Берёза — Сергей Есенин", "Описание")],
        collection_id="playlist-esenin",
        collection_title="Сергей Есенин",
        member_ids=["yt-1"],
    )
    target = _audit(
        PlatformName.VK,
        "235216998",
        [_video(PlatformName.VK, "235216998", "-235216998_1", "Береза — Сергей Есенин", "Старое")],
        collection_id="77",
        collection_title="Сергей Есенин",
        member_ids=[],
    )

    plan = build_vk_catalog_plan(source, target)

    assert plan["album_operations"] == []
    assert plan["placement_operations"] == []
    assert any(
        item["kind"] == "collection_identity_conflict"
        and item["reason"] == "unreviewed_existing_candidate"
        and item["candidate_target_collection_ids"] == ["77"]
        for item in plan["review_only"]
    )


def test_reviewed_renamed_album_remains_exact_target() -> None:
    source = _audit(
        PlatformName.YOUTUBE,
        "youtube-channel",
        [_video(PlatformName.YOUTUBE, "youtube-channel", "yt-1", "Берёза — Сергей Есенин", "Описание")],
        collection_id="playlist-esenin",
        collection_title="Сергей Есенин",
        member_ids=["yt-1"],
    )
    target = _audit(
        PlatformName.VK,
        "235216998",
        [_video(PlatformName.VK, "235216998", "-235216998_1", "Береза — Сергей Есенин", "Старое")],
        collection_id="77",
        collection_title="Есенин — архив",
        member_ids=[],
    )

    plan = build_vk_catalog_plan(
        source,
        target,
        reviewed_mappings={"yt-1": "-235216998_1"},
        reviewed_collection_mappings={"playlist-esenin": "77"},
    )

    assert plan["album_operations"] == []
    assert plan["placement_operations"][0]["target_collection_id"] == "77"
    assert any(item["kind"] == "reviewed_collection_title_drift" for item in plan["review_only"])


def test_reviewed_mapping_resolves_ambiguous_matches() -> None:
    source = _audit(
        PlatformName.YOUTUBE,
        "youtube-channel",
        [
            _video(PlatformName.YOUTUBE, "youtube-channel", "yt-a", "Одинаковое название", "Первое"),
            _video(PlatformName.YOUTUBE, "youtube-channel", "yt-b", "Одинаковое название", "Второе"),
        ],
    )
    target = _audit(
        PlatformName.VK,
        "235216998",
        [
            _video(PlatformName.VK, "235216998", "-235216998_1", "Одинаковое название", "Старое 1"),
            _video(PlatformName.VK, "235216998", "-235216998_2", "Одинаковое название", "Старое 2"),
        ],
    )

    plan = build_vk_catalog_plan(
        source,
        target,
        reviewed_mappings={"yt-a": "-235216998_1", "yt-b": "-235216998_2"},
    )

    assert plan["resolved_video_mappings"] == {
        "yt-a": "-235216998_1",
        "yt-b": "-235216998_2",
    }
    assert plan["review_only"] == []


def test_catalog_plan_rejects_catalog_identity_tampering() -> None:
    source = _audit(
        PlatformName.YOUTUBE,
        "youtube-channel",
        [_video(PlatformName.YOUTUBE, "youtube-channel", "yt-1", "Берёза — Сергей Есенин", "Описание")],
        collection_id="playlist-esenin",
        collection_title="Сергей Есенин",
        member_ids=["yt-1"],
    )
    target = _audit(
        PlatformName.VK,
        "235216998",
        [_video(PlatformName.VK, "235216998", "-235216998_1", "Береза — Сергей Есенин", "Старое")],
    )
    plan = build_vk_catalog_plan(
        source,
        target,
        reviewed_mappings={"yt-1": "-235216998_1"},
        approved_collection_creates={"playlist-esenin"},
    )
    tampered = deepcopy(plan)
    tampered["catalog_identity"]["decisions"][0]["decision"] = "conflict"
    tampered["plan_sha256"] = calculate_vk_catalog_plan_sha256(tampered)

    with pytest.raises(ValueError, match="digest"):
        validate_vk_catalog_plan(tampered)


def test_catalog_plan_rejects_text_tampering() -> None:
    source = _audit(
        PlatformName.YOUTUBE,
        "youtube-channel",
        [_video(PlatformName.YOUTUBE, "youtube-channel", "yt-1", "Берёза — Сергей Есенин", "Описание")],
    )
    target = _audit(
        PlatformName.VK,
        "235216998",
        [_video(PlatformName.VK, "235216998", "-235216998_1", "Береза — Сергей Есенин", "Старое")],
    )
    plan = build_vk_catalog_plan(source, target, reviewed_mappings={"yt-1": "-235216998_1"})
    tampered = deepcopy(plan)
    tampered["text_operations"][0]["after_description"] += " Подмена"

    with pytest.raises(ValueError, match="self-digest"):
        validate_vk_catalog_plan(tampered)

    tampered["plan_sha256"] = calculate_vk_catalog_plan_sha256(tampered)
    with pytest.raises(ValueError, match="Text hash mismatch"):
        validate_vk_catalog_plan(tampered)


@pytest.mark.parametrize("duration", [None, 240])
def test_same_title_distinct_recordings_are_review_candidates_not_mutation_authority(duration):
    from video_channel_manager.application.cross_platform import compare_audit_packages

    source = _audit(
        PlatformName.YOUTUBE,
        "youtube-channel",
        [_video(PlatformName.YOUTUBE, "youtube-channel", "yt-1", "Same work", "Studio recording A")],
        collection_id="playlist-esenin",
        collection_title="Album",
        member_ids=["yt-1"],
    )
    target = _audit(
        PlatformName.VK,
        "235216998",
        [
            _video(PlatformName.VK, "235216998", "-235216998_1", "Same work", "Concert recording B").model_copy(
                update={"duration_seconds": duration}
            )
        ],
        collection_id="77",
        collection_title="Album",
    )
    comparison = compare_audit_packages(source, target, reviewed_collection_mapping={"playlist-esenin": "77"})
    assert len(comparison.candidate_matches) == 1
    assert comparison.confirmed_video_mapping == {}
    assert comparison.missing_on_target == []
    assert comparison.unresolved_source_count == 1
    assert comparison.collection_gaps[0].unmapped_source_video_ids == ["yt-1"]
    assert comparison.collection_gaps[0].missing_target_video_ids == []
    plan = build_vk_catalog_plan(source, target, reviewed_collection_mappings={"playlist-esenin": "77"})
    assert plan["resolved_video_mappings"] == {}
    assert not plan["placement_operations"] and not plan["text_operations"]
    assert any(item["kind"] == "unconfirmed_video_identity" for item in plan["review_only"])

    renamed = target.model_copy(update={"videos": [target.videos[0].model_copy(update={"title": "Renamed original"})]})
    reviewed = build_vk_catalog_plan(
        source,
        renamed,
        reviewed_mappings={"yt-1": "-235216998_1"},
        reviewed_collection_mappings={"playlist-esenin": "77"},
    )
    assert len(reviewed["placement_operations"]) == len(reviewed["text_operations"]) == 1
    tampered = deepcopy(reviewed)
    tampered["reviewed_mappings"] = {}
    tampered["plan_sha256"] = calculate_vk_catalog_plan_sha256(tampered)
    with pytest.raises(ValueError, match="exact reviewed identities"):
        validate_vk_catalog_plan(tampered)
    tampered = deepcopy(reviewed)
    tampered["text_operations"][0]["source_video_id"] = "unreviewed"
    tampered["plan_sha256"] = calculate_vk_catalog_plan_sha256(tampered)
    with pytest.raises(ValueError, match="exact reviewed video identity"):
        validate_vk_catalog_plan(tampered)


def test_legacy_plan_membership_evidence_cannot_be_rehashed_into_reviewed_authority():
    source = _audit(
        PlatformName.YOUTUBE,
        "youtube-channel",
        [_video(PlatformName.YOUTUBE, "youtube-channel", "yt-1", "Song", "Studio")],
        collection_id="playlist-esenin",
        collection_title="Album",
        member_ids=["yt-1"],
    )
    target = _audit(
        PlatformName.VK,
        "235216998",
        [_video(PlatformName.VK, "235216998", "-235216998_1", "Song", "Concert")],
    )
    reviewed = build_vk_catalog_plan(
        source, target, reviewed_mappings={"yt-1": "-235216998_1"}, approved_collection_creates={"playlist-esenin"}
    )
    old = deepcopy(reviewed)
    old["reviewed_mappings"] = old["resolved_video_mappings"] = {}
    old["plan_sha256"] = calculate_vk_catalog_plan_sha256(old)
    with pytest.raises(ValueError, match="membership evidence differs"):
        validate_vk_catalog_plan(old)
