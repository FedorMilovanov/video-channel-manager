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
    seen_handlers: list[tuple[type, ...]] = []

    class _Opener:
        def open(self, req, timeout=30):
            return io.BytesIO(json.dumps(payload).encode())

    def _build(*handlers):
        seen_handlers.append(tuple(type(h) for h in handlers))
        return _Opener()

    monkeypatch.setattr(lineage.urllib.request, "build_opener", _build)
    assert lineage._safe_github_json("https://api.github.com/test", token="token") == payload
    assert seen_handlers == [(lineage.urllib.request.ProxyHandler, lineage._NoRedirectHandler)]


def test_safe_request_wraps_network_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Opener:
        def open(self, req, timeout=30):
            raise OSError("offline")

    monkeypatch.setattr(lineage.urllib.request, "build_opener", lambda *_h: _Opener())
    with pytest.raises(MainLineageError, match="request failed: offline"):
        lineage._safe_github_json("https://api.github.com/test", token="token")


def test_safe_request_refuses_redirects(monkeypatch: pytest.MonkeyPatch) -> None:
    handler = lineage._NoRedirectHandler()
    req = lineage.urllib.request.Request("https://api.github.com/test")
    with pytest.raises(lineage.urllib.error.HTTPError, match="refused redirect"):
        handler.redirect_request(req, None, 302, "Found", {}, "https://evil.example/steal")


def test_fetch_rejects_non_object_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Opener:
        def open(self, req, timeout=30):
            return io.BytesIO(b"[1]")

    monkeypatch.setattr(lineage.urllib.request, "build_opener", lambda *_h: _Opener())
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

    class _Opener:
        def open(self, req, timeout=30):
            return io.BytesIO(json.dumps(payload).encode())

    monkeypatch.setattr(lineage.urllib.request, "build_opener", lambda *_h: _Opener())
    with pytest.raises(SystemExit, match="0"):
        runpy.run_path(str(Path(lineage.__file__)), run_name="__main__")
    assert '"diagnostic_only": true' in capsys.readouterr().out


@pytest.mark.parametrize(
    "api_url",
    [
        "https://evil@api.github.com",  # userinfo
        "https://user:pass@api.github.com",  # userinfo with password
        "https://api.github.com:8443",  # unexpected port
        "https://github.com",  # web host, not the API host
        "https://api.github.com.evil.example",  # look-alike suffix
        "https://api.github.com\\@evil.example",  # backslash authority confusion
        "https://api.github.com/v3?x=1",  # query smuggled onto a valid URL
        "http://api.github.com",  # plaintext scheme
    ],
)
def test_fetch_refuses_a_host_or_url_that_could_receive_the_token(
    monkeypatch: pytest.MonkeyPatch, api_url: str
) -> None:
    """A Bearer token must never leave for anywhere but the GitHub API origin."""

    def forbidden(req, timeout=30):
        raise AssertionError(f"request was attempted: {req.full_url}")

    monkeypatch.setattr(lineage.urllib.request, "urlopen", forbidden)
    with pytest.raises(MainLineageError):
        lineage.fetch_main_lineage(
            api_url=api_url,
            repository="owner/repo",
            token="token",
            head_sha=SHA,
        )
    # And the low-level helper carries the same rule even if called directly.
    with pytest.raises(MainLineageError):
        lineage._safe_github_json(f"{api_url}/repos/owner/repo", token="token")


@pytest.mark.parametrize(
    "repository",
    [
        "../users/other",  # parent traversal
        "owner/repo/extra",  # too many segments
        "owner/../other",  # dot-segment
        "./repo",  # dot-segment
        "owner",  # missing repository
        "owner/re rep",  # whitespace
        "owner/repo?x=1",  # query delimiter
        "owner/repo#frag",  # fragment delimiter
        "owner%2Frepo",  # encoded separator
        "owner/repo\n",  # trailing newline
    ],
)
def test_fetch_refuses_a_repository_that_is_not_exactly_owner_slash_repo(repository: str) -> None:
    with pytest.raises(MainLineageError, match="owner/repository"):
        lineage.fetch_main_lineage(
            api_url="https://api.github.com",
            repository=repository,
            token="token",
            head_sha=SHA,
        )


@pytest.mark.parametrize(
    "head_sha",
    [
        "a" * 39,
        "a" * 41,
        "A" * 40,  # uppercase is not a git object name
        "g" * 40,  # not hex
        "a" * 40 + "?x=1",
        "../" + "a" * 37,
        "a" * 40 + "\n",
        "",
    ],
)
def test_fetch_refuses_a_head_sha_that_is_not_exactly_40_lowercase_hex(head_sha: str) -> None:
    with pytest.raises(MainLineageError, match="commit SHA"):
        lineage.fetch_main_lineage(
            api_url="https://api.github.com",
            repository="owner/repo",
            token="token",
            head_sha=head_sha,
        )


def test_fetch_builds_the_url_from_validated_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, str] = {}

    def fake(url: str, *, token: str) -> dict[str, Any]:
        captured["url"] = url
        return _compare("identical", 0, 0)

    monkeypatch.setattr(lineage, "_safe_github_json", fake)
    lineage.fetch_main_lineage(
        api_url="https://api.github.com/",
        repository="owner/repo",
        token="token",
        head_sha=SHA,
    )
    assert captured["url"] == f"https://api.github.com/repos/owner/repo/compare/{SHA}...main"


@pytest.mark.parametrize(
    "bad",
    [
        "https://api.github.com/repos/owner/repo\n",
        "https://api.github.com/repos/owner/repo with space",
        "https://api.github.com\\@evil.example/repos/owner/repo",
    ],
)
def test_safe_request_refuses_malformed_url_before_any_token_is_built(bad: str) -> None:
    """Backslashes and whitespace are refused even when the host would parse as GitHub."""

    with pytest.raises(MainLineageError, match="malformed"):
        lineage._safe_github_json(bad, token="token")


@pytest.mark.parametrize("token", ["token\n", "tok en", "token\x00", "token\r\nX-Injected: 1"])
def test_token_with_whitespace_or_control_characters_is_refused(token: str) -> None:
    """A token that could split an HTTP header is rejected before the request exists."""

    with pytest.raises(MainLineageError, match="read credentials"):
        lineage._safe_github_json("https://api.github.com/repos/owner/repo", token=token)
