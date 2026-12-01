from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from video_channel_manager.domain.enums import ChannelKind, PlatformName
from video_channel_manager.domain.models import ChannelRecord, RemoteRef, VideoRecord
from video_channel_manager.exchange.audit_package import AuditPackage
from video_channel_manager.platforms.vk.models import VkAccessToken
from video_channel_manager.platforms.vk.store import VkTokenStore
from video_channel_manager.platforms.vk.wall import (
    VkWallRecoveryRequired,
    VkWallWriter,
    build_vk_wall_post_plan,
    calculate_vk_wall_plan_sha256,
    render_vk_wall_post,
    validate_vk_wall_post_plan,
)
from video_channel_manager.platforms.vk.writer import VkWriteError

COMMUNITY_ID = 235216998
OWNER_ID = -COMMUNITY_ID
VIDEO_ID = 456239142
NOW = datetime(2026, 8, 4, 2, 0, tzinfo=UTC)
PUBLISH_AT = NOW + timedelta(hours=12)
PUBLISH_DATE = int(PUBLISH_AT.timestamp())


def _audit() -> AuditPackage:
    channel_id = str(COMMUNITY_ID)
    video_remote_id = f"{OWNER_ID}_{VIDEO_ID}"
    return AuditPackage(
        channel=ChannelRecord(
            ref=RemoteRef(platform=PlatformName.VK, channel_id=channel_id, remote_id=channel_id),
            title="The Legendary Poet",
            kind=ChannelKind.COMMUNITY,
        ),
        videos=[
            VideoRecord(
                ref=RemoteRef(platform=PlatformName.VK, channel_id=channel_id, remote_id=video_remote_id),
                title="О, Русь моя! Жена моя! ⚡ На поле Куликовом",
                description="Описание\n\n🌐 https://thelegendarypoet.ru/",
                duration_seconds=300,
                privacy_status="public",
                revision="sha256:video",
            )
        ],
    )


def _writer(tmp_path: Path, transport: httpx.MockTransport) -> VkWallWriter:
    store = VkTokenStore(tmp_path)
    store.save_token("synthetic-vk-wall", VkAccessToken(access_token="secret", scopes=["video", "groups", "wall"]))
    return VkWallWriter(
        token_store=store,
        account_alias="synthetic-vk-wall",
        http_client=httpx.Client(transport=transport),
        api_base_url="https://api.example/method",
    )


def _video_post(
    post_id: int,
    *,
    text: str,
    date: int = PUBLISH_DATE,
    video_id: int = VIDEO_ID,
) -> dict[str, object]:
    return {
        "owner_id": OWNER_ID,
        "id": post_id,
        "date": date,
        "text": text,
        "attachments": [
            {
                "type": "video",
                "video": {"owner_id": OWNER_ID, "id": video_id},
            }
        ],
    }


def _surface_filter(request: httpx.Request) -> str:
    return parse_qs(request.content.decode("utf-8"))["filter"][0]


def test_render_wall_post_accepts_underscores_inside_source_urls() -> None:
    message = render_vk_wall_post(
        project_key="legendary-poet",
        headline="На поле Куликовом ⚡ Александр Блок",
        lead="Пять частей одного цикла.",
        paragraphs=["Историческая память становится разговором о настоящем."],
        source_links=[
            (
                "Текст",
                "https://ru.wikisource.org/wiki/На_поле_Куликовом_(Блок)",
            )
        ],
        hashtags=["АлександрБлок", "Русская Поэзия"],
    )

    assert "На_поле_Куликовом" in message
    assert message.count("thelegendarypoet.ru") == 1
    assert "#РусскаяПоэзия" in message


def test_render_wall_post_requires_registered_project() -> None:
    with pytest.raises(ValueError, match="registered project_key"):
        render_vk_wall_post(
            project_key="unknown",
            headline="Заголовок",
            lead="Лид",
            paragraphs=[],
            source_links=[],
        )


def test_build_wall_plan_is_project_bound_postponed_and_self_validating() -> None:
    message = (
        "На поле Куликовом ⚡ Александр Блок\n\n"
        "Пять частей одного цикла.\n\n"
        "🌐 Проект: https://thelegendarypoet.ru/\n\n"
        "Источник: https://ru.wikisource.org/wiki/На_поле_Куликовом_(Блок)"
    )
    plan = build_vk_wall_post_plan(
        _audit(),
        video_remote_id=f"{OWNER_ID}_{VIDEO_ID}",
        message=message,
        source_links=[
            {
                "label": "Текст цикла",
                "kind": "primary_text",
                "url": "https://ru.wikisource.org/wiki/На_поле_Куликовом_(Блок)",
            }
        ],
        publish_at=PUBLISH_AT,
        now=NOW,
    )

    assert plan["project_key"] == "legendary-poet"
    assert plan["target_owner_id"] == OWNER_ID
    assert plan["attachment"] == f"video{OWNER_ID}_{VIDEO_ID}"
    assert plan["publication_mode"] == "postponed"
    assert plan["immediate_publication_authorized"] is False
    assert plan["publish_date"] == PUBLISH_DATE
    assert plan["guid"].startswith("vcm-")
    validate_vk_wall_post_plan(plan)

    tampered = deepcopy(plan)
    tampered["message"] += " Подмена"
    with pytest.raises(ValueError, match="hash mismatch"):
        validate_vk_wall_post_plan(tampered)

    tampered = deepcopy(plan)
    tampered["immediate_publication_authorized"] = True
    tampered["plan_sha256"] = calculate_vk_wall_plan_sha256(tampered)
    with pytest.raises(ValueError, match="not authorized"):
        validate_vk_wall_post_plan(tampered)

    tampered = deepcopy(plan)
    tampered["publish_date"] += 60
    tampered["plan_sha256"] = calculate_vk_wall_plan_sha256(tampered)
    with pytest.raises(ValueError, match="guid"):
        validate_vk_wall_post_plan(tampered)


def test_wall_probe_reads_exactly_one_published_item(tmp_path: Path) -> None:
    calls: list[tuple[str, str]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/wall.get")
        form = parse_qs(request.content.decode("utf-8"))
        calls.append((form["filter"][0], form["count"][0]))
        return httpx.Response(
            200,
            json={
                "response": {
                    "count": 250,
                    "items": [_video_post(101, text="Published head")],
                }
            },
        )

    writer = _writer(tmp_path, httpx.MockTransport(respond))
    items, total = writer.probe_wall_get(community_id=COMMUNITY_ID)

    assert total == 250
    assert len(items) == 1
    assert calls == [("owner", "1")]


def test_upload_wall_guard_reads_exactly_one_head_page_per_surface(tmp_path: Path) -> None:
    calls: list[tuple[str, str]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/wall.get")
        form = parse_qs(request.content.decode("utf-8"))
        surface = form["filter"][0]
        calls.append((surface, form["count"][0]))
        if surface == "owner":
            return httpx.Response(
                200,
                json={
                    "response": {
                        "count": 250,
                        "items": [_video_post(101, text="Published head")],
                    }
                },
            )
        return httpx.Response(
            200,
            json={
                "response": {
                    "count": 12,
                    "items": [_video_post(202, text="Postponed head")],
                }
            },
        )

    writer = _writer(tmp_path, httpx.MockTransport(respond))
    guard = writer.capture_upload_wall_guard(
        community_id=COMMUNITY_ID,
        head_limit=25,
    )

    assert guard.community_id == COMMUNITY_ID
    assert guard.head_limit == 25
    assert guard.published_total == 250
    assert guard.postponed_total == 12
    assert [post.post_id for post in guard.published_posts] == [101]
    assert [post.post_id for post in guard.postponed_posts] == [202]
    assert calls == [("owner", "25"), ("postponed", "25")]
    assert guard.guard_sha256.startswith("sha256:")


def test_wall_writer_posts_once_to_postponed_and_reconciles_exact_delta(tmp_path: Path) -> None:
    calls: list[str] = []
    message = "На поле Куликовом\n\nhttps://thelegendarypoet.ru/"
    wall_get_calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal wall_get_calls
        calls.append(request.url.path)
        if request.url.path.endswith("/wall.get"):
            wall_get_calls += 1
            surface = _surface_filter(request)
            if wall_get_calls <= 2:
                return httpx.Response(200, json={"response": {"count": 0, "items": []}})
            if surface == "owner":
                return httpx.Response(200, json={"response": {"count": 0, "items": []}})
            return httpx.Response(
                200,
                json={"response": {"count": 1, "items": [_video_post(77, text=message)]}},
            )
        if request.url.path.endswith("/wall.post"):
            form = parse_qs(request.content.decode("utf-8"))
            assert form["from_group"] == ["1"]
            assert form["attachments"] == [f"video{OWNER_ID}_{VIDEO_ID}"]
            assert form["publish_date"] == [str(PUBLISH_DATE)]
            assert form["guid"] == ["vcm-test"]
            return httpx.Response(200, json={"response": {"post_id": 77}})
        raise AssertionError(request.url)

    writer = _writer(tmp_path, httpx.MockTransport(respond))
    result = writer.post_video(
        community_id=COMMUNITY_ID,
        video_owner_id=OWNER_ID,
        video_id=VIDEO_ID,
        message=message,
        guid="vcm-test",
        publish_at=PUBLISH_AT,
        now=NOW,
    )

    assert result.remote_id == f"{OWNER_ID}_77"
    assert result.publish_date == PUBLISH_DATE
    assert result.before_snapshot_sha256.startswith("sha256:")
    assert result.after_snapshot_sha256.startswith("sha256:")
    assert calls == [
        "/method/wall.get",
        "/method/wall.get",
        "/method/wall.post",
        "/method/wall.get",
        "/method/wall.get",
    ]


def test_wall_writer_blocks_existing_video_on_postponed_surface(tmp_path: Path) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/wall.get")
        if _surface_filter(request) == "owner":
            return httpx.Response(200, json={"response": {"count": 0, "items": []}})
        return httpx.Response(
            200,
            json={"response": {"count": 1, "items": [_video_post(12, text="Старый пост")]}},
        )

    writer = _writer(tmp_path, httpx.MockTransport(respond))
    with pytest.raises(VkWriteError, match="published/postponed"):
        writer.post_video(
            community_id=COMMUNITY_ID,
            video_owner_id=OWNER_ID,
            video_id=VIDEO_ID,
            message="Пост",
            guid="vcm-test",
            publish_at=PUBLISH_AT,
            now=NOW,
        )


def test_wall_writer_blocks_schedule_slot_collision(tmp_path: Path) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/wall.get")
        if _surface_filter(request) == "owner":
            return httpx.Response(200, json={"response": {"count": 0, "items": []}})
        return httpx.Response(
            200,
            json={
                "response": {
                    "count": 1,
                    "items": [_video_post(13, text="Другой пост", video_id=VIDEO_ID + 1)],
                }
            },
        )

    writer = _writer(tmp_path, httpx.MockTransport(respond))
    with pytest.raises(VkWriteError, match="schedule slot"):
        writer.post_video(
            community_id=COMMUNITY_ID,
            video_owner_id=OWNER_ID,
            video_id=VIDEO_ID,
            message="Пост",
            guid="vcm-test",
            publish_at=PUBLISH_AT,
            now=NOW,
        )


def test_wall_post_does_not_retry_ambiguous_failure_and_stays_unknown(tmp_path: Path) -> None:
    wall_post_calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal wall_post_calls
        if request.url.path.endswith("/wall.get"):
            return httpx.Response(200, json={"response": {"count": 0, "items": []}})
        if request.url.path.endswith("/wall.post"):
            wall_post_calls += 1
            return httpx.Response(503, text="ambiguous")
        raise AssertionError(request.url)

    writer = _writer(tmp_path, httpx.MockTransport(respond))
    with pytest.raises(VkWallRecoveryRequired, match="exactly one postponed"):
        writer.post_video(
            community_id=COMMUNITY_ID,
            video_owner_id=OWNER_ID,
            video_id=VIDEO_ID,
            message="Пост",
            guid="vcm-test",
            publish_at=PUBLISH_AT,
            now=NOW,
        )

    assert wall_post_calls == 1


def test_ambiguous_wall_response_can_reconcile_exact_post_without_replay(tmp_path: Path) -> None:
    wall_post_calls = 0
    wall_get_calls = 0
    message = "Пост"

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal wall_post_calls, wall_get_calls
        if request.url.path.endswith("/wall.get"):
            wall_get_calls += 1
            surface = _surface_filter(request)
            if wall_get_calls <= 2 or surface == "owner":
                return httpx.Response(200, json={"response": {"count": 0, "items": []}})
            return httpx.Response(
                200,
                json={"response": {"count": 1, "items": [_video_post(88, text=message)]}},
            )
        if request.url.path.endswith("/wall.post"):
            wall_post_calls += 1
            return httpx.Response(503, text="response lost after acceptance")
        raise AssertionError(request.url)

    writer = _writer(tmp_path, httpx.MockTransport(respond))
    result = writer.post_video(
        community_id=COMMUNITY_ID,
        video_owner_id=OWNER_ID,
        video_id=VIDEO_ID,
        message=message,
        guid="vcm-test",
        publish_at=PUBLISH_AT,
        now=NOW,
    )

    assert result.remote_id == f"{OWNER_ID}_88"
    assert wall_post_calls == 1


def test_incomplete_wall_surface_blocks_before_mutation(tmp_path: Path) -> None:
    wall_post_calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal wall_post_calls
        if request.url.path.endswith("/wall.get"):
            return httpx.Response(
                200,
                json={
                    "response": {
                        "count": 2,
                        "items": [_video_post(90, text="Нерелевантно", video_id=VIDEO_ID + 1)],
                    }
                },
            )
        if request.url.path.endswith("/wall.post"):
            wall_post_calls += 1
        raise AssertionError(request.url)

    writer = _writer(tmp_path, httpx.MockTransport(respond))
    with pytest.raises(VkWriteError, match="preflight snapshot is incomplete"):
        writer.post_video(
            community_id=COMMUNITY_ID,
            video_owner_id=OWNER_ID,
            video_id=VIDEO_ID,
            message="Пост",
            guid="vcm-test",
            publish_at=PUBLISH_AT,
            now=NOW,
            max_posts_per_surface=1,
        )

    assert wall_post_calls == 0


def test_wall_plan_validation_and_upload_head_guards(tmp_path: Path) -> None:
    from copy import deepcopy
    from video_channel_manager.domain.enums import ChannelKind, PlatformName
    from video_channel_manager.domain.models import ChannelRecord, RemoteRef, VideoRecord
    from video_channel_manager.exchange.audit_package import AuditPackage
    from video_channel_manager.platforms.vk.wall import build_vk_wall_post_plan, validate_vk_wall_post_plan
    from video_channel_manager.platforms.vk.wall_safety import VkWallSurface

    ch_ref = RemoteRef(platform=PlatformName.VK, channel_id=str(COMMUNITY_ID), remote_id=str(OWNER_ID))
    vid_ref = RemoteRef(platform=PlatformName.VK, channel_id=str(COMMUNITY_ID), remote_id=f"{OWNER_ID}_{VIDEO_ID}")
    target = AuditPackage(
        channel=ChannelRecord(ref=ch_ref, title="Poet", kind=ChannelKind.VIDEO_CHANNEL),
        videos=[VideoRecord(ref=vid_ref, title="Poem", description="Desc", revision="sha256:r")],
    )
    plan = build_vk_wall_post_plan(
        target,
        project_key="legendary-poet",
        video_remote_id=f"{OWNER_ID}_{VIDEO_ID}",
        message="Обычный текст поста без разметки.",
        source_links=[],
        publish_at=PUBLISH_AT,
        now=NOW,
    )
    validate_vk_wall_post_plan(plan)

    for patch, match in [
        ({"schema_name": "other"}, "Unsupported VK wall post plan schema"),
        ({"target_community_id": 0}, "positive exact integer"),
        ({"target_owner_id": 1}, "target owner is inconsistent"),
        ({"project_key": "lord-god-strength"}, "project/community identity is inconsistent"),
        ({"video_owner_id": -1}, "video identity is inconsistent"),
        ({"attachment": "video0_0"}, "attachment does not match"),
        ({"message_sha256": "sha256:" + "0" * 64}, "hash mismatch"),
        ({"publication_mode": "immediate"}, "postponed publication mode"),
        ({"immediate_publication_authorized": "no"}, "exact boolean"),
        ({"immediate_publication_authorized": True}, "not authorized"),
        ({"publish_date": 0}, "positive exact integer"),
        ({"guid": "bad"}, "guid is invalid"),
        ({"guid": "vcm-0000000000000000000000000000"}, "guid does not match"),
        ({"plan_sha256": "sha256:" + "0" * 64}, "self-digest does not match"),
    ]:
        with pytest.raises(ValueError, match=match):
            validate_vk_wall_post_plan({**deepcopy(plan), **patch})

    # probe_wall_get + capture_upload_wall_guard + malformed responses
    writer = _writer(
        tmp_path,
        httpx.MockTransport(
            lambda _req: httpx.Response(200, json={"response": {"count": 1, "items": [_video_post(1, text="A")]}})
        ),
    )
    items, total = writer.probe_wall_get(community_id=COMMUNITY_ID)
    assert len(items) == 1 and total == 1
    guard = writer.capture_upload_wall_guard(community_id=COMMUNITY_ID, head_limit=10)
    assert guard.published_total == 1 and guard.postponed_total == 1

    with pytest.raises(ValueError, match="head_limit"):
        writer._read_upload_wall_head(community_id=0, surface=VkWallSurface.PUBLISHED, head_limit=10)

    # Helper, render, plan-builder, and upload-guard validation branches
    import video_channel_manager.platforms.vk.wall as wm

    with pytest.raises(ValueError, match=r"absolute http\(s\) URL"):
        wm._absolute_http_url("ftp://example.com", "site_url")
    for bad_rid in ("no-sep", "abc_123", "0_123", "-1_0"):
        with pytest.raises(ValueError, match="Invalid VK video remote ID"):
            wm._parse_video_remote_id(bad_rid)
    with pytest.raises(ValueError, match="timezone-aware"):
        wm._aware_utc(datetime(2026, 8, 1, 12, 0), field="publish_at")
    with pytest.raises(ValueError, match="cannot be negative"):
        wm._future_publish_date(PUBLISH_AT, now=NOW, minimum_future_seconds=-1)
    with pytest.raises(ValueError, match="not safely in the future"):
        wm._future_publish_date(NOW, now=NOW, minimum_future_seconds=300)

    rendered = wm.render_vk_wall_post(
        project_key="legendary-poet",
        headline="Заголовок",
        lead="Подзаголовок",
        paragraphs=["Абзац первый."],
        source_links=[("Источник", "https://example.org/a"), ("Дубликат", "https://example.org/a")],
        hashtags=["#поэзия", "поэзия"],
    )
    assert "Первоисточники:" in rendered
    assert "#поэзия" in rendered
    with pytest.raises(ValueError, match="headline and lead cannot be blank"):
        wm.render_vk_wall_post(
            project_key="legendary-poet",
            headline="  ",
            lead="Подзаголовок",
            paragraphs=[],
            source_links=[],
        )

    for bad_resp, msg in (
        ({"response": "bad"}, "invalid upload-guard response"),
        ({"response": {"count": -1, "items": []}}, "invalid upload-guard total count"),
        ({"response": {"count": 1, "items": ["bad"]}}, "non-object upload-guard item"),
        (
            {"response": {"count": 2, "items": [{"owner_id": OWNER_ID}, {"owner_id": OWNER_ID}]}},
            "too many upload-guard",
        ),
        ({"response": {"count": 1, "items": [{"owner_id": -999}]}}, "from another owner"),
    ):
        w_bad = _writer(tmp_path, httpx.MockTransport(lambda _r, p=bad_resp: httpx.Response(200, json=p)))
        with pytest.raises(VkWriteError, match=msg):
            w_bad._read_upload_wall_head(community_id=COMMUNITY_ID, surface=VkWallSurface.PUBLISHED, head_limit=1)
