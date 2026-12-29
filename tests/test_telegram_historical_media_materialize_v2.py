from __future__ import annotations

import io
import json
import struct
import sys
import types
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

import video_channel_manager.telegram_historical_media_materialize_v2 as mat
from video_channel_manager.telegram_historical_media_materialize_v2 import (
    RenderPlan,
    _PLANS,
    _binary_identity,
    _git_blob,
    _json_bytes,
    _materialize_one,
    _plain_html,
    _purpose_for,
    _render_epub_excerpt,
    _render_json_record,
    _render_pdf_page,
    _write_text_card,
    main,
    materialize_complete_v2,
)


def _png_bytes(width: int = 800, height: int = 600) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + struct.pack(">II", width, height)


def _install_fake_pil(monkeypatch: pytest.MonkeyPatch) -> None:
    png = _png_bytes(1600, 1000)

    class FakeImageObj:
        def __enter__(self) -> "FakeImageObj":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def rotate(self, angle: int, *, expand: bool = False) -> "FakeImageObj":
            assert expand is True
            return self

        def crop(self, box: tuple[int, int, int, int]) -> "FakeImageObj":
            return self

        def copy(self) -> "FakeImageObj":
            return self

        def thumbnail(self, size: tuple[int, int], resample: object = None) -> None:
            return None

        def save(
            self, target: Path, *, format: str = "PNG", optimize: bool = False, quality: int | None = None
        ) -> None:
            assert format in {"PNG", "JPEG"}
            Path(target).write_bytes(_jpeg_bytes(1600, 1000) if format == "JPEG" else png)

    class FakeDrawObj:
        def text(self, xy: tuple[int, int], text: str, *, fill: tuple[int, int, int], font: object) -> None:
            return None

    pil_pkg = types.ModuleType("PIL")
    image_mod = types.ModuleType("PIL.Image")
    draw_mod = types.ModuleType("PIL.ImageDraw")
    font_mod = types.ModuleType("PIL.ImageFont")
    image_mod.Resampling = SimpleNamespace(LANCZOS="LANCZOS")  # type: ignore[attr-defined]
    image_mod.open = lambda path: FakeImageObj()  # type: ignore[attr-defined]
    image_mod.new = lambda mode, size, color: FakeImageObj()  # type: ignore[attr-defined]
    draw_mod.Draw = lambda img: FakeDrawObj()  # type: ignore[attr-defined]
    font_mod.load_default = lambda size=12: SimpleNamespace(size=size)  # type: ignore[attr-defined]
    pil_pkg.Image = image_mod  # type: ignore[attr-defined]
    pil_pkg.ImageDraw = draw_mod  # type: ignore[attr-defined]
    pil_pkg.ImageFont = font_mod  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "PIL", pil_pkg)
    monkeypatch.setitem(sys.modules, "PIL.Image", image_mod)
    monkeypatch.setitem(sys.modules, "PIL.ImageDraw", draw_mod)
    monkeypatch.setitem(sys.modules, "PIL.ImageFont", font_mod)


def test_complete_v2_render_plan_is_exactly_sixteen_unique_assets() -> None:
    assert len(_PLANS) == 16
    assert len({plan.asset_id for plan in _PLANS}) == 16
    assert len({plan.output_file_name for plan in _PLANS}) == 16
    assert sum(plan.transform == "pdf_page" for plan in _PLANS) == 6
    assert sum(plan.transform == "identity_copy" for plan in _PLANS) == 7
    assert sum(plan.transform == "json_record_card" for plan in _PLANS) == 2
    assert sum(plan.transform == "epub_html_card" for plan in _PLANS) == 1


def test_complete_v2_render_plan_keeps_catalog_and_frus_semantically_distinct() -> None:
    by_id = {plan.asset_id: plan for plan in _PLANS}
    assert by_id["img-fuller-v3-gospel-worthy-1785-pr1"].exhibit_kind == "institutional_catalog_record"
    assert by_id["img-fuller-v3-taylor-wellcome-catalog"].exhibit_kind == "institutional_catalog_record"
    assert by_id["img-stam-v3-frus-1934-epub"].exhibit_kind == "official_document_excerpt"
    assert by_id["img-stam-v3-frus-1934-epub"].archive_member == "OEBPS/d381.html"


def test_plain_html_removes_markup_and_decodes_entities() -> None:
    assert (
        _plain_html("<script>evil()</script><style>body{}</style><p>John &amp; Betty <strong>Stam</strong></p>")
        == "John & Betty Stam"
    )


def test_catalog_and_official_excerpt_boundaries_are_not_facsimile_claims() -> None:
    for kind, snippet in (
        ("archival_portrait", "attributed archival portrait"),
        ("contextual_historical_map", "geographic context"),
        ("institutional_catalog_record", "catalogue record"),
        ("official_document_excerpt", "official diplomatic document"),
        ("primary_document_facsimile", "bound historical document"),
    ):
        purpose, boundary = _purpose_for(kind)
        assert snippet in purpose
        assert boundary


def test_render_helpers_and_materialize_one_cover_all_transforms(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_pil(monkeypatch)
    png = _png_bytes(800, 600)

    # 1. identity_copy + binary identity
    src_img = tmp_path / "source.png"
    src_img.write_bytes(png)
    copied = tmp_path / "out/copied.png"
    meta = _materialize_one(
        RenderPlan("id-copy", "copied.png", "identity_copy", "archival_portrait"),
        source=src_img,
        target=copied,
    )
    assert meta == {"kind": "identity_copy"}
    ident = _binary_identity(copied)
    assert ident["mime"] == "image/png"
    assert ident["width"] == 800
    assert ident["height"] == 600
    assert ident["git_blob_sha"] == _git_blob(png)

    # 2. pdf_page (page validation + rotated and unrotated pdftoppm mocks)
    with pytest.raises(ValueError, match="1-based"):
        _render_pdf_page(src_img, tmp_path / "p.png", page=0, rotation_clockwise=0)
    with pytest.raises(ValueError, match="no page"):
        _materialize_one(
            RenderPlan("pdf-bad", "p.png", "pdf_page", "primary_document_facsimile", page=None),
            source=src_img,
            target=tmp_path / "p.png",
        )

    def fake_run(cmd: list[str], *, check: bool) -> None:
        assert cmd[0] == "pdftoppm"
        assert check is True
        Path(cmd[-1] + ".png").write_bytes(png)

    monkeypatch.setattr(mat.subprocess, "run", fake_run)
    pdf_out = tmp_path / "out/page.png"
    pdf_meta = _materialize_one(
        RenderPlan("pdf-rot", "page.png", "pdf_page", "critical_edition_facsimile", page=12, rotation_clockwise=90),
        source=src_img,
        target=pdf_out,
    )
    assert pdf_meta["rotation_degrees_clockwise"] == 90
    assert pdf_out.is_file()
    assert not pdf_out.with_name("page-raw.png").exists()

    # 2b. identity_copy + pdf_page with crop/resize/jpeg_quality
    cropped_jpg = tmp_path / "out/cropped.jpg"
    crop_meta = _materialize_one(
        RenderPlan(
            "jpg-crop",
            "cropped.jpg",
            "identity_copy",
            "archival_portrait",
            crop_box=(0, 0, 100, 100),
            max_dimension=80,
            jpeg_quality=88,
        ),
        source=src_img,
        target=cropped_jpg,
    )
    assert crop_meta == {"kind": "identity_copy", "crop_box": [0, 0, 100, 100], "max_dimension": 80, "jpeg_quality": 88}
    assert cropped_jpg.is_file()

    cropped_pdf = tmp_path / "out/pdf-crop.png"
    pdf_crop_meta = _materialize_one(
        RenderPlan(
            "pdf-crop",
            "pdf-crop.png",
            "pdf_page",
            "critical_edition_facsimile",
            page=44,
            crop_box=(0, 0, 1080, 1755),
        ),
        source=src_img,
        target=cropped_pdf,
    )
    assert pdf_crop_meta["crop_box"] == [0, 0, 1080, 1755]
    assert mat._ascii_safe_card_text("FRUS 1934 — Chargé ‘Stam’…") == "FRUS 1934 - Charge 'Stam'..."

    # 3. json_record_card + validation errors
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON object"):
        _render_json_record(bad_json, tmp_path / "c.png", title="Title")
    bad_json.write_text('{"id": "wrong"}', encoding="utf-8")
    with pytest.raises(ValueError, match="identity differs"):
        _render_json_record(bad_json, tmp_path / "c.png", title="Title")
    bad_json.write_text('{"id": "d2cy4t36", "title": "  "}', encoding="utf-8")
    with pytest.raises(ValueError, match="no title"):
        _render_json_record(bad_json, tmp_path / "c.png", title="Title")
    with pytest.raises(ValueError, match="no title"):
        _materialize_one(
            RenderPlan("json-no-title", "c.png", "json_record_card", "institutional_catalog_record", title=None),
            source=bad_json,
            target=tmp_path / "c.png",
        )

    good_json = tmp_path / "wellcome.json"
    good_json.write_bytes(_json_bytes({"id": "d2cy4t36", "title": "Observations on Andrew Fuller " * 30}))
    card_out = tmp_path / "out/wellcome.png"
    assert _materialize_one(
        RenderPlan("json-ok", "wellcome.png", "json_record_card", "institutional_catalog_record", title="Wellcome"),
        source=good_json,
        target=card_out,
    ) == {"kind": "institutional_catalog_record", "record_id": "d2cy4t36"}
    assert card_out.is_file()

    good_json_1785 = tmp_path / "wellcome-1785.json"
    good_json_1785.write_bytes(
        _json_bytes({"id": "ev8wpye6", "title": "The gospel of Christ worthy of all acceptation"})
    )
    card_out_1785 = tmp_path / "out/wellcome-1785.png"
    assert _materialize_one(
        RenderPlan(
            "json-ok-1785",
            "wellcome-1785.png",
            "json_record_card",
            "institutional_catalog_record",
            title="Wellcome 1785",
        ),
        source=good_json_1785,
        target=card_out_1785,
    ) == {"kind": "institutional_catalog_record", "record_id": "ev8wpye6"}
    assert card_out_1785.is_file()

    # Direct overflow coverage in _write_text_card (> 860px vertical break).
    _write_text_card(tmp_path / "tall.png", title="T", body="\n".join(["Long paragraph " * 15] * 40), footer="F")

    # 4. epub_html_card + validation errors
    epub_path = tmp_path / "frus.epub"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("OEBPS/other.html", "<p>Nothing</p>")
        zf.writestr("OEBPS/no-anchor.html", "<p>Only Stam without infant anchor</p>")
        zf.writestr("OEBPS/d381.html", "<p>Consul report: John and Betty Stam and their baby Helen Priscilla.</p>")
    epub_path.write_bytes(buf.getvalue())

    with pytest.raises(ValueError, match="member missing"):
        _render_epub_excerpt(epub_path, tmp_path / "e.png", member="OEBPS/missing.html", title="FRUS")
    with pytest.raises(ValueError, match="Stam/baby anchors"):
        _render_epub_excerpt(epub_path, tmp_path / "e.png", member="OEBPS/no-anchor.html", title="FRUS")
    with pytest.raises(ValueError, match="incomplete"):
        _materialize_one(
            RenderPlan("epub-bad", "e.png", "epub_html_card", "official_document_excerpt"),
            source=epub_path,
            target=tmp_path / "e.png",
        )

    epub_out = tmp_path / "out/frus.png"
    assert _materialize_one(
        RenderPlan(
            "epub-ok",
            "frus.png",
            "epub_html_card",
            "official_document_excerpt",
            archive_member="OEBPS/d381.html",
            title="FRUS 1934",
        ),
        source=epub_path,
        target=epub_out,
    ) == {"kind": "official_document_excerpt", "epub_member": "OEBPS/d381.html"}
    assert epub_out.is_file()


def _jpeg_bytes(width: int = 800, height: int = 600) -> bytes:
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 8, 8, height, width, 1)
    return b"\xff\xd8" + sof + b"\xff\xd9"


def test_materialize_complete_v2_and_cli_main_orchestrate_all_eight_topics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_pil(monkeypatch)
    png = _png_bytes(900, 700)
    jpeg = _jpeg_bytes(900, 700)
    repo = tmp_path / "repo"
    v3_dir = repo / "content/telegram/lordchrist/historical-editorial/v1/v3"
    v3_dir.mkdir(parents=True)

    # Map the 16 _PLANS across 8 synthetic topics (2 assets per topic: hero + document).
    topics = []
    manifest_assets = []
    acquired_results = []
    for idx in range(8):
        pub_id = f"lordchrist-history-topic-{idx + 1:02d}-v3"
        topic_slug = f"topic-{idx + 1:02d}"
        t_dir = v3_dir / topic_slug
        t_dir.mkdir(parents=True)
        post_rel = f"content/telegram/lordchrist/historical-editorial/v1/v3/{topic_slug}/post.json"
        ver_rel = f"content/telegram/lordchrist/historical-editorial/v1/v3/{topic_slug}/verification.json"
        s1_rel = f"content/telegram/lordchrist/historical-editorial/v1/v3/{topic_slug}/source-a.json"
        s2_rel = f"content/telegram/lordchrist/historical-editorial/v1/v3/{topic_slug}/source-b.json"
        (repo / post_rel).write_bytes(b"{}\n")
        topics.append(
            {
                "publication_id": pub_id,
                "post": {"path": post_rel, "git_blob_sha": "1" * 40},
                "verification": {"path": ver_rel, "git_blob_sha": "2" * 40},
                "source_shards": [
                    {"path": s1_rel, "git_blob_sha": "3" * 40},
                    {"path": s2_rel, "git_blob_sha": "5" * 40},
                ],
            }
        )
        for slot_idx, slot in enumerate(("hero", "document")):
            plan = _PLANS[idx * 2 + slot_idx]
            manifest_assets.append(
                {
                    "asset_id": plan.asset_id,
                    "publication_id": pub_id,
                    "slot": slot,
                    "source_id": f"src-{idx + 1}-{slot_idx + 1}",
                    "rights_basis": "Public-domain archival source verified for provider-inert exhibit.",
                    "attribution_text": f"Archive Attribution {plan.asset_id}",
                }
            )
            acquired_results.append(
                {
                    "asset_id": plan.asset_id,
                    "output_file_name": f"raw-{plan.asset_id}.bin",
                    "source_sha256": "sha256:" + f"{idx}{slot_idx}".ljust(64, "a"),
                }
            )

    batch_path = v3_dir / "batch-manifest-2026-09-08.json"
    batch_path.write_bytes(
        _json_bytes(
            {
                "theology_profile": {"path": "content/theology.json", "git_blob_sha": "4" * 40},
                "topics": topics,
            }
        )
    )
    manifest_path = v3_dir / "media-acquisition-manifest-v2-2026-09-09.json"
    manifest_path.write_bytes(_json_bytes({"manifest_id": "archival-v2-test", "assets": manifest_assets}))

    def fake_acquire(manifest: Path, *, output_dir: Path, repo_root: Path) -> SimpleNamespace:
        output_dir.mkdir(parents=True, exist_ok=True)
        for item in acquired_results:
            (output_dir / item["output_file_name"]).write_bytes(png)
        return SimpleNamespace(model_dump=lambda mode="json": {"results": acquired_results})

    def fake_materialize_one(plan: RenderPlan, *, source: Path, target: Path) -> dict[str, object]:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(jpeg if target.suffix == ".jpg" else png)
        return {"kind": "identity_copy"}

    monkeypatch.setattr(mat, "acquire_historical_media_v2", fake_acquire)
    monkeypatch.setattr(mat, "_materialize_one", fake_materialize_one)
    monkeypatch.setattr(
        mat,
        "preflight_historical_archival_revision",
        lambda pkg_path, *, repo_root: SimpleNamespace(
            model_dump=lambda mode="json": {"status": "PASS", "package": pkg_path.name}
        ),
    )

    exit_code = main(
        [
            "content/telegram/lordchrist/historical-editorial/v1/v3/media-acquisition-manifest-v2-2026-09-09.json",
            "--repo-root",
            str(repo),
            "--acquisition-dir",
            ".runtime/acq",
        ]
    )
    assert exit_code == 0
    receipt = json.loads((v3_dir / "media-render-receipt-v2-2026-09-09.json").read_text(encoding="utf-8"))
    assert receipt["asset_count"] == 16
    assert receipt["provider_writes_authorized"] is False

    # Fail closed if manifest is not a JSON object.
    bad_manifest = tmp_path / "bad-manifest.json"
    bad_manifest.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="must be JSON objects"):
        materialize_complete_v2(bad_manifest, repo_root=repo)
