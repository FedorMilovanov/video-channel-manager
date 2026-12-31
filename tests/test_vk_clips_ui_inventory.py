from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any

import pytest

from video_channel_manager.platforms.vk import clips_ui_inventory
from video_channel_manager.platforms.vk.clips_ui_inventory import (
    MILOVI_PUBLIC_CLIPS_URL,
    build_vk_clips_ui_inventory,
)

MILOVI_COMMUNITY_ID = 68859909
MILOVI_OWNER_ID = -68859909
KNOWN_SHREK_CLIP = "-68859909_456239130"


def test_network_short_video_extraction_keeps_exact_owner_and_counts_foreign_noise() -> None:
    records: dict[str, dict[str, Any]] = {}
    foreign: set[str] = set()
    payload = {
        "response": {
            "items": [
                {
                    "type": "short_video",
                    "owner_id": MILOVI_OWNER_ID,
                    "id": 456239130,
                    "title": "Торт со Шреком",
                    "description": "Milovi Cake",
                },
                {
                    "type": "short_video",
                    "owner_id": -235216998,
                    "id": 456240001,
                    "title": "Poet recommendation",
                },
                {
                    "type": "video",
                    "owner_id": MILOVI_OWNER_ID,
                    "id": 456239135,
                },
            ]
        }
    }

    observed = clips_ui_inventory._merge_network_payload(
        payload,
        owner_id=MILOVI_OWNER_ID,
        target_records=records,
        foreign_remote_ids=foreign,
    )

    assert observed == 2
    assert sorted(records) == [KNOWN_SHREK_CLIP]
    assert records[KNOWN_SHREK_CLIP]["type"] == "short_video"
    assert records[KNOWN_SHREK_CLIP]["evidence_sources"] == ["network_json_type_short_video"]
    assert foreign == {"-235216998_456240001"}


def test_dom_clip_links_are_deduplicated_and_query_strings_are_not_persisted() -> None:
    records: dict[str, dict[str, Any]] = {}
    foreign: set[str] = set()
    rows = [
        {
            "href": "https://vk.com/clip-68859909_456239130?c=1&tracking=secret",
            "text": "Торт со Шреком",
            "context": "Торт со Шреком от Milovi Cake",
        },
        {
            "href": "https://vk.com/clip-68859909_456239130?c=2",
            "title": "Торт со Шреком",
        },
    ]

    clips_ui_inventory._merge_dom_rows(
        rows,
        owner_id=MILOVI_OWNER_ID,
        target_records=records,
        foreign_remote_ids=foreign,
    )

    assert sorted(records) == [KNOWN_SHREK_CLIP]
    record = records[KNOWN_SHREK_CLIP]
    assert record["canonical_permalink"] == "https://vk.com/clip-68859909_456239130"
    assert record["observed_href_paths"] == ["https://vk.com/clip-68859909_456239130"]
    assert "tracking" not in str(record)
    assert foreign == set()


def test_snapshot_keeps_public_ui_observation_bounded_and_non_authorizing(monkeypatch) -> None:
    probe = {
        "status": "ok_bounded_ui_observation",
        "requested_url": MILOVI_PUBLIC_CLIPS_URL,
        "final_url": MILOVI_PUBLIC_CLIPS_URL,
        "page_title": "Milovi Cake",
        "browser_executable_name": "browser.exe",
        "playwright_version": "1.54.0",
        "headless": False,
        "persistent_profile_used": False,
        "scroll_iterations": 14,
        "stable_rounds_observed": 5,
        "stable_rounds_required": 5,
        "reached_stable_end": True,
        "response_json_documents": 3,
        "network_short_video_observations": 2,
        "foreign_clip_identity_count": 1,
        "blocked_hints": [],
        "interaction_evidence": {
            "navigation_calls": 1,
            "scroll_calls": 14,
            "dom_reads": True,
            "network_response_reads": True,
            "click_calls": 0,
            "form_fill_calls": 0,
            "keyboard_submit_calls": 0,
        },
        "clips": [
            {
                "remote_id": KNOWN_SHREK_CLIP,
                "owner_id": MILOVI_OWNER_ID,
                "video_id": 456239130,
                "type": "short_video",
                "is_native_clip": True,
                "title": "Торт со Шреком",
                "description": "",
                "canonical_permalink": "https://vk.com/clip-68859909_456239130",
                "observed_href_paths": ["https://vk.com/clip-68859909_456239130"],
                "evidence_sources": ["dom_clip_href"],
            }
        ],
    }
    monkeypatch.setattr(clips_ui_inventory, "_run_playwright_probe", lambda **kwargs: probe)

    snapshot = build_vk_clips_ui_inventory(
        project_key="milovi-cake",
        community_id=MILOVI_COMMUNITY_ID,
        owner_id=MILOVI_OWNER_ID,
        required_remote_ids=[KNOWN_SHREK_CLIP],
    )

    assert snapshot["schema"] == "vk-clips-browser-ui-read-v1"
    assert snapshot["project_key"] == "milovi-cake"
    assert snapshot["read_only"] is True
    assert snapshot["provider_writes"] == 0
    assert snapshot["provider_mutation_authorized"] is False
    assert snapshot["transport"] == "browser_ui_read"
    assert snapshot["coverage"]["clip_count"] == 1
    assert snapshot["coverage"]["required_remote_ids_found"] == [KNOWN_SHREK_CLIP]
    assert snapshot["coverage"]["required_remote_ids_missing"] == []
    assert snapshot["coverage"]["bounded_ui_end_observed"] is True
    assert snapshot["coverage"]["surface_complete_claim"] is False
    assert snapshot["browser_probe"]["interaction_evidence"]["click_calls"] == 0


def test_reader_rejects_cross_project_or_wrong_route_before_browser_probe(monkeypatch) -> None:
    called = False

    def fake_probe(**kwargs: Any) -> dict[str, Any]:
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(clips_ui_inventory, "_run_playwright_probe", fake_probe)

    with pytest.raises(ValueError, match="intentionally scoped"):
        build_vk_clips_ui_inventory(
            project_key="legendary-poet",
            community_id=235216998,
            owner_id=-235216998,
        )

    with pytest.raises(ValueError, match="unexpected Milovi public Clips route"):
        build_vk_clips_ui_inventory(
            project_key="milovi-cake",
            community_id=MILOVI_COMMUNITY_ID,
            owner_id=MILOVI_OWNER_ID,
            url="https://vkvideo.ru/@thelegendarypoet/clips",
        )

    assert called is False


def test_browser_probe_source_contains_no_click_fill_or_submit_primitives() -> None:
    source = inspect.getsource(clips_ui_inventory._run_playwright_probe)
    forbidden = (
        ".click(",
        ".dblclick(",
        ".fill(",
        ".press(",
        ".check(",
        ".uncheck(",
        ".select_option(",
        ".set_input_files(",
        ".tap(",
    )
    assert not any(token in source for token in forbidden)
    assert "page.goto(" in source
    assert "window.scrollTo" not in source  # scrolling is confined to the fixed constant, not ad-hoc JS.


def test_browser_autodiscovery_accepts_explicit_existing_executable(tmp_path: Path) -> None:
    executable = tmp_path / "browser.exe"
    executable.write_bytes(b"placeholder")
    assert clips_ui_inventory._resolve_browser_executable(executable) == executable.resolve()


def test_playwright_probe_scroll_loop_and_cli_roundtrip(tmp_path: Path, monkeypatch, capsys) -> None:
    import json
    import sys
    from types import SimpleNamespace

    import pytest

    exe = tmp_path / "chrome.exe"
    exe.write_bytes(b"bin")

    # Discovery via Windows-style env vars + error paths
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "pf"))
    monkeypatch.delenv("ProgramFiles(x86)", raising=False)
    with pytest.raises(RuntimeError, match="no supported installed Chromium browser"):
        clips_ui_inventory._resolve_browser_executable(None)
    with pytest.raises(RuntimeError, match="browser executable does not exist"):
        clips_ui_inventory._resolve_browser_executable(tmp_path / "missing.exe")

    # Required ID and bounds validation
    with pytest.raises(ValueError, match="does not belong to exact Milovi owner"):
        clips_ui_inventory._normalize_required_remote_ids(["-235216998_1"], owner_id=MILOVI_OWNER_ID)
    with pytest.raises(ValueError, match="invalid required Clip ID"):
        clips_ui_inventory._normalize_required_remote_ids(["-68859909_abc"], owner_id=MILOVI_OWNER_ID)
    with pytest.raises(ValueError, match="must be unique"):
        clips_ui_inventory._normalize_required_remote_ids(
            [KNOWN_SHREK_CLIP, KNOWN_SHREK_CLIP], owner_id=MILOVI_OWNER_ID
        )
    for bad_kwargs in (
        {"max_scrolls": 0},
        {"stable_rounds_required": 1},
        {"wait_ms": 50},
    ):
        with pytest.raises(ValueError):
            build_vk_clips_ui_inventory(
                project_key="milovi-cake",
                community_id=MILOVI_COMMUNITY_ID,
                owner_id=MILOVI_OWNER_ID,
                **bad_kwargs,
            )

    # Fake Playwright module exercising persistent & ephemeral contexts, response listener, scroll stabilization
    class FakeResponse:
        def __init__(self, url: str, ctype: str, payload: Any) -> None:
            self.url = url
            self.headers = {"content-type": ctype}
            self._payload = payload

        def json(self) -> Any:
            if isinstance(self._payload, Exception):
                raise self._payload
            return self._payload

    class FakePage:
        def __init__(self, dom_rows: list[dict[str, str]], body_text: str = "Milovi clips") -> None:
            self._dom_rows = dom_rows
            self._body_text = body_text
            self.url = "https://vkvideo.ru/@milovi_cake/clips?secret=1"
            self._listeners: list[Any] = []

        def on(self, event: str, cb: Any) -> None:
            if event == "response":
                self._listeners.append(cb)

        def goto(self, _url: str, **_kwargs: Any) -> None:
            for cb in self._listeners:
                cb(FakeResponse("https://evil.example/api", "application/json", {}))
                cb(FakeResponse("https://vkvideo.ru/img.png", "image/png", {}))
                cb(FakeResponse("https://vkvideo.ru/bad", "application/json", ValueError("bad json")))
                cb(
                    FakeResponse(
                        "https://vkvideo.ru/al_video.php",
                        "application/json; charset=utf-8",
                        {
                            "items": [
                                {
                                    "type": "short_video",
                                    "owner_id": MILOVI_OWNER_ID,
                                    "id": 456239130,
                                    "title": "Шрек",
                                },
                                {"type": "short_video", "owner_id": True, "id": 1},
                            ]
                        },
                    )
                )

        def wait_for_timeout(self, _ms: int) -> None:
            return

        def evaluate(self, script: str) -> Any:
            if "querySelectorAll" in script:
                return self._dom_rows
            if "innerHeight" in script:
                return {"scrollHeight": 1000, "scrollY": 500, "innerHeight": 500}
            if "innerText" in script:
                return self._body_text
            return None

        def title(self) -> str:
            return "Milovi Cake Clips"

    class FakeContext:
        def __init__(self, page: FakePage) -> None:
            self.pages = [page]
            self.closed = False

        def new_page(self) -> FakePage:
            return self.pages[0]

        def close(self) -> None:
            self.closed = True

    def install_fake_playwright(dom_rows: list[dict[str, str]], body_text: str = "", emit_clips: bool = True) -> None:
        page = FakePage(dom_rows, body_text)
        if not emit_clips:
            page.goto = lambda _u, **_kw: None  # type: ignore[method-assign]
        ctx = FakeContext(page)

        class FakeBrowser:
            def new_context(self) -> FakeContext:
                return ctx

            def close(self) -> None:
                return

        class FakeChromium:
            def launch_persistent_context(self, **_kw: Any) -> FakeContext:
                return ctx

            def launch(self, **_kw: Any) -> FakeBrowser:
                return FakeBrowser()

        class FakeMgr:
            def __enter__(self) -> Any:
                return SimpleNamespace(chromium=FakeChromium())

            def __exit__(self, *_args: Any) -> None:
                return

        monkeypatch.setattr(
            clips_ui_inventory.importlib,
            "import_module",
            lambda _name: SimpleNamespace(sync_playwright=FakeMgr),
        )

    install_fake_playwright(
        [
            {"href": "https://vk.com/clip-68859909_456239130?q=1", "title": "Шрек"},
            {"href": "https://vk.com/clip-235216998_456240001", "title": "Foreign"},
        ]
    )

    out_path = tmp_path / "out" / "inventory.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "clips_ui_inventory",
            "--project",
            "milovi-cake",
            "--community",
            str(MILOVI_COMMUNITY_ID),
            "--owner-id",
            str(MILOVI_OWNER_ID),
            f"--require-remote-id={KNOWN_SHREK_CLIP}",
            "--browser-executable",
            str(exe),
            "--profile-dir",
            str(tmp_path / "profile"),
            "--max-scrolls",
            "5",
            "--stable-rounds",
            "2",
            "--wait-ms",
            "250",
            "--output",
            str(out_path),
        ],
    )
    assert clips_ui_inventory.main() == 0
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["status"] == "ok_bounded_ui_observation"
    assert cli_out["clips"] == 1
    assert cli_out["required_found"] == [KNOWN_SHREK_CLIP]
    assert out_path.is_file()

    # Blocked/login status when no clips and captcha hint in body
    install_fake_playwright([], body_text="Пожалуйста, войдите или пройдите captcha", emit_clips=False)
    blocked_probe = clips_ui_inventory._run_playwright_probe(
        url=MILOVI_PUBLIC_CLIPS_URL,
        owner_id=MILOVI_OWNER_ID,
        browser_executable=exe,
        profile_dir=None,
        headless=True,
        max_scrolls=1,
        stable_rounds_required=2,
        wait_ms=250,
    )
    assert blocked_probe["status"] == "blocked_or_login_required"
    assert "captcha" in blocked_probe["blocked_hints"]

    # CLI failure path writes failure receipt and exits 2
    err_out = tmp_path / "failed.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "clips_ui_inventory",
            "--project",
            "wrong-project",
            "--community",
            "1",
            "--owner-id",
            "-1",
            "--output",
            str(err_out),
        ],
    )
    assert clips_ui_inventory.main() == 2
    assert json.loads(err_out.read_text(encoding="utf-8"))["status"] == "failed_before_inventory"


def test_ui_routes_do_not_turn_foreign_recommendations_or_tracking_into_clips():
    hrefs = [
        "https://vk.com/clip-777_5?ref=clip-68859909_191",
        "https://outside.invalid/clip-68859909_192",
        "https://vk.com/clip-68859909_0",
        "https://vk.com/clip-68859909_193extra",
        "https://vk.com/query#clip-68859909_194",
        "https://vk.com/?z=clip-68859909_195&z=clip-68859909_196",
        "https://vk.com@outside.invalid/clip-68859909_197",
        "https://[broken/clip-68859909_198",
        "/clip-68859909_199?z=clip-68859909_200",
        "https://m.vk.com/clips?z=clip-68859909_201%2Ffeed&track=secret",
        "https://vkvideo.ru/@milovi_cake/clip-68859909_202/",
        "https://vk.ru/clips?z=not-a-clip",
    ]
    records: dict[str, dict[str, Any]] = {}
    foreign: set[str] = set()
    clips_ui_inventory._merge_dom_rows(
        [None, *({"href": href} for href in hrefs)],
        owner_id=MILOVI_OWNER_ID,
        target_records=records,
        foreign_remote_ids=foreign,
    )
    assert set(records) == {"-68859909_199", "-68859909_201", "-68859909_202"}
    assert foreign == {"-777_5"}
    assert "secret" not in repr(records)


@pytest.mark.parametrize(
    "change",
    [
        {"owner_id": -777},
        {"remote_id": "-68859909_fake"},
        {"remote_id": "-68859909_10"},
        {"video_id": True},
        {"video_id": 0},
        {"type": "video"},
        {"is_native_clip": False},
    ],
)
def test_inconsistent_rows_cannot_inflate_the_coverage_counter(monkeypatch, change):
    row = clips_ui_inventory._new_record(owner_id=MILOVI_OWNER_ID, video_id=9)
    monkeypatch.setattr(clips_ui_inventory, "_run_playwright_probe", lambda **_: {"clips": [{**row, **change}]})
    with pytest.raises(ValueError, match="browser probe"):
        build_vk_clips_ui_inventory(
            project_key="milovi-cake", community_id=MILOVI_COMMUNITY_ID, owner_id=MILOVI_OWNER_ID
        )


@pytest.mark.parametrize("clips", [None, [None], "duplicate"])
def test_probe_requires_distinct_visible_rows(monkeypatch, clips):
    if clips == "duplicate":
        row = clips_ui_inventory._new_record(owner_id=MILOVI_OWNER_ID, video_id=9)
        clips = [row, row.copy()]
    monkeypatch.setattr(clips_ui_inventory, "_run_playwright_probe", lambda **_: {"clips": clips})
    with pytest.raises(ValueError, match="browser probe"):
        build_vk_clips_ui_inventory(
            project_key="milovi-cake", community_id=MILOVI_COMMUNITY_ID, owner_id=MILOVI_OWNER_ID
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"community_id": 777},
        {"owner_id": -777},
        {"required_remote_ids": ["-68859909_０１１"]},
        {"required_remote_ids": ["-68859909_09"]},
        {"required_remote_ids": [KNOWN_SHREK_CLIP, KNOWN_SHREK_CLIP]},
    ],
)
def test_bad_identity_is_rejected_before_browsing(monkeypatch, overrides):
    args = dict(project_key="milovi-cake", community_id=MILOVI_COMMUNITY_ID, owner_id=MILOVI_OWNER_ID)
    monkeypatch.setattr(clips_ui_inventory, "_run_playwright_probe", lambda **_: pytest.fail("unexpected browser"))
    with pytest.raises(ValueError):
        build_vk_clips_ui_inventory(**(args | overrides))
