from __future__ import annotations

import argparse
import json
import os
import re
import time
import urllib.parse
import urllib.request
from typing import Any, cast

from video_channel_manager.github_main_lineage import (
    fetch_main_lineage,
    require_main_lineage,
)

ALLOWED_QUALITY_EVENTS = frozenset({"push", "workflow_dispatch"})
SCHEDULED_QUALITY_WAIT_SECONDS = 420.0


def _require_https_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise ValueError("GitHub quality gate requires a safe HTTPS API URL")
    return url


def _safe_github_json(url: str, *, token: str) -> dict[str, Any]:
    _require_https_url(url)
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "video-channel-manager-svodka-quality-gate",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.load(response)
    except Exception as exc:
        raise RuntimeError(f"GitHub quality proof unavailable: {type(exc).__name__}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("GitHub quality proof returned a non-object response")
    return cast(dict[str, Any], payload)


def require_current_main_ref(payload: dict[str, Any], *, head_sha: str) -> None:
    if payload.get("ref") != "refs/heads/main":
        raise ValueError("GitHub main reference proof returned the wrong ref")
    target = payload.get("object")
    if not isinstance(target, dict) or target.get("type") != "commit" or target.get("sha") != head_sha:
        raise ValueError("writer SHA is no longer the current main commit")


def select_successful_quality_run(
    payload: dict[str, Any],
    *,
    workflow_file: str,
    head_sha: str,
) -> dict[str, Any]:
    runs = payload.get("workflow_runs")
    if not isinstance(runs, list):
        raise ValueError("GitHub quality proof has no workflow_runs list")

    expected_path = f".github/workflows/{workflow_file}"
    matching: list[dict[str, Any]] = []
    for candidate in runs:
        if not isinstance(candidate, dict):
            continue
        workflow_path = str(candidate.get("path") or "").split("@", 1)[0]
        if (
            candidate.get("head_sha") == head_sha
            and candidate.get("head_branch") == "main"
            and candidate.get("status") == "completed"
            and candidate.get("conclusion") == "success"
            and candidate.get("event") in ALLOWED_QUALITY_EVENTS
            and workflow_path == expected_path
        ):
            matching.append(cast(dict[str, Any], candidate))
    if not matching:
        raise ValueError("no successful quality run proves the exact current main SHA")

    def run_number(value: dict[str, Any]) -> int:
        raw = value.get("id", 0)
        try:
            return int(raw)
        except (TypeError, ValueError):
            return 0

    return max(matching, key=run_number)


def require_successful_quality_run(
    *,
    api_url: str,
    repository: str,
    token: str,
    workflow_file: str,
    head_sha: str,
    wait_seconds: float = 0,
    poll_seconds: float = 10,
    allow_advanced_main: bool = False,
) -> dict[str, Any]:
    if re.fullmatch(r"[0-9a-f]{40}", head_sha) is None:
        raise ValueError("quality gate requires an exact 40-character GitHub SHA")
    if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository) is None or any(
        part in {".", ".."} for part in repository.split("/")
    ):
        raise ValueError("quality gate requires an exact owner/repository name")
    if re.fullmatch(r"[A-Za-z0-9_.-]+\.ya?ml", workflow_file) is None:
        raise ValueError("quality gate requires an exact workflow filename")
    if not token.strip():
        raise ValueError("quality gate requires GitHub Actions read credentials")
    if wait_seconds < 0:
        raise ValueError("quality gate wait_seconds must be non-negative")
    if poll_seconds <= 0:
        raise ValueError("quality gate poll_seconds must be positive")

    main_ref_url = f"{api_url.rstrip('/')}/repos/{repository}/git/ref/heads/main"
    encoded_workflow = urllib.parse.quote(workflow_file, safe="")
    query = urllib.parse.urlencode(
        {
            "head_sha": head_sha,
            "status": "success",
            "per_page": "100",
        }
    )
    runs_url = f"{api_url.rstrip('/')}/repos/{repository}/actions/workflows/{encoded_workflow}/runs?{query}"
    deadline = time.monotonic() + wait_seconds

    while True:
        if allow_advanced_main:
            # A scheduled run checks out the main tip at trigger time.  Main may
            # advance before the step runs; the exact commit is still main
            # history, so prove ancestry instead of live equality.
            compare = fetch_main_lineage(api_url=api_url, repository=repository, token=token, head_sha=head_sha)
            require_main_lineage(
                compare,
                head_sha=head_sha,
                ref="refs/heads/main",
                allow_advanced_main=True,
            )
        else:
            main_ref = _safe_github_json(main_ref_url, token=token)
            require_current_main_ref(main_ref, head_sha=head_sha)

        payload = _safe_github_json(runs_url, token=token)
        try:
            return select_successful_quality_run(payload, workflow_file=workflow_file, head_sha=head_sha)
        except ValueError as exc:
            if str(exc) != "no successful quality run proves the exact current main SHA":
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise
            time.sleep(min(poll_seconds, remaining))


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        description="Require the current main SHA and its successful GitHub Actions quality proof"
    )
    root.add_argument("--workflow", required=True)
    root.add_argument("--sha", required=True)
    root.add_argument("--wait-seconds", type=float)
    root.add_argument("--poll-seconds", type=float, default=10)
    return root


def main() -> int:
    args = parser().parse_args()
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")
    wait_seconds = args.wait_seconds
    if wait_seconds is None:
        wait_seconds = SCHEDULED_QUALITY_WAIT_SECONDS if event_name == "schedule" else 0
    run = require_successful_quality_run(
        api_url=os.environ.get("GITHUB_API_URL", "https://api.github.com"),
        repository=os.environ.get("GITHUB_REPOSITORY", ""),
        token=os.environ.get("GH_TOKEN", ""),
        workflow_file=args.workflow,
        head_sha=args.sha,
        wait_seconds=wait_seconds,
        poll_seconds=args.poll_seconds,
        allow_advanced_main=event_name == "schedule",
    )
    print(
        json.dumps(
            {
                "quality_proven": True,
                "current_main_proven": True,
                "advanced_main_tolerated": event_name == "schedule",
                "workflow": args.workflow,
                "head_sha": args.sha,
                "run_id": run.get("id"),
                "run_attempt": run.get("run_attempt"),
                "event": run.get("event"),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
