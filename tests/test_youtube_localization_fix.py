from __future__ import annotations

import copy
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from youtube_privacy_fixtures import record_test_privacy_consent

from video_channel_manager.platforms.youtube import (
    InstalledClientConfig,
    OAuthToken,
    TokenStore,
    YOUTUBE_FORCE_SSL_SCOPE,
    YOUTUBE_READONLY_SCOPE,
    YouTubeDescriptionWriter,
    YouTubeRevisionConflictError,
    YouTubeWriteError,
    YouTubeWriteScopeError,
)


def _raw() -> dict[str, Any]:
    return {
        "kind": "youtube#video",
        "id": "video-test",
        "etag": "one",
        "snippet": {
            "channelId": "channel-test",
            "title": "Russian title",
            "description": "Russian text",
            "categoryId": "22",
            "tags": ["faith"],
            "defaultLanguage": "ru",
            "defaultAudioLanguage": "ru",
        },
        "status": {"privacyStatus": "public"},
        "contentDetails": {"duration": "PT6M"},
        "localizations": {
            "ru": {"title": "Russian title", "description": "Russian text"},
            "en-US": {"title": "English title", "description": "Old English"},
            "de": {"title": "German title", "description": "German text"},
        },
    }


def _writer(
    tmp_path: Path,
    handler: Any,
    *,
    write: bool = True,
    verification_delays: tuple[float, ...] = (),
    account: str = "account",
    client_id: str = "fake",
    retry_policy: Any = None,
) -> YouTubeDescriptionWriter:
    store = TokenStore(tmp_path)
    store.save_token(
        account,
        OAuthToken(
            access_token="fake",
            refresh_token="fake_refresh",
            scopes=[YOUTUBE_FORCE_SSL_SCOPE] if write else [YOUTUBE_READONLY_SCOPE],
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        ),
    )
    record_test_privacy_consent(store, account, _TLP_CHANNEL if account == "legendary-poet" else "channel-test")
    return YouTubeDescriptionWriter(
        client_config=InstalledClientConfig(client_id=client_id, client_secret="fake"),
        retry_policy=retry_policy,
        token_store=store,
        account_alias=account,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        api_base_url="https://youtube.test",
        verification_delays=verification_delays,
    )


def _args(raw: dict[str, Any]) -> dict[str, Any]:
    sn = raw["snippet"]
    return {
        "video_id": raw["id"],
        "expected_channel_id": sn["channelId"],
        "expected_title": sn["title"],
        "expected_primary_description": sn["description"],
        "expected_snippet_fields": {
            k: sn.get(k) for k in ("title", "categoryId", "tags", "defaultLanguage", "defaultAudioLanguage")
        },
        "expected_privacy": raw["status"]["privacyStatus"],
        "expected_duration": raw["contentDetails"]["duration"],
        "expected_localizations": copy.deepcopy(raw["localizations"]),
        "language": "en-US",
        "expected_localized_description": "Old English",
        "new_description": "Improved English.",
    }


def test_localization_only_put_preserves_russian_german_and_metadata(tmp_path: Path) -> None:
    raw = _raw()
    orig = copy.deepcopy(raw)
    methods: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal raw
        methods.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json={"items": [raw]})
        assert request.url.params["part"] == "localizations"
        assert request.method == "PUT"
        payload = json.loads(request.content)
        assert set(payload) == {"id", "localizations"}
        assert payload["localizations"]["en-US"] == {
            "title": "English title",
            "description": "Improved English.",
        }
        assert payload["localizations"]["ru"] == orig["localizations"]["ru"]
        assert payload["localizations"]["de"] == orig["localizations"]["de"]
        raw = copy.deepcopy(raw)
        raw["localizations"] = payload["localizations"]
        return httpx.Response(200, json=raw)

    writer = _writer(tmp_path, handle)
    after = writer.replace_localized_description(**_args(orig))
    assert methods == ["GET", "PUT", "GET"]
    assert after.description == "Russian text"
    assert after.raw["snippet"] == orig["snippet"]
    assert after.raw["localizations"]["de"] == orig["localizations"]["de"]
    assert after.raw["localizations"]["en-US"]["description"] == "Improved English."


@pytest.mark.parametrize(
    "drift",
    [
        "wrong_channel",
        "changed_title",
        "changed_ru_text",
        "changed_en_text",
        "removed_locale",
        "changed_privacy",
        "changed_tags",
        "changed_audio",
        "changed_duration",
        "bad_language",
    ],
)
def test_localization_guard_refuses_stale_or_unsafe_before_put(tmp_path: Path, drift: str) -> None:
    orig = _raw()
    raw = copy.deepcopy(orig)
    args = _args(orig)
    if drift == "wrong_channel":
        raw["snippet"]["channelId"] = "other"
    elif drift == "changed_title":
        raw["snippet"]["title"] = "Other title"
    elif drift == "changed_ru_text":
        raw["snippet"]["description"] = "Other Russian"
    elif drift == "changed_en_text":
        raw["localizations"]["en-US"]["description"] = "Other English"
    elif drift == "removed_locale":
        del raw["localizations"]["de"]
    elif drift == "changed_privacy":
        raw["status"]["privacyStatus"] = "private"
    elif drift == "changed_tags":
        raw["snippet"]["tags"].append("other")
    elif drift == "changed_audio":
        raw["snippet"]["defaultAudioLanguage"] = "en"
    elif drift == "changed_duration":
        raw["contentDetails"]["duration"] = "PT7M"
    else:
        args["language"] = "ru"
    methods: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        assert request.method == "GET"
        return httpx.Response(200, json={"items": [raw]})

    writer = _writer(tmp_path, handle)
    with pytest.raises((YouTubeRevisionConflictError, YouTubeWriteError), match="no PUT sent"):
        writer.replace_localized_description(**args)
    assert methods == ["GET"]


@pytest.mark.parametrize("post_effect", ["changed_audio", "changed_secondary_locale", "changed_primary"])
def test_localization_postflight_drift_blocks_without_replay(tmp_path: Path, post_effect: str) -> None:
    raw = _raw()
    orig = copy.deepcopy(raw)
    methods: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal raw
        methods.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json={"items": [raw]})
        payload = json.loads(request.content)
        raw = copy.deepcopy(raw)
        raw["localizations"] = payload["localizations"]
        if post_effect == "changed_audio":
            raw["snippet"]["defaultAudioLanguage"] = "en-US"
        elif post_effect == "changed_secondary_locale":
            raw["localizations"]["de"]["description"] = "Altered"
        else:
            raw["snippet"]["description"] = "Auto translation"
        return httpx.Response(200, json=raw)

    writer = _writer(tmp_path, handle)
    with pytest.raises(YouTubeWriteError, match="postflight drift"):
        writer.replace_localized_description(**_args(orig))
    assert methods == ["GET", "PUT", "GET"]


def test_localization_readonly_token_no_put(tmp_path: Path) -> None:
    raw = _raw()
    methods: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        assert request.method == "GET"
        return httpx.Response(200, json={"items": [raw]})

    writer = _writer(tmp_path, handle, write=False)
    with pytest.raises(YouTubeWriteScopeError):
        writer.replace_localized_description(**_args(raw))
    assert methods == ["GET"]


def test_localization_api_503_never_retries_put(tmp_path: Path) -> None:
    raw = _raw()
    methods: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json={"items": [raw]})
        return httpx.Response(503, json={"error": {"message": "Ambiguous failure"}})

    writer = _writer(tmp_path, handle)
    with pytest.raises(YouTubeWriteError):
        writer.replace_localized_description(**_args(raw))
    assert methods == ["GET", "PUT"]


# CLI contract: dry-run has no provider effect; execute is one locked, journaled mutation.
def _make_localization_plan(tmp_path: Path) -> Path:
    import hashlib

    def h(text: str) -> str:
        return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()

    raw = _raw()
    path = tmp_path / "localized-plan.json"
    plan = {
        "schema_name": "video-manager.youtube-localization-fix-plan",
        "schema_version": 1,
        "provider_mutation_authorized": True,
        "project_key": "lord-god-strength",
        "channel_id": "UCeSJsC6go2c9pdJCuUI1BYA",
        "video_id": raw["id"],
        "language": "en-US",
        "expected_title": raw["snippet"]["title"],
        "expected_primary_description": raw["snippet"]["description"],
        "expected_primary_sha256": h(raw["snippet"]["description"]),
        "expected_localizations": raw["localizations"],
        "expected_localized_description": "Old English",
        "before_sha256": h("Old English"),
        "after_description": "Improved English.",
        "after_sha256": h("Improved English."),
        "expected_snippet_fields": _args(raw)["expected_snippet_fields"],
        "expected_privacy": "public",
        "expected_duration": "PT6M",
    }
    path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    return path


class _FakeCliWriter:
    def __init__(self, *, fail: bool = False) -> None:
        self.raw = _raw()
        self.raw["snippet"]["channelId"] = "UCeSJsC6go2c9pdJCuUI1BYA"
        self.fail = fail
        self.writes = 0

    def read_description(self, video_id: str) -> Any:
        from types import SimpleNamespace

        assert video_id == "video-test"
        return SimpleNamespace(
            channel_id=self.raw["snippet"]["channelId"],
            video_id=video_id,
            title=self.raw["snippet"]["title"],
            description=self.raw["snippet"]["description"],
            raw=copy.deepcopy(self.raw),
        )

    def replace_localized_description(self, **kwargs: Any) -> Any:
        self.writes += 1
        if self.fail:
            raise YouTubeWriteError("Ambiguous 503; may have reached YouTube")
        assert kwargs["language"] == "en-US"
        assert kwargs["expected_localizations"] == self.raw["localizations"]
        self.raw["localizations"]["en-US"]["description"] = kwargs["new_description"]
        return self.read_description(kwargs["video_id"])


def _mock_localization_cli(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, fail: bool = False) -> _FakeCliWriter:
    from contextlib import nullcontext
    from types import SimpleNamespace

    from video_channel_manager.cli import youtube as youtube_cli

    writer = _FakeCliWriter(fail=fail)
    store = SimpleNamespace(load_token=lambda _: SimpleNamespace(scopes=[YOUTUBE_FORCE_SSL_SCOPE]))
    monkeypatch.setattr(youtube_cli, "prepare_windows_youtube_console", lambda: None)
    monkeypatch.setattr(youtube_cli, "get_settings", lambda: SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(youtube_cli, "_writer_components", lambda *_: (store, None, writer))
    monkeypatch.setattr(
        youtube_cli,
        "YouTubeApiClient",
        lambda **_: SimpleNamespace(
            list_my_channels=lambda: [SimpleNamespace(ref=SimpleNamespace(remote_id="UCeSJsC6go2c9pdJCuUI1BYA"))]
        ),
    )
    monkeypatch.setattr(youtube_cli, "local_youtube_write_lock", lambda *_args, **_kwargs: nullcontext())
    monkeypatch.setattr(youtube_cli, "presentation_issues", lambda _: [])
    monkeypatch.setattr(youtube_cli, "source_preservation_issues", lambda *_: [])
    return writer


def test_localization_cli_dry_run_never_writes_or_creates_journals(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from video_channel_manager.cli import youtube as youtube_cli

    writer = _mock_localization_cli(monkeypatch, tmp_path)
    plan = _make_localization_plan(tmp_path)
    backup, result = tmp_path / "backup.json", tmp_path / "result.json"
    youtube_cli.apply_localization_fix(
        plan,
        account="account",
        confirm_channel="UCeSJsC6go2c9pdJCuUI1BYA",
        execute=False,
        backup_output=backup,
        result_output=result,
        client_secret=None,
    )
    assert writer.writes == 0
    assert not backup.exists() and not result.exists()


def test_localization_cli_single_write_journal_and_second_attempt_blocked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from video_channel_manager.cli import youtube as youtube_cli
    import typer

    writer = _mock_localization_cli(monkeypatch, tmp_path)
    plan = _make_localization_plan(tmp_path)
    backup, result = tmp_path / "backup.json", tmp_path / "result.json"
    opts = {
        "account": "account",
        "confirm_channel": "UCeSJsC6go2c9pdJCuUI1BYA",
        "execute": True,
        "confirm_target": "video-test@en-US",
        "confirm_after_sha256": json.loads(plan.read_text(encoding="utf-8"))["after_sha256"],
        "backup_output": backup,
        "result_output": result,
        "client_secret": None,
    }
    youtube_cli.apply_localization_fix(plan, **opts)
    assert writer.writes == 1
    stored = json.loads(result.read_text(encoding="utf-8"))
    assert stored["status"] == "completed"
    assert stored["provider_dispatch"] == "verified"
    assert (
        json.loads(backup.read_text(encoding="utf-8"))["snapshot"]["localizations"]["en-US"]["description"]
        == "Old English"
    )
    with pytest.raises(typer.Exit):
        youtube_cli.apply_localization_fix(plan, **opts)
    assert writer.writes == 1


def test_localization_cli_ambiguous_write_does_not_rollback_or_replay(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from video_channel_manager.cli import youtube as youtube_cli
    import typer

    writer = _mock_localization_cli(monkeypatch, tmp_path, fail=True)
    plan = _make_localization_plan(tmp_path)
    backup, result = tmp_path / "backup.json", tmp_path / "result.json"
    opts = {
        "account": "account",
        "confirm_channel": "UCeSJsC6go2c9pdJCuUI1BYA",
        "execute": True,
        "confirm_target": "video-test@en-US",
        "confirm_after_sha256": json.loads(plan.read_text(encoding="utf-8"))["after_sha256"],
        "backup_output": backup,
        "result_output": result,
        "client_secret": None,
    }
    with pytest.raises(typer.Exit) as error:
        youtube_cli.apply_localization_fix(plan, **opts)
    assert error.value.exit_code == 2
    assert writer.writes == 1
    stored = json.loads(result.read_text(encoding="utf-8"))
    assert stored["status"] == "pending_reconciliation"
    assert stored["provider_dispatch"] == "may_exist"
    assert backup.exists()
    with pytest.raises(typer.Exit):
        youtube_cli.apply_localization_fix(plan, **opts)
    assert writer.writes == 1


@pytest.mark.parametrize(
    ("confirmed_target", "confirmed_sha"),
    [
        ("", ""),
        ("video-test@de", "EXPECTED"),
        ("video-test@en-US", "sha256:" + "0" * 64),
    ],
)
def test_localization_write_requires_separate_exact_cli_confirmation_before_oauth(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    confirmed_target: str,
    confirmed_sha: str,
) -> None:
    from video_channel_manager.cli import youtube as youtube_cli
    import typer

    plan = _make_localization_plan(tmp_path)
    data = json.loads(plan.read_text(encoding="utf-8"))
    effective_sha = data["after_sha256"] if confirmed_sha == "EXPECTED" else confirmed_sha

    monkeypatch.setattr(youtube_cli, "prepare_windows_youtube_console", lambda: None)

    def forbidden_writer(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("Missing exact confirmation reached OAuth/API")

    monkeypatch.setattr(youtube_cli, "_writer_components", forbidden_writer)
    backup, result = tmp_path / "no-backup.json", tmp_path / "no-result.json"
    with pytest.raises(typer.Exit) as error:
        youtube_cli.apply_localization_fix(
            plan,
            account="account",
            confirm_channel="UCeSJsC6go2c9pdJCuUI1BYA",
            confirm_target=confirmed_target,
            confirm_after_sha256=effective_sha,
            execute=True,
            backup_output=backup,
            result_output=result,
            client_secret=None,
        )
    assert error.value.exit_code == 2
    assert not backup.exists() and not result.exists()


def test_localization_cli_corrupted_digest_blocked_pre_auth(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from video_channel_manager.cli import youtube as youtube_cli
    import typer

    writer = _mock_localization_cli(monkeypatch, tmp_path)
    plan = _make_localization_plan(tmp_path)
    body = json.loads(plan.read_text(encoding="utf-8"))
    body["after_description"] += " unreviewed modification"
    plan.write_text(json.dumps(body), encoding="utf-8")
    with pytest.raises(typer.Exit) as error:
        youtube_cli.apply_localization_fix(
            plan,
            account="account",
            confirm_channel="UCeSJsC6go2c9pdJCuUI1BYA",
            execute=False,
            backup_output=None,
            result_output=None,
            client_secret=None,
        )
    assert error.value.exit_code == 2
    assert writer.writes == 0


def test_localization_cli_requires_explicit_write_authority(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from video_channel_manager.cli import youtube as youtube_cli
    import typer

    writer = _mock_localization_cli(monkeypatch, tmp_path)
    plan = _make_localization_plan(tmp_path)
    data = json.loads(plan.read_text(encoding="utf-8"))
    data["provider_mutation_authorized"] = False
    plan.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(typer.Exit) as failure:
        youtube_cli.apply_localization_fix(
            plan,
            account="account",
            confirm_channel="UCeSJsC6go2c9pdJCuUI1BYA",
            execute=True,
            backup_output=tmp_path / "no-backup.json",
            result_output=tmp_path / "no-receipt.json",
            client_secret=None,
        )
    assert failure.value.exit_code == 2
    assert writer.writes == 0
    assert not (tmp_path / "no-backup.json").exists()


@pytest.mark.parametrize("stale_reads", [1, 2])
def test_localization_postwrite_eventual_consistency_is_get_only(tmp_path: Path, stale_reads: int) -> None:
    """The first owner read can show the old EN despite one successful PUT."""
    original = _raw()
    current = copy.deepcopy(original)
    methods: list[str] = []
    saved = False
    reads_after_put = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal current, saved, reads_after_put
        methods.append(request.method)
        if request.method == "PUT":
            assert request.url.params["part"] == "localizations"
            assert not saved, "a second mutation must never happen"
            current = copy.deepcopy(current)
            current["localizations"] = json.loads(request.content)["localizations"]
            saved = True
            return httpx.Response(200, json=current)
        if saved:
            reads_after_put += 1
            if reads_after_put <= stale_reads:
                return httpx.Response(200, json={"items": [original]})
        return httpx.Response(200, json={"items": [current]})

    writer = _writer(tmp_path, handle, verification_delays=(0.0, 0.0))
    verified = writer.replace_localized_description(**_args(original))
    assert verified.raw["localizations"]["en-US"]["description"] == "Improved English."
    assert verified.description == original["snippet"]["description"]
    assert methods == ["GET", "PUT", *(["GET"] * (stale_reads + 1))]
    assert methods.count("PUT") == 1


def test_localization_postwrite_persistent_old_get_blocks_without_reput(
    tmp_path: Path,
) -> None:
    """Exhausted reads keep the ambiguous result blocked, without rollback."""
    original = _raw()
    methods: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        if request.method == "PUT":
            assert request.url.params["part"] == "localizations"
            return httpx.Response(200, json={"id": "video-test"})
        return httpx.Response(200, json={"items": [original]})

    writer = _writer(tmp_path, handle, verification_delays=(0.0, 0.0))
    with pytest.raises(YouTubeWriteError, match="still mismatched after 3 safe GET reads"):
        writer.replace_localized_description(**_args(original))
    assert methods == ["GET", "PUT", "GET", "GET", "GET"]


def test_localization_transport_error_never_enters_eventual_get_loop(
    tmp_path: Path,
) -> None:
    original = _raw()
    methods: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        if request.method == "PUT":
            return httpx.Response(503, json={"error": {"message": "ambiguous"}})
        return httpx.Response(200, json={"items": [original]})

    writer = _writer(tmp_path, handle, verification_delays=(0.0, 0.0))
    with pytest.raises(YouTubeWriteError, match="YouTube API 503"):
        writer.replace_localized_description(**_args(original))
    assert methods == ["GET", "PUT"]


def test_localization_postwrite_persistent_language_drift_is_not_accepted(
    tmp_path: Path,
) -> None:
    original = _raw()
    current = copy.deepcopy(original)
    methods: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal current
        methods.append(request.method)
        if request.method == "PUT":
            current = copy.deepcopy(current)
            current["localizations"] = json.loads(request.content)["localizations"]
            current["snippet"]["defaultAudioLanguage"] = "en-US"
            return httpx.Response(200, json=current)
        return httpx.Response(200, json={"items": [current]})

    writer = _writer(tmp_path, handle, verification_delays=(0.0, 0.0))
    with pytest.raises(YouTubeWriteError, match="still mismatched after 3 safe GET reads"):
        writer.replace_localized_description(**_args(original))
    assert methods == ["GET", "PUT", "GET", "GET", "GET"]


@pytest.mark.parametrize("delays", [(), (0.0, 0.0)])
def test_localization_postflight_missing_tags_never_verifies(tmp_path: Path, delays: tuple[float, ...]) -> None:
    original = _raw()
    current = copy.deepcopy(original)
    original["snippet"]["tags"] = []
    current["snippet"]["tags"] = []
    methods: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        if request.method == "PUT":
            current["localizations"] = json.loads(request.content)["localizations"]
            current["snippet"].pop("tags")
            return httpx.Response(200, json=current)
        return httpx.Response(200, json={"items": [current]})

    writer = _writer(tmp_path, handle, verification_delays=delays)
    with pytest.raises(YouTubeWriteError, match=r"snippet\.protected_fields"):
        writer.replace_localized_description(**_args(original))
    assert methods == ["GET", "PUT", *(["GET"] * (1 + len(delays)))]


@pytest.mark.parametrize("keep_russian", [True, False])
def test_full_map_transport_sends_only_localizations(tmp_path: Path, keep_russian: bool) -> None:
    original = _raw()
    replacement = {"ru": original["localizations"]["ru"]} if keep_russian else {}
    methods: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        if request.method == "PUT":
            assert request.url.params["part"] == "localizations"
            assert json.loads(request.content) == {"id": original["id"], "localizations": replacement}
            return httpx.Response(200, json={"id": original["id"]})
        return httpx.Response(200, json={"items": [{**original, "localizations": replacement}]})

    writer = _writer(tmp_path, handle)
    observed = writer._put_localization_map(original["id"], replacement)
    assert observed.raw["localizations"] == replacement
    assert observed.raw["snippet"] == original["snippet"]
    assert methods == ["PUT", "GET"]


@pytest.mark.parametrize(
    "scenario",
    [
        "success",
        "stale",
        "foreign_owner",
        "membership_drift",
        "caption_drift",
        "ambiguous",
        "delayed_drift",
        "bad_review",
        "etag_only",
    ],
)
def test_panorama_reduction_one_shot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str) -> None:
    from contextlib import nullcontext

    from video_channel_manager.platforms.youtube.chapter_release import PANORAMA_PLAYLIST
    from video_channel_manager.platforms.youtube.copy_plan import canonical_sha256, sha256_text
    from video_channel_manager.platforms.youtube.lord_god_presentation import (
        panorama_owner_revision,
        plan_panorama_russian_metadata,
    )
    from video_channel_manager.platforms.youtube.lord_god_source_preservation import LORD_GOD_OWNER_CHANNEL

    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    raw = _raw()
    raw["id"] = "video000000"
    raw["snippet"]["channelId"] = LORD_GOD_OWNER_CHANNEL
    owner = {
        "schema": "panorama-exact-owner-one-probe-v1",
        "status": "OWNER_READ_SUCCESS",
        "read_only": True,
        "provider_writes": 0,
        "api_read_operations": 1,
        "video_id": raw["id"],
        "owner_channel_id_expected": LORD_GOD_OWNER_CHANNEL,
        "owner_channel_id": LORD_GOD_OWNER_CHANNEL,
        "title": raw["snippet"]["title"],
        "description_sha256": sha256_text(raw["snippet"]["description"]),
        "revision": panorama_owner_revision(raw),
        "locale_keys": sorted(raw["localizations"]),
        "raw": copy.deepcopy(raw),
    }
    members = [
        {
            "position": i,
            "video_id": f"video{i:06d}",
            "video_owner": LORD_GOD_OWNER_CHANNEL,
            "video_title": raw["snippet"]["title"],
        }
        for i in range(68)
    ]
    playlist = {
        "schema": "panorama-current-owner-playlist-v1",
        "playlist_id": PANORAMA_PLAYLIST,
        "owner_channel_id": LORD_GOD_OWNER_CHANNEL,
        "memberships": members,
    }
    candidate = plan_panorama_russian_metadata(owner, playlist, video_id=raw["id"])
    review = {
        "schema": "panorama-russian-metadata-approval-v1",
        "candidate_sha256": canonical_sha256(candidate),
        "approved": scenario != "bad_review",
        "reviewer": "independent-test-reviewer",
        "reviewed_at": "2026-11-25T12:00:00+00:00",
    }
    methods = []
    put_count = 0
    intent = tmp_path / "youtube" / "panorama-localization-intents" / LORD_GOD_OWNER_CHANNEL / "video000000.json"

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal put_count
        resource = request.url.path.rsplit("/", 1)[-1]
        methods.append((request.method, resource))
        if request.method == "PUT":
            put_count += 1
            assert intent.is_file()
            assert request.url.params["part"] == "localizations"
            assert json.loads(request.content) == {"id": raw["id"], "localizations": candidate["after_localizations"]}
            if scenario == "ambiguous":
                return httpx.Response(503, json={"error": {"message": "unknown"}})
            raw["localizations"] = copy.deepcopy(candidate["after_localizations"])
            return httpx.Response(200, json={"id": raw["id"]})
        if resource == "channels":
            channel_id = "other" if scenario == "foreign_owner" else LORD_GOD_OWNER_CHANNEL
            return httpx.Response(200, json={"items": [{"id": channel_id}]})
        if resource == "playlists":
            return httpx.Response(
                200, json={"items": [{"id": PANORAMA_PLAYLIST, "snippet": {"channelId": LORD_GOD_OWNER_CHANNEL}}]}
            )
        if resource == "playlistItems":
            second = request.url.params.get("pageToken") == "next"
            selected = members[50:] if second else members[:50]
            items = [
                {
                    "snippet": {
                        "position": m["position"],
                        "resourceId": {"videoId": m["video_id"]},
                        "videoOwnerChannelId": m["video_owner"],
                        "title": m["video_title"],
                    }
                }
                for m in selected
            ]
            if scenario == "membership_drift" and second:
                items.pop()
            return httpx.Response(200, json={"items": items, **({} if second else {"nextPageToken": "next"})})
        if resource == "captions":
            caption = {"id": "caption-en", "snippet": {"videoId": raw["id"], "language": "en", "status": "serving"}}
            if scenario == "caption_drift" and put_count:
                return httpx.Response(200, json={"items": []})
            return httpx.Response(200, json={"items": [caption]})
        observed = copy.deepcopy(raw)
        if scenario == "etag_only":
            observed["etag"] = "fresh-etag"
        if scenario == "stale" or (scenario == "delayed_drift" and put_count):
            observed["snippet"]["description"] = "changed"
        return httpx.Response(200, json={"items": [observed]})

    writer = _writer(tmp_path, handle, account="fedor-milovanov")
    monkeypatch.setattr(writer, "_reserve_reviewed_shared_quota", lambda _: nullcontext())
    monkeypatch.setattr(writer, "_request_sleep", lambda _: None)
    args = {
        "candidate": candidate,
        "owner": owner,
        "playlist": playlist,
        "review": review,
        "confirm_video_id": raw["id"],
        "confirm_after_sha256": candidate["after_sha256"],
    }
    if scenario in {"success", "etag_only"}:
        receipt = writer.reduce_panorama_localizations(**args)
        assert receipt["captions_inventory_verified"]
        assert not receipt["public_display_verified"]
        assert intent.with_suffix(".verified.json").exists()
    else:
        with pytest.raises((YouTubeWriteError, ValueError)):
            writer.reduce_panorama_localizations(**args)
    dispatched = scenario in {"success", "caption_drift", "ambiguous", "delayed_drift", "etag_only"}
    assert put_count == int(dispatched)
    assert intent.exists() is dispatched
    if dispatched:
        count = len(methods)
        with pytest.raises(YouTubeWriteError, match="never replay"):
            writer.reduce_panorama_localizations(**args)
        assert len(methods) == count


# W56 isolated transport proof: mock HTTP, never a provider request.
_TLP_CHANNEL = "UC-78ys2S3cQ3lpqgXfo-SvQ"


@pytest.fixture
def historical_tlp_metadata_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replay the retired Dec 6 contract only in historical MockTransport tests.

    This preserves journal/reconciliation regression evidence without authorizing
    a production English write. Current-policy tests below do not use this fixture.
    """
    from video_channel_manager.platforms.youtube import tlp_metadata_policy, writer

    monkeypatch.setattr(writer, "english_metadata_write_forbidden", lambda *_: False)
    monkeypatch.setattr(tlp_metadata_policy, "english_metadata_forbidden", lambda *_: False)


def _tlp_args(raw: dict[str, Any], *, title: bool = True, description: bool = True) -> dict[str, Any]:
    args = _args(raw)
    args["project_key"] = "legendary-poet"
    args["new_title"] = "New English title" if title else None
    if not description:
        args["new_description"] = raw["localizations"]["en-US"]["description"]
    if "defaultAudioLanguage" not in raw["snippet"]:
        args["expected_snippet_fields"].pop("defaultAudioLanguage")
        args["absent_snippet_fields"] = ("defaultAudioLanguage",)
    return args


@pytest.mark.parametrize("title,description", [(True, False), (False, True), (True, True)])
@pytest.mark.parametrize("audio", [False, True])
@pytest.mark.usefixtures("historical_tlp_metadata_contract")
def test_tlp_extended_localization_exact_map(tmp_path: Path, title: bool, description: bool, audio: bool) -> None:
    raw = _raw()
    raw["snippet"]["channelId"] = _TLP_CHANNEL
    if not audio:
        raw["snippet"].pop("defaultAudioLanguage")
    orig = copy.deepcopy(raw)
    args = _tlp_args(orig, title=title, description=description)
    methods: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal raw
        methods.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json={"items": [raw]})
        assert request.url.params["part"] == "localizations"
        assert request.method == "PUT"
        payload = json.loads(request.content)
        assert set(payload) == {"id", "localizations"}
        expected = copy.deepcopy(orig["localizations"])
        expected["en-US"]["description"] = args["new_description"]
        if title:
            expected["en-US"]["title"] = args["new_title"]
        assert payload["localizations"] == expected
        raw["localizations"] = payload["localizations"]
        return httpx.Response(200, json=raw)

    writer = _writer(tmp_path, handle, account="legendary-poet")
    try:
        after = writer.replace_localized_description(**args)
    finally:
        writer.close()
    assert methods == ["GET", "PUT", "GET"]
    assert after.raw["snippet"] == orig["snippet"]
    assert after.raw["localizations"]["de"] == orig["localizations"]["de"]
    assert after.raw["localizations"]["ru"] == orig["localizations"]["ru"]


@pytest.mark.parametrize(
    "drift",
    [
        "insert_null_audio",
        "insert_audio",
        "remove_audio",
        "other_locale",
        "ru",
        "wrong_alias",
        "title_limit",
        "wrong_locale",
        "bad_absence",
    ],
)
@pytest.mark.usefixtures("historical_tlp_metadata_contract")
def test_tlp_extended_localization_preflight_refusal(tmp_path: Path, drift: str) -> None:
    raw = _raw()
    raw["snippet"]["channelId"] = _TLP_CHANNEL
    if drift != "remove_audio":
        raw["snippet"].pop("defaultAudioLanguage")
    orig = copy.deepcopy(raw)
    args = _tlp_args(orig)
    alias = "legendary-poet"
    if drift == "insert_null_audio":
        raw["snippet"]["defaultAudioLanguage"] = None
    elif drift == "insert_audio":
        raw["snippet"]["defaultAudioLanguage"] = "en"
    elif drift == "remove_audio":
        raw["snippet"].pop("defaultAudioLanguage")
    elif drift == "other_locale":
        raw["localizations"]["de"]["title"] = "changed"
    elif drift == "ru":
        raw["snippet"]["description"] = "changed"
    elif drift == "wrong_alias":
        alias = "account"
    elif drift == "title_limit":
        args["new_title"] = "a" * 101
    elif drift == "wrong_locale":
        args["language"] = "de"
    else:
        args["absent_snippet_fields"] = ("tags",)
    methods: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        assert request.method == "GET"
        return httpx.Response(200, json={"items": [raw]})

    writer = _writer(tmp_path, handle, account=alias)
    try:
        with pytest.raises((YouTubeWriteError, ValueError)):
            writer.replace_localized_description(**args)
    finally:
        writer.close()
    assert "PUT" not in methods


@pytest.mark.parametrize("effect", ["audio_null", "audio_set", "other_locale", "primary"])
@pytest.mark.usefixtures("historical_tlp_metadata_contract")
def test_tlp_extended_postflight_refusal(tmp_path: Path, effect: str) -> None:
    raw = _raw()
    raw["snippet"]["channelId"] = _TLP_CHANNEL
    raw["snippet"].pop("defaultAudioLanguage")
    args = _tlp_args(copy.deepcopy(raw))
    methods: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json={"items": [raw]})
        raw["localizations"] = json.loads(request.content)["localizations"]
        if effect == "audio_null":
            raw["snippet"]["defaultAudioLanguage"] = None
        elif effect == "audio_set":
            raw["snippet"]["defaultAudioLanguage"] = "en"
        elif effect == "other_locale":
            raw["localizations"]["de"]["title"] = "changed"
        else:
            raw["snippet"]["description"] = "changed"
        return httpx.Response(200, json=raw)

    writer = _writer(tmp_path, handle, account="legendary-poet", verification_delays=(0,))
    try:
        with pytest.raises(YouTubeWriteError, match="postflight"):
            writer.replace_localized_description(**args)
    finally:
        writer.close()
    assert methods == ["GET", "PUT", "GET", "GET"]


@pytest.mark.usefixtures("historical_tlp_metadata_contract")
def test_tlp_delayed_title_readback_no_second_put(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    raw = _raw()
    raw["snippet"]["channelId"] = _TLP_CHANNEL
    raw["snippet"].pop("defaultAudioLanguage")
    orig = copy.deepcopy(raw)
    args = _tlp_args(orig, description=False)
    methods: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        if request.method == "GET":
            state = orig if methods == ["GET", "PUT", "GET"] else raw
            return httpx.Response(200, json={"items": [state]})
        raw["localizations"] = json.loads(request.content)["localizations"]
        return httpx.Response(200, json=raw)

    writer = _writer(tmp_path, handle, account="legendary-poet", verification_delays=(0.25,))
    sleeps: list[float] = []
    monkeypatch.setattr(writer, "_sleep", sleeps.append)
    try:
        after = writer.replace_localized_description(**args)
    finally:
        writer.close()
    assert sleeps == [0.25]
    assert methods == ["GET", "PUT", "GET", "GET"]
    assert after.raw["localizations"]["en-US"]["title"] == "New English title"


@pytest.mark.usefixtures("historical_tlp_metadata_contract")
def test_tlp_execution_without_quota_guard_refuses_before_http(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        pytest.fail(f"Unexpected provider request: {request.method}")

    writer = _writer(tmp_path, handle, account="legendary-poet")
    monkeypatch.setattr(writer, "_quota_guard", None)
    try:
        with pytest.raises(YouTubeWriteError, match="requires a shared project quota guard"):
            with writer.reserve_localization_execution():
                pytest.fail("Execution without quota guard was admitted")
    finally:
        writer.close()


@pytest.mark.usefixtures("historical_tlp_metadata_contract")
def test_tlp_ambiguous_put_never_replayed(tmp_path: Path) -> None:
    raw = _raw()
    raw["snippet"]["channelId"] = _TLP_CHANNEL
    raw["snippet"].pop("defaultAudioLanguage")
    methods: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        if request.method == "GET":
            return httpx.Response(200, json={"items": [raw]})
        return httpx.Response(503, json={"error": {"message": "Ambiguous failure"}})

    writer = _writer(tmp_path, handle, account="legendary-poet", verification_delays=(0,))
    try:
        with pytest.raises(YouTubeWriteError):
            writer.replace_localized_description(**_tlp_args(raw))
    finally:
        writer.close()
    assert methods == ["GET", "PUT"]


def test_legacy_missing_audio_remains_rejected(tmp_path: Path) -> None:
    raw = _raw()
    raw["snippet"].pop("defaultAudioLanguage")
    methods: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        assert request.method == "GET"
        return httpx.Response(200, json={"items": [raw]})

    writer = _writer(tmp_path, handle)
    try:
        with pytest.raises(YouTubeWriteError, match="Incomplete language metadata"):
            writer.replace_localized_description(**_args(raw))
    finally:
        writer.close()
    assert methods == ["GET"]


# W60 isolated CLI proof. Every provider request is routed to MockTransport.
def _tlp_cli_plan(tmp_path, raw, *, title=True, description=True):
    import hashlib

    def h(s):
        return "sha256:" + hashlib.sha256(s.encode("utf-8")).hexdigest()

    def f(p):
        return "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest()

    a = _tlp_args(raw, title=title, description=description)
    before = raw["localizations"]["en-US"]
    after_title = a["new_title"] if title else before["title"]
    after_description = a["new_description"]
    review = tmp_path / "review.json"
    review.write_text(
        json.dumps(
            {
                "schema": "tlp-localization-review-v1",
                "project_key": "legendary-poet",
                "channel_id": _TLP_CHANNEL,
                "video_id": raw["id"],
                "locale": "en-US",
                "before_title_sha256": h(before["title"]),
                "after_title_sha256": h(after_title),
                "before_description_sha256": h(before["description"]),
                "after_description_sha256": h(after_description),
                "editorial_review": "APPROVED",
                "rights_review": "APPROVED",
                "reviewer": "synthetic fixture",
                "reviewed_at": "2026-12-07T00:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )
    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps(
            {
                "schema_name": "video-manager.youtube-localization-fix-plan",
                "schema_version": 2,
                "project_key": "legendary-poet",
                "channel_id": _TLP_CHANNEL,
                "provider_mutation_authorized": True,
                "video_id": raw["id"],
                "language": "en-US",
                "expected_title": raw["snippet"]["title"],
                "expected_primary_description": raw["snippet"]["description"],
                "expected_primary_sha256": h(raw["snippet"]["description"]),
                "expected_localizations": raw["localizations"],
                "expected_localized_description": before["description"],
                "before_sha256": h(before["description"]),
                "after_description": after_description,
                "after_sha256": h(after_description),
                "before_title_sha256": h(before["title"]),
                "after_title_sha256": h(after_title),
                "after_title": after_title,
                "fields": (["title"] if title else []) + (["description"] if description else []),
                "expected_snippet_fields": a["expected_snippet_fields"],
                "absent_snippet_fields": list(a.get("absent_snippet_fields", ())),
                "expected_privacy": raw["status"]["privacyStatus"],
                "expected_duration": raw["contentDetails"]["duration"],
                "review_path": str(review.resolve()),
                "review_sha256": f(review),
            }
        ),
        encoding="utf-8",
    )
    return plan, review, f(plan)


def _tlp_cli_fixture(monkeypatch, tmp_path, *, failure=None, title=True, description=True, quota=100, reviewed=True):
    from types import SimpleNamespace
    from video_channel_manager.cli import youtube as cli

    raw = _raw()
    raw["id"] = "a1234567890"
    raw["snippet"]["channelId"] = _TLP_CHANNEL
    raw["snippet"].pop("defaultAudioLanguage")
    orig = copy.deepcopy(raw)
    methods = []
    plan, review, digest = _tlp_cli_plan(tmp_path, raw, title=title, description=description)

    def handle(req):
        methods.append(req.method)
        if req.method == "GET":
            if failure == "independent_duration" and methods.count("PUT") == 1 and methods.count("GET") == 4:
                raw["contentDetails"]["duration"] = "PT7M"
            return httpx.Response(200, json={"items": [raw]})
        assert req.method == "PUT" and req.url.params["part"] == "localizations"
        assert intent.exists()
        assert json.loads(result.read_text(encoding="utf-8"))["status"] == "pending_reconciliation"
        if failure == "ambiguous":
            return httpx.Response(503, json={"error": {"message": "ambiguous"}})
        if failure == "competing_quota":
            from video_channel_manager.platforms.youtube.store import ProjectQuotaGuard, YouTubeQuotaBlocked

            competitor = ProjectQuotaGuard(writer._quota_guard.path, "other-channel")
            with pytest.raises(YouTubeQuotaBlocked):
                competitor(lambda: pytest.fail("competing HTTP admitted"), "GET", "videos")
        body = json.loads(req.content)
        assert set(body) == {"id", "localizations"}
        raw["localizations"] = body["localizations"]
        return httpx.Response(200, json=raw)

    from video_channel_manager.platforms.http import RetryPolicy

    writer = _writer(
        tmp_path,
        handle,
        account="legendary-poet",
        client_id="123456-test.apps.googleusercontent.com",
        retry_policy=RetryPolicy(max_attempts=1),
    )
    guard = writer._quota_guard
    assert guard is not None
    if reviewed:
        guard.configure_day(
            day=guard._day(),
            allowances={"shared": quota, "search": 0, "uploads": 0},
            evidence="synthetic test allowance",
        )
    monkeypatch.setattr(cli, "get_settings", lambda: SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(cli, "_writer_components", lambda *_: (writer.token_store, writer.client_config, writer))
    monkeypatch.setattr(
        cli,
        "YouTubeApiClient",
        lambda **_: SimpleNamespace(
            list_my_channels=lambda: [SimpleNamespace(ref=SimpleNamespace(remote_id=_TLP_CHANNEL))]
        ),
    )
    result = tmp_path / "result.json"
    backup = tmp_path / "backup.json"
    intent = tmp_path / "youtube" / "localization-intents" / _TLP_CHANNEL / f"{raw['id']}@en-US.json"
    opts = dict(
        account="legendary-poet",
        confirm_channel=_TLP_CHANNEL,
        execute=True,
        confirm_target=raw["id"] + "@en-US",
        confirm_after_sha256=digest,
        backup_output=backup,
        result_output=result,
        client_secret=None,
    )
    return cli, plan, review, opts, methods, raw, orig, intent, writer


@pytest.mark.parametrize("title,description", [(True, False), (False, True), (True, True)])
@pytest.mark.usefixtures("historical_tlp_metadata_contract")
def test_tlp_cli_v2_success(monkeypatch, tmp_path, title, description):
    cli, p, _r, opts, methods, raw, orig, intent, w = _tlp_cli_fixture(
        monkeypatch, tmp_path, title=title, description=description
    )
    try:
        cli.apply_localization_fix(p, **opts)
    finally:
        w.close()
    assert methods == ["GET", "GET", "PUT", "GET", "GET"]
    assert raw["snippet"] == orig["snippet"] and raw["localizations"]["ru"] == orig["localizations"]["ru"]
    assert intent.exists()
    assert json.loads(opts["result_output"].read_text())["status"] == "completed"


@pytest.mark.parametrize("failure", ["ambiguous", "independent_duration"])
@pytest.mark.usefixtures("historical_tlp_metadata_contract")
def test_tlp_cli_v2_reconciliation_and_renamed_paths(monkeypatch, tmp_path, failure):
    import typer

    cli, p, _r, opts, methods, _raw_state, _orig, intent, w = _tlp_cli_fixture(monkeypatch, tmp_path, failure=failure)
    try:
        with pytest.raises(typer.Exit):
            cli.apply_localization_fix(p, **opts)
        assert methods.count("PUT") == 1 and intent.exists()
        assert json.loads(opts["result_output"].read_text())["status"] == "pending_reconciliation"
        renamed = tmp_path / "renamed-plan.json"
        renamed.write_bytes(p.read_bytes())
        opts.update(backup_output=tmp_path / "new-backup.json", result_output=tmp_path / "new-result.json")
        n = len(methods)
        with pytest.raises(typer.Exit):
            cli.apply_localization_fix(renamed, **opts)
        assert len(methods) == n and not opts["result_output"].exists()
    finally:
        w.close()


@pytest.mark.parametrize(
    "defect",
    [
        "wrong_hash",
        "wrong_target",
        "review_changed",
        "wrong_alias",
        "unapproved",
        "wrong_review",
        "stale_audio",
        "url_removal",
    ],
)
@pytest.mark.usefixtures("historical_tlp_metadata_contract")
def test_tlp_cli_v2_reject(monkeypatch, tmp_path, defect):
    import hashlib
    import typer

    cli, p, r, opts, methods, raw, _orig, intent, w = _tlp_cli_fixture(monkeypatch, tmp_path)
    payload = json.loads(p.read_text())
    if defect == "wrong_hash":
        opts["confirm_after_sha256"] = "sha256:" + "0" * 64
    elif defect == "wrong_target":
        opts["confirm_target"] = "wrong@en-US"
    elif defect == "review_changed":
        r.write_text("{}")
    elif defect == "wrong_alias":
        opts["account"] = "account"
    elif defect == "unapproved":
        payload["provider_mutation_authorized"] = False
    elif defect == "wrong_review":
        review = json.loads(r.read_text())
        review["rights_review"] = "HOLD"
        r.write_text(json.dumps(review))
        payload["review_sha256"] = "sha256:" + hashlib.sha256(r.read_bytes()).hexdigest()
    elif defect == "stale_audio":
        raw["snippet"]["defaultAudioLanguage"] = None
    elif defect == "url_removal":
        payload["expected_localized_description"] += " https://example.invalid/a"
        payload["expected_localizations"]["en-US"]["description"] = payload["expected_localized_description"]
        payload["before_sha256"] = (
            "sha256:" + hashlib.sha256(payload["expected_localized_description"].encode()).hexdigest()
        )
    if defect in ("unapproved", "wrong_review", "url_removal"):
        p.write_text(json.dumps(payload))
        opts["confirm_after_sha256"] = "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest()
    try:
        with pytest.raises(typer.Exit):
            cli.apply_localization_fix(p, **opts)
    finally:
        w.close()
    assert "PUT" not in methods and not intent.exists() and not opts["result_output"].exists()


@pytest.mark.usefixtures("historical_tlp_metadata_contract")
def test_tlp_cli_v2_dry_run_no_journals(monkeypatch, tmp_path):
    cli, p, _r, opts, methods, _raw_state, _orig, intent, w = _tlp_cli_fixture(monkeypatch, tmp_path)
    opts.update(execute=False, confirm_after_sha256="", confirm_target="")
    try:
        cli.apply_localization_fix(p, **opts)
    finally:
        w.close()
    assert methods == ["GET"] and not intent.exists() and not opts["result_output"].exists()


@pytest.mark.usefixtures("historical_tlp_metadata_contract")
def test_tlp_cli_review_requires_exact_url_evidence_binding(monkeypatch, tmp_path):
    import hashlib
    import typer

    cli, p, r, opts, methods, raw, _orig, intent, w = _tlp_cli_fixture(monkeypatch, tmp_path)

    def h(s):
        return "sha256:" + hashlib.sha256(s.encode("utf-8")).hexdigest()

    payload = json.loads(p.read_text())
    review = json.loads(r.read_text())
    before = (
        raw["localizations"]["en-US"]["description"] + "\nAdditional references:\n- Research source: https://www.yo"
    )
    raw["localizations"]["en-US"]["description"] = before
    payload["expected_localizations"]["en-US"]["description"] = before
    payload["expected_localized_description"] = before
    payload["before_sha256"] = h(before)
    payload["url_removal_evidence"] = [
        dict(video_id=raw["id"], url="https://www.yo", kind="incomplete_terminal_source", retained_url=None)
    ]
    review["before_description_sha256"] = h(before)
    r.write_text(json.dumps(review))
    payload["review_sha256"] = "sha256:" + hashlib.sha256(r.read_bytes()).hexdigest()
    p.write_text(json.dumps(payload))
    opts["confirm_after_sha256"] = "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest()
    try:
        with pytest.raises(typer.Exit):
            cli.apply_localization_fix(p, **opts)
        assert not methods and not intent.exists()
        review["url_removal_evidence"] = payload["url_removal_evidence"]
        r.write_text(json.dumps(review))
        payload["review_sha256"] = "sha256:" + hashlib.sha256(r.read_bytes()).hexdigest()
        p.write_text(json.dumps(payload))
        opts["confirm_after_sha256"] = "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest()
        cli.apply_localization_fix(p, **opts)
        assert methods == ["GET", "GET", "PUT", "GET", "GET"] and intent.exists()
    finally:
        w.close()


# W68 real temporary SQLite; no provider credentials or network.
@pytest.mark.parametrize("quota,reviewed", [(53, True), (100, False)])
@pytest.mark.usefixtures("historical_tlp_metadata_contract")
def test_tlp_quota_admission_before_preflight_and_intent(monkeypatch, tmp_path, quota, reviewed):
    import typer

    cli, p, _r, opts, methods, _raw_state, _orig, intent, w = _tlp_cli_fixture(
        monkeypatch, tmp_path, quota=quota, reviewed=reviewed
    )
    try:
        with pytest.raises(typer.Exit):
            cli.apply_localization_fix(p, **opts)
        assert not methods and not intent.exists() and not opts["result_output"].exists()
        budget = w._quota_guard.budget_status()["buckets"]["shared"]
        assert budget["estimated_units"] == budget["reserved_units"] == 0
    finally:
        w.close()


@pytest.mark.usefixtures("historical_tlp_metadata_contract")
def test_tlp_exact_quota_blocks_competing_alias_through_independent_get(monkeypatch, tmp_path):
    cli, p, _r, opts, methods, _raw_state, _orig, _intent, w = _tlp_cli_fixture(
        monkeypatch, tmp_path, failure="competing_quota", quota=54
    )
    try:
        cli.apply_localization_fix(p, **opts)
        assert methods == ["GET", "GET", "PUT", "GET", "GET"]
        budget = w._quota_guard.budget_status()["buckets"]["shared"]
        assert budget == {"estimated_units": 54, "reserved_units": 0, "local_remaining": 0}
    finally:
        w.close()


@pytest.mark.usefixtures("historical_tlp_metadata_contract")
def test_tlp_ambiguous_put_charged_once_unused_reserve_released(monkeypatch, tmp_path):
    import typer

    cli, p, _r, opts, methods, _raw_state, _orig, intent, w = _tlp_cli_fixture(
        monkeypatch, tmp_path, failure="ambiguous", quota=54
    )
    try:
        with pytest.raises(typer.Exit):
            cli.apply_localization_fix(p, **opts)
        assert methods == ["GET", "GET", "PUT"] and intent.exists()
        budget = w._quota_guard.budget_status()["buckets"]["shared"]
        assert budget == {"estimated_units": 52, "reserved_units": 0, "local_remaining": 2}
        assert json.loads(opts["result_output"].read_text())["status"] == "pending_reconciliation"
    finally:
        w.close()


@pytest.mark.parametrize("failure_point", ["before_backup", "after_verified"])
@pytest.mark.usefixtures("historical_tlp_metadata_contract")
def test_tlp_journal_failure_preserves_no_replay_boundary(monkeypatch, tmp_path, failure_point):
    import typer

    cli, p, _r, opts, methods, _raw_state, _orig, intent, w = _tlp_cli_fixture(monkeypatch, tmp_path, quota=54)
    original_write = cli._write_json

    def fail_write(path, payload):
        if failure_point == "before_backup" and path == opts["backup_output"]:
            raise OSError("synthetic disk failure before backup")
        if failure_point == "after_verified" and path == opts["result_output"] and payload.get("status") == "completed":
            raise OSError("synthetic terminal journal failure")
        return original_write(path, payload)

    monkeypatch.setattr(cli, "_write_json", fail_write)
    try:
        with pytest.raises(typer.Exit):
            cli.apply_localization_fix(p, **opts)
        budget = w._quota_guard.budget_status()["buckets"]["shared"]
        assert budget["reserved_units"] == 0
        if failure_point == "before_backup":
            assert methods == ["GET"] and not intent.exists()
            assert budget["estimated_units"] == 1
        else:
            assert methods == ["GET", "GET", "PUT", "GET", "GET"] and intent.exists()
            assert budget["estimated_units"] == 54
            assert json.loads(opts["result_output"].read_text())["status"] == "pending_reconciliation"
            opts.update(backup_output=tmp_path / "other-backup.json", result_output=tmp_path / "other-result.json")
            with pytest.raises(typer.Exit):
                cli.apply_localization_fix(p, **opts)
            assert methods.count("PUT") == 1
    finally:
        w.close()


@pytest.mark.parametrize(
    "effect,expected",
    [
        ("after", "live_after"),
        ("before", "live_before"),
        ("third", "live_third_state"),
        ("audio_null", "protected_metadata_drift"),
        ("other_locale", "protected_metadata_drift"),
        ("duration", "protected_metadata_drift"),
        ("primary", "protected_metadata_drift"),
    ],
)
@pytest.mark.usefixtures("historical_tlp_metadata_contract")
def test_tlp_readonly_reconciliation(monkeypatch, tmp_path, effect, expected):
    import hashlib
    import typer
    from types import SimpleNamespace

    cli, p, _r, opts, methods, raw, _orig, intent, w = _tlp_cli_fixture(
        monkeypatch, tmp_path, failure="ambiguous", quota=100
    )
    try:
        with pytest.raises(typer.Exit):
            cli.apply_localization_fix(p, **opts)
        assert methods == ["GET", "GET", "PUT"] and intent.exists()
        plan = json.loads(p.read_bytes())
        if effect == "after":
            raw["localizations"]["en-US"] = {"title": plan["after_title"], "description": plan["after_description"]}
        elif effect == "third":
            raw["localizations"]["en-US"]["title"] = "Third state"
        elif effect == "audio_null":
            raw["snippet"]["defaultAudioLanguage"] = None
        elif effect == "other_locale":
            raw["localizations"]["de"]["title"] = "Changed"
        elif effect == "duration":
            raw["contentDetails"]["duration"] = "PT7M"
        elif effect == "primary":
            raw["snippet"]["description"] = "Changed"

        # use fresh client over same synthetic DB; no credential/network access
        def handler(req):
            assert req.method == "GET"
            methods.append(req.method)
            return httpx.Response(200, json={"items": [raw]})

        w2 = _writer(tmp_path, handler, account="legendary-poet", client_id="123456-test.apps.googleusercontent.com")
        monkeypatch.setattr(cli, "_writer_components", lambda *_: (w2.token_store, w2.client_config, w2))
        monkeypatch.setattr(
            cli,
            "YouTubeApiClient",
            lambda **_: SimpleNamespace(
                list_my_channels=lambda: [SimpleNamespace(ref=SimpleNamespace(remote_id=_TLP_CHANNEL))],
                close=lambda: None,
            ),
        )
        files = (p, opts["backup_output"], opts["result_output"], intent)
        hashes = [hashlib.sha256(x.read_bytes()).hexdigest() for x in files]
        report = tmp_path / "reconcile.json"
        cli.reconcile_localization_fix(
            p,
            backup=files[1],
            result=files[2],
            account="legendary-poet",
            confirm_channel=_TLP_CHANNEL,
            report_output=report,
        )
        out = json.loads(report.read_bytes())
        assert out["state"] == expected and out["safe_to_replay"] is False
        assert out["completed_live_verified"] is False and methods.count("PUT") == 1
        assert [hashlib.sha256(x.read_bytes()).hexdigest() for x in files] == hashes
    finally:
        w.close()


@pytest.mark.parametrize("defect", ["plan", "backup", "intent", "result", "report"])
@pytest.mark.usefixtures("historical_tlp_metadata_contract")
def test_tlp_reconciliation_rejects_mismatched_evidence(monkeypatch, tmp_path, defect):
    import typer

    cli, p, _r, opts, methods, _raw_state, _orig, intent, w = _tlp_cli_fixture(
        monkeypatch, tmp_path, failure="ambiguous", quota=100
    )
    try:
        with pytest.raises(typer.Exit):
            cli.apply_localization_fix(p, **opts)
        files = {"plan": p, "backup": opts["backup_output"], "intent": intent, "result": opts["result_output"]}
        if defect in files:
            obj = json.loads(files[defect].read_bytes())
            obj["video_id"] = "b1234567890"
            files[defect].write_text(json.dumps(obj))
        report = tmp_path / "report.json"
        if defect == "report":
            report = opts["backup_output"]
        count = len(methods)
        with pytest.raises(typer.Exit):
            cli.reconcile_localization_fix(
                p,
                backup=files["backup"],
                result=files["result"],
                account="legendary-poet",
                confirm_channel=_TLP_CHANNEL,
                report_output=report,
            )
        assert len(methods) == count and methods.count("PUT") == 1
    finally:
        w.close()


@pytest.mark.usefixtures("historical_tlp_metadata_contract")
def test_tlp_transient_terminal_journal_failure_never_marks_completed(monkeypatch, tmp_path):
    import typer

    cli, p, _r, opts, methods, _raw_state, _orig, intent, w = _tlp_cli_fixture(monkeypatch, tmp_path, quota=54)
    original = cli._write_json
    failed = False

    def fail_once(path, payload):
        nonlocal failed
        if path == opts["result_output"] and payload.get("status") == "completed" and not failed:
            failed = True
            raise OSError("transient terminal write failure")
        return original(path, payload)

    monkeypatch.setattr(cli, "_write_json", fail_once)
    try:
        with pytest.raises(typer.Exit):
            cli.apply_localization_fix(p, **opts)
        rec = json.loads(opts["result_output"].read_bytes())
        assert failed and rec["status"] == "pending_reconciliation" and rec["provider_dispatch"] == "may_exist"
        assert "verified_at" not in rec and "verified_title_sha256" not in rec
        assert intent.exists() and methods.count("PUT") == 1
    finally:
        w.close()


@pytest.mark.parametrize(
    "receipt_mode,expected_state,verified",
    [
        ("completed", "completed", True),
        ("missing", "missing_or_unreadable", False),
        ("malformed", "missing_or_unreadable", False),
        ("inconsistent", "inconsistent_completed_receipt", False),
    ],
)
@pytest.mark.usefixtures("historical_tlp_metadata_contract")
def test_tlp_readonly_terminal_evidence(monkeypatch, tmp_path, receipt_mode, expected_state, verified):
    import hashlib
    from types import SimpleNamespace

    cli, p, _r, opts, methods, raw, _orig, intent, w = _tlp_cli_fixture(monkeypatch, tmp_path, quota=100)
    try:
        cli.apply_localization_fix(p, **opts)
        result = opts["result_output"]
        if receipt_mode == "missing":
            result.unlink()
        elif receipt_mode == "malformed":
            result.write_text("{", encoding="utf-8")
        elif receipt_mode == "inconsistent":
            rec = json.loads(result.read_bytes())
            rec["error"] = "inconsistent terminal result"
            result.write_text(json.dumps(rec), encoding="utf-8")

        def handle(req):
            assert req.method == "GET"
            methods.append(req.method)
            return httpx.Response(200, json={"items": [raw]})

        w2 = _writer(tmp_path, handle, account="legendary-poet", client_id="123456-test.apps.googleusercontent.com")
        monkeypatch.setattr(cli, "_writer_components", lambda *_: (w2.token_store, w2.client_config, w2))
        monkeypatch.setattr(
            cli,
            "YouTubeApiClient",
            lambda **_: SimpleNamespace(
                list_my_channels=lambda: [SimpleNamespace(ref=SimpleNamespace(remote_id=_TLP_CHANNEL))],
                close=lambda: None,
            ),
        )
        files = (p, opts["backup_output"], result, intent)

        def hash_or_none(x):
            return hashlib.sha256(x.read_bytes()).hexdigest() if x.exists() else None

        before = [hash_or_none(x) for x in files]
        report = tmp_path / "reconcile.json"
        cli.reconcile_localization_fix(
            p,
            backup=files[1],
            result=result,
            account="legendary-poet",
            confirm_channel=_TLP_CHANNEL,
            report_output=report,
        )
        out = json.loads(report.read_bytes())
        assert out["state"] == "live_after"
        assert out["receipt_state"] == expected_state
        assert out["completed_live_verified"] is verified
        assert out["safe_to_replay"] is False and methods.count("PUT") == 1
        assert out["plan_sha256"] == "sha256:" + before[0]
        assert [hash_or_none(x) for x in files] == before
    finally:
        w.close()


@pytest.mark.parametrize("language", ["en", "en-US", "EN-gb", "en_AU", "en-Latn-US"])
def test_current_tlp_writer_refuses_english_before_token(tmp_path: Path, language: str) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        pytest.fail(f"Unexpected provider request: {request.method}")

    writer = _writer(tmp_path, handle, account="legendary-poet", write=False)
    try:
        with pytest.raises(YouTubeWriteError, match="English title/description localization is retired"):
            writer._request(
                "PUT",
                "videos",
                params={"part": "localizations"},
                json_body={"id": "a1234567890", "localizations": {language: {"title": "x", "description": "y"}}},
                require_write=True,
            )
    finally:
        writer.close()


@pytest.mark.parametrize("execute", [False, True])
def test_current_tlp_cli_retired_plan_has_no_dispatch(monkeypatch, tmp_path, execute):
    import typer

    cli, p, _r, opts, methods, _raw_state, _orig, intent, writer = _tlp_cli_fixture(monkeypatch, tmp_path)
    opts["execute"] = execute
    try:
        with pytest.raises(typer.Exit):
            cli.apply_localization_fix(p, **opts)
    finally:
        writer.close()
    assert methods == []
    assert not intent.exists()
    assert not opts["result_output"].exists()
    assert not opts["backup_output"].exists()


def test_current_tlp_policy_is_scoped_to_english_video_metadata():
    from video_channel_manager.platforms.youtube.tlp_metadata_policy import (
        english_metadata_write_forbidden,
        remove_english_metadata,
    )

    raw = {
        "ru": {"title": "RU", "description": "source"},
        "fr-FR": {"title": "FR", "description": "French"},
        "de": {"title": "DE", "description": "German"},
        "en-US": {"title": "EN", "description": "English"},
        "en": {"title": "EN2", "description": "English 2"},
    }
    before = copy.deepcopy(raw)
    after = remove_english_metadata(raw)
    assert after == {k: before[k] for k in ("ru", "fr-FR", "de")}
    assert raw == before
    assert english_metadata_write_forbidden("legendary-poet", "PUT", "videos", {"localizations": raw})
    assert not english_metadata_write_forbidden("legendary-poet", "PUT", "videos", {"localizations": after})
    assert not english_metadata_write_forbidden("legendary-poet", "POST", "captions", {"snippet": {"language": "en"}})
    assert not english_metadata_write_forbidden("lord-god-strength", "PUT", "videos", {"localizations": raw})
    assert not english_metadata_write_forbidden("legendary-poet", "GET", "videos", {"localizations": raw})


@pytest.mark.parametrize("effect", ["success", "audio_drift", "ambiguous"])
def test_current_tlp_removal_one_put_and_no_replay(tmp_path, effect):
    from scripts.tlp_remove_english_metadata import execute_one

    raw = _raw()
    raw["id"] = "a1234567890"
    raw["snippet"]["channelId"] = _TLP_CHANNEL
    raw["localizations"]["fr-FR"] = {"title": "French", "description": "French description"}
    frozen = copy.deepcopy(raw)
    expected = {key: value for key, value in frozen["localizations"].items() if key != "en-US"}
    methods = []
    journal = tmp_path / "journal"
    journal.mkdir()

    def handle(req):
        methods.append(req.method)
        if req.method == "GET":
            return httpx.Response(200, json={"items": [raw]})
        assert req.method == "PUT"
        assert req.url.params["part"] == "localizations"
        assert json.loads(req.content) == {"id": raw["id"], "localizations": expected}
        assert (journal / f"{raw['id']}.intent.json").exists()
        if effect == "ambiguous":
            return httpx.Response(503, json={"error": {"message": "ambiguous"}})
        raw["localizations"] = copy.deepcopy(expected)
        if effect == "audio_drift":
            raw["snippet"]["defaultAudioLanguage"] = "en"
        return httpx.Response(200, json=raw)

    from video_channel_manager.platforms.http import RetryPolicy

    writer = _writer(
        tmp_path,
        handle,
        account="legendary-poet",
        client_id="123456-test.apps.googleusercontent.com",
        retry_policy=RetryPolicy(max_attempts=1),
    )
    guard = writer._quota_guard
    assert guard is not None
    guard.configure_day(
        day=guard._day(),
        allowances={"shared": 1000, "search": 0, "uploads": 0},
        evidence="synthetic test allowance",
    )
    try:
        assert execute_one(writer, frozen, journal, execute=False) == "ready"
        assert not list(journal.iterdir())
        if effect == "success":
            assert execute_one(writer, frozen, journal, execute=True) == "removed_verified"
            assert execute_one(writer, frozen, journal, execute=True) == "already_verified"
            assert raw["localizations"] == expected
            assert raw["snippet"] == frozen["snippet"]
        else:
            with pytest.raises((ValueError, YouTubeWriteError)):
                execute_one(writer, frozen, journal, execute=True)
            with pytest.raises((ValueError, YouTubeWriteError)):
                execute_one(writer, frozen, journal, execute=True)
            assert not (journal / f"{raw['id']}.result.json").exists()
        assert methods.count("PUT") == 1
    finally:
        writer.close()


@pytest.mark.parametrize("language", ["en", "en-US", "EN-gb"])
@pytest.mark.parametrize("project_key", [None, "legendary-poet"])
def test_current_tlp_legacy_owner_identity_refuses_english_before_get(tmp_path, language, project_key):
    raw = _raw()
    raw["snippet"]["channelId"] = _TLP_CHANNEL
    args = _tlp_args(raw)
    args["project_key"] = project_key
    args["language"] = language
    writer = _writer(tmp_path, lambda req: pytest.fail(f"Unexpected provider request: {req.method}"), account="account")
    try:
        with pytest.raises(YouTubeWriteError, match="English title/description localization is retired"):
            writer.replace_localized_description(**args)
    finally:
        writer.close()


@pytest.mark.parametrize("bad", [None, [], {}])
def test_current_tlp_removal_rejects_missing_exact_map(bad):
    from video_channel_manager.platforms.youtube.tlp_metadata_policy import remove_english_metadata

    with pytest.raises(ValueError, match="Exact nonempty owner localization map"):
        remove_english_metadata(bad)


@pytest.mark.parametrize(
    "bad",
    [
        {1: {"title": "x", "description": "y"}},
        {"": {"title": "x", "description": "y"}},
        {"fr": None},
        {"fr": {"title": "x"}},
        {"fr": {"title": 1, "description": "y"}},
        {"fr": {"title": " ", "description": "y"}},
        {"fr": {"title": "x", "description": 1}},
    ],
)
def test_current_tlp_removal_rejects_incomplete_locale(bad):
    from video_channel_manager.platforms.youtube.tlp_metadata_policy import remove_english_metadata

    with pytest.raises(ValueError, match="Incomplete owner localization map"):
        remove_english_metadata(bad)
