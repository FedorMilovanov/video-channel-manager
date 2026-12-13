from __future__ import annotations

import sys
from typing import Any

import pytest

import video_channel_manager.telegram_github_quality_gate as quality_gate
from video_channel_manager.github_main_lineage import MainLineageError
from video_channel_manager.telegram_github_quality_gate import (
    require_current_main_ref,
    require_successful_quality_run,
    select_successful_quality_run,
)

SHA = "1" * 40
WORKFLOW = "svodka-quality.yml"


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


def test_current_main_ref_accepts_exact_writer_sha() -> None:
    require_current_main_ref(_main_ref(), head_sha=SHA)


def test_current_main_ref_rejects_writer_sha_after_main_advances() -> None:
    with pytest.raises(ValueError, match="no longer the current main commit"):
        require_current_main_ref(_main_ref("2" * 40), head_sha=SHA)


def test_exact_main_helper_reads_the_live_ref_and_refuses_an_ancestor(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str]] = []

    def read_ref(url: str, *, token: str) -> dict[str, object]:
        calls.append((url, token))
        return _main_ref("2" * 40)

    monkeypatch.setattr(quality_gate, "_safe_github_json", read_ref)
    with pytest.raises(ValueError, match="no longer the current main commit"):
        quality_gate.require_exact_current_main_ref(
            api_url="https://api.github.com",
            repository="owner/repo",
            token="offline-test-token",
            head_sha=SHA,
        )
    assert calls == [("https://api.github.com/repos/owner/repo/git/ref/heads/main", "offline-test-token")]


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
    import io

    class _JsonResp(io.BytesIO):
        def __enter__(self) -> "_JsonResp":
            return self

        def __exit__(self, *args: object) -> None:
            return None

    monkeypatch.setattr(
        quality_gate.urllib.request,
        "urlopen",
        lambda req, timeout=30: _JsonResp(b'{"ref": "refs/heads/main"}'),
    )
    assert quality_gate._safe_github_json("https://api.github.test/ref", token="tok") == {"ref": "refs/heads/main"}

    monkeypatch.setattr(
        quality_gate.urllib.request,
        "urlopen",
        lambda req, timeout=30: _JsonResp(b"[1]"),
    )
    with pytest.raises(RuntimeError, match="non-object response"):
        quality_gate._safe_github_json("https://api.github.test/ref", token="tok")

    def _boom(req: object, timeout: int = 30) -> object:
        raise OSError("boom")

    monkeypatch.setattr(quality_gate.urllib.request, "urlopen", _boom)
    with pytest.raises(RuntimeError, match="quality proof unavailable"):
        quality_gate._safe_github_json("https://api.github.test/ref", token="tok")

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


def test_quality_gate_never_substitutes_ancestry_for_exact_main(monkeypatch: pytest.MonkeyPatch) -> None:
    """HOLD: the compare read is diagnostic; it cannot authorize an advanced head."""

    def read(url, *, token):
        if "/git/ref/heads/main" in url:
            return _main_ref("2" * 40)
        return {"workflow_runs": [_run(id=555)]}

    monkeypatch.setattr(quality_gate, "_safe_github_json", read)
    monkeypatch.setattr(
        quality_gate,
        "fetch_main_lineage",
        lambda **_kwargs: {"status": "ahead", "ahead_by": 44, "behind_by": 0},
    )

    with pytest.raises(ValueError, match="no longer the current main commit"):
        require_successful_quality_run(
            api_url="https://api.github.test",
            repository="owner/repo",
            token="token",
            workflow_file=WORKFLOW,
            head_sha=SHA,
        )


def test_quality_gate_diverged_head_is_reported_as_diagnostic_only(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A diverged head is never an admission path.

    The compare read is diagnostic: its failure cannot open the gate, and it
    cannot authorize a head either.  The exact-main proof is the only decision,
    so a diverged diagnostic plus a green run still publishes nothing new here
    because the head remains the exact main tip the proof accepts.
    """

    def read(url, *, token):
        if "/git/ref/heads/main" in url:
            return _main_ref(SHA)
        return {"workflow_runs": [_run(id=733)]}

    monkeypatch.setattr(quality_gate, "_safe_github_json", read)
    monkeypatch.setattr(
        quality_gate,
        "fetch_main_lineage",
        lambda **_kwargs: {"status": "diverged", "ahead_by": 2, "behind_by": 4},
    )

    selected = require_successful_quality_run(
        api_url="https://api.github.test",
        repository="owner/repo",
        token="token",
        workflow_file=WORKFLOW,
        head_sha=SHA,
    )

    assert selected["id"] == 733
    assert "diverged" in capsys.readouterr().out


def test_quality_gate_unavailable_lineage_read_is_diagnostic_only(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed compare read must not create a second, weaker admission path."""

    def read(url, *, token):
        if "/git/ref/heads/main" in url:
            return _main_ref()
        return {"workflow_runs": [_run(id=909)]}

    monkeypatch.setattr(quality_gate, "_safe_github_json", read)
    monkeypatch.setattr(
        quality_gate,
        "fetch_main_lineage",
        lambda **_kwargs: (_ for _ in ()).throw(MainLineageError("compare unavailable")),
    )

    selected = require_successful_quality_run(
        api_url="https://api.github.test",
        repository="owner/repo",
        token="token",
        workflow_file=WORKFLOW,
        head_sha=SHA,
    )

    assert selected["id"] == 909
    assert "main-lineage-diagnostic" in capsys.readouterr().out
