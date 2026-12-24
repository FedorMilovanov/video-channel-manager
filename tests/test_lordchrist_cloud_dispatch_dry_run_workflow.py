from __future__ import annotations

import json
import re
import shlex
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts import lordchrist_cloud_dispatch as cd

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/lordchrist-cloud-dispatch-dry-run.yml"


def test_read_only_workflow_is_manual_and_pr_only_without_a_recurring_schedule() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    parsed = yaml.safe_load(text)

    assert isinstance(parsed, dict)
    triggers = parsed.get("on", parsed.get(True))
    assert isinstance(triggers, dict)
    assert set(triggers) == {"pull_request", "workflow_dispatch"}
    assert parsed["permissions"] == {"actions": "read", "contents": "read"}
    assert re.search(r"(?m)^  pull_request:$", text)
    assert re.search(r"(?m)^  workflow_dispatch:$", text)
    assert not re.search(r"(?m)^  schedule:$", text)

    command_match = re.search(
        r"(?m)^[ \t]*python -B -m scripts\.lordchrist_cloud_dispatch\b(?P<args>.*)$",
        text,
    )
    assert command_match is not None
    command_tokens = shlex.split(command_match.group(0).strip())
    assert "--state-dir" in command_tokens
    assert "--dispatch" not in command_tokens
    assert "--dry-run" not in command_tokens

    assert re.search(r"(?m)^permissions:\n  actions: read\n  contents: read$", text)
    assert "--only-binary=:all:" in text
    assert not re.search(r"(?m)^\s*(?:actions|contents): write$", text)
    for line in text.splitlines():
        if "uses: actions/" in line:
            assert re.search(r"uses: actions/[^@]+@[0-9a-f]{40}(?:\s+#.*)?$", line), line


def test_default_cli_dry_run_makes_no_post_and_preserves_journal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    class ReadOnlyClient:
        def __init__(self) -> None:
            self.posts: list[tuple[str, dict[str, str]]] = []

        def get_json(self, path: str) -> Any:
            assert path == "git/ref/heads/main"
            return {"ref": "refs/heads/main", "object": {"sha": "a" * 40, "type": "commit"}}

        def dispatch_workflow(self, workflow_file: str, inputs: dict[str, str]) -> int:
            self.posts.append((workflow_file, inputs))
            raise AssertionError("default dry-run must never POST a workflow dispatch")

    client = ReadOnlyClient()
    monkeypatch.setenv("GH_TOKEN", "test-only-placeholder")
    monkeypatch.setattr(cd, "StdlibGitHubClient", lambda token: client if token == "test-only-placeholder" else None)

    def noop_evaluator(lane_name: str):
        def evaluate(_client: Any, *, main_sha: str, now_utc: Any, journal: dict[str, Any]) -> cd.DispatchDecision:
            assert main_sha == "a" * 40
            assert now_utc.tzinfo is not None
            assert isinstance(journal, dict)
            return cd.DispatchDecision(lane=lane_name, action="noop", reason="test_safe_noop")

        return evaluate

    for lane_name, attribute in (
        ("quote-batch", "_evaluate_quote_batch"),
        ("charnock-v4", "_evaluate_charnock_v4"),
        ("quiz", "_evaluate_quiz"),
    ):
        monkeypatch.setattr(cd, attribute, noop_evaluator(lane_name))

    journal_path = tmp_path / "cloud-dispatch-journal.json"
    original_journal = b'{"schema_version":1,"dispatches":{"existing":{"status":"dispatched"}}}\n'
    journal_path.write_bytes(original_journal)

    real_evaluate_and_dispatch = cd.evaluate_and_dispatch
    cli_options: dict[str, Any] = {}

    def checked_evaluate_and_dispatch(client_arg: Any, **kwargs: Any) -> dict[str, Any]:
        cli_options.update(kwargs)
        return real_evaluate_and_dispatch(client_arg, **kwargs)

    monkeypatch.setattr(cd, "evaluate_and_dispatch", checked_evaluate_and_dispatch)
    exit_code = cd.main(["--state-dir", str(tmp_path)])

    report = json.loads(capsys.readouterr().out)
    assert exit_code == 0
    assert cli_options["execute"] is False
    assert report["mode"] == "dry-run"
    assert {lane["lane"] for lane in report["lanes"]} == {"quote-batch", "charnock-v4", "quiz"}
    assert all(lane["dispatched"] is False for lane in report["lanes"])
    assert client.posts == []
    assert journal_path.read_bytes() == original_journal
