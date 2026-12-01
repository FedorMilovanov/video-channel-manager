from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from video_channel_manager import telegram_historical_archival_revision as archival_rev
from video_channel_manager import telegram_historical_bundle as hist_bundle
from video_channel_manager import telegram_historical_media as hist_media
from video_channel_manager import telegram_historical_media_release as media_release
from video_channel_manager import telegram_historical_workflow as hist_workflow

ROOT = Path(__file__).resolve().parents[1]
BUNYAN_PKG = Path(
    "content/telegram/lordchrist/historical-editorial/v1/v3/bunyan-bedford-prison/revision-package-v2-2026-09-09.json"
)
CYCLE01_MANIFEST = Path("content/telegram/lordchrist/historical-editorial/v1/cycles/2026-09-cycle-01/manifest.json")
SPURGEON_RELEASE = (
    ROOT / "content/telegram/lordchrist/historical-editorial/v1/production-release-spurgeon-v3-media-canary.json"
)


def _valid_jpeg(width: int = 8, height: int = 6) -> bytes:
    return (
        b"\xff\xd8"
        + b"\xff\xff\xd8"
        + b"\xff\xe0\x00\x02"
        + b"\xff\xc0\x00\x07\x08"
        + height.to_bytes(2, "big")
        + width.to_bytes(2, "big")
        + b"\xff\xd9"
    )


def test_archival_revision_preflight_cli_and_probe_guards(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    report = archival_rev.preflight_historical_archival_revision(BUNYAN_PKG, repo_root=ROOT)
    assert report.status == "PASS"
    assert report.publication_id == "lordchrist-history-bunyan-bedford-prison-v3"
    assert report.archival_media_count >= 1
    assert report.provider_writes_authorized is False

    assert archival_rev.main([str(BUNYAN_PKG), "--repo-root", str(ROOT)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "PASS"

    # JPEG and PNG probe edge cases
    assert archival_rev._probe_image(_valid_jpeg(16, 12)) == ("image/jpeg", 16, 12)
    with pytest.raises(ValueError, match="invalid archival revision PNG"):
        archival_rev._probe_image(b"\x89PNG\r\n\x1a\nshort")
    with pytest.raises(ValueError, match="invalid archival revision PNG dimensions"):
        archival_rev._probe_image(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x00\x00\x00\x00\x01")
    with pytest.raises(ValueError, match="invalid archival revision JPEG segment"):
        archival_rev._probe_image(b"\xff\xd8\xff\xe0\x00\x01\xff\xd9")
    with pytest.raises(ValueError, match="invalid archival revision JPEG SOF segment"):
        archival_rev._probe_image(b"\xff\xd8\xff\xc0\x00\x04\x00\x00\xff\xd9")
    with pytest.raises(ValueError, match="JPEG dimensions not found"):
        archival_rev._probe_image(b"\xff\xd8\xff\xda\x00\x02\xff\xd9")
    with pytest.raises(ValueError, match="must be JPEG or PNG"):
        archival_rev._probe_image(b"GIF89a")

    # Path & JSON guards
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{broken", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid historical archival revision JSON"):
        archival_rev._read_json(bad_json)
    with pytest.raises(ValueError, match="must be repository-relative"):
        archival_rev._resolve_repo_path(tmp_path, "/etc/passwd")
    with pytest.raises(ValueError, match="escapes repository root"):
        archival_rev._resolve_repo_path(tmp_path, "../escape.json")

    # Aspect ratio & missing binary file
    pkg = archival_rev.load_historical_archival_revision_package(BUNYAN_PKG, repo_root=ROOT)
    dumped = pkg.model_dump(mode="json")
    dumped["archival_media"][0]["accepted_width"] = 10000
    dumped["archival_media"][0]["accepted_height"] = 100
    with pytest.raises(ValidationError, match="aspect ratio"):
        archival_rev.HistoricalRevisionPackageV2.model_validate(dumped)

    dumped_dup = pkg.model_dump(mode="json")
    dumped_dup["verification"] = dumped_dup["post"]
    with pytest.raises(ValidationError, match="paths must be unique"):
        archival_rev.HistoricalRevisionPackageV2.model_validate(dumped_dup)

    with pytest.raises(ValueError, match="missing archival revision media"):
        archival_rev._verify_binary_identity(
            pkg.archival_media[0].accepted_file,
            repo_root=tmp_path,
            sha256=pkg.archival_media[0].accepted_sha256,
            byte_length=10,
            mime="image/jpeg",
            width=10,
            height=10,
        )


def test_historical_media_probe_hosts_result_and_cli_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert hist_media._download_host_allowed(None) is False
    assert hist_media._download_host_allowed("archive.org") is True
    assert hist_media._download_host_allowed("ia800100.us.archive.org.") is True
    assert hist_media._download_host_allowed("evil.example.com") is False

    # HistoricalMediaAcquisitionResult dimension validator
    base_res: dict[str, Any] = {
        "asset_id": "img-ex-doc",
        "publication_id": "lordchrist-history-example-topic-v3",
        "slot": "document",
        "source_id": "src-ex",
        "source_page_url": "https://archive.org/details/ex",
        "acquisition_page_url": "https://archive.org/details/ex",
        "requested_url": "https://archive.org/download/ex/doc.pdf",
        "effective_url": "https://archive.org/download/ex/doc.pdf",
        "source_sha1": "a" * 40,
        "source_sha256": "sha256:" + "b" * 64,
        "source_byte_length": 120,
        "mime": "application/pdf",
        "width": 100,
        "height": None,
        "output_file_name": "doc.pdf",
        "rights_basis": "Public domain archival document.",
        "attribution_text": "Archive org",
        "provider_write_performed": False,
    }
    with pytest.raises(ValidationError, match="must not invent image dimensions"):
        hist_media.HistoricalMediaAcquisitionResult.model_validate(base_res)
    with pytest.raises(ValidationError, match="requires dimensions"):
        hist_media.HistoricalMediaAcquisitionResult.model_validate({**base_res, "mime": "image/jpeg", "width": None})

    # Image probe errors
    assert hist_media._image_probe(_valid_jpeg(20, 10)) == ("image/jpeg", 20, 10)
    with pytest.raises(ValueError, match="invalid PNG"):
        hist_media._image_probe(b"\x89PNG\r\n\x1a\nbad")
    with pytest.raises(ValueError, match="invalid JPEG segment length"):
        hist_media._image_probe(b"\xff\xd8\xff\xe0\x00\x01\xff\xd9")
    with pytest.raises(ValueError, match="JPEG dimensions not found"):
        hist_media._image_probe(b"\xff\xd8\xff\xda\x00\x02\xff\xd9")
    with pytest.raises(ValueError, match="not an accepted JPEG or PNG"):
        hist_media._image_probe(b"WEBP")

    # Repo path & JSON errors
    bad = tmp_path / "bad.json"
    bad.write_text("not-json", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid historical media acquisition JSON"):
        hist_media._read_json(bad)
    with pytest.raises(ValueError, match="must be repository-relative"):
        hist_media._resolve_repo_path(tmp_path, "/abs/path")
    with pytest.raises(ValueError, match="escapes repository root"):
        hist_media._resolve_repo_path(tmp_path, "../outside")

    # CLI main() via monkeypatched acquire_historical_media
    dummy_receipt = hist_media.HistoricalMediaAcquisitionReceipt(
        schema_name="video-channel-manager.telegram-historical-media-acquisition-receipt",
        schema_version=1,
        status="PASS",
        manifest_id="historical-media-acquisition-fixture",
        asset_count=1,
        results=(
            hist_media.HistoricalMediaAcquisitionResult.model_validate({**base_res, "width": None, "height": None}),
        ),
        provider_writes_authorized=False,
        live_eligible=False,
        provider_write_performed=False,
    )
    monkeypatch.setattr(hist_media, "acquire_historical_media", lambda *_a, **_k: dummy_receipt)
    assert hist_media.main(["manifest.json", "--output-dir", str(tmp_path / "out")]) == 0
    assert '"status": "PASS"' in capsys.readouterr().out


def test_historical_bundle_and_workflow_cli_and_validation_guards(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Bundle CLI preflight + scaffold-next
    assert hist_bundle.main(["preflight", str(CYCLE01_MANIFEST), "--repo-root", str(ROOT)]) == 0
    assert '"status": "PASS"' in capsys.readouterr().out

    out_scaffold = tmp_path / "next-scaffold.json"
    assert (
        hist_bundle.main(
            [
                "scaffold-next",
                str(CYCLE01_MANIFEST),
                "--cycle-id",
                "history-cycle-2026-10-test",
                "--start-on",
                "2026-10-05",
                "--slot-count",
                "3",
                "--repo-root",
                str(ROOT),
                "--output",
                str(out_scaffold),
            ]
        )
        == 0
    )
    created = json.loads(capsys.readouterr().out)
    assert created["status"] == "CREATED"
    assert out_scaffold.is_file()

    # Overwrite protection in write_scaffold
    scaffold_obj = hist_workflow.HistoricalCycleScaffoldV1.model_validate_json(out_scaffold.read_text(encoding="utf-8"))
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        hist_workflow.write_scaffold(out_scaffold, scaffold_obj)

    # Workflow CLI scaffold subcommand
    wf_out = tmp_path / "wf-scaffold.json"
    assert (
        hist_workflow.main(
            [
                "scaffold",
                "--cycle-id",
                "history-cycle-2026-11-test",
                "--start-on",
                "2026-11-02",
                "--source-binding-kind",
                "catalog",
                "--source-binding-path",
                "content/catalog.json",
                "--source-binding-sha256",
                "sha256:" + "1" * 64,
                "--source-registry-sha256",
                "sha256:" + "2" * 64,
                "--theology-profile-path",
                "content/theology.json",
                "--theology-profile-sha256",
                "sha256:" + "3" * 64,
                "--slot-count",
                "3",
                "--output",
                str(wf_out),
            ]
        )
        == 0
    )
    assert '"status": "CREATED"' in capsys.readouterr().out

    # Bundle & workflow error guards
    with pytest.raises(ValueError, match="must be repository-relative"):
        hist_bundle.resolve_repo_path(tmp_path, "/abs")
    with pytest.raises(ValueError, match="escapes repository root"):
        hist_bundle.resolve_repo_path(tmp_path, "../up")
    with pytest.raises(ValueError, match="escapes repository root"):
        hist_workflow._resolve_repo_path(tmp_path, "../up")
    with pytest.raises(ValueError, match=r"count must be in 1\.\.99"):
        hist_workflow.next_cadence_dates(date(2026, 10, 1), count=0)
    with pytest.raises(ValueError, match="unique sorted ISO weekdays"):
        hist_workflow.next_cadence_dates(date(2026, 10, 1), iso_weekdays=(3, 1, 6))


def test_historical_media_release_validation_and_remote_transport_guards(tmp_path: Path) -> None:
    release, queue, sources, profile_path, aux = media_release.load_media_release(SPURGEON_RELEASE, ROOT)

    with pytest.raises(ValueError, match="escapes repository root"):
        media_release._resolve(tmp_path, "../outside")

    arr_path = tmp_path / "arr.json"
    arr_path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="must be a JSON object"):
        media_release._read_json(arr_path)

    with pytest.raises(ValueError, match="unexpected fields"):
        media_release._require_bound_file(ROOT, {"path": "a"}, label="test")
    with pytest.raises(ValueError, match="binding is invalid"):
        media_release._require_bound_file(ROOT, {"path": "", "git_blob_sha": "short"}, label="test")
    with pytest.raises(ValueError, match="is missing"):
        media_release._require_bound_file(ROOT, {"path": "missing.json", "git_blob_sha": "a" * 40}, label="test")

    # Header/policy validation errors
    bad_rel = copy.deepcopy(release)
    bad_rel["schema_name"] = "wrong"
    p1 = tmp_path / "r1.json"
    p1.write_text(json.dumps(bad_rel), encoding="utf-8")
    with pytest.raises(ValueError, match="not a historical live-media release"):
        media_release.load_media_release(p1, ROOT)

    bad_rel2 = copy.deepcopy(release)
    bad_rel2["backfill_policy"] = "allow"
    p2 = tmp_path / "r2.json"
    p2.write_text(json.dumps(bad_rel2), encoding="utf-8")
    with pytest.raises(ValueError, match="header/policy is invalid"):
        media_release.load_media_release(p2, ROOT)

    bad_rel3 = copy.deepcopy(release)
    bad_rel3["publication_ids"] = []
    p3 = tmp_path / "r3.json"
    p3.write_text(json.dumps(bad_rel3), encoding="utf-8")
    with pytest.raises(ValueError, match="exactly one publication"):
        media_release.load_media_release(p3, ROOT)

    # build_media_document wrong publication guard
    with pytest.raises(ValueError, match="restricted to the exact canary"):
        media_release.build_media_document(
            ROOT, release, queue, sources, profile_path, aux["target_binding_path"], "other-id"
        )

    # verify_transport_media_bytes remote checks
    with pytest.raises(ValueError, match="requires a historical live-media release"):
        media_release.verify_transport_media_bytes(ROOT, {"schema_name": "other"})

    client_404 = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(404, request=req)))
    with pytest.raises(ValueError, match="HTTP status differs"):
        media_release.verify_transport_media_bytes(ROOT, release, client=client_404)

    record = release["media"][0]
    body = (ROOT / str(record["path"])).read_bytes()
    with pytest.raises(ValueError, match="MIME differs"):
        media_release._verify_remote_payload(
            record, content=body, content_type="image/png", content_length=str(len(body))
        )
    with pytest.raises(ValueError, match="Content-Length is invalid"):
        media_release._verify_remote_payload(record, content=body, content_type="image/jpeg", content_length="nan")
    with pytest.raises(ValueError, match="Content-Length differs"):
        media_release._verify_remote_payload(record, content=body, content_type="image/jpeg", content_length="1")
    with pytest.raises(ValueError, match="byte length differs"):
        media_release._verify_remote_payload(record, content=body[:-1], content_type="image/jpeg", content_length=None)
