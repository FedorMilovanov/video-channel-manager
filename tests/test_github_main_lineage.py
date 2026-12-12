from __future__ import annotations

import io
import sys
from typing import Any

import pytest

import video_channel_manager.github_main_lineage as lineage
from video_channel_manager.github_main_lineage import (
    MainLineageError,
    classify_main_lineage,
    require_main_lineage,
)

SHA = "a" * 40
OLD = "b" * 40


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
def test_classify_fails_closed_on_contradictory_or_malformed_payload(payload: dict[str, Any]) -> None:
    with pytest.raises(MainLineageError):
        classify_main_lineage(payload)


def test_require_accepts_identical_on_main() -> None:
    assert (
        require_main_lineage(
            _compare("identical", 0, 0),
            head_sha=SHA,
            ref="refs/heads/main",
            allow_advanced_main=False,
        )
        == "identical"
    )


def test_require_tolerates_advanced_main_only_for_scheduled_execution() -> None:
    payload = _compare("ahead", 44, 0)
    assert require_main_lineage(payload, head_sha=SHA, ref="refs/heads/main", allow_advanced_main=True) == "ancestor"
    with pytest.raises(MainLineageError, match="no longer the current main commit"):
        require_main_lineage(payload, head_sha=SHA, ref="refs/heads/main", allow_advanced_main=False)


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        (_compare("behind", 0, 3), "ahead of main"),
        (_compare("diverged", 2, 4), "diverged from main"),
    ],
)
def test_require_rejects_non_main_history(payload: dict[str, Any], match: str) -> None:
    with pytest.raises(MainLineageError, match=match):
        require_main_lineage(payload, head_sha=SHA, ref="refs/heads/main", allow_advanced_main=True)


def test_require_rejects_non_main_ref_and_malformed_sha() -> None:
    payload = _compare("identical", 0, 0)
    with pytest.raises(MainLineageError, match="not on refs/heads/main"):
        require_main_lineage(payload, head_sha=SHA, ref="refs/heads/feature", allow_advanced_main=True)
    with pytest.raises(MainLineageError, match="40-character"):
        require_main_lineage(payload, head_sha="abc", ref="refs/heads/main", allow_advanced_main=True)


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


def test_fetch_fails_closed_on_non_object_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lineage.urllib.request, "urlopen", lambda req, timeout=30: io.BytesIO(b"[1]"))
    with pytest.raises(MainLineageError, match="non-object"):
        lineage.fetch_main_lineage(
            api_url="https://api.github.test",
            repository="owner/repo",
            token="token",
            head_sha=SHA,
        )


@pytest.mark.parametrize(
    ("event", "expected_code", "expected_lineage"),
    [("schedule", 0, "ancestor"), ("workflow_dispatch", 3, None)],
)
def test_cli_tolerates_advanced_main_only_for_schedule(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    event: str,
    expected_code: int,
    expected_lineage: str | None,
) -> None:
    monkeypatch.setattr(
        lineage,
        "fetch_main_lineage",
        lambda **kwargs: _compare("ahead", 44, 0),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["main-lineage", "--sha", SHA, "--ref", "refs/heads/main", "--event", event],
    )

    assert lineage.main() == expected_code
    out = capsys.readouterr().out
    if expected_lineage is None:
        assert out == ""
    else:
        assert f'"main_lineage": "{expected_lineage}"' in out
        assert '"advanced_main_tolerated": true' in out


def test_cli_reports_failure_on_stderr(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    def boom(**kwargs: Any) -> dict[str, Any]:
        raise MainLineageError("proof unavailable: boom")

    monkeypatch.setattr(lineage, "fetch_main_lineage", boom)
    monkeypatch.setattr(
        sys,
        "argv",
        ["main-lineage", "--sha", SHA, "--ref", "refs/heads/main", "--event", "schedule"],
    )

    assert lineage.main() == 3
    assert "proof unavailable: boom" in capsys.readouterr().err
