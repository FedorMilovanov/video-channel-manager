from __future__ import annotations

import hashlib
import json
import shutil
from datetime import UTC, datetime as RealDateTime
from pathlib import Path
from types import SimpleNamespace

import pytest

import video_channel_manager.wave_engine.vk_article_provider as provider_module
from video_channel_manager.platforms.vk.wall_safety import build_wall_snapshot
from video_channel_manager.wave_engine.engine import UnknownProviderOutcomeError
from video_channel_manager.wave_engine.models import (
    MutationClass,
    ProjectBinding,
    WaveOperation,
    WaveOperationSpec,
)
from video_channel_manager.wave_engine.vk_article_provider import (
    VK_ARTICLE_ACCOUNT_ALIAS,
    VK_ARTICLE_APPROVED_POLICY_SHA256,
    VK_ARTICLE_COMMUNITY_ID,
    VK_ARTICLE_OPERATION_KIND,
    VK_ARTICLE_OWNER_ID,
    VK_ARTICLE_POLICY_RELATIVE_PATH,
    ArticleOperation,
    VkArticleWallError,
    VkArticleWallWriter,
    VkPostponedArticlePhotoAdapter,
    WallCapture,
    jpeg_dimensions,
    parse_article_operation,
)

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / VK_ARTICLE_POLICY_RELATIVE_PATH
ARTICLE_URL = "https://thelegendarypoet.ru/essays/test-article"
MESSAGE = f"Историческая заметка.\n\nЧитайте полную статью:\n{ARTICLE_URL}"
PUBLISH_DATE = 1_800_000_000


def _jpeg(width: int = 1200, height: int = 630) -> bytes:
    return (
        b"\xff\xd8"
        b"\xff\xc0"
        b"\x00\x11"
        b"\x08"
        + height.to_bytes(2, "big")
        + width.to_bytes(2, "big")
        + b"\x03\x01\x11\x00\x02\x11\x00\x03\x11\x00"
        + b"\xff\xd9"
    )


def _operation(*, asset_path: str = "asset.jpg") -> WaveOperation:
    message_sha256 = "sha256:" + hashlib.sha256(MESSAGE.encode("utf-8")).hexdigest()
    spec = WaveOperationSpec(
        order_key="01-test",
        operation_kind=VK_ARTICLE_OPERATION_KIND,
        mutation_class=MutationClass.AMBIGUOUS_MUTATION,
        payload={
            "editorial_operation_id": "approved-01",
            "account_alias": VK_ARTICLE_ACCOUNT_ALIAS,
            "article_url": ARTICLE_URL,
            "image_source_url": "https://thelegendarypoet.ru/images/test.webp",
            "message": MESSAGE,
            "message_sha256": message_sha256,
            "publish_date": PUBLISH_DATE,
            "publish_at": "2027-01-15T11:00:00+03:00",
            "guid": "vcm-art-0123456789abcdef0123456789ab",
            "asset_path": asset_path,
            "asset_sha256": hashlib.sha256(_jpeg()).hexdigest(),
            "asset_width": 1200,
            "asset_height": 630,
            "policy_sha256": VK_ARTICLE_APPROVED_POLICY_SHA256,
            "required_canary": None,
        },
    )
    return WaveOperation.build(
        sequence=0,
        project=ProjectBinding(
            project_key="legendary-poet",
            community_id=VK_ARTICLE_COMMUNITY_ID,
            owner_id=VK_ARTICLE_OWNER_ID,
        ),
        source_snapshot_id="b" * 64,
        policy_version="test-v1",
        spec=spec,
    )


def _article(*, message: str = MESSAGE, publish_date: int = PUBLISH_DATE) -> ArticleOperation:
    return ArticleOperation(
        editorial_operation_id="approved-01",
        account_alias=VK_ARTICLE_ACCOUNT_ALIAS,
        article_url=ARTICLE_URL,
        image_source_url="https://thelegendarypoet.ru/images/test.webp",
        message=message,
        message_sha256="sha256:" + hashlib.sha256(message.encode("utf-8")).hexdigest(),
        publish_date=publish_date,
        guid="vcm-art-0123456789abcdef0123456789ab",
        asset_path="asset.jpg",
        asset_sha256=hashlib.sha256(_jpeg()).hexdigest(),
        asset_width=1200,
        asset_height=630,
        policy_sha256=VK_ARTICLE_APPROVED_POLICY_SHA256,
        required_canary=None,
    )


def _post(*, post_id: int, text: str, publish_date: int, photo_id: int = 10) -> dict[str, object]:
    return {
        "owner_id": VK_ARTICLE_OWNER_ID,
        "id": post_id,
        "date": publish_date,
        "text": text,
        "attachments": [
            {
                "type": "photo",
                "photo": {"owner_id": VK_ARTICLE_OWNER_ID, "id": photo_id},
            }
        ],
    }


def _capture(
    *,
    published: list[dict[str, object]] | None = None,
    postponed: list[dict[str, object]] | None = None,
) -> WallCapture:
    published_items = published or []
    postponed_items = postponed or []
    snapshot = build_wall_snapshot(
        community_id=VK_ARTICLE_COMMUNITY_ID,
        published_items=published_items,
        postponed_items=postponed_items,
        published_pages=1,
        postponed_pages=1,
        complete=True,
    )
    return WallCapture(
        published=tuple(published_items),
        postponed=tuple(postponed_items),
        snapshot=snapshot,
    )


def _approved_operation() -> WaveOperation:
    policy = json.loads(POLICY.read_text(encoding="utf-8"))
    row = policy["operations"][0]
    message_sha256 = row["message_sha256"]
    seed = f"{VK_ARTICLE_APPROVED_POLICY_SHA256}:{row['operation_id']}:{row['publish_date']}:{message_sha256}"
    guid = "vcm-art-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:28]
    spec = WaveOperationSpec(
        order_key="01-approved",
        operation_kind=VK_ARTICLE_OPERATION_KIND,
        mutation_class=MutationClass.AMBIGUOUS_MUTATION,
        payload={
            "editorial_operation_id": row["operation_id"],
            "account_alias": VK_ARTICLE_ACCOUNT_ALIAS,
            "article_url": row["url"],
            "image_source_url": row["image_url"],
            "message": row["message"],
            "message_sha256": message_sha256,
            "publish_date": row["publish_date"],
            "publish_at": row["publish_at"],
            "guid": guid,
            "asset_path": "asset.jpg",
            "asset_sha256": hashlib.sha256(_jpeg()).hexdigest(),
            "asset_width": 1200,
            "asset_height": 630,
            "policy_sha256": VK_ARTICLE_APPROVED_POLICY_SHA256,
            "required_canary": None,
        },
    )
    return WaveOperation.build(
        sequence=0,
        project=ProjectBinding(
            project_key="legendary-poet",
            community_id=VK_ARTICLE_COMMUNITY_ID,
            owner_id=VK_ARTICLE_OWNER_ID,
        ),
        source_snapshot_id="c" * 64,
        policy_version="approved-test-v1",
        spec=spec,
    )


def _temporary_repository(tmp_path: Path) -> Path:
    repository_root = tmp_path / "repository"
    policy_target = repository_root / VK_ARTICLE_POLICY_RELATIVE_PATH
    policy_target.parent.mkdir(parents=True)
    shutil.copyfile(POLICY, policy_target)
    (repository_root / "asset.jpg").write_bytes(_jpeg())
    return repository_root


def test_parse_article_operation_and_jpeg_dimensions() -> None:
    parsed = parse_article_operation(_operation())
    assert parsed.article_url == ARTICLE_URL
    assert parsed.message == MESSAGE
    assert parsed.publish_date == PUBLISH_DATE
    assert jpeg_dimensions(_jpeg()) == (1200, 630)


def test_invalid_message_digest_fails_closed() -> None:
    operation = _operation()
    payload = dict(operation.payload)
    payload["message_sha256"] = "sha256:" + "0" * 64
    tampered = operation.model_copy(update={"payload": payload})
    with pytest.raises(VkArticleWallError, match="message_sha256 mismatch"):
        parse_article_operation(tampered)


def test_same_article_url_can_have_distinct_approved_posts() -> None:
    earlier_message = f"Другой самостоятельный анонс.\n\n{ARTICLE_URL}"
    capture = _capture(
        postponed=[
            _post(
                post_id=11,
                text=earlier_message,
                publish_date=PUBLISH_DATE - 172_800,
            )
        ]
    )
    assert VkArticleWallWriter._preflight_conflicts(capture, _article()) is None


def test_exact_existing_post_is_adopted_but_schedule_collision_is_blocked() -> None:
    exact_capture = _capture(postponed=[_post(post_id=12, text=MESSAGE, publish_date=PUBLISH_DATE)])
    existing = VkArticleWallWriter._preflight_conflicts(exact_capture, _article())
    assert existing is not None
    assert existing.remote_id == f"{VK_ARTICLE_OWNER_ID}_12"

    collision_capture = _capture(
        postponed=[
            _post(
                post_id=13,
                text="Другая публикация.\n\nhttps://thelegendarypoet.ru/essays/other",
                publish_date=PUBLISH_DATE,
            )
        ]
    )
    with pytest.raises(VkArticleWallError, match="schedule slot"):
        VkArticleWallWriter._preflight_conflicts(collision_capture, _article())


class _FakeWriter:
    def __init__(self, *, unknown: bool = False) -> None:
        self.unknown = unknown
        self.calls = 0

    def schedule(self, *, article: ArticleOperation, jpeg: bytes) -> dict[str, object]:
        self.calls += 1
        assert article.editorial_operation_id.startswith("legendary-poet-article-wave-202608-01-")
        assert jpeg_dimensions(jpeg) == (1200, 630)
        if self.unknown:
            raise UnknownProviderOutcomeError("provider response lost")
        return {"status": "scheduled", "remote_id": f"{VK_ARTICLE_OWNER_ID}_101"}


def _adapter(repository_root: Path, writer: _FakeWriter) -> VkPostponedArticlePhotoAdapter:
    adapter = object.__new__(VkPostponedArticlePhotoAdapter)
    adapter.repository_root = repository_root.resolve()
    adapter.account_alias = VK_ARTICLE_ACCOUNT_ALIAS
    adapter.settings = SimpleNamespace(data_dir=repository_root / "data")
    adapter.writer = writer
    return adapter


class _FrozenDateTime:
    @classmethod
    def now(cls, tz: object = None) -> RealDateTime:
        return RealDateTime(2026, 8, 4, 12, 0, tzinfo=UTC)


def test_adapter_verifies_exact_policy_and_asset_before_single_dispatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository_root = _temporary_repository(tmp_path)
    writer = _FakeWriter()
    adapter = _adapter(repository_root, writer)
    monkeypatch.setattr(provider_module, "datetime", _FrozenDateTime)

    evidence = adapter.execute(_approved_operation())
    assert evidence["status"] == "scheduled"
    assert writer.calls == 1


def test_adapter_preserves_unknown_outcome_and_does_not_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository_root = _temporary_repository(tmp_path)
    writer = _FakeWriter(unknown=True)
    adapter = _adapter(repository_root, writer)
    monkeypatch.setattr(provider_module, "datetime", _FrozenDateTime)

    with pytest.raises(UnknownProviderOutcomeError):
        adapter.execute(_approved_operation())
    assert writer.calls == 1


def test_vk_article_wall_writer_and_adapter_reconcile_offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    from video_channel_manager.wave_engine.engine import OperationRejectedError

    # Validation edge cases on jpeg_dimensions & _parse_required_canary
    with pytest.raises(VkArticleWallError, match="not a JPEG"):
        jpeg_dimensions(b"notjpeg")
    with pytest.raises(VkArticleWallError, match="invalid segment length"):
        jpeg_dimensions(b"\xff\xd8\xff\xe0\x00\x01\xff\xd9")

    canary_payload = {
        "editorial_operation_id": "op-canary",
        "article_url": ARTICLE_URL,
        "message": MESSAGE,
        "message_sha256": "sha256:" + hashlib.sha256(MESSAGE.encode("utf-8")).hexdigest(),
        "publish_date": PUBLISH_DATE,
    }
    parsed_canary = provider_module._parse_required_canary(canary_payload)
    assert parsed_canary is not None and parsed_canary["editorial_operation_id"] == "op-canary"

    # Exercise VkArticleWallWriter upload + save + schedule + reconcile_exact with mocked _call & _http_client
    writer = object.__new__(VkArticleWallWriter)
    article = _article()
    scheduled_post = _post(post_id=555, text=MESSAGE, publish_date=PUBLISH_DATE, photo_id=77)
    captures = [_capture(), _capture(postponed=[scheduled_post])]
    writer._read_wall_surface = lambda **_kw: (  # type: ignore[method-assign]
        ([], 1, True) if _kw["surface"].value == "published" else (list(captures[0].postponed), 1, True)
    )
    # Override capture_complete_wall directly to pop before/after
    call_idx = {"i": 0}

    def fake_capture(**_kw: object) -> WallCapture:
        res = captures[min(call_idx["i"], len(captures) - 1)]
        call_idx["i"] += 1
        return res

    writer.capture_complete_wall = fake_capture  # type: ignore[method-assign]

    def fake_call(method: str, *, params: dict[str, object], **_kw: object) -> object:
        if method == "photos.getWallUploadServer":
            return {"upload_url": "https://pu.vk.com/upload"}
        if method == "photos.saveWallPhoto":
            return [{"owner_id": VK_ARTICLE_OWNER_ID, "id": 77, "access_key": "k1"}]
        if method == "wall.post":
            return {"post_id": 555}
        raise AssertionError(method)

    writer._call = fake_call  # type: ignore[method-assign]
    writer._http_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(200, json={"photo": "ph_blob", "server": 12, "hash": "h_abc"})
        )
    )

    scheduled_res = writer.schedule(article=article, jpeg=_jpeg())
    assert scheduled_res["status"] == "scheduled"
    assert scheduled_res["remote_id"] == f"{VK_ARTICLE_OWNER_ID}_555"

    # Subsequent call sees existing exact postponed post -> already_scheduled
    already_res = writer.schedule(article=article, jpeg=_jpeg())
    assert already_res["status"] == "already_scheduled"

    # Reconcile exact
    reconciled = writer.reconcile_exact(article=article)
    assert reconciled["status"] == "reconciled_exact_post"

    # Adapter rejection & reconcile paths
    repo_root = _temporary_repository(tmp_path)
    (repo_root / "asset.jpg").write_bytes(b"corrupted")
    adapter = _adapter(repo_root, _FakeWriter())
    with pytest.raises(OperationRejectedError, match="SHA-256 mismatch"):
        adapter.execute(_approved_operation())

    # Adapter reconcile with writer stub
    (repo_root / "asset.jpg").write_bytes(_jpeg())
    approved_op = _approved_operation()
    approved_art = parse_article_operation(approved_op)
    captures[:] = [
        _capture(
            postponed=[
                _post(
                    post_id=888,
                    text=approved_art.message,
                    publish_date=approved_art.publish_date,
                    photo_id=99,
                )
            ]
        )
    ]
    call_idx["i"] = 0
    adapter.writer = writer
    rec_out = adapter.reconcile(approved_op)
    assert rec_out["status"] == "reconciled_exact_post"


def test_vk_article_validation_policy_and_writer_rejection_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    from video_channel_manager.wave_engine.engine import OperationRejectedError

    # Field validators
    with pytest.raises(VkArticleWallError, match="exact non-empty string"):
        provider_module._exact_string("  padded ", field="f")
    with pytest.raises(VkArticleWallError, match="exact integer"):
        provider_module._exact_int(True, field="n")
    with pytest.raises(VkArticleWallError, match="absolute HTTPS URL"):
        provider_module._https_url("http://thelegendarypoet.ru/x", field="u")
    with pytest.raises(VkArticleWallError, match="must use host"):
        provider_module._https_url("https://example.org/x", field="u", required_host="thelegendarypoet.ru")
    with pytest.raises(VkArticleWallError, match="canonical VK plain text"):
        provider_module._normalized_message(f"Trailing \r\n{ARTICLE_URL}", article_url=ARTICLE_URL)
    with pytest.raises(VkArticleWallError, match="15,000-character"):
        provider_module._normalized_message(("а" * 15_001) + f"\n{ARTICLE_URL}", article_url=ARTICLE_URL)
    with pytest.raises(VkArticleWallError, match="exact article URL once"):
        provider_module._normalized_message("Без ссылки", article_url=ARTICLE_URL)
    with pytest.raises(VkArticleWallError, match="object or null"):
        provider_module._parse_required_canary("bad")
    with pytest.raises(VkArticleWallError, match="required_canary message digest mismatch"):
        provider_module._parse_required_canary(
            {
                "editorial_operation_id": "op-1",
                "article_url": ARTICLE_URL,
                "message": MESSAGE,
                "message_sha256": "sha256:" + "0" * 64,
                "publish_date": PUBLISH_DATE,
            }
        )

    # parse_article_operation guards
    base_op = _operation()
    with pytest.raises(VkArticleWallError, match="unsupported operation kind"):
        parse_article_operation(base_op.model_copy(update={"operation_kind": "other.kind"}))
    with pytest.raises(VkArticleWallError, match="project/community/owner binding"):
        parse_article_operation(
            base_op.model_copy(
                update={
                    "project": ProjectBinding.model_construct(
                        project_key="other",
                        community_id=1,
                        owner_id=-1,
                    )
                }
            )
        )
    for bad_update, expected_msg in (
        ({"asset_sha256": "BAD"}, "lowercase SHA-256"),
        ({"policy_sha256": "sha256:" + "0" * 64}, "approved article policy"),
        ({"guid": "bad-guid"}, "vcm-art-"),
    ):
        pl = dict(base_op.payload)
        pl.update(bad_update)
        with pytest.raises(VkArticleWallError, match=expected_msg):
            parse_article_operation(base_op.model_copy(update={"payload": pl}))

    # _expected_canary & assert_approved_article_operation guards
    with pytest.raises(VkArticleWallError, match="no canary operation"):
        provider_module._expected_canary({"operations": []})

    repo = _temporary_repository(tmp_path / "pol1")
    pol_file = repo / VK_ARTICLE_POLICY_RELATIVE_PATH
    orig_pol_text = pol_file.read_text(encoding="utf-8")
    approved_art = parse_article_operation(_approved_operation())

    pol_file.write_text("{invalid", encoding="utf-8")
    with pytest.raises(VkArticleWallError, match="cannot read approved article policy"):
        provider_module.assert_approved_article_operation(repository_root=repo, article=approved_art)

    pol_file.write_text("[]", encoding="utf-8")
    with pytest.raises(VkArticleWallError, match="JSON object"):
        provider_module.assert_approved_article_operation(repository_root=repo, article=approved_art)

    pol_file.write_text('{"policy_sha256": "bad"}', encoding="utf-8")
    with pytest.raises(VkArticleWallError, match="policy digest mismatch"):
        provider_module.assert_approved_article_operation(repository_root=repo, article=approved_art)

    import dataclasses

    pol_file.write_text(orig_pol_text, encoding="utf-8")
    with pytest.raises(VkArticleWallError, match="absent or duplicated"):
        provider_module.assert_approved_article_operation(
            repository_root=repo,
            article=dataclasses.replace(approved_art, editorial_operation_id="missing-id"),
        )
    with pytest.raises(VkArticleWallError, match="differs from its exact approved policy row"):
        provider_module.assert_approved_article_operation(
            repository_root=repo,
            article=dataclasses.replace(approved_art, publish_date=approved_art.publish_date + 1),
        )
    with pytest.raises(VkArticleWallError, match="guid differs"):
        provider_module.assert_approved_article_operation(
            repository_root=repo,
            article=dataclasses.replace(approved_art, guid="vcm-art-0000000000000000000000000000"),
        )
    with pytest.raises(VkArticleWallError, match="cannot require itself"):
        provider_module.assert_approved_article_operation(
            repository_root=repo,
            article=dataclasses.replace(approved_art, required_canary={"x": 1}),
        )

    # Batch row (ordinal 2) requires exact canary
    pol_obj = json.loads(orig_pol_text)
    row2 = pol_obj["operations"][1]
    seed2 = (
        f"{VK_ARTICLE_APPROVED_POLICY_SHA256}:{row2['operation_id']}:{row2['publish_date']}:{row2['message_sha256']}"
    )
    guid2 = "vcm-art-" + hashlib.sha256(seed2.encode("utf-8")).hexdigest()[:28]
    art2 = ArticleOperation(
        editorial_operation_id=row2["operation_id"],
        account_alias=VK_ARTICLE_ACCOUNT_ALIAS,
        article_url=row2["url"],
        image_source_url=row2["image_url"],
        message=row2["message"],
        message_sha256=row2["message_sha256"],
        publish_date=row2["publish_date"],
        guid=guid2,
        asset_path="asset.jpg",
        asset_sha256="a" * 64,
        asset_width=1200,
        asset_height=630,
        policy_sha256=VK_ARTICLE_APPROVED_POLICY_SHA256,
        required_canary=None,
    )
    with pytest.raises(VkArticleWallError, match="lacks the exact approved canary requirement"):
        provider_module.assert_approved_article_operation(repository_root=repo, article=art2)

    # jpeg_dimensions edge cases: filler bytes, APP0 skip, short SOF, zero dims, missing SOF
    app0_then_sof = b"\xff\xd8\x00\xff\xff\xd0\xff\xe0\x00\x04\x00\x00" + _jpeg()[2:]
    assert jpeg_dimensions(app0_then_sof) == (1200, 630)
    with pytest.raises(VkArticleWallError, match="SOF segment is too short"):
        jpeg_dimensions(b"\xff\xd8\xff\xc0\x00\x04\x00\x00\xff\xd9")
    with pytest.raises(VkArticleWallError, match="invalid dimensions"):
        jpeg_dimensions(_jpeg(width=0, height=630))
    with pytest.raises(VkArticleWallError, match="dimensions were not found"):
        jpeg_dimensions(b"\xff\xd8\xff\xe0\x00\x04\x00\x00\xff\xd9")

    # Writer preflight & upload/save/reconcile guards
    dup_post = _post(post_id=1, text=MESSAGE, publish_date=PUBLISH_DATE)
    with pytest.raises(VkArticleWallError, match="more than one exact"):
        VkArticleWallWriter._preflight_conflicts(_capture(postponed=[dup_post, {**dup_post, "id": 2}]), _article())
    with pytest.raises(VkArticleWallError, match="already published"):
        VkArticleWallWriter._preflight_conflicts(_capture(published=[dup_post]), _article())
    non_exact_same_msg = {**dup_post, "attachments": []}
    with pytest.raises(VkArticleWallError, match="non-exact"):
        VkArticleWallWriter._preflight_conflicts(_capture(published=[non_exact_same_msg]), _article())
    with pytest.raises(VkArticleWallError, match="postponed canary is absent"):
        VkArticleWallWriter._assert_canary(
            _capture(), {"message": MESSAGE, "article_url": ARTICLE_URL, "publish_date": PUBLISH_DATE}
        )

    w = object.__new__(VkArticleWallWriter)
    w._read_wall_surface = lambda **_kw: ([], 1, False)  # type: ignore[method-assign]
    with pytest.raises(VkArticleWallError, match="incomplete"):
        w.capture_complete_wall()
    w._read_wall_surface = lambda **_kw: ([], 1, True)  # type: ignore[method-assign]
    cap_ok = w.capture_complete_wall()
    assert cap_ok.published == ()

    w._call = lambda *_a, **_kw: {"upload_url": "http://insecure"}  # type: ignore[method-assign]
    with pytest.raises(VkArticleWallError, match="no usable HTTPS URL"):
        w._wall_upload_url()

    for bad_json, err_match in (
        ([], "non-object"),
        ({"photo": ""}, "no photo"),
        ({"photo": "p", "hash": ""}, "no hash"),
        ({"photo": "p", "hash": "h", "server": "1"}, "exact integer"),
    ):
        w._http_client = httpx.Client(transport=httpx.MockTransport(lambda _r, j=bad_json: httpx.Response(200, json=j)))
        with pytest.raises(RuntimeError, match=err_match):
            w._upload_jpeg_once(upload_url="https://pu.vk.com/u", article=_article(), jpeg=_jpeg())

    w._call = lambda *_a, **_kw: []  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="returned 0 photos"):
        w._save_wall_photo({"photo": "p", "server": 1, "hash": "h"})
    w._call = lambda *_a, **_kw: [{"owner_id": 0, "id": 0}]  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="invalid photo identity"):
        w._save_wall_photo({"photo": "p", "server": 1, "hash": "h"})

    w.capture_complete_wall = lambda **_kw: _capture()  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="requires one match"):
        w.reconcile_exact(article=_article())
    w.capture_complete_wall = lambda **_kw: _capture(published=[dup_post])  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="not on the postponed surface"):
        w.reconcile_exact(article=_article())

    # Adapter init & dimension/time rejection guards
    with pytest.raises(ValueError, match="exact local VK alias"):
        VkPostponedArticlePhotoAdapter(repository_root=repo, account_alias="wrong-alias")

    bad_jpeg = _jpeg(width=800, height=600)
    (repo / "asset.jpg").write_bytes(bad_jpeg)
    op_bad_dim = _approved_operation()
    pl_dim = dict(op_bad_dim.payload)
    pl_dim["asset_sha256"] = hashlib.sha256(bad_jpeg).hexdigest()
    adp = _adapter(repo, _FakeWriter())
    monkeypatch.setattr(provider_module, "datetime", _FrozenDateTime)
    with pytest.raises(OperationRejectedError, match="dimensions differ"):
        adp.execute(op_bad_dim.model_copy(update={"payload": pl_dim}))

    (repo / "asset.jpg").write_bytes(_jpeg())

    class _LateDateTime:
        @classmethod
        def now(cls, tz: object = None) -> RealDateTime:
            return RealDateTime(2035, 1, 1, 0, 0, tzinfo=UTC)

    monkeypatch.setattr(provider_module, "datetime", _LateDateTime)
    with pytest.raises(OperationRejectedError, match="not safely in the future"):
        adp.execute(_approved_operation())
