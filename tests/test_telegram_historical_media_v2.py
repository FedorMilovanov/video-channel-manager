from __future__ import annotations

import io
import zipfile

import pytest
from pydantic import ValidationError

from video_channel_manager.telegram_historical_media_v2 import (
    HistoricalMediaAcquisitionAssetV2,
    HistoricalMediaAcquisitionManifestV2,
    _download_host_allowed_v2,
    _epub_probe,
    _json_probe,
)


def _epub(*, mimetype: bytes = b"application/epub+zip", compress_mimetype: bool = False) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "mimetype",
            mimetype,
            compress_type=zipfile.ZIP_DEFLATED if compress_mimetype else zipfile.ZIP_STORED,
        )
        archive.writestr(
            "META-INF/container.xml",
            "<?xml version='1.0'?><container><rootfiles/></container>",
            compress_type=zipfile.ZIP_DEFLATED,
        )
        archive.writestr("OEBPS/document.xhtml", "<html><body>Stam</body></html>")
    return buffer.getvalue()


def _asset(publication_index: int, slot: str) -> dict[str, object]:
    suffix = "hero" if slot == "hero" else "document"
    return {
        "asset_id": f"img-complete-{publication_index}-{suffix}",
        "publication_id": f"lordchrist-history-complete-topic-{publication_index}-v3",
        "slot": slot,
        "source_id": f"src-complete-{publication_index}-{suffix}",
        "source_page_url": "https://history.state.gov/historicaldocuments/frus1934v03/ch8",
        "acquisition_page_url": "https://history.state.gov/historicaldocuments/frus1934v03/d381",
        "download_url": "https://static.history.state.gov/frus/frus1934v03/ebook/frus1934v03.epub",
        "expected_upstream_sha1": "a" * 40,
        "expected_source_mime": "application/epub+zip",
        "output_file_name": f"complete-{publication_index}-{suffix}.epub",
        "rights_basis": "Official United States Department of State historical publication used as archival evidence.",
        "attribution_text": "U.S. Department of State, Office of the Historian.",
        "acquisition_kind": "direct_epub",
        "provider_write_performed": False,
    }


def test_epub_probe_accepts_well_formed_epub_container() -> None:
    assert _epub_probe(_epub()) == ("application/epub+zip", None, None)


def test_epub_probe_rejects_compressed_or_wrong_mimetype_entry() -> None:
    with pytest.raises(ValueError, match="uncompressed"):
        _epub_probe(_epub(compress_mimetype=True))
    with pytest.raises(ValueError, match="invalid mimetype"):
        _epub_probe(_epub(mimetype=b"application/zip"))


def test_json_probe_requires_utf8_json_object() -> None:
    assert _json_probe(b'{"id":"d2cy4t36"}') == ("application/json", None, None)
    with pytest.raises(ValueError, match="object"):
        _json_probe(b"[]")
    with pytest.raises(ValueError, match="UTF-8 JSON"):
        _json_probe(b"{broken")


def test_v2_extra_archive_hosts_are_narrowly_allowlisted() -> None:
    assert _download_host_allowed_v2("bedsarchives.bedford.gov.uk")
    assert _download_host_allowed_v2("api.wellcomecollection.org")
    assert not _download_host_allowed_v2("example.invalid")


def test_epub_asset_requires_epub_kind_and_extension() -> None:
    payload = _asset(1, "document")
    assert HistoricalMediaAcquisitionAssetV2.model_validate(payload)

    payload["acquisition_kind"] = "direct_pdf"
    with pytest.raises(ValidationError, match="kind differs"):
        HistoricalMediaAcquisitionAssetV2.model_validate(payload)

    payload = _asset(1, "document")
    payload["output_file_name"] = "wrong.pdf"
    with pytest.raises(ValidationError, match="suffix"):
        HistoricalMediaAcquisitionAssetV2.model_validate(payload)


def test_json_asset_requires_json_kind_and_extension() -> None:
    payload = _asset(1, "document")
    payload.update(
        {
            "source_page_url": "https://wellcomecollection.org/works/d2cy4t36",
            "acquisition_page_url": "https://api.wellcomecollection.org/catalogue/v2/works/d2cy4t36",
            "download_url": "https://api.wellcomecollection.org/catalogue/v2/works/d2cy4t36",
            "expected_source_mime": "application/json",
            "output_file_name": "taylor-1786.json",
            "acquisition_kind": "direct_json",
        }
    )
    assert HistoricalMediaAcquisitionAssetV2.model_validate(payload)
    payload["acquisition_kind"] = "direct_epub"
    with pytest.raises(ValidationError, match="kind differs"):
        HistoricalMediaAcquisitionAssetV2.model_validate(payload)


def test_complete_manifest_requires_exactly_sixteen_assets_two_per_eight_publications() -> None:
    assets = []
    for index in range(1, 9):
        assets.extend((_asset(index, "hero"), _asset(index, "document")))
    manifest = HistoricalMediaAcquisitionManifestV2.model_validate(
        {
            "schema_name": "video-channel-manager.telegram-historical-media-acquisition-manifest",
            "schema_version": 2,
            "manifest_id": "historical-media-acquisition-complete-example-v2",
            "owning_issue": 561,
            "project_key": "lord-god-strength",
            "channel_username": "@lordchrist",
            "state": "provider_inert",
            "provider_writes_authorized": False,
            "live_eligible": False,
            "batch_manifest": {"path": "content/batch.json", "git_blob_sha": "b" * 40},
            "assets": assets,
        }
    )
    assert len(manifest.assets) == 16
    assert len({asset.publication_id for asset in manifest.assets}) == 8

    with pytest.raises(ValidationError):
        HistoricalMediaAcquisitionManifestV2.model_validate(
            {
                **manifest.model_dump(mode="json"),
                "assets": manifest.model_dump(mode="json")["assets"][:-1],
            }
        )


def test_acquire_historical_media_v2_and_cli_offline(
    tmp_path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import hashlib
    import json

    import httpx

    import video_channel_manager.telegram_historical_media_v2 as m2

    epub_bytes = _epub()
    epub_sha1 = hashlib.sha1(epub_bytes).hexdigest()
    json_bytes = b'{"id": "d2cy4t36", "title": "Taylor"}'
    json_sha1 = hashlib.sha1(json_bytes).hexdigest()

    assets = []
    for index in range(1, 9):
        hero = _asset(index, "hero")
        hero["expected_upstream_sha1"] = epub_sha1
        doc = _asset(index, "document")
        doc.update(
            {
                "source_page_url": "https://wellcomecollection.org/works/d2cy4t36",
                "acquisition_page_url": "https://api.wellcomecollection.org/catalogue/v2/works/d2cy4t36",
                "download_url": "https://api.wellcomecollection.org/catalogue/v2/works/d2cy4t36",
                "expected_upstream_sha1": json_sha1,
                "expected_source_mime": "application/json",
                "output_file_name": f"complete-{index}-document.json",
                "acquisition_kind": "direct_json",
            }
        )
        assets.extend((hero, doc))

    manifest_path = tmp_path / "manifest-v2.json"
    manifest_payload = {
        "schema_name": "video-channel-manager.telegram-historical-media-acquisition-manifest",
        "schema_version": 2,
        "manifest_id": "historical-media-acquisition-complete-example-v2",
        "owning_issue": 561,
        "project_key": "lord-god-strength",
        "channel_username": "@lordchrist",
        "state": "provider_inert",
        "provider_writes_authorized": False,
        "live_eligible": False,
        "batch_manifest": {"path": "content/batch.json", "git_blob_sha": "b" * 40},
        "assets": assets,
    }
    manifest_path.write_text(json.dumps(manifest_payload), encoding="utf-8")
    monkeypatch.setattr(m2, "_validate_manifest_bindings", lambda *_a, **_kw: None)

    def handler(request: httpx.Request) -> httpx.Response:
        if "wellcomecollection" in str(request.url):
            return httpx.Response(
                200,
                headers={"content-length": str(len(json_bytes)), "etag": '"j1"'},
                content=json_bytes,
            )
        return httpx.Response(
            200,
            headers={"content-length": str(len(epub_bytes)), "last-modified": "Mon, 01 Jan 2024 00:00:00 GMT"},
            content=epub_bytes,
        )

    monkeypatch.setattr(
        m2,
        "_build_acquisition_client",
        lambda: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    out_dir = tmp_path / "acquired"
    assert (
        m2.main(
            [
                str(manifest_path),
                "--output-dir",
                str(out_dir),
                "--repo-root",
                str(tmp_path),
            ]
        )
        == 0
    )
    cli_receipt = json.loads(capsys.readouterr().out)
    assert cli_receipt["status"] == "PASS"
    assert cli_receipt["asset_count"] == 16
    assert cli_receipt["provider_write_performed"] is False
    assert (out_dir / "acquisition-receipt.json").is_file()

    # Re-running into existing output_dir fails closed on existing file
    with pytest.raises(ValueError, match="already exists"):
        m2.acquire_historical_media_v2(manifest_path, output_dir=out_dir, repo_root=tmp_path)


def test_acquire_reports_all_asset_failures_together(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    import hashlib
    import json

    import httpx

    import video_channel_manager.telegram_historical_media_v2 as m2

    epub_bytes = _epub()
    epub_sha1 = hashlib.sha1(epub_bytes).hexdigest()
    json_bytes = b'{"id": "d2cy4t36", "title": "Taylor"}'
    json_sha1 = hashlib.sha1(json_bytes).hexdigest()

    assets = []
    for index in range(1, 9):
        hero = _asset(index, "hero")
        hero["expected_upstream_sha1"] = epub_sha1
        doc = _asset(index, "document")
        doc.update(
            {
                "source_page_url": "https://wellcomecollection.org/works/d2cy4t36",
                "acquisition_page_url": "https://api.wellcomecollection.org/catalogue/v2/works/d2cy4t36",
                "download_url": "https://api.wellcomecollection.org/catalogue/v2/works/d2cy4t36",
                "expected_upstream_sha1": json_sha1,
                "expected_source_mime": "application/json",
                "output_file_name": f"complete-{index}-document.json",
                "acquisition_kind": "direct_json",
            }
        )
        assets.extend((hero, doc))

    manifest_path = tmp_path / "manifest-v2.json"
    manifest_path.write_text(
        json.dumps(
            {
                "schema_name": "video-channel-manager.telegram-historical-media-acquisition-manifest",
                "schema_version": 2,
                "manifest_id": "historical-media-acquisition-complete-example-v2",
                "owning_issue": 561,
                "project_key": "lord-god-strength",
                "channel_username": "@lordchrist",
                "state": "provider_inert",
                "provider_writes_authorized": False,
                "live_eligible": False,
                "batch_manifest": {"path": "content/batch.json", "git_blob_sha": "b" * 40},
                "assets": assets,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(m2, "_validate_manifest_bindings", lambda *_a, **_kw: None)

    epub_requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal epub_requests
        url = str(request.url)
        if "wellcomecollection" in url:
            return httpx.Response(404, content=b"gone")
        epub_requests += 1
        if epub_requests == 1:
            # First hero asset: upstream bytes drifted from the pinned SHA-1.
            return httpx.Response(200, headers={"content-length": "5"}, content=b"wrong")
        return httpx.Response(
            200,
            headers={"content-length": str(len(epub_bytes)), "last-modified": "Mon, 01 Jan 2024 00:00:00 GMT"},
            content=epub_bytes,
        )

    monkeypatch.setattr(
        m2,
        "_build_acquisition_client",
        lambda: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    out_dir = tmp_path / "acquired"
    with pytest.raises(ValueError) as excinfo:
        m2.acquire_historical_media_v2(manifest_path, output_dir=out_dir, repo_root=tmp_path)

    message = str(excinfo.value)
    # Both failure classes are named in one fail-closed error, not just the first.
    assert "img-complete-1-hero" in message and "upstream SHA-1 differs" in message
    assert "img-complete-1-document" in message and "404" in message
    assert "img-complete-8-hero" not in message
    # Successful assets were still acquired; no receipt is written on failure.
    assert (out_dir / "complete-2-hero.epub").is_file()
    assert not (out_dir / "acquisition-receipt.json").exists()


def test_acquire_retries_transient_upstream_status(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    import hashlib
    import json

    import httpx

    import video_channel_manager.telegram_historical_media_v2 as m2

    epub_bytes = _epub()
    epub_sha1 = hashlib.sha1(epub_bytes).hexdigest()
    json_bytes = b'{"id": "d2cy4t36", "title": "Taylor"}'
    json_sha1 = hashlib.sha1(json_bytes).hexdigest()

    assets = []
    for index in range(1, 9):
        hero = _asset(index, "hero")
        hero["expected_upstream_sha1"] = epub_sha1
        doc = _asset(index, "document")
        doc.update(
            {
                "source_page_url": "https://wellcomecollection.org/works/d2cy4t36",
                "acquisition_page_url": "https://api.wellcomecollection.org/catalogue/v2/works/d2cy4t36",
                "download_url": "https://api.wellcomecollection.org/catalogue/v2/works/d2cy4t36",
                "expected_upstream_sha1": json_sha1,
                "expected_source_mime": "application/json",
                "output_file_name": f"complete-{index}-document.json",
                "acquisition_kind": "direct_json",
            }
        )
        assets.extend((hero, doc))

    manifest_path = tmp_path / "manifest-v2.json"
    manifest_path.write_text(
        json.dumps(
            {
                "schema_name": "video-channel-manager.telegram-historical-media-acquisition-manifest",
                "schema_version": 2,
                "manifest_id": "historical-media-acquisition-complete-example-v2",
                "owning_issue": 561,
                "project_key": "lord-god-strength",
                "channel_username": "@lordchrist",
                "state": "provider_inert",
                "provider_writes_authorized": False,
                "live_eligible": False,
                "batch_manifest": {"path": "content/batch.json", "git_blob_sha": "b" * 40},
                "assets": assets,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(m2, "_validate_manifest_bindings", lambda *_a, **_kw: None)
    monkeypatch.setattr(m2.time, "sleep", lambda _seconds: None)

    attempts = {"epub": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if "wellcomecollection" in str(request.url):
            return httpx.Response(
                200,
                headers={"content-length": str(len(json_bytes)), "etag": '"j1"'},
                content=json_bytes,
            )
        attempts["epub"] += 1
        if attempts["epub"] <= 2:
            return httpx.Response(403, content=b"blocked")
        return httpx.Response(
            200,
            headers={"content-length": str(len(epub_bytes)), "last-modified": "Mon, 01 Jan 2024 00:00:00 GMT"},
            content=epub_bytes,
        )

    monkeypatch.setattr(
        m2,
        "_build_acquisition_client",
        lambda: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    receipt = m2.acquire_historical_media_v2(manifest_path, output_dir=tmp_path / "acquired", repo_root=tmp_path)
    assert receipt.status == "PASS"
    assert receipt.asset_count == 16
    # First epub asset needed 3 attempts (403, 403, 200); the rest succeeded at once.
    assert attempts["epub"] == 10


def test_committed_v2_manifest_bindings_match_repo_blobs() -> None:
    from pathlib import Path

    from video_channel_manager.telegram_historical_media_v2 import _load_manifest_v2

    root = Path(__file__).resolve().parents[1]
    manifest_path = (
        root / "content/telegram/lordchrist/historical-editorial/v1/v3/media-acquisition-manifest-v2-2026-09-09.json"
    )
    manifest = _load_manifest_v2(manifest_path, repo_root=root)
    assert len(manifest.assets) == 16
