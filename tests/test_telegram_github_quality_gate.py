from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Any

import httpx
import pytest

import video_channel_manager.telegram_github_quality_gate as quality_gate
from video_channel_manager.platforms import http as http_module
from video_channel_manager.telegram_github_quality_gate import (
    require_current_main_ref,
    require_successful_quality_run,
    select_successful_quality_run,
)

SHA = "1" * 40
WORKFLOW = "svodka-quality.yml"
_REAL_HTTPX_CLIENT = httpx.Client


def _run(**overrides):
    value = {
        "id": 100,
        "head_sha": SHA,
        "head_branch": "main",
        "status": "completed",
        "conclusion": "success",
        "event": "push",
        "path": ".github/workflows/svodka-quality.yml@main",
        "run_attempt": 1,
    }
    value.update(overrides)
    return value


def _main_ref(sha: str = SHA) -> dict[str, object]:
    return {
        "ref": "refs/heads/main",
        "object": {
            "type": "commit",
            "sha": sha,
        },
    }


class _FakeTime:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _install_mock_http_transport(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
) -> list[dict[str, Any]]:
    client_kwargs: list[dict[str, Any]] = []

    def make_client(**kwargs: Any) -> httpx.Client:
        client_kwargs.append(kwargs)
        return _REAL_HTTPX_CLIENT(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(http_module.httpx, "Client", make_client)
    return client_kwargs


def _disable_retry_wait(monkeypatch: pytest.MonkeyPatch, *, sleeps: list[float]) -> None:
    execute = quality_gate.execute_http_request

    def execute_without_real_sleep(*args: Any, **kwargs: Any) -> Any:
        kwargs["sleep"] = sleeps.append
        kwargs["jitter"] = lambda: 0.0
        return execute(*args, **kwargs)

    monkeypatch.setattr(quality_gate, "execute_http_request", execute_without_real_sleep)


def test_current_main_ref_accepts_exact_writer_sha() -> None:
    require_current_main_ref(_main_ref(), head_sha=SHA)


def test_current_main_ref_rejects_writer_sha_after_main_advances() -> None:
    with pytest.raises(ValueError, match="no longer the current main commit"):
        require_current_main_ref(_main_ref("2" * 40), head_sha=SHA)


def test_current_main_ref_rejects_wrong_reference() -> None:
    payload = _main_ref()
    payload["ref"] = "refs/heads/other"

    with pytest.raises(ValueError, match="wrong ref"):
        require_current_main_ref(payload, head_sha=SHA)


def test_quality_gate_accepts_only_completed_success_for_exact_main_sha() -> None:
    payload = {
        "workflow_runs": [
            _run(id=90, head_sha="2" * 40),
            _run(id=91, conclusion="failure"),
            _run(id=92, status="in_progress", conclusion=None),
            _run(id=93, head_branch="other"),
            _run(id=94, event="pull_request"),
            _run(id=95, path=".github/workflows/ci.yml@main"),
            _run(id=101),
        ]
    }

    selected = select_successful_quality_run(payload, workflow_file=WORKFLOW, head_sha=SHA)

    assert selected["id"] == 101


def test_quality_gate_normalizes_workflow_path_ref_suffix() -> None:
    payload = {"workflow_runs": [_run(id=101, path=".github/workflows/svodka-quality.yml@refs/heads/main")]}

    selected = select_successful_quality_run(payload, workflow_file=WORKFLOW, head_sha=SHA)

    assert selected["id"] == 101


def test_quality_gate_accepts_plain_workflow_path_fallback() -> None:
    payload = {"workflow_runs": [_run(id=101, path=".github/workflows/svodka-quality.yml")]}

    selected = select_successful_quality_run(payload, workflow_file=WORKFLOW, head_sha=SHA)

    assert selected["id"] == 101


def test_quality_gate_accepts_manual_full_quality_for_same_sha() -> None:
    payload = {"workflow_runs": [_run(id=102, event="workflow_dispatch")]}

    selected = select_successful_quality_run(payload, workflow_file=WORKFLOW, head_sha=SHA)

    assert selected["id"] == 102


def test_quality_gate_rejects_when_exact_sha_has_no_valid_success() -> None:
    payload = {"workflow_runs": [_run(head_sha="3" * 40), _run(conclusion="failure")]}

    with pytest.raises(ValueError, match="exact current main SHA"):
        select_successful_quality_run(payload, workflow_file=WORKFLOW, head_sha=SHA)


def test_quality_gate_waits_for_exact_sha_success(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_time = _FakeTime()
    run_reads = 0

    def fake_github_json(url: str, *, token: str) -> dict[str, Any]:
        nonlocal run_reads
        assert token == "token"
        if "/git/ref/heads/main" in url:
            return _main_ref()
        run_reads += 1
        if run_reads == 1:
            return {"workflow_runs": []}
        return {"workflow_runs": [_run(id=777)]}

    monkeypatch.setattr(quality_gate, "_safe_github_json", fake_github_json)
    monkeypatch.setattr(quality_gate, "time", fake_time)

    selected = require_successful_quality_run(
        api_url="https://api.github.test",
        repository="owner/repo",
        token="token",
        workflow_file=WORKFLOW,
        head_sha=SHA,
        wait_seconds=30,
        poll_seconds=10,
    )

    assert selected["id"] == 777
    assert run_reads == 2
    assert fake_time.sleeps == [10]


def test_quality_gate_reproves_main_while_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_time = _FakeTime()
    main_reads = 0

    def fake_github_json(url: str, *, token: str) -> dict[str, Any]:
        nonlocal main_reads
        if "/git/ref/heads/main" in url:
            main_reads += 1
            return _main_ref() if main_reads == 1 else _main_ref("2" * 40)
        return {"workflow_runs": []}

    monkeypatch.setattr(quality_gate, "_safe_github_json", fake_github_json)
    monkeypatch.setattr(quality_gate, "time", fake_time)

    with pytest.raises(ValueError, match="no longer the current main commit"):
        require_successful_quality_run(
            api_url="https://api.github.test",
            repository="owner/repo",
            token="token",
            workflow_file=WORKFLOW,
            head_sha=SHA,
            wait_seconds=30,
            poll_seconds=10,
        )

    assert main_reads == 2
    assert fake_time.sleeps == [10]


def test_quality_gate_wait_times_out_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_time = _FakeTime()
    run_reads = 0

    def fake_github_json(url: str, *, token: str) -> dict[str, Any]:
        nonlocal run_reads
        if "/git/ref/heads/main" in url:
            return _main_ref()
        run_reads += 1
        return {"workflow_runs": []}

    monkeypatch.setattr(quality_gate, "_safe_github_json", fake_github_json)
    monkeypatch.setattr(quality_gate, "time", fake_time)

    with pytest.raises(ValueError, match="exact current main SHA"):
        require_successful_quality_run(
            api_url="https://api.github.test",
            repository="owner/repo",
            token="token",
            workflow_file=WORKFLOW,
            head_sha=SHA,
            wait_seconds=5,
            poll_seconds=10,
        )

    assert run_reads == 2
    assert fake_time.sleeps == [5]


@pytest.mark.parametrize(("event_name", "expected_wait"), [("schedule", 420.0), ("workflow_dispatch", 0.0)])
def test_cli_uses_bounded_wait_only_for_scheduled_execution(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    event_name: str,
    expected_wait: float,
) -> None:
    captured: dict[str, Any] = {}

    def fake_require(**kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return _run(id=888)

    monkeypatch.setenv("GITHUB_API_URL", "https://api.github.test")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("GH_TOKEN", "token")
    monkeypatch.setenv("GITHUB_EVENT_NAME", event_name)
    monkeypatch.setattr(quality_gate, "require_successful_quality_run", fake_require)
    monkeypatch.setattr(sys, "argv", ["quality-gate", "--workflow", WORKFLOW, "--sha", SHA])

    assert quality_gate.main() == 0
    assert captured["wait_seconds"] == expected_wait
    assert '"quality_proven": true' in capsys.readouterr().out


@pytest.mark.parametrize(
    "unsafe_url",
    [
        "file:///etc/passwd",
        "http://api.github.test/repos/owner/repo",
        "https://user:secret@api.github.test/repos/owner/repo",
    ],
)
def test_quality_gate_rejects_non_https_or_credential_bearing_api_urls(unsafe_url: str) -> None:
    with pytest.raises(ValueError, match="safe HTTPS API URL"):
        quality_gate._safe_github_json(unsafe_url, token="token")


def test_quality_gate_http_json_and_parameter_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    payloads: list[object] = [{"ref": "refs/heads/main"}, [1]]

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer tok"
        assert request.headers["Accept"] == "application/vnd.github+json"
        assert request.headers["X-GitHub-Api-Version"] == "2022-11-28"
        return httpx.Response(200, json=payloads.pop(0), request=request)

    client_kwargs = _install_mock_http_transport(monkeypatch, respond)
    assert quality_gate._safe_github_json("https://api.github.test/ref", token="tok") == {"ref": "refs/heads/main"}
    with pytest.raises(RuntimeError, match="non-object response"):
        quality_gate._safe_github_json("https://api.github.test/ref", token="tok")
    assert all(kwargs["follow_redirects"] is False for kwargs in client_kwargs)
    assert all(kwargs["trust_env"] is False for kwargs in client_kwargs)

    network_calls = 0
    fake_sleeps: list[float] = []
    _disable_retry_wait(monkeypatch, sleeps=fake_sleeps)

    def _network_error(request: httpx.Request) -> httpx.Response:
        nonlocal network_calls
        network_calls += 1
        raise httpx.ConnectError("temporary connection failure", request=request)

    _install_mock_http_transport(monkeypatch, _network_error)
    with pytest.raises(RuntimeError, match="quality proof unavailable"):
        quality_gate._safe_github_json("https://api.github.test/ref", token="tok")
    assert network_calls == 4
    assert fake_sleeps == [0.5, 1.0, 2.0]

    for kwargs, match in (
        ({"head_sha": "abc"}, "40-character"),
        ({"repository": "../bad"}, "exact owner/repository"),
        ({"workflow_file": "../ci.yml"}, "exact workflow filename"),
        ({"token": "  "}, "read credentials"),
        ({"wait_seconds": -1}, "non-negative"),
        ({"poll_seconds": 0}, "positive"),
    ):
        params: dict[str, Any] = {
            "api_url": "https://api.github.test",
            "repository": "owner/repo",
            "token": "tok",
            "workflow_file": WORKFLOW,
            "head_sha": SHA,
        }
        params.update(kwargs)
        with pytest.raises(ValueError, match=match):
            require_successful_quality_run(**params)


def test_quality_gate_full_read_flow_proves_main_before_and_after_quality_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[httpx.Request] = []
    main_path = "/repos/owner/repo/git/ref/heads/main"
    runs_path = f"/repos/owner/repo/actions/workflows/{WORKFLOW}/runs"

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == main_path:
            payload: dict[str, Any] = _main_ref()
        elif request.url.path == runs_path:
            payload = {"total_count": 1, "workflow_runs": [_run(id=777)]}
        else:
            raise AssertionError(f"unexpected mocked GitHub request path: {request.url.path}")
        return httpx.Response(200, json=payload, request=request)

    _install_mock_http_transport(monkeypatch, respond)

    selected = require_successful_quality_run(
        api_url="https://api.github.test",
        repository="owner/repo",
        token="test-token",
        workflow_file=WORKFLOW,
        head_sha=SHA,
    )

    assert selected["id"] == 777
    assert [request.method for request in requests] == ["GET", "GET", "GET"]
    assert [request.url.path for request in requests] == [main_path, runs_path, main_path]
    assert dict(requests[1].url.params) == {"head_sha": SHA, "branch": "main", "per_page": "100"}
    assert all(request.headers["Authorization"] == "Bearer test-token" for request in requests)


def test_quality_gate_retries_github_rate_limit_and_honors_retry_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    fake_sleeps: list[float] = []

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(
                403,
                headers={"Retry-After": "7", "X-RateLimit-Remaining": "0"},
                request=request,
            )
        return httpx.Response(200, json={"ref": "refs/heads/main"}, request=request)

    _install_mock_http_transport(monkeypatch, respond)
    _disable_retry_wait(monkeypatch, sleeps=fake_sleeps)

    assert quality_gate._safe_github_json("https://api.github.test/ref", token="tok") == {"ref": "refs/heads/main"}
    assert calls == 2
    assert fake_sleeps == [7.0]


def test_quality_gate_recognizes_github_primary_rate_limit_header(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0
    fake_sleeps: list[float] = []

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(403, headers={"X-RateLimit-Remaining": "0"}, request=request)
        return httpx.Response(200, json={"ref": "refs/heads/main"}, request=request)

    _install_mock_http_transport(monkeypatch, respond)
    _disable_retry_wait(monkeypatch, sleeps=fake_sleeps)

    assert quality_gate._safe_github_json("https://api.github.test/ref", token="tok") == {"ref": "refs/heads/main"}
    assert calls == 2
    assert fake_sleeps == [0.5]


def test_quality_gate_does_not_retry_permission_403(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    def forbidden(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(403, json={"message": "resource access denied"}, request=request)

    _install_mock_http_transport(monkeypatch, forbidden)
    with pytest.raises(RuntimeError, match=r"HTTP 403 \(permanent_http\) after 1 attempt"):
        quality_gate._safe_github_json("https://api.github.test/ref", token="tok")
    assert calls == 1


def test_quality_gate_rejects_redirect_without_forwarding_bearer_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[httpx.Request] = []

    def redirect(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            302,
            headers={"Location": "https://attacker.github.test/collect"},
            request=request,
        )

    client_kwargs = _install_mock_http_transport(monkeypatch, redirect)
    with pytest.raises(RuntimeError, match=r"HTTP 302 \(permanent_http\) after 1 attempt"):
        quality_gate._safe_github_json("https://api.github.test/ref", token="tok")

    assert len(requests) == 1
    assert requests[0].url.host == "api.github.test"
    assert requests[0].headers["Authorization"] == "Bearer tok"
    assert client_kwargs == [{"timeout": 30.0, "follow_redirects": False, "trust_env": False}]


@pytest.mark.parametrize(
    "newer", [_run(id=101, conclusion="failure"), _run(run_attempt=2, status="queued", conclusion=None)]
)
def test_no_fallback_to_stale_green(newer):
    with pytest.raises(ValueError, match="exact current main SHA"):
        select_successful_quality_run({"workflow_runs": [newer, _run()]}, workflow_file=WORKFLOW, head_sha=SHA)


def test_successful_rerun_proves_only_its_own_attempt():
    latest = _run(run_attempt=2)
    assert (
        select_successful_quality_run(
            {"workflow_runs": [latest, _run(conclusion="failure")]}, workflow_file=WORKFLOW, head_sha=SHA
        )
        == latest
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"workflow_runs": [_run()], "total_count": 101},
        {"workflow_runs": [_run(), None]},
        {"workflow_runs": [_run(), _run()]},
        {"workflow_runs": [_run(id=True)]},
        {"workflow_runs": [_run(run_attempt="1")]},
        {"workflow_runs": [_run(path=f".github/workflows/{WORKFLOW}@other")]},
        {},
    ],
)
def test_incomplete_or_unbound_quality_evidence(payload):
    with pytest.raises(ValueError):
        select_successful_quality_run(payload, workflow_file=WORKFLOW, head_sha=SHA)


def test_main_advances_during_successful_lookup(monkeypatch):
    refs = iter([_main_ref(), _main_ref("2" * 40)])

    def read(url, *, token):
        if "/git/ref/" in url:
            return next(refs)
        assert "status=success" not in url and "branch=main" in url
        return {"workflow_runs": [_run()]}

    monkeypatch.setattr(quality_gate, "_safe_github_json", read)
    with pytest.raises(ValueError, match="no longer"):
        require_successful_quality_run(
            api_url="https://api.github.test",
            repository="owner/repo",
            token="test",
            workflow_file=WORKFLOW,
            head_sha=SHA,
        )


@pytest.mark.parametrize(("remaining", "expected"), [(-1, 0), (0, 0), (1200, 0), (1260, 60), (1620, 420), (3600, 420)])
def test_admission_wait_preserves_writer_budget(remaining, expected):
    from datetime import UTC, datetime, timedelta

    end = datetime.fromisoformat("2026-12-12T21:00:00+03:00")
    now = end.astimezone(UTC) - timedelta(seconds=remaining)
    assert quality_gate.admission_wait_seconds(end.isoformat(), now=now, requested=420) == expected
    assert quality_gate.admission_wait_seconds("", now=now, requested=420) == 0
    with pytest.raises(ValueError, match="timezone-aware"):
        quality_gate.admission_wait_seconds("2026-12-12T21:00", now=now, requested=420)


@pytest.mark.parametrize("workflow", ["lordchrist-quote-v6-publisher", "lordchrist-quiz-series-04-poster"])
def test_all_scheduled_quality_waits_are_explicit_and_outside_writer(workflow):
    from pathlib import Path
    import yaml

    jobs = yaml.safe_load(
        (Path(__file__).parents[1] / ".github/workflows" / f"{workflow}.yml").read_text(encoding="utf-8")
    )["jobs"]
    for name, job in jobs.items():
        gates = [step for step in job["steps"] if "telegram_github_quality_gate" in step.get("run", "")]
        if name == "scheduled-admission":
            assert len(gates) == 1
            assert gates[0]["env"]["ADMISSION_DEADLINE"] == "${{ steps.admission.outputs.deadline }}"
            assert '--wait-seconds 420 --admission-deadline "$ADMISSION_DEADLINE"' in gates[0]["run"]
            assert "deadline=" in next(step["run"] for step in job["steps"] if step.get("id") == "admission")
        else:
            assert len(gates) == 2
            assert all("--wait-seconds 0" in step["run"] for step in gates)
