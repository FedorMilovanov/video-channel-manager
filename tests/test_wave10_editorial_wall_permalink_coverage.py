from __future__ import annotations

import json
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from video_channel_manager import telegram_research_public_permalink_probe as probe_mod
from video_channel_manager.editorial import _content_validation_support as cvs
from video_channel_manager.platforms.vk import wall_wave as ww
from video_channel_manager.platforms.youtube import comment_content as yt_cc
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_multichannel_transport import render_message_payload

ROOT = Path(__file__).resolve().parents[1]
PROFILE_PATH = ROOT / "content/telegram/channels/lordchrist.json"


def test_content_validation_support_all_branches() -> None:
    assert cvs._string_list("not-a-list") == []
    assert cvs._string_list([" a ", 1, "b"]) == ["a", "b"]
    assert cvs._object("not-a-dict") == {}
    assert cvs._object({"k": 1}) == {"k": 1}

    assert cvs._valid_aware_datetime(123) is False
    assert cvs._valid_aware_datetime("   ") is False
    assert cvs._valid_aware_datetime("not-iso") is False
    assert cvs._valid_aware_datetime("2026-10-01T12:00:00") is False
    assert cvs._valid_aware_datetime("2026-10-01T12:00:00Z") is True

    errs: list[str] = []
    assert cvs._string_field({}, "opt", location="loc", errors=errs, optional=True) == ""
    assert cvs._string_field({"opt": 1}, "opt", location="loc", errors=errs, optional=True) == ""
    assert cvs._validate_string_list("bad", location="loc", errors=errs) == []
    assert cvs._validate_string_list(["ok", 1], location="loc", errors=errs) == ["ok"]
    assert len(errs) >= 3

    # _source_validation branches
    s_errs, _, _ = cvs._source_validation({"sources": "bad"})
    assert s_errs == ["sources must be a list"]

    s_errs2, by_id, urls = cvs._source_validation(
        {
            "sources": [
                "bad",
                {"source_id": ""},
                {"source_id": "!bad!", "title": "", "url": "not-a-url"},
                {"source_id": "src-valid", "title": "Valid", "path": "../escape.md"},
                {"source_id": "src-valid", "title": "Dup", "path": "docs/x.md"},
                {"source_id": "src-both", "title": "Both"},
            ]
        }
    )
    assert "sources[0] must be an object" in s_errs2
    assert "sources[1].source_id cannot be blank" in s_errs2
    assert "duplicate source_id: src-valid" in s_errs2
    assert any("unsafe repository path" in e for e in s_errs2)
    assert any("must declare exactly one" in e for e in s_errs2)
    assert "src-valid" in by_id
    assert urls == set()

    # _validate_rendering_metadata & _validate_platform_metadata
    assert cvs._validate_rendering_metadata(None) == []
    assert cvs._validate_rendering_metadata("bad") == ["rendering_metadata must be an object"]
    assert cvs._validate_rendering_metadata({"preferred_link_order": 123}) == [
        "rendering_metadata.preferred_link_order must be a list or object"
    ]
    rm_errs = cvs._validate_rendering_metadata(
        {
            "preferred_link_order": {
                "   ": ["site"],
                "bogus": ["site"],
                "youtube.bogus": ["site"],
                "default": ["", "site", "site", "unknown_kind"],
            }
        }
    )
    assert any("keys must be nonblank" in e for e in rm_errs)
    assert any("unsupported preferred_link_order target: bogus" in e for e in rm_errs)
    assert any("unsupported preferred_link_order target: youtube.bogus" in e for e in rm_errs)
    assert any("cannot contain blanks" in e for e in rm_errs)
    assert any("cannot contain duplicates" in e for e in rm_errs)
    assert any("unsupported link kinds" in e for e in rm_errs)

    pm_errs1 = cvs._validate_platform_metadata(
        {"platform_suitability": None, "platform_targets": "bad"}, schema_is_canonical=True
    )
    assert "canonical content requires explicit platform_suitability" in pm_errs1
    assert "platform_targets must be an object" in pm_errs1

    pm_errs2 = cvs._validate_platform_metadata(
        {
            "platform_suitability": {},
            "platform_targets": {
                1: "x",  # type: ignore[dict-item]
                "k1": 2,
                "k2": "   ",
                "k3": "has space",
                "youtube": "UC123",
                "bogus.surface": "id",
                "youtube.bogus": "id",
                "instagram.feed": "@handle",
                "youtube.comment": "UC123",
            },
        },
        schema_is_canonical=True,
    )
    assert "canonical platform_suitability cannot be empty" in pm_errs2
    assert any("numeric Instagram provider account ID" in e for e in pm_errs2)
    assert any("not enabled by platform_suitability" in e for e in pm_errs2)

    pm_errs3 = cvs._validate_platform_metadata(
        {
            "platform_suitability": {
                1: ["comment"],  # type: ignore[dict-item]
                "unknown": ["x"],
                "youtube": ["", "comment", "comment", "bogus"],
                "vk": [],
            },
            "platform_targets": {"unknown_legacy": "val"},
        },
        schema_is_canonical=False,
    )
    assert any("unsupported platform_suitability platform" in e for e in pm_errs3)
    assert any("unsupported platform target: unknown_legacy" in e for e in pm_errs3)


def test_youtube_comment_content_v1_and_v2_validation_branches() -> None:
    assert yt_cc.validate_comment_content({"schema_version": 99}) == ["schema_version must be one of [1, 2]"]
    with pytest.raises(ValueError, match="Unsupported comment content schema version"):
        yt_cc.render_comment_content({"schema_version": 99})

    # Legacy v1 validation branches
    v1_errs = yt_cc.validate_comment_content(
        {
            "schema_name": "wrong",
            "schema_version": 1,
            "status": "approved",
            "channel_id": "",
            "video_id": "",
            "sources": "bad",
            "source_ids": [],
            "comment_text": "",
        },
        expected_channel_id="UCexpected",
    )
    assert any("schema_name must be" in e for e in v1_errs)
    assert "channel_id cannot be blank" in v1_errs
    assert "video_id cannot be blank" in v1_errs
    assert "approved content requires reviewed_at" in v1_errs
    assert "sources must be a list" in v1_errs
    assert "source_ids must contain at least one source" in v1_errs

    v1_errs2 = yt_cc.validate_comment_content(
        {
            "schema_name": yt_cc.CONTENT_SCHEMA_NAME,
            "schema_version": 1,
            "status": "unknown",
            "channel_id": "UCother",
            "video_id": "vid1",
            "sources": [
                {"source_id": "s1", "url": "https://rvb.ru/poem"},
            ],
            "source_ids": ["", "s1", "s1", "missing"],
            "comment_text": "Читаем стихотворение: https://unapproved.example.org/x",
        },
        expected_channel_id="UCexpected",
    )
    assert "unsupported editorial status" in v1_errs2
    assert "channel_id does not match the requested channel" in v1_errs2
    assert "source_ids cannot contain blanks" in v1_errs2
    assert "source_ids cannot contain duplicates" in v1_errs2
    assert any("missing from sources" in e for e in v1_errs2)
    assert any("URLs absent from sources" in e for e in v1_errs2)

    # _source_map unsafe path & duplicate
    for bad_sources, match in [
        (["bad"], r"sources\[0\] must be an object"),
        ([{"source_id": ""}], "cannot be blank"),
        ([{"source_id": "s1", "path": "a.md"}, {"source_id": "s1", "path": "b.md"}], "duplicate source_id"),
        ([{"source_id": "s1"}], "must declare exactly one"),
        ([{"source_id": "s1", "path": "../secret.md"}], "unsafe repository path"),
    ]:
        with pytest.raises(ValueError, match=match):
            yt_cc._source_map({"sources": bad_sources})

    # _validate_v2_youtube_rules branches
    v2_errs = yt_cc._validate_v2_youtube_rules(
        {
            "profile": "unknown",
            "variation_key": "",
            "fact": "not-a-dict",
        }
    )
    assert "schema v2 requires a supported profile" in v2_errs
    assert "schema v2 requires variation_key" in v2_errs
    assert "schema v2 fact must be an object" in v2_errs

    v2_errs2 = yt_cc._validate_v2_youtube_rules(
        {
            "profile": "short",
            "variation_key": "v1",
            "fact": {"heading": "🔵 bad*", "text": "short"},
            "question": {"lead": "*unbalanced", "text": "too short"},
            "links": [
                {"kind": "site", "label": "bad"},
                {"kind": "playlist", "label": "bad"},
                {"kind": "vk", "label": "bad"},
                {"kind": "primary_text", "label": "bad"},
            ],
        }
    )
    v2_errs_bad_link = yt_cc._validate_v2_youtube_rules(
        {
            "profile": "long_form_poetry",
            "variation_key": "v1",
            "fact": {"heading": "*ok heading*", "text": "x" * 120},
            "links": ["not-dict", {"kind": "bogus", "label": "x"}, {"kind": "bogus", "label": "x"}],
        }
    )
    assert any("links[0] must be an object" in e for e in v2_errs_bad_link)
    assert any("cannot repeat the same kind" in e for e in v2_errs_bad_link)
    assert any("unbalanced emphasis" in e for e in v2_errs2)
    assert any("colored circle markers" in e for e in v2_errs2)
    assert any("question.lead" in e for e in v2_errs2)
    assert any("question.text" in e for e in v2_errs2)
    assert any("site link label" in e for e in v2_errs2)
    assert any("playlist link label" in e for e in v2_errs2)
    assert any("VK link label" in e for e in v2_errs2)
    assert any("primary-text link label" in e for e in v2_errs2)
    assert any("missing link kinds: full_version" in e for e in v2_errs2)


def test_vk_wall_wave_policy_bundle_preflight_and_postflight(tmp_path: Path) -> None:
    community_id = 235216998
    now = datetime(2026, 8, 1, 12, 0, tzinfo=UTC)
    operations: list[dict[str, Any]] = []
    videos_audit: list[dict[str, Any]] = []
    for idx in range(1, 13):
        pub_dt = now + timedelta(days=idx)
        vid = f"-{community_id}_{100 + idx}"
        msg = f"Пост №{idx}\nhttps://example.org/{idx}"
        operations.append(
            {
                "operation_id": f"op-{idx:02d}",
                "video_id": vid,
                "video_title": f"Видео {idx}",
                "attachment": f"video{vid}",
                "expected_source_state": "unposted",
                "mode": "postponed",
                "publish_date": int(pub_dt.timestamp()),
                "publish_at": pub_dt.isoformat(),
                "message": msg,
                "message_sha256": ww.message_sha256(msg),
                "required_url": f"https://example.org/{idx}",
            }
        )
        videos_audit.append({"video_id": vid, "title": f"Видео {idx}", "state": "unposted"})

    audit_body: dict[str, Any] = {
        "schema_name": ww.VK_WALL_WAVE_SOURCE_SCHEMA,
        "schema_version": 1,
        "read_only": True,
        "community_id": community_id,
        "summary": {"videos": 12},
        "videos": videos_audit,
    }
    audit_body["audit_sha256"] = ww.canonical_sha256(audit_body)

    files_map: dict[str, bytes] = {
        "00-videos.json": b"[]",
        "01-published-wall-posts.json": b"[]",
        "02-postponed-wall-posts.json": b"[]",
        "03-wall-content-audit.json": json.dumps(audit_body).encode("utf-8"),
        "04-wall-content-audit.md": b"# Audit\n",
        "README.txt": b"readme\n",
    }
    manifest_body = {
        "schema_name": ww.VK_WALL_WAVE_SOURCE_HANDOFF_SCHEMA,
        "schema_version": 1,
        "mode": "read-only",
        "community_id": community_id,
        "audit_sha256": audit_body["audit_sha256"],
        "summary": audit_body["summary"],
        "files": [
            {"name": name, "size_bytes": len(raw), "sha256": ww.sha256_bytes(raw)} for name, raw in files_map.items()
        ],
    }
    bundle_path = tmp_path / "audit-bundle.zip"
    with zipfile.ZipFile(bundle_path, "w") as zf:
        for name, raw in files_map.items():
            zf.writestr(name, raw)
        zf.writestr("manifest.json", json.dumps(manifest_body).encode("utf-8"))

    policy: dict[str, Any] = {
        "schema_name": ww.VK_WALL_WAVE_POLICY_SCHEMA,
        "schema_version": ww.VK_WALL_WAVE_POLICY_VERSION,
        "community_id": community_id,
        "decision_set_id": "vk-wall-wave-202608",
        "source_audit_bundle_name": bundle_path.name,
        "source_audit_bundle_sha256": ww.sha256_bytes(bundle_path.read_bytes()),
        "source_audit_sha256": audit_body["audit_sha256"],
        "source_audit_summary": audit_body["summary"],
        "operations": operations,
        "summary": {
            "first_publish_at": operations[0]["publish_at"],
            "immediate_posts": 0,
            "last_publish_at": operations[-1]["publish_at"],
            "postponed_posts": 12,
            "unique_videos": 12,
        },
    }
    policy["policy_sha256"] = ww.calculate_wall_wave_policy_sha256(policy)

    ww.validate_wall_wave_policy(policy)
    _audit_out, ver_out = ww.verify_source_audit_bundle(bundle_path, policy)
    assert ver_out["status"] == "verified"

    # Preflight ready -> comparable -> postflight verified
    preflight_ready = ww.build_wall_wave_preflight(policy, published_posts=[], postponed_posts=[], now=now)
    assert preflight_ready["ready"] == 12
    comp = ww.comparable_preflight(preflight_ready)
    assert comp["ready"] == 12
    with pytest.raises(ValueError, match="still contains ready"):
        ww.verify_wall_wave_postflight(policy, preflight_ready)

    applied_postponed = [
        {
            "owner_id": -community_id,
            "id": 500 + idx,
            "date": op["publish_date"],
            "text": op["message"],
            "attachments": [{"type": "video", "video": {"owner_id": -community_id, "id": 100 + idx}}],
        }
        for idx, op in enumerate(operations, start=1)
    ]
    postflight = ww.build_wall_wave_preflight(policy, published_posts=[], postponed_posts=applied_postponed, now=now)
    verified = ww.verify_wall_wave_postflight(policy, postflight)
    assert verified["status"] == "verified_completed"
    assert verified["verified_postponed"] == 12

    assert ww.wall_post_id(42) == 42
    assert ww.wall_post_id({"post_id": 99}) == 99
    with pytest.raises(ValueError, match="no positive post ID"):
        ww.wall_post_id({"post_id": 0})
    with pytest.raises(ValueError, match="cannot be negative"):
        ww.build_wall_wave_preflight(policy, published_posts=[], postponed_posts=[], minimum_future_seconds=-1)
    with pytest.raises(ValueError, match="timezone-aware"):
        ww.build_wall_wave_preflight(policy, published_posts=[], postponed_posts=[], now=datetime(2026, 8, 1, 12, 0))


def test_public_permalink_probe_parser_ambiguous_errors_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    profile = load_channel_profile(PROFILE_PATH)
    payload = render_message_payload(
        profile,
        publication_id="lordchrist-pub-test-1",
        html_text="<b>📖 Заголовок</b>\n\nТочный текст без ссылок.",
    )

    embed_html_10 = (
        '<div class="tgme_widget_message" data-post="lordchrist/10">'
        '<div class="tgme_widget_message_text"><img alt="📖"/> Заголовок<br/><br/>Точный текст без ссылок.</div>'
        "</div>"
    )
    embed_html_11 = embed_html_10.replace("lordchrist/10", "lordchrist/11")

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if "/10?" in url:
            return httpx.Response(200, text=embed_html_10, headers={"content-type": "text/html"}, request=req)
        if "/11?" in url:
            return httpx.Response(200, text=embed_html_11, headers={"content-type": "text/html"}, request=req)
        return httpx.Response(404, request=req)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    amb = probe_mod.probe_public_permalinks(
        payload=payload,
        channel_username="@lordchrist",
        first_message_id=10,
        last_message_id=12,
        historical_run_id="r1",
        historical_run_attempt="1",
        historical_outcome_artifact_sha256="sha256:" + "a" * 64,
        client=client,
    )
    assert amb.status == "ambiguous"
    assert len(amb.candidates) == 2

    # Range & HTTP status/content-type guards
    with pytest.raises(ValueError, match="invalid Telegram message-id scan range"):
        probe_mod.probe_public_permalinks(
            payload=payload,
            channel_username="@testchan",
            first_message_id=10,
            last_message_id=9,
            historical_run_id="r1",
            historical_run_attempt="1",
            historical_outcome_artifact_sha256="sha256:" + "a" * 64,
            client=client,
        )
    with pytest.raises(ValueError, match="exceeds 51 ids"):
        probe_mod.probe_public_permalinks(
            payload=payload,
            channel_username="@testchan",
            first_message_id=1,
            last_message_id=60,
            historical_run_id="r1",
            historical_run_attempt="1",
            historical_outcome_artifact_sha256="sha256:" + "a" * 64,
            client=client,
        )

    client_500 = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(500, request=req)))
    with pytest.raises(ValueError, match="unexpected public Telegram status 500"):
        probe_mod.probe_public_permalinks(
            payload=payload,
            channel_username="@testchan",
            first_message_id=10,
            last_message_id=10,
            historical_run_id="r1",
            historical_run_attempt="1",
            historical_outcome_artifact_sha256="sha256:" + "a" * 64,
            client=client_500,
        )

    client_json = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, text="{}", headers={"content-type": "application/json"}, request=req)
        )
    )
    with pytest.raises(ValueError, match="unexpected public Telegram content type"):
        probe_mod.probe_public_permalinks(
            payload=payload,
            channel_username="@testchan",
            first_message_id=10,
            last_message_id=10,
            historical_run_id="r1",
            historical_run_attempt="1",
            historical_outcome_artifact_sha256="sha256:" + "a" * 64,
            client=client_json,
        )

    # Model validator guards
    dumped = amb.model_dump(mode="json")
    with pytest.raises(ValidationError, match="must not precede"):
        probe_mod.TelegramResearchPublicPermalinkProbe.model_validate(
            {**dumped, "first_message_id": 20, "last_message_id": 10}
        )
    with pytest.raises(ValidationError, match="at most 51 ids"):
        probe_mod.TelegramResearchPublicPermalinkProbe.model_validate(
            {**dumped, "first_message_id": 1, "last_message_id": 60}
        )
    with pytest.raises(ValidationError, match="requires exactly 1"):
        probe_mod.TelegramResearchPublicPermalinkProbe.model_validate({**dumped, "status": "found"})

    # CLI main() via monkeypatched _release_message_payload + probe_public_permalinks
    monkeypatch.setattr(probe_mod, "_release_message_payload", lambda *_a: payload)
    monkeypatch.setattr(probe_mod, "probe_public_permalinks", lambda **_kw: amb)
    out_file = tmp_path / "probe-out.json"
    assert (
        probe_mod.main(
            [
                "--release",
                "rel.json",
                "--publication-id",
                "pub-test-1",
                "--channel-username",
                "@testchan",
                "--first-message-id",
                "10",
                "--last-message-id",
                "12",
                "--historical-run-id",
                "r1",
                "--historical-run-attempt",
                "1",
                "--historical-outcome-artifact-sha256",
                "sha256:" + "a" * 64,
                "--output",
                str(out_file),
            ]
        )
        == 0
    )
    assert out_file.is_file()
    assert '"status": "ambiguous"' in capsys.readouterr().out
