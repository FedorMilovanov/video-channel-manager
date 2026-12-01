from __future__ import annotations

import copy
import hashlib
import json
import shutil
import struct
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from video_channel_manager.wave_engine import article_prepare as ap
from video_channel_manager.wave_engine.article_prepare import (
    ARTICLE_POLICY_VERSION,
    ArticlePreparationError,
    load_approved_policy,
    prepare_legendary_poet_article_wave,
)
from video_channel_manager.wave_engine.vk_article_provider import (
    VK_ARTICLE_COMMUNITY_ID,
    VK_ARTICLE_OWNER_ID,
    VK_ARTICLE_PROJECT_KEY,
)

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "data" / "editorial" / "legendary-poet-article-wave-202608.json"


def test_approved_legendary_poet_article_policy_is_digest_locked() -> None:
    policy = load_approved_policy(POLICY)
    assert policy["project_key"] == VK_ARTICLE_PROJECT_KEY
    assert policy["vk_community_id"] == VK_ARTICLE_COMMUNITY_ID
    assert policy["vk_owner_id"] == VK_ARTICLE_OWNER_ID
    assert policy["source_repository_commit"] == "85c4303dc683abc6e201ea707a0b4d6f5f19f82c"
    assert policy["policy_sha256"] == ("sha256:af210867d2ea392394e2034cffa9d43c3e1adc632386e9ec4827b033c8fff9a0")
    assert ARTICLE_POLICY_VERSION == "legendary-poet-article-photo-wave-202608-v1"


def test_approved_policy_contains_exact_ten_post_schedule_and_messages() -> None:
    policy = load_approved_policy(POLICY)
    operations = policy["operations"]
    assert len(operations) == 10
    assert [item["ordinal"] for item in operations] == list(range(1, 11))
    assert len({item["operation_id"] for item in operations}) == 10
    assert len({item["guid"] for item in operations}) == 10

    previous: int | None = None
    for operation in operations:
        publish_at = datetime.fromisoformat(operation["publish_at"])
        assert publish_at.hour == 19
        assert publish_at.minute == 0
        assert publish_at.utcoffset() is not None
        assert publish_at.utcoffset().total_seconds() == 3 * 3600
        assert int(publish_at.timestamp()) == operation["publish_date"]
        if previous is not None:
            assert operation["publish_date"] - previous == 2 * 86_400
        previous = operation["publish_date"]

        message = operation["message"]
        expected_message_sha = "sha256:" + hashlib.sha256(message.encode("utf-8")).hexdigest()
        assert operation["message_sha256"] == expected_message_sha
        assert message.count(operation["url"]) == 1
        assert operation["url"].startswith("https://thelegendarypoet.ru/essays/")


def test_policy_json_round_trips_without_ascii_escaping() -> None:
    raw = POLICY.read_text(encoding="utf-8")
    payload = json.loads(raw)
    assert "Лермонтов" in raw
    assert payload["operations"][0]["message"].startswith("🌌")


def _minimal_jpeg(width: int = 1200, height: int = 630) -> bytes:
    sof0 = struct.pack(">BHHB", 8, height, width, 3) + b"\x01\x11\x00\x02\x11\x00\x03\x11\x00"
    seg = b"\xff\xc0" + struct.pack(">H", len(sof0) + 2) + sof0
    return b"\xff\xd8" + seg + b"\xff\xd9"


def test_url_path_policy_and_page_validation_reject_invalid_inputs(tmp_path: Path) -> None:
    assert ap._canonical_url("https://TheLegendaryPoet.ru/essays/test/#frag") == (
        "https://thelegendarypoet.ru/essays/test"
    )
    with pytest.raises(ArticlePreparationError, match="invalid port"):
        ap._canonical_url("https://thelegendarypoet.ru:99999/essays/test")
    with pytest.raises(ArticlePreparationError, match="exact non-empty string"):
        ap._https_url(" https://example.com ", field="url")
    with pytest.raises(ArticlePreparationError, match="absolute HTTPS URL"):
        ap._https_url("http://thelegendarypoet.ru/x", field="url")
    with pytest.raises(ArticlePreparationError, match="must use host"):
        ap._https_url("https://evil.example/x", field="url", required_host="thelegendarypoet.ru")

    with pytest.raises(ArticlePreparationError, match="exact non-empty path"):
        ap._relative_posix("", field="source_path")
    with pytest.raises(ArticlePreparationError, match="normalized repository-relative"):
        ap._relative_posix("../escape.ts", field="source_path")

    assert ap._suffix_for_image("https://x/a", "image/webp") == ".webp"
    assert ap._suffix_for_image("https://x/a", "image/png") == ".png"
    assert ap._suffix_for_image("https://x/a", "image/jpeg") == ".jpg"
    assert ap._suffix_for_image("https://x/a.webp", "application/octet-stream") == ".webp"
    assert ap._suffix_for_image("https://x/a.bin", "application/octet-stream") == ".img"

    base = json.loads(POLICY.read_text(encoding="utf-8"))

    def write_policy(mutated: Any) -> Path:
        if isinstance(mutated, dict) and mutated.get("policy_sha256") != "KEEP_BAD":
            mutated["policy_sha256"] = ap._policy_digest(mutated)
        target = tmp_path / "policy.json"
        target.write_text(json.dumps(mutated, ensure_ascii=False), encoding="utf-8")
        return target

    bad_file = tmp_path / "broken.json"
    bad_file.write_text("{", encoding="utf-8")
    with pytest.raises(ArticlePreparationError, match="Cannot read approved policy"):
        load_approved_policy(bad_file)
    with pytest.raises(ArticlePreparationError, match="JSON object"):
        load_approved_policy(write_policy([]))

    wrong_digest = copy.deepcopy(base)
    wrong_digest["policy_sha256"] = "KEEP_BAD"
    with pytest.raises(ArticlePreparationError, match="self-digest mismatch"):
        load_approved_policy(write_policy(wrong_digest))

    cases: list[tuple[Any, str]] = [
        (lambda p: p.__setitem__("project_key", "other"), "project_key mismatch"),
        (lambda p: p.__setitem__("source_repository_commit", "XYZ"), "lowercase Git SHA"),
        (lambda p: p.__setitem__("operations", p["operations"][:2]), "exactly ten operations"),
        (lambda p: p["operations"][0].__setitem__("ordinal", 9), "wrong ordinal"),
        (lambda p: p["operations"][1].__setitem__("operation_id", p["operations"][0]["operation_id"]), "duplicate ID"),
        (lambda p: p["operations"][0].__setitem__("message", "no link here"), "exact article URL once"),
        (lambda p: p["operations"][0].__setitem__("message_sha256", "sha256:00"), "message digest mismatch"),
        (lambda p: p["operations"][0].__setitem__("publish_date", 0), "publish_date is invalid"),
        (lambda p: p["operations"][0].__setitem__("publish_at", "not-iso"), "publish_at is invalid"),
        (lambda p: p["operations"][0].__setitem__("publish_at", "2026-08-06T19:00:00"), "lacks a timezone"),
        (lambda p: p["operations"][0].__setitem__("publish_at", "2026-08-06T20:00:00+03:00"), "publish time mismatch"),
        (
            lambda p: (
                p["operations"][1].__setitem__("publish_date", p["operations"][0]["publish_date"] + 3600)
                or p["operations"][1].__setitem__("publish_at", "2026-08-06T20:00:00+03:00")
            ),
            "not scheduled for 19:00|must be scheduled for 19:00",
        ),
        (lambda p: p["operations"][0].__setitem__("source_markers", ["only-one"]), "at least two exact source markers"),
    ]
    for mutate, pattern in cases:
        candidate = copy.deepcopy(base)
        mutate(candidate)
        with pytest.raises(ArticlePreparationError, match=pattern):
            load_approved_policy(write_policy(candidate))


def test_prepare_legendary_poet_article_wave_end_to_end_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_root = tmp_path / "repo"
    policy_rel = Path("data/editorial/legendary-poet-article-wave-202608.json")
    policy_dst = repo_root / policy_rel
    policy_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(POLICY, policy_dst)

    policy = json.loads(POLICY.read_text(encoding="utf-8"))
    cover_bytes = b"RIFF\x10\x00\x00\x00WEBPVP8 "
    long_desc = "Подробный источниковедческий и текстологический разбор стихотворения и биографического контекста."

    routes: dict[str, tuple[str, bytes]] = {}
    markers_by_src: dict[str, list[str]] = {}
    for op in policy["operations"]:
        html = (
            "<!doctype html><html><head>"
            f'<link rel="canonical" href="{op["url"]}">'
            f'<meta property="og:url" content="{op["url"]}">'
            f'<meta property="og:image" content="{op["image_url"]}">'
            f'<meta property="og:title" content="{op["article_title"]}">'
            f'<meta property="og:description" content="{long_desc}">'
            '<meta name="robots" content="index,follow">'
            "</head><body>ok</body></html>"
        ).encode("utf-8")
        routes[op["url"]] = ("text/html; charset=utf-8", html)
        routes[op["image_url"]] = ("image/webp", cover_bytes)

        src_url = ap._raw_source_url(policy, op["source_path"])
        markers_by_src.setdefault(src_url, []).extend(op["source_markers"])

        if op.get("image_source_path") is not None:
            img_src_url = ap._raw_source_url(policy, op["image_source_path"])
            routes[img_src_url] = ("image/webp", cover_bytes)

    for src_url, markers in markers_by_src.items():
        routes[src_url] = ("text/plain; charset=utf-8", " :: ".join(markers).encode("utf-8"))

    class _FakeHttpClient:
        def __enter__(self) -> _FakeHttpClient:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def get(self, url: str) -> httpx.Response:
            if url not in routes:
                return httpx.Response(404, request=httpx.Request("GET", url))
            ctype, body = routes[url]
            return httpx.Response(
                200,
                headers={"content-type": ctype},
                content=body,
                request=httpx.Request("GET", url),
            )

    monkeypatch.setattr(ap, "_ArticleHttpClient", _FakeHttpClient)
    monkeypatch.setattr(ap.shutil, "which", lambda _tool: "/usr/bin/ffmpeg")

    def fake_ffmpeg_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        out_jpg = Path(cmd[-1])
        out_jpg.write_bytes(_minimal_jpeg(1200, 630))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(ap.subprocess, "run", fake_ffmpeg_run)

    output_root = repo_root / "data" / "operator" / "legendary-poet-article-wave-202608"
    summary = prepare_legendary_poet_article_wave(
        policy_path=policy_dst,
        repository_root=repo_root,
        output_root=output_root,
    )

    assert summary["status"] == "prepared"
    assert summary["assets"] == 10
    assert summary["canary"]["operation_count"] == 1
    assert summary["batch"]["operation_count"] == 9
    assert (output_root / "README.md").is_file()
    assert (output_root / "preparation-summary.json").is_file()
    assert (output_root / "canary" / "operator-request.json").is_file()
    assert (output_root / "batch" / "operator-request.json").is_file()

    # Re-running against a populated output directory fails closed.
    with pytest.raises(ArticlePreparationError, match="Output root is not empty"):
        prepare_legendary_poet_article_wave(
            policy_path=policy_dst,
            repository_root=repo_root,
            output_root=output_root,
        )

    # Verify page error branches quickly with isolated _verify_page calls.
    op0 = policy["operations"][0]
    http = _FakeHttpClient()
    routes[op0["url"]] = ("application/json", b"{}")
    with pytest.raises(ArticlePreparationError, match="not HTML"):
        ap._verify_page(http, operation=op0)  # type: ignore[arg-type]

    noindex_html = (
        f'<link rel="canonical" href="{op0["url"]}">'
        f'<meta property="og:image" content="{op0["image_url"]}">'
        f'<meta property="og:title" content="{op0["article_title"]}">'
        f'<meta property="og:description" content="{long_desc}">'
        '<meta name="robots" content="noindex">'
    ).encode("utf-8")
    routes[op0["url"]] = ("text/html", noindex_html)
    with pytest.raises(ArticlePreparationError, match="marked noindex"):
        ap._verify_page(http, operation=op0)  # type: ignore[arg-type]
