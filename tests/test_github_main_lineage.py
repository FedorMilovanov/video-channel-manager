from __future__ import annotations

import io
import json
import runpy
import sys
from pathlib import Path
from typing import Any

import pytest

import video_channel_manager.github_main_lineage as lineage
from video_channel_manager.github_main_lineage import MainLineageError, classify_main_lineage

SHA = "a" * 40


def _compare(status: str, ahead_by: int, behind_by: int) -> dict[str, Any]:
    return {"status": status, "ahead_by": ahead_by, "behind_by": behind_by}


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (_compare("identical", 0, 0), "identical"),
        (_compare("ahead", 5, 0), "ancestor"),
        (_compare("behind", 0, 3), "ahead"),
        (_compare("diverged", 2, 4), "diverged"),
    ],
)
def test_classify_matches_compare_counts(payload: dict[str, Any], expected: str) -> None:
    assert classify_main_lineage(payload) == expected


def test_classify_accepts_payload_without_status() -> None:
    assert classify_main_lineage({"ahead_by": 1, "behind_by": 0}) == "ancestor"


@pytest.mark.parametrize(
    "payload",
    [
        {"status": "ahead", "ahead_by": 0, "behind_by": 0},
        {"status": "identical", "ahead_by": 4, "behind_by": 0},
        {"ahead_by": -1, "behind_by": 0},
        {"ahead_by": True, "behind_by": 0},
        {"ahead_by": "1", "behind_by": 0},
        {"behind_by": 0},
    ],
)
def test_classify_rejects_contradictory_or_malformed_payload(payload: dict[str, Any]) -> None:
    with pytest.raises(MainLineageError):
        classify_main_lineage(payload)


def test_fetch_rejects_unsafe_url_and_missing_token() -> None:
    with pytest.raises(MainLineageError, match="safe HTTPS"):
        lineage.fetch_main_lineage(
            api_url="http://api.github.test",
            repository="owner/repo",
            token="token",
            head_sha=SHA,
        )
    with pytest.raises(MainLineageError, match="read credentials"):
        lineage.fetch_main_lineage(
            api_url="https://api.github.test",
            repository="owner/repo",
            token="  ",
            head_sha=SHA,
        )


def test_fetch_builds_exact_compare_url(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, str] = {}

    def fake(url: str, *, token: str) -> dict[str, Any]:
        captured["url"] = url
        captured["token"] = token
        return _compare("ahead", 7, 0)

    monkeypatch.setattr(lineage, "_safe_github_json", fake)
    payload = lineage.fetch_main_lineage(
        api_url="https://api.github.test",
        repository="owner/repo",
        token="token",
        head_sha=SHA,
    )
    assert captured["url"].endswith("/repos/owner/repo/compare/" + SHA + "...main")
    assert captured["token"] == "token"
    assert classify_main_lineage(payload) == "ancestor"


def test_safe_request_returns_object(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = _compare("identical", 0, 0)
    monkeypatch.setattr(
        lineage.urllib.request, "urlopen", lambda req, timeout=30: io.BytesIO(json.dumps(payload).encode())
    )
    assert lineage._safe_github_json("https://api.github.com/test", token="token") == payload


def test_safe_request_wraps_network_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(req, timeout=30):
        raise OSError("offline")

    monkeypatch.setattr(lineage.urllib.request, "urlopen", fail)
    with pytest.raises(MainLineageError, match="request failed: offline"):
        lineage._safe_github_json("https://api.github.com/test", token="token")


def test_fetch_rejects_non_object_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lineage.urllib.request, "urlopen", lambda req, timeout=30: io.BytesIO(b"[1]"))
    with pytest.raises(MainLineageError, match="non-object"):
        lineage.fetch_main_lineage(
            api_url="https://api.github.com",
            repository="owner/repo",
            token="token",
            head_sha=SHA,
        )


@pytest.mark.parametrize(
    ("event", "payload", "expected"),
    [
        ("schedule", _compare("ahead", 44, 0), "ancestor"),
        ("workflow_dispatch", _compare("ahead", 44, 0), "ancestor"),
        ("workflow_dispatch", _compare("diverged", 2, 4), "diverged"),
    ],
)
def test_cli_is_diagnostic_only_for_every_event(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    event: str,
    payload: dict[str, Any],
    expected: str,
) -> None:
    monkeypatch.setattr(lineage, "fetch_main_lineage", lambda **kwargs: payload)
    monkeypatch.setattr(
        sys,
        "argv",
        ["main-lineage", "--sha", SHA, "--ref", "refs/heads/main", "--event", event],
    )

    assert lineage.main() == 0
    out = capsys.readouterr().out
    assert f'"main_lineage": "{expected}"' in out
    assert '"diagnostic_only": true' in out


def test_cli_diagnostic_error_never_changes_exit_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def boom(**kwargs: Any) -> dict[str, Any]:
        raise MainLineageError("diagnostic unavailable: boom")

    monkeypatch.setattr(lineage, "fetch_main_lineage", boom)
    monkeypatch.setattr(
        sys,
        "argv",
        ["main-lineage", "--sha", SHA, "--ref", "refs/heads/main", "--event", "schedule"],
    )

    assert lineage.main() == 0
    output = capsys.readouterr()
    assert '"main_lineage": "unavailable"' in output.out
    assert "diagnostic unavailable: boom" in output.out
    assert output.err == ""


def test_module_entrypoint_returns_diagnostic_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = _compare("ahead", 1, 0)
    monkeypatch.setattr(sys, "argv", ["github_main_lineage", "--sha", SHA, "--token", "test-token"])
    monkeypatch.setattr(
        lineage.urllib.request, "urlopen", lambda req, timeout=30: io.BytesIO(json.dumps(payload).encode())
    )
    with pytest.raises(SystemExit, match="0"):
        runpy.run_path(str(Path(lineage.__file__)), run_name="__main__")
    assert '"diagnostic_only": true' in capsys.readouterr().out
