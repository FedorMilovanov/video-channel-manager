from __future__ import annotations

import io
import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from video_channel_manager.platforms.vk import milovi_gap_thumbnail_evidence as gap


def _json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _build_exact_input(tmp_path: Path) -> Path:
    clip_ids = list(range(456239001, 456239107))
    shrek_id = 456239130
    clip_ids[-1] = shrek_id
    remote_ids = [f"{gap.MILOVI_OWNER_ID}_{video_id}" for video_id in clip_ids]

    posts = [
        {
            "id": index + 1,
            "attachments": [
                {
                    "type": "video",
                    "video": {
                        "type": "short_video",
                        "owner_id": gap.MILOVI_OWNER_ID,
                        "id": video_id,
                        "duration": 30,
                        "date": 1_700_000_000 + index,
                        "description": f"Торт evidence {index}",
                    },
                }
            ],
        }
        for index, video_id in enumerate(clip_ids)
    ]
    posts_bytes = _json_bytes(posts)

    nested_buffer = io.BytesIO()
    with zipfile.ZipFile(nested_buffer, "w", compression=zipfile.ZIP_DEFLATED) as nested:
        nested.writestr("wall/vk-wall-content-audit-test/01-published-wall-posts.json", posts_bytes)
    wall_bytes = nested_buffer.getvalue()

    ui = {
        "schema": gap.UI_SCHEMA,
        "project_key": gap.MILOVI_PROJECT_KEY,
        "community_id": gap.MILOVI_COMMUNITY_ID,
        "owner_id": gap.MILOVI_OWNER_ID,
        "read_only": True,
        "provider_writes": 0,
        "provider_mutation_authorized": False,
        "browser_probe": {"status": "ok_bounded_ui_observation"},
        "coverage": {
            "clip_count": gap.EXPECTED_CLIP_COUNT,
            "bounded_ui_end_observed": True,
            "surface_complete_claim": False,
            "required_remote_ids_found": [gap.KNOWN_SHREK_CLIP],
        },
        "clips": [{"remote_id": remote_id} for remote_id in remote_ids],
    }
    ui_bytes = _json_bytes(ui)
    manifest = {
        "schema": gap.INPUT_SCHEMA,
        "target": {
            "project_key": gap.MILOVI_PROJECT_KEY,
            "community_id": gap.MILOVI_COMMUNITY_ID,
            "owner_id": gap.MILOVI_OWNER_ID,
        },
        "ui_inventory": {"sha256": gap._sha256_bytes(ui_bytes)},
        "wall_evidence": {"sha256": gap._sha256_bytes(wall_bytes)},
    }

    path = tmp_path / "input.zip"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as outer:
        outer.writestr("00-manifest.json", _json_bytes(manifest))
        outer.writestr("01-vk-clips-ui-inventory.json", ui_bytes)
        outer.writestr("02-wall-evidence-handoff.zip", wall_bytes)
    return path


def test_gap_candidate_manifest_is_exact_scope_and_unique() -> None:
    rows = gap._GAP_CANDIDATES
    ids = [str(row["youtube_id"]) for row in rows]

    assert len(rows) == 25
    assert len(ids) == len(set(ids))
    assert {str(row["scope"]) for row in rows} == {"CAKE", "DESSERT"}
    assert "FQGxV4DRPQw" in ids
    assert "R0KjJvbxS8s" in ids


def test_transfer_gates_keep_ip_visual_and_trademark_reviews_blocking() -> None:
    assert gap._transfer_gate("IP_HOLD_HIDE") == "IP_HOLD_DO_NOT_TRANSFER"
    assert gap._transfer_gate("VISUAL_REVIEW") == "VISUAL_REVIEW_REQUIRED"
    assert gap._transfer_gate("TRADEMARK_REVIEW") == "TRADEMARK_REVIEW_REQUIRED"
    assert gap._transfer_gate("LOW") == "MEDIA_RECONCILIATION_REQUIRED"


def test_image_url_allowlist_is_exact_and_https_only() -> None:
    assert gap._allowed_image_url("https://i.ytimg.com/vi/abc/0.jpg")
    assert gap._allowed_image_url("https://iv.okcdn.ru/getVideoPreview?id=1")
    assert gap._allowed_image_url("https://sun1.userapi.com/example.jpg")
    assert not gap._allowed_image_url("http://i.ytimg.com/vi/abc/0.jpg")
    assert not gap._allowed_image_url("https://i.ytimg.com.evil.example/vi/abc/0.jpg")
    assert not gap._allowed_image_url("https://example.com/image.jpg")


def test_exact_reconciliation_input_requires_same_106_ui_and_wall_ids(tmp_path: Path) -> None:
    path = _build_exact_input(tmp_path)
    wall_clips, hashes = gap._read_input(path)

    assert len(wall_clips) == 106
    assert gap.KNOWN_SHREK_CLIP in wall_clips
    assert len(hashes["outer_input_sha256"]) == 64
    assert len(hashes["ui_inventory_sha256"]) == 64
    assert len(hashes["wall_handoff_sha256"]) == 64


def test_metadata_ranking_prefers_semantic_duration_and_date_support() -> None:
    candidate = {
        "title": "3D Торт Свинка",
        "duration_s": 20,
        "published": "2024-10-29",
    }
    exact_date = int(datetime(2024, 10, 30, tzinfo=UTC).timestamp())
    wall_clips = {
        "-68859909_456239159": {
            "description": "3D Торт Свинка от Milovi Cake",
            "duration": 19,
            "date": exact_date,
        },
        "-68859909_456239999": {
            "description": "Торт на день рождения",
            "duration": 55,
            "date": exact_date - 200 * 86_400,
        },
    }

    ranked = gap._rank(candidate, [], wall_clips, {})

    assert ranked[0]["remote_id"] == "-68859909_456239159"
    assert ranked[0]["metadata_score"] > ranked[1]["metadata_score"]


def test_result_contract_never_promotes_support_to_mutation_authority() -> None:
    source = Path(gap.__file__).read_text(encoding="utf-8")

    assert '"provider_writes": 0' in source
    assert '"same_media_claim": False' in source
    assert '"missing_native_clip_claim": False' in source
    assert '"upload_authorized": False' in source
    assert '"delete_authorized": False' in source
    assert '"hide_authorized": False' in source
    assert '"wall_post_authorized": False' in source
    assert '"schedule_authorized": False' in source
    assert "video.save" not in source
    assert "wall.post" not in source


def _make_fake_pillow() -> object:
    from types import SimpleNamespace

    class FakeImageObj:
        def __init__(self, width: int = 16, height: int = 16) -> None:
            self.size = (width, height)

        def __enter__(self) -> "FakeImageObj":
            return self

        def __exit__(self, *_args: object) -> None:
            return

        def load(self) -> None:
            return

        def convert(self, _mode: str) -> "FakeImageObj":
            return self

        def resize(self, size: tuple[int, int], _resample: object = None) -> "FakeImageObj":
            return FakeImageObj(size[0], size[1])

        def getdata(self) -> list[int]:
            return [(i * 17) % 256 for i in range(self.size[0] * self.size[1])]

    return SimpleNamespace(
        open=lambda _buf: FakeImageObj(),
        Resampling=SimpleNamespace(LANCZOS=1),
    )


def test_build_gap_thumbnail_evidence_and_cli_with_mocked_http_and_pillow(tmp_path: Path, monkeypatch, capsys) -> None:
    import sys

    import httpx
    import pytest

    # Build input zip where the first VK clip has a first_frame URL and another has none
    in_zip = _build_exact_input(tmp_path)
    monkeypatch.setattr(gap, "_load_pillow", _make_fake_pillow)

    # Exercise _pick_vk_frame_url, _youtube_thumb_url, _support_label, _dhash
    assert (
        gap._pick_vk_frame_url(
            {
                "first_frame": [
                    {"url": "http://insecure.example/x.jpg", "width": 100, "height": 100},
                    {"url": "https://sun1.userapi.com/small.jpg", "width": 100, "height": 100},
                    {"url": "https://sun1.userapi.com/large.jpg", "width": 400, "height": 400},
                ]
            }
        )
        == "https://sun1.userapi.com/large.jpg"
    )
    assert gap._pick_vk_frame_url({"image": [{"url": "https://example.com/no.jpg"}]}) is None
    with pytest.raises(ValueError, match="invalid YouTube thumbnail kind"):
        gap._youtube_thumb_url("abc", "9")

    assert gap._support_label(None) == "NO_SUPPORTING_VISUAL_EVIDENCE"
    assert (
        gap._support_label({"visual_dhash_distance": 3, "duration_delta_s": 1, "metadata_score": 0.5})
        == "STRONG_SUPPORTING_CANDIDATE"
    )
    assert (
        gap._support_label({"visual_dhash_distance": 9, "duration_delta_s": 2, "metadata_score": 0.1})
        == "POSSIBLE_SUPPORTING_CANDIDATE"
    )
    assert (
        gap._support_label({"visual_dhash_distance": 30, "duration_delta_s": 1, "metadata_score": 0.7})
        == "METADATA_SUPPORTING_CANDIDATE"
    )
    assert (
        gap._support_label({"visual_dhash_distance": 30, "duration_delta_s": 20, "metadata_score": 0.1})
        == "NO_STRONG_MATCH_OBSERVED"
    )

    # Direct _download_image edge cases: rejected host, non-image content-type, HTTP error
    def mock_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "non-image" in url:
            return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html>")
        if "boom" in url:
            return httpx.Response(503, content=b"err")
        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"\xff\xd8\xffJPG")

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_handler))
    ev_rej, st_rej = gap._download_image(
        mock_client, url="https://evil.example/a.jpg", output=tmp_path / "r.jpg", timeout_seconds=5.0
    )
    assert ev_rej is None and st_rej["status"] == "rejected_url"
    ev_html, st_html = gap._download_image(
        mock_client, url="https://i.ytimg.com/non-image.jpg", output=tmp_path / "h.jpg", timeout_seconds=5.0
    )
    assert ev_html is None and st_html["status"] == "non_image_response"
    ev_err, st_err = gap._download_image(
        mock_client, url="https://i.ytimg.com/boom.jpg", output=tmp_path / "e.jpg", timeout_seconds=5.0
    )
    assert ev_err is None and st_err["status"] == "error"

    # Inject a single frame URL on one wall clip by monkeypatching _read_input
    orig_read_input = gap._read_input

    def patched_read_input(path: Path):
        clips, hashes = orig_read_input(path)
        first_key = sorted(clips)[0]
        clips[first_key] = {
            **clips[first_key],
            "first_frame": [{"url": "https://sun1.userapi.com/frame.jpg", "width": 320, "height": 568}],
        }
        return clips, hashes

    monkeypatch.setattr(gap, "_read_input", patched_read_input)
    orig_httpx_client = httpx.Client
    monkeypatch.setattr(
        gap.httpx,
        "Client",
        lambda **_kw: orig_httpx_client(transport=httpx.MockTransport(mock_handler)),
    )

    out_dir = tmp_path / "gap-out"
    out_zip = tmp_path / "gap-out.zip"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "milovi_gap_thumbnail_evidence",
            "--input",
            str(in_zip),
            "--output-dir",
            str(out_dir),
            "--zip-output",
            str(out_zip),
            "--timeout-seconds",
            "10",
        ],
    )
    assert gap.main() == 0
    cli_summary = json.loads(capsys.readouterr().out)
    assert cli_summary["status"] == "partial_network_evidence"
    assert cli_summary["candidate_count"] == 25
    assert cli_summary["provider_writes"] == 0
    assert out_zip.is_file()

    # Re-run fails closed with exit code 2 because output_dir exists
    assert gap.main() == 2
    err_summary = json.loads(capsys.readouterr().out)
    assert err_summary["status"] == "failed"

    # Timeout bounds validation
    with pytest.raises(ValueError, match="timeout_seconds"):
        gap.build_gap_thumbnail_evidence(
            input_zip=in_zip,
            output_dir=tmp_path / "x",
            zip_output=tmp_path / "x.zip",
            timeout_seconds=1.0,
        )
