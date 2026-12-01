from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_multichannel_transport import render_message_payload
from video_channel_manager.telegram_research_update_probe import probe_research_channel_post

ROOT = Path(__file__).parents[1]
PROFILE_PATH = ROOT / "content/telegram/channels/lordchrist.json"
CHAT_ID = -1001295216957
USERNAME = "lordchrist"
ATTEMPTED = datetime(2026, 8, 10, 12, 58, 6, tzinfo=UTC)
ARTIFACT_SHA = "sha256:" + "a" * 64


def _payload():
    profile = load_channel_profile(PROFILE_PATH)
    return render_message_payload(
        profile,
        publication_id="lordchrist-research-recovery-probe-test",
        html_text=(
            "<b>📖 Не рекорд, а мера труда</b>\n\n"
            "Точный исследовательский текст без URL.\n\n"
            "✦ Благодарим Бога за верный труд."
        ),
    )


def _channel_post(payload, *, update_id: int = 800, message_id: int = 1700, seconds_after: int = 3) -> dict[str, Any]:
    return {
        "update_id": update_id,
        "channel_post": {
            "message_id": message_id,
            "date": int(ATTEMPTED.timestamp()) + seconds_after,
            "chat": {"id": CHAT_ID, "username": USERNAME, "type": "channel"},
            "text": payload.expected_plain_text,
            "entities": [entity.model_dump(mode="json", exclude_none=True) for entity in payload.expected_entities],
        },
    }


def _probe_with_client(client: httpx.Client):
    return probe_research_channel_post(
        payload=_payload(),
        expected_chat_id=CHAT_ID,
        expected_chat_username=USERNAME,
        attempted_at_utc=ATTEMPTED,
        match_window_seconds=180,
        token="test-token",
        historical_run_id="31390497205",
        historical_run_attempt="1",
        historical_outcome_artifact_sha256=ARTIFACT_SHA,
        github_sha="b" * 40,
        api_base="https://telegram.test",
        client=client,
    )


def test_probe_stops_at_configured_webhook_without_get_updates() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls.append((request.url.path, body))
        return httpx.Response(200, json={"ok": True, "result": {"url": "https://example.test/hook"}}, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = _probe_with_client(client)

    assert result.status == "webhook_configured"
    assert result.get_updates_called is False
    assert result.target_channel_neighbors == ()
    assert result.provider_write_performed is False
    assert len(calls) == 1
    assert calls[0][0].endswith("/getWebhookInfo")
    assert calls[0][1] == {}


def test_probe_finds_exact_channel_post_without_sending_offset_or_allowed_updates() -> None:
    payload = _payload()
    calls: list[tuple[str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls.append((request.url.path, body))
        if request.url.path.endswith("/getWebhookInfo"):
            result: Any = {"url": ""}
        else:
            result = [_channel_post(payload)]
        return httpx.Response(200, json={"ok": True, "result": result}, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = _probe_with_client(client)

    assert result.status == "found"
    assert result.message_id == 1700
    assert result.message_url == "https://t.me/lordchrist/1700"
    assert result.matching_update_ids == (800,)
    assert len(result.target_channel_neighbors) == 1
    neighbor = result.target_channel_neighbors[0]
    assert neighbor.message_id == 1700
    assert neighbor.message_date_utc == datetime.fromtimestamp(int(ATTEMPTED.timestamp()) + 3, tz=UTC)
    assert neighbor.text_sha256 == "sha256:" + hashlib.sha256(payload.expected_plain_text.encode()).hexdigest()
    assert result.updates_confirmed is False
    assert result.webhook_changed is False
    assert result.provider_write_performed is False
    assert len(calls) == 2
    get_updates_body = calls[1][1]
    assert calls[1][0].endswith("/getUpdates")
    assert get_updates_body == {"limit": 100, "timeout": 0}
    assert "offset" not in get_updates_body
    assert "allowed_updates" not in get_updates_body


def test_probe_rejects_text_or_time_drift_as_not_found_but_retains_sanitized_neighbor() -> None:
    payload = _payload()
    wrong = _channel_post(payload, seconds_after=600)
    drifted_text = payload.expected_plain_text + " drift"
    wrong["channel_post"]["text"] = drifted_text

    def handler(request: httpx.Request) -> httpx.Response:
        result: Any = {"url": ""} if request.url.path.endswith("/getWebhookInfo") else [wrong]
        return httpx.Response(200, json={"ok": True, "result": result}, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = _probe_with_client(client)

    assert result.status == "not_found"
    assert result.message_id is None
    assert result.examined_updates == 1
    assert len(result.target_channel_neighbors) == 1
    neighbor = result.target_channel_neighbors[0]
    assert neighbor.message_id == 1700
    assert neighbor.text_sha256 == "sha256:" + hashlib.sha256(drifted_text.encode()).hexdigest()
    assert drifted_text not in result.model_dump_json()


def test_probe_ignores_neighbor_metadata_from_other_chats() -> None:
    payload = _payload()
    other = _channel_post(payload, message_id=9000)
    other["channel_post"]["chat"] = {"id": -1009999999999, "username": "other_public_channel", "type": "channel"}

    def handler(request: httpx.Request) -> httpx.Response:
        result: Any = {"url": ""} if request.url.path.endswith("/getWebhookInfo") else [other]
        return httpx.Response(200, json={"ok": True, "result": result}, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = _probe_with_client(client)

    assert result.status == "not_found"
    assert result.target_channel_neighbors == ()


def test_probe_fails_closed_when_more_than_one_exact_match_exists() -> None:
    payload = _payload()
    updates = [
        _channel_post(payload, update_id=800, message_id=1700, seconds_after=3),
        _channel_post(payload, update_id=801, message_id=1701, seconds_after=4),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        result: Any = {"url": ""} if request.url.path.endswith("/getWebhookInfo") else updates
        return httpx.Response(200, json={"ok": True, "result": result}, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = _probe_with_client(client)

    assert result.status == "ambiguous"
    assert result.message_id is None
    assert result.matching_update_ids == (800, 801)
    assert [neighbor.message_id for neighbor in result.target_channel_neighbors] == [1700, 1701]


def test_probe_cli_main_and_release_payload_lookup(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    import pytest
    import video_channel_manager.telegram_research_update_probe as probe_mod
    from video_channel_manager.telegram_multichannel_release import (
        GenericReleaseItem,
        GenericReleaseQueue,
        save_release,
    )
    from video_channel_manager.telegram_research_update_probe import (
        _release_message_payload,
        main,
    )
    from video_channel_manager.telegram_target_binding import load_target_binding

    profile = load_channel_profile(PROFILE_PATH)
    binding = load_target_binding(ROOT / "content/telegram/channels/lordchrist-target-binding.json", profile)
    payload = _payload()
    item = GenericReleaseItem(
        sequence=1,
        publication_id=payload.publication_id,
        scheduled_at=ATTEMPTED,
        source_sha256="sha256:" + "c" * 64,
        payload=payload,
    )
    release = GenericReleaseQueue(
        schema_name="video-channel-manager.telegram-release-queue",
        schema_version=1,
        release_id="lordchrist-research-probe-cli-test",
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        timezone=profile.timezone,
        daily_verified_limit=profile.daily_verified_limit,
        target_binding_sha256=binding.digest,
        chat_id=binding.chat_id,
        bot_id=binding.bot_id,
        bot_username=binding.bot_username,
        release_authorized=False,
        items=(item,),
    )
    release_path = tmp_path / "release.json"
    save_release(release_path, release)

    with pytest.raises(ValueError, match="identify exactly one release item"):
        _release_message_payload(release_path, "missing-id")

    monkeypatch.delenv("LORDCHRIST_TELEGRAM_BOT_TOKEN", raising=False)
    with pytest.raises(SystemExit, match="LORDCHRIST_TELEGRAM_BOT_TOKEN is required"):
        main(
            [
                "--release",
                str(release_path),
                "--publication-id",
                payload.publication_id,
                "--expected-chat-id",
                f"--expected-chat-id={CHAT_ID}".split("=", 1)[1],
                "--expected-chat-username",
                f"@{USERNAME}",
                "--attempted-at-utc",
                "2026-08-10T12:58:06Z",
                "--historical-run-id",
                "31390497205",
                "--historical-run-attempt",
                "1",
                "--historical-outcome-artifact-sha256",
                ARTIFACT_SHA,
                "--output",
                str(tmp_path / "out.json"),
            ]
        )

    def handler(request: httpx.Request) -> httpx.Response:
        res: Any = {"url": ""} if request.url.path.endswith("/getWebhookInfo") else [_channel_post(payload)]
        return httpx.Response(200, json={"ok": True, "result": res}, request=request)

    orig_client = httpx.Client
    monkeypatch.setattr(
        probe_mod.httpx,
        "Client",
        lambda **kw: orig_client(transport=httpx.MockTransport(handler), timeout=kw.get("timeout")),
    )
    monkeypatch.setenv("LORDCHRIST_TELEGRAM_BOT_TOKEN", "test-token")

    out_path = tmp_path / "probe-out.json"
    rc = main(
        [
            "--release",
            str(release_path),
            "--publication-id",
            payload.publication_id,
            f"--expected-chat-id={CHAT_ID}",
            "--expected-chat-username",
            f"@{USERNAME}",
            "--attempted-at-utc",
            "2026-08-10T12:58:06Z",
            "--historical-run-id",
            "31390497205",
            "--historical-run-attempt",
            "1",
            "--historical-outcome-artifact-sha256",
            ARTIFACT_SHA,
            "--github-sha",
            "b" * 40,
            "--output",
            str(out_path),
        ]
    )
    assert rc == 0
    saved = json.loads(out_path.read_text(encoding="utf-8"))
    assert saved["status"] == "found"
    assert saved["message_id"] == 1700
