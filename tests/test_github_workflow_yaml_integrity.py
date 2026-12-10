"""Prevent malformed GitHub Actions workflows from reaching main without CI detection."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from yaml.nodes import MappingNode, ScalarNode

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted(path for path in (REPO_ROOT / ".github" / "workflows").iterdir() if path.suffix in {".yml", ".yaml"})


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda path: path.name)
def test_each_github_workflow_is_valid_yaml(workflow: Path) -> None:
    """Parse exact workflow bytes, including inline run commands with YAML colons."""
    try:
        root = yaml.compose(workflow.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        pytest.fail(f"Invalid GitHub Actions YAML in {workflow.relative_to(REPO_ROOT)}: {exc}")
    assert isinstance(root, MappingNode), workflow.name
    keys = [key.value for key, _value in root.value if isinstance(key, ScalarNode)]
    assert "on" in keys and "jobs" in keys, workflow.name
    _assert_no_runner_in_job_env(root, workflow.name)


def test_unquoted_pip_binary_selector_reproduces_the_original_yaml_error() -> None:
    invalid = "run: python -m pip install --only-binary=:all: -r requirements/telegram-publisher.txt\n"
    with pytest.raises(yaml.YAMLError):
        yaml.compose(invalid)


def _assert_no_runner_in_job_env(root: MappingNode, source: str) -> None:
    """GitHub evaluates jobs.<job_id>.env before the runner context exists."""
    jobs = next(value for key, value in root.value if isinstance(key, ScalarNode) and key.value == "jobs")
    assert isinstance(jobs, MappingNode), source
    for job_name, job in jobs.value:
        assert isinstance(job_name, ScalarNode)
        assert isinstance(job, MappingNode), source
        for key, env in job.value:
            if not isinstance(key, ScalarNode) or key.value != "env":
                continue
            assert isinstance(env, MappingNode), source
            for env_name, value in env.value:
                assert isinstance(env_name, ScalarNode)
                if isinstance(value, ScalarNode):
                    assert not re.search(r"\$\{\{[^}]*\brunner\s*(?:\.|\[)", value.value), (
                        f"{source}: {job_name.value}.env.{env_name.value} uses unavailable runner context"
                    )


def test_job_env_rejects_runner_context_but_step_env_allows_it() -> None:
    invalid = yaml.compose("jobs:\n  example:\n    env:\n      DIR: ${{ runner.temp }}/state\n")
    assert isinstance(invalid, MappingNode)
    with pytest.raises(AssertionError, match="unavailable runner context"):
        _assert_no_runner_in_job_env(invalid, "synthetic")
    valid = yaml.compose("jobs:\n  example:\n    steps:\n      - env:\n          DIR: ${{ runner.temp }}/state\n")
    assert isinstance(valid, MappingNode)
    _assert_no_runner_in_job_env(valid, "synthetic")
