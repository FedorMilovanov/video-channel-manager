from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from video_channel_manager.platforms.http import HttpFailureKind
from video_channel_manager.platforms.vk import postponed_text_edit as pte
from video_channel_manager.platforms.vk.models import VkAccessToken
from video_channel_manager.platforms.vk.store import VkTokenStore
from video_channel_manager.platforms.vk.upload_lifecycle import (
    UploadStage,
    VkUploadReadiness,
)
from video_channel_manager.platforms.vk.writer import (
    VkUploadTicket,
    VkVideoWriter,
    VkWriteError,
    _provider_response_kind,
)
from video_channel_manager.wave_engine import vk_video_provider as vvp
from video_channel_manager.wave_engine.canonical import write_json_atomic
from video_channel_manager.wave_engine.engine import (
    OperationRejectedError,
)
from video_channel_manager.wave_engine.models import (
    MutationClass,
    ProjectBinding,
    WaveOperation,
    WaveOperationSpec,
)
from video_channel_manager.wave_engine.vk_lord_god_wall_provider import (
    LORD_GOD_ACCOUNT_ALIAS,
    LORD_GOD_WALL_OPERATION_KIND,
    LORD_GOD_WALL_POLICY_VERSION,
    LordGodWallError,
    LordGodWallWriter,
    parse_lord_god_wall_operation,
)


def _vk_writer(tmp_path: Path, handler: Any, *, scopes: list[str] | None = None) -> VkVideoWriter:
    store = VkTokenStore(tmp_path)
    store.save_token(
        "synthetic-vk",
        VkAccessToken(access_token="secret-tok", scopes=scopes if scopes is not None else ["video", "wall"]),
    )
    return VkVideoWriter(
        token_store=store,
        account_alias="synthetic-vk",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        api_base_url="https://api.example/method",
        max_attempts=1,
        sleep=lambda _s: None,
    )


def test_vk_writer_classifier_scopes_call_and_inventory_error_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # _provider_response_kind branches
    assert _provider_response_kind(httpx.Response(500)) is None
    assert _provider_response_kind(httpx.Response(200, content=b"not-json")) is None
    assert _provider_response_kind(httpx.Response(200, json=["arr"])) is None
    assert _provider_response_kind(httpx.Response(200, json={"response": 1})) is None
    assert _provider_response_kind(httpx.Response(200, json={"error": {"error_code": 9}})) is (
        HttpFailureKind.PROVIDER_FLOOD_CONTROL
    )
    assert _provider_response_kind(httpx.Response(200, json={"error": {"error_code": 6}})) is (
        HttpFailureKind.PROVIDER_TRANSIENT
    )
    assert _provider_response_kind(httpx.Response(200, json={"error": {"error_code": 100}})) is (
        HttpFailureKind.PROVIDER_ERROR
    )

    # Expired & community token guards
    expired_store = VkTokenStore(tmp_path / "exp")
    expired_store.save_token(
        "exp-alias",
        VkAccessToken(
            access_token="tok",
            scopes=["video"],
            expires_at=datetime.now(UTC) - timedelta(seconds=60),
        ),
    )
    exp_writer = VkVideoWriter(
        token_store=expired_store,
        account_alias="exp-alias",
        http_client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, request=r))),
    )
    with pytest.raises(VkWriteError, match="expired"):
        exp_writer.assert_token_scopes("video")

    comm_store = VkTokenStore(tmp_path / "comm")
    comm_store.save_token(
        "comm-alias",
        VkAccessToken(access_token="tok", token_type="community", scopes=["wall"]),
    )
    comm_writer = VkVideoWriter(
        token_store=comm_store,
        account_alias="comm-alias",
        http_client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, request=r))),
    )
    with pytest.raises(VkWriteError, match="user access token"):
        comm_writer.assert_token_scopes("wall")

    # _call payload validation errors
    mode = "http500"

    def respond(request: httpx.Request) -> httpx.Response:
        if mode == "http500":
            return httpx.Response(500, request=request)
        if mode == "bad_json":
            return httpx.Response(200, content=b"{broken", request=request)
        if mode == "non_obj":
            return httpx.Response(200, json=[1, 2], request=request)
        if mode == "no_resp":
            return httpx.Response(200, json={"other": 1}, request=request)
        return httpx.Response(200, json={"response": "bad"}, request=request)

    writer = _vk_writer(tmp_path / "w1", respond)
    with pytest.raises(VkWriteError, match="VK API HTTP 500"):
        writer._call("video.get")
    mode = "bad_json"
    with pytest.raises(VkWriteError, match="invalid JSON"):
        writer._call("video.get")
    mode = "non_obj"
    with pytest.raises(VkWriteError, match="non-object response"):
        writer._call("video.get")
    mode = "no_resp"
    with pytest.raises(VkWriteError, match="no 'response' field"):
        writer._call("video.get")
    mode = "bad_resp"
    with pytest.raises(VkWriteError, match="invalid album ID"):
        writer.create_album(community_id=10, title="Album")
    with pytest.raises(VkWriteError, match="non-list response"):
        writer.album_ids_for_video(community_id=10, owner_id=-10, video_id=1)

    with pytest.raises(ValueError, match="community_id must be positive"):
        writer.create_album(community_id=0, title="Album")
    with pytest.raises(ValueError, match="must be positive"):
        writer.album_ids_for_video(community_id=0, owner_id=-10, video_id=1)
    with pytest.raises(ValueError, match="must be positive"):
        writer.add_to_album(community_id=0, album_id=1, owner_id=-10, video_id=1)
    with pytest.raises(ValueError, match="must be positive"):
        writer.list_community_videos(community_id=0)
    with pytest.raises(ValueError, match="community_id must be positive"):
        writer.begin_upload(community_id=0, title="T", description="D")
    with pytest.raises(ValueError, match="title cannot be blank"):
        writer.begin_upload(community_id=10, title="   ", description="D")
    with pytest.raises(ValueError, match="owner_id cannot be zero"):
        writer.read_video(owner_id=0, video_id=1)
    with pytest.raises(ValueError, match="must be positive"):
        writer.wait_until_available(VkUploadTicket(owner_id=-10, video_id=1, upload_url="https://u"), timeout_seconds=0)

    # upload_file error paths
    ticket = VkUploadTicket(owner_id=-10, video_id=55, upload_url="https://upload.example/v")
    with pytest.raises(ValueError, match="ticket is invalid"):
        writer.upload_file(VkUploadTicket(owner_id=0, video_id=0, upload_url=""), tmp_path / "x.mp4")
    with pytest.raises(FileNotFoundError):
        writer.upload_file(ticket, tmp_path / "missing.mp4")
    empty_mp4 = tmp_path / "empty.mp4"
    empty_mp4.write_bytes(b"")
    with pytest.raises(ValueError, match="file is empty"):
        writer.upload_file(ticket, empty_mp4)

    valid_mp4 = tmp_path / "video.mp4"
    valid_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    up_mode = "500"

    def upload_respond(req: httpx.Request) -> httpx.Response:
        if up_mode == "500":
            return httpx.Response(500, request=req)
        if up_mode == "bad_json":
            return httpx.Response(200, content=b"not-json", request=req)
        if up_mode == "non_obj":
            return httpx.Response(200, json=["arr"], request=req)
        return httpx.Response(200, json={"video_id": 999}, request=req)

    up_writer = _vk_writer(tmp_path / "up", upload_respond)
    with pytest.raises(VkWriteError, match="returned HTTP 500"):
        up_writer.upload_file(ticket, valid_mp4)
    up_mode = "bad_json"
    with pytest.raises(VkWriteError, match="invalid JSON"):
        up_writer.upload_file(ticket, valid_mp4)
    up_mode = "non_obj"
    with pytest.raises(VkWriteError, match="non-object response"):
        up_writer.upload_file(ticket, valid_mp4)
    up_mode = "mismatch"
    with pytest.raises(VkWriteError, match="differs from ticket"):
        up_writer.upload_file(ticket, valid_mp4)

    # wait_until_available timeout + readiness assessment callback
    ticks = iter([0.0, 0.1, 0.2, 5.0, 6.0])
    monkeypatch.setattr("video_channel_manager.platforms.vk.writer.time.monotonic", lambda: next(ticks))
    monkeypatch.setattr("video_channel_manager.platforms.vk.writer.time.sleep", lambda _s: None)
    obs: list[Any] = []

    def poll_respond(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"response": {"items": [{"owner_id": -10, "id": 55, "title": "Other", "duration": 10}]}},
            request=req,
        )

    poll_writer = _vk_writer(tmp_path / "poll", poll_respond)
    readiness = VkUploadReadiness(expected_title="Expected", minimum_duration_seconds=30)
    with pytest.raises(VkWriteError, match="did not become ready"):
        poll_writer.wait_until_available(
            ticket,
            readiness=readiness,
            timeout_seconds=2,
            poll_seconds=1.0,
            on_observation=lambda item, ass: obs.append((item, ass)),
        )
    assert len(obs) == 1 and obs[0][1] is not None


def test_vk_video_provider_validation_error_mapping_and_reconcile_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # _validate_owner_absence_evidence error guards
    with pytest.raises(OperationRejectedError, match="must be a JSON object"):
        vvp._validate_owner_absence_evidence(
            "bad",
            project_key="legendary-poet",
            community_id=235216998,
            source_channel_id="UC-78ys2S3cQ3lpqgXfo-SvQ",
            source_video_id="yt-1",
        )

    base_ev: dict[str, Any] = {
        "schema_name": vvp.OWNER_ABSENCE_SCHEMA,
        "project_key": "legendary-poet",
        "community_id": 235216998,
        "owner_id": -235216998,
        "source_channel_id": "UC-78ys2S3cQ3lpqgXfo-SvQ",
        "source_video_id": "yt-1",
        "capture_method": "owner_authenticated_creator_read_only",
        "read_only": True,
        "provider_effect": "safe_read_only",
        "verdict": "confirmed_absent",
        "observed_at": "not-a-date",
    }
    with pytest.raises(OperationRejectedError, match="invalid observed_at"):
        vvp._validate_owner_absence_evidence(
            base_ev,
            project_key="legendary-poet",
            community_id=235216998,
            source_channel_id="UC-78ys2S3cQ3lpqgXfo-SvQ",
            source_video_id="yt-1",
        )
    with pytest.raises(OperationRejectedError, match="timezone-aware observed_at"):
        vvp._validate_owner_absence_evidence(
            {**base_ev, "observed_at": "2026-11-30T12:00:00"},
            project_key="legendary-poet",
            community_id=235216998,
            source_channel_id="UC-78ys2S3cQ3lpqgXfo-SvQ",
            source_video_id="yt-1",
        )

    # Adapter constructor boundaries
    with pytest.raises(ValueError, match="inside repository root"):
        vvp.VkNativeVideoUploadAdapter(
            repository_root=tmp_path / "repo",
            journal_directory=tmp_path / "outside",
        )
    with pytest.raises(ValueError, match="cannot be blank"):
        vvp.VkNativeVideoUploadAdapter(
            repository_root=tmp_path,
            journal_directory=tmp_path / "j",
            account_alias="   ",
        )

    # _validate_operation guards + reconcile failure branches
    adapter = object.__new__(vvp.VkNativeVideoUploadAdapter)
    adapter.repository_root = tmp_path.resolve()
    adapter.journal_directory = (tmp_path / "j").resolve()
    adapter.account_alias = "poet-vk"
    adapter._community_ids = {235216998}
    adapter._owns_writer = True
    closed = []
    adapter.writer = SimpleNamespace(close=lambda: closed.append(True))
    adapter.close()
    assert closed == [True]

    base_payload: dict[str, Any] = {
        "source_video_id": "yt-1",
        "source_channel_id": "UC-78ys2S3cQ3lpqgXfo-SvQ",
        "source_title": "Поэма",
        "source_duration_seconds": 300,
        "privacy_status": "public",
        "published_title": "Поэма",
        "published_description": "Описание\n\nИсточник: https://www.youtube.com/watch?v=yt-1",
        "media_manifest_path": "m.json",
        "media_manifest_sha256": "sha256:" + "a" * 64,
        "media_artifact_manifest_sha256": "sha256:" + "b" * 64,
        "wallpost": False,
        "auto_publish": False,
        "repeat": False,
    }

    def make_op(
        *,
        kind: str = vvp.VK_VIDEO_OPERATION_KIND,
        policy: str = vvp.VK_VIDEO_POLICY_VERSION,
        community_id: int = 235216998,
        payload_overrides: dict[str, Any] | None = None,
    ) -> WaveOperation:
        p = {**base_payload, **(payload_overrides or {})}
        return WaveOperation.build(
            sequence=0,
            project=ProjectBinding(
                project_key="legendary-poet",
                community_id=community_id,
                owner_id=-community_id,
            ),
            source_snapshot_id="1" * 64,
            policy_version=policy,
            spec=WaveOperationSpec(
                order_key="2026-09-01",
                operation_kind=kind,
                mutation_class=MutationClass.AMBIGUOUS_MUTATION,
                payload=p,
            ),
        )

    with pytest.raises(OperationRejectedError, match="Unsupported VK video operation kind"):
        adapter._validate_operation(make_op(kind="other"))
    with pytest.raises(OperationRejectedError, match="Unsupported VK video policy"):
        adapter._validate_operation(make_op(policy="v0"))
    adapter._community_ids = set()
    with pytest.raises(OperationRejectedError, match="does not bind community"):
        adapter._validate_operation(make_op())
    adapter._community_ids = {235216998}
    with pytest.raises(OperationRejectedError, match="source channel does not match"):
        adapter._validate_operation(make_op(payload_overrides={"source_channel_id": "UCwrong"}))
    with pytest.raises(OperationRejectedError, match="positive integer duration"):
        adapter._validate_operation(make_op(payload_overrides={"source_duration_seconds": 0}))
    with pytest.raises(OperationRejectedError, match="requires >180s"):
        adapter._validate_operation(make_op(payload_overrides={"source_duration_seconds": 60}))
    with pytest.raises(OperationRejectedError, match="only valid for <=180s"):
        adapter._validate_operation(
            make_op(payload_overrides={"source_duration_seconds": 300, "reviewed_short_horizontal_video": True})
        )
    with pytest.raises(OperationRejectedError, match="must be public"):
        adapter._validate_operation(make_op(payload_overrides={"privacy_status": "unlisted"}))
    with pytest.raises(OperationRejectedError, match="must be exactly false"):
        adapter._validate_operation(make_op(payload_overrides={"wallpost": True}))

    # reconcile missing/corrupt/verified/ineligible journal paths
    valid_op = make_op()
    with pytest.raises(RuntimeError, match="no provider journal"):
        adapter.reconcile(valid_op)

    jpath = adapter._provider_journal_path(valid_op)
    jpath.parent.mkdir(parents=True, exist_ok=True)
    jpath.write_text("[]", encoding="utf-8")
    with pytest.raises(RuntimeError, match="journal is invalid"):
        adapter.reconcile(valid_op)

    write_json_atomic(
        jpath,
        {
            "stage": UploadStage.VERIFIED.value,
            "reservation": {"remote_id": "-235216998_10", "owner_id": -235216998, "video_id": 10},
            "verification": {"ok": True},
        },
    )
    already = adapter.reconcile(valid_op)
    assert already["reconciliation"] == "already_verified"

    write_json_atomic(jpath, {"stage": UploadStage.PLANNED.value})
    with pytest.raises(RuntimeError, match="no exact remote ID"):
        adapter.reconcile(valid_op)

    write_json_atomic(
        jpath,
        {
            "stage": UploadStage.PLANNED.value,
            "reservation": {"remote_id": "-235216998_10", "owner_id": -235216998, "video_id": 10},
        },
    )
    with pytest.raises(RuntimeError, match="not eligible"):
        adapter.reconcile(valid_op)


def test_lord_god_wall_provider_parser_and_writer_guards(tmp_path: Path) -> None:
    msg = "Праведный верою жив будет."
    msg_sha = "sha256:" + hashlib.sha256(msg.encode("utf-8")).hexdigest()
    base_payload: dict[str, Any] = {
        "content_kind": "text",
        "account_alias": LORD_GOD_ACCOUNT_ALIAS,
        "message": msg,
        "message_sha256": msg_sha,
        "publish_date": 2_000_000_000,
        "guid": "vcm-lgw-0001",
        "source_id": "src-1",
    }

    def lg_op(overrides: dict[str, Any]) -> WaveOperation:
        return WaveOperation.build(
            sequence=0,
            project=ProjectBinding(project_key="lord-god-strength", community_id=60805374, owner_id=-60805374),
            source_snapshot_id="0" * 64,
            policy_version=LORD_GOD_WALL_POLICY_VERSION,
            spec=WaveOperationSpec(
                order_key="2026-09-13",
                operation_kind=LORD_GOD_WALL_OPERATION_KIND,
                mutation_class=MutationClass.AMBIGUOUS_MUTATION,
                payload={**base_payload, **overrides},
            ),
        )

    for patch, match in [
        ({"content_kind": "audio"}, "video or text"),
        ({"account_alias": "legendary-poet"}, "quarantined legacy"),
        ({"account_alias": "other"}, "differs from the reviewed"),
        ({"message": "a  \n"}, "exact non-empty"),
        ({"message": "x" * 15001}, "exceeds the 15,000-character"),
        ({"message_sha256": "bad"}, "sha256: digest"),
        ({"message_sha256": "sha256:" + "A" * 64}, "lowercase hexadecimal"),
        ({"message_sha256": "sha256:" + "0" * 64}, "message_sha256 mismatch"),
        ({"guid": "bad-guid"}, "vcm-lgw- identifier"),
        ({"photo_path": "a.jpg"}, "supplied together"),
        ({"photo_path": "../a.jpg", "photo_sha256": msg_sha}, "repository-relative .jpg"),
    ]:
        with pytest.raises(LordGodWallError, match=match):
            parse_lord_god_wall_operation(lg_op(patch))

    # Community key writer branches
    store = VkTokenStore(tmp_path / "lg")
    store.save_token(
        LORD_GOD_ACCOUNT_ALIAS,
        VkAccessToken(
            access_token="comm-sec",
            token_type="community",
            scopes=["wall"],
            expires_at=datetime.now(UTC) - timedelta(seconds=10),
        ),
    )
    lg_writer = LordGodWallWriter(
        token_store=store,
        account_alias=LORD_GOD_ACCOUNT_ALIAS,
        http_client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, request=r))),
    )
    assert lg_writer.is_community_key() is True
    with pytest.raises(VkWriteError, match="community access key is expired"):
        lg_writer.assert_token_scopes("wall")

    store.save_token(
        LORD_GOD_ACCOUNT_ALIAS,
        VkAccessToken(access_token="comm-sec", token_type="community", scopes=["wall"]),
    )
    with pytest.raises(VkWriteError, match="does not verify required permission"):
        lg_writer.assert_token_scopes("video")
    assert lg_writer._token_value() == "comm-sec"

    wall_op = parse_lord_god_wall_operation(lg_op({}))
    with pytest.raises(LordGodWallError, match="verify_video requires a video operation"):
        lg_writer.verify_video(wall_op)


def test_postponed_text_edit_execution_stop_and_postcondition_branches(tmp_path: Path) -> None:
    from tests.test_vk_postponed_text_edit import (
        NOW,
        FakeWriter,
        _post,
        _request,
    )

    posts = [_post(101, quote="Первая цитата"), _post(102, quote="Вторая цитата")]
    writer = FakeWriter(postponed=posts, data_dir=tmp_path / "data")
    plan = pte.build_vk_postponed_text_edit_plan(writer, _request([101, 102], expected_count=2))
    sha = str(plan["plan_sha256"])

    # Guard checks before lock
    with pytest.raises(pte.VkPostponedTextEditError, match="enable_provider_writes=True"):
        pte.execute_vk_postponed_text_edit_plan(
            writer, plan, output_dir=tmp_path / "o0", confirm_plan_sha256=sha, enable_provider_writes=False
        )
    with pytest.raises(pte.VkPostponedTextEditError, match="confirmation mismatch"):
        pte.execute_vk_postponed_text_edit_plan(
            writer, plan, output_dir=tmp_path / "o0", confirm_plan_sha256="wrong", enable_provider_writes=True
        )
    with pytest.raises(ValueError, match="cannot be negative"):
        pte.execute_vk_postponed_text_edit_plan(
            writer,
            plan,
            output_dir=tmp_path / "o0",
            confirm_plan_sha256=sha,
            enable_provider_writes=True,
            minimum_future_seconds=-1,
        )
    with pytest.raises(ValueError, match="delays cannot be negative"):
        pte.execute_vk_postponed_text_edit_plan(
            writer,
            plan,
            output_dir=tmp_path / "o0",
            confirm_plan_sha256=sha,
            enable_provider_writes=True,
            postflight_delay_seconds=-1.0,
        )
    with pytest.raises(ValueError, match="timezone-aware"):
        pte._aware_now(lambda: datetime(2026, 8, 6, 12, 0))

    # Output dir belonging to another plan
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    (other_dir / "result.json").write_text(json.dumps({"plan_sha256": "other"}), encoding="utf-8")
    with pytest.raises(pte.VkPostponedTextEditError, match="already belongs to another plan"):
        pte.execute_vk_postponed_text_edit_plan(
            writer, plan, output_dir=other_dir, confirm_plan_sha256=sha, enable_provider_writes=True
        )

    # _journal_path collision suffixing
    jdir = tmp_path / "jcol"
    (jdir / "journal").mkdir(parents=True)
    (jdir / "journal" / "0001-101-attempt-1.json").write_text("{}", encoding="utf-8")
    p2 = pte._journal_path(jdir, ordinal=1, operation={"post_id": 101}, attempt=1)
    assert p2.name == "0001-101-attempt-1-run-2.json"

    # Too close to scheduled publication stops cleanly before dispatch
    too_close_res = pte.execute_vk_postponed_text_edit_plan(
        writer,
        plan,
        output_dir=tmp_path / "close",
        confirm_plan_sha256=sha,
        enable_provider_writes=True,
        minimum_future_seconds=30 * 86400,
        now=lambda: NOW,
        sleep=lambda _s: None,
    )
    assert too_close_res["status"] == "stopped_too_close_to_publication"

    # Initial conflict stops cleanly before dispatch
    conflict_writer = FakeWriter(
        postponed=[{**posts[0], "text": "tampered"}, posts[1]],
        data_dir=tmp_path / "data2",
    )
    conflict_res = pte.execute_vk_postponed_text_edit_plan(
        conflict_writer,
        plan,
        output_dir=tmp_path / "conf",
        confirm_plan_sha256=sha,
        enable_provider_writes=True,
        now=lambda: NOW,
        sleep=lambda _s: None,
    )
    assert conflict_res["status"] == "blocked_conflict"

    # Captcha error (code 14) with confirmed_absent readback stops with stopped_captcha_required
    cap_writer = FakeWriter(postponed=posts, data_dir=tmp_path / "data3")
    cap_writer.failures[101] = [VkWriteError("captcha", method="wall.edit", code=14)]
    cap_res = pte.execute_vk_postponed_text_edit_plan(
        cap_writer,
        plan,
        output_dir=tmp_path / "cap",
        confirm_plan_sha256=sha,
        enable_provider_writes=True,
        inter_operation_delay_seconds=0.0,
        postflight_delay_seconds=0.0,
        now=lambda: NOW,
        sleep=lambda _s: None,
    )
    assert cap_res["status"] == "stopped_captcha_required"
