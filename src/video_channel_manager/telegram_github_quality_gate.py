from __future__ import annotations

import argparse
import json
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from typing import Any, cast

from video_channel_manager.github_main_lineage import (
    MainLineageError,
    classify_main_lineage,
    fetch_main_lineage,
)
from video_channel_manager.telegram_evidence import unique_json_object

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
            payload = json.load(response, object_pairs_hook=unique_json_object)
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


def require_exact_current_main_ref(*, api_url: str, repository: str, token: str, head_sha: str) -> None:
    """Re-read exact main immediately before a writer-side mutation."""
    if re.fullmatch(r"[0-9a-f]{40}", head_sha) is None:
        raise ValueError("current-main proof requires an exact 40-character SHA")
    if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository) is None or any(
        part in {".", ".."} for part in repository.split("/")
    ):
        raise ValueError("current-main proof requires an exact owner/repository name")
    if not token.strip():
        raise ValueError("current-main proof requires GitHub Actions read credentials")
    url = f"{api_url.rstrip('/')}/repos/{repository}/git/ref/heads/main"
    require_current_main_ref(_safe_github_json(url, token=token), head_sha=head_sha)


def select_successful_quality_run(
    payload: dict[str, Any],
    *,
    workflow_file: str,
    head_sha: str,
) -> dict[str, Any]:
    runs = payload.get("workflow_runs")
    if not isinstance(runs, list):
        raise ValueError("GitHub quality proof has no workflow_runs list")

    # Never fall back to an older green proof while a newer run is red or
    # unfinished. A rerun keeps its id; its attempt is part of the proof.
    total = payload.get("total_count", len(runs))
    if type(total) is not int or total != len(runs):
        raise ValueError("incomplete GitHub quality run inventory")
    expected_path = f".github/workflows/{workflow_file}"
    matching: dict[tuple[int, int], dict[str, Any]] = {}
    for candidate in runs:
        if not isinstance(candidate, dict):
            raise ValueError("invalid GitHub quality run")
        if (
            candidate.get("head_sha") != head_sha
            or candidate.get("head_branch") != "main"
            or candidate.get("event") not in ALLOWED_QUALITY_EVENTS
        ):
            continue
        path, separator, ref = str(candidate.get("path") or "").partition("@")
        if path != expected_path:
            continue
        if separator and ref not in ("main", "refs/heads/main", head_sha):
            raise ValueError("unexpected quality workflow ref")
        run_id, attempt = candidate.get("id"), candidate.get("run_attempt")
        if type(run_id) is not int or run_id <= 0 or type(attempt) is not int or attempt <= 0:
            raise ValueError("invalid quality run identity or attempt")
        key = (run_id, attempt)
        if key in matching:
            raise ValueError("duplicate quality run identity and attempt")
        matching[key] = candidate
    latest = matching[max(matching)] if matching else None
    if not latest or latest.get("status") != "completed" or latest.get("conclusion") != "success":
        raise ValueError("no successful quality run proves the exact current main SHA")
    return latest


def require_successful_quality_run(
    *,
    api_url: str,
    repository: str,
    token: str,
    workflow_file: str,
    head_sha: str,
    wait_seconds: float = 0,
    poll_seconds: float = 10,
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
            "branch": "main",
            "per_page": "100",
        }
    )
    runs_url = f"{api_url.rstrip('/')}/repos/{repository}/actions/workflows/{encoded_workflow}/runs?{query}"
    deadline = time.monotonic() + wait_seconds

    # Ancestry is diagnostic context only: it never replaces the exact-main
    # proof below and it is not a second decision path.  The compare read is an
    # extra read-only call; when it is unavailable the exact-main proof still
    # governs, so a missing diagnostic can never open or close the gate.
    try:
        lineage = classify_main_lineage(
            fetch_main_lineage(
                api_url=api_url,
                repository=repository,
                token=token,
                head_sha=head_sha,
            )
        )
        if lineage != "identical":
            print(f"::notice title=main-lineage-diagnostic::main lineage: {lineage}")
    except MainLineageError as exc:
        print(f"::notice title=main-lineage-diagnostic::{exc}")

    while True:
        main_ref = _safe_github_json(main_ref_url, token=token)
        require_current_main_ref(main_ref, head_sha=head_sha)

        payload = _safe_github_json(runs_url, token=token)
        try:
            selected = select_successful_quality_run(payload, workflow_file=workflow_file, head_sha=head_sha)
        except ValueError as exc:
            if str(exc) != "no successful quality run proves the exact current main SHA":
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise
            time.sleep(min(poll_seconds, remaining))
            continue
        require_current_main_ref(_safe_github_json(main_ref_url, token=token), head_sha=head_sha)
        return selected


def admission_wait_seconds(deadline: str, *, now: datetime, requested: float) -> float:
    """Limit polling only. A current green proof and the writer's own window remain mandatory."""
    if not deadline:
        return 0.0  # No proven slack, e.g. reconciliation of an unresolved intent.
    end = datetime.fromisoformat(deadline)
    if end.tzinfo is None or now.tzinfo is None:
        raise ValueError("admission deadline and clock must be timezone-aware")
    # Reserve 20 minutes for runner queue and setup (observed p90 ~18 minutes).
    # This is a scheduling allowance, not an assertion that the writer will start.
    slack = (end.astimezone(UTC) - now.astimezone(UTC)).total_seconds() - 1200
    return min(requested, SCHEDULED_QUALITY_WAIT_SECONDS, max(0.0, slack))


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        description="Require the current main SHA and its successful GitHub Actions quality proof"
    )
    root.add_argument("--workflow", required=True)
    root.add_argument("--sha", required=True)
    root.add_argument("--wait-seconds", type=float)
    root.add_argument("--admission-deadline")
    root.add_argument("--poll-seconds", type=float, default=10)
    return root


def main() -> int:
    args = parser().parse_args()
    wait_seconds = args.wait_seconds
    if wait_seconds is None:
        wait_seconds = SCHEDULED_QUALITY_WAIT_SECONDS if os.environ.get("GITHUB_EVENT_NAME") == "schedule" else 0
    if args.admission_deadline is not None:
        wait_seconds = admission_wait_seconds(args.admission_deadline, now=datetime.now(UTC), requested=wait_seconds)
    run = require_successful_quality_run(
        api_url=os.environ.get("GITHUB_API_URL", "https://api.github.com"),
        repository=os.environ.get("GITHUB_REPOSITORY", ""),
        token=os.environ.get("GH_TOKEN", ""),
        workflow_file=args.workflow,
        head_sha=args.sha,
        wait_seconds=wait_seconds,
        poll_seconds=args.poll_seconds,
    )
    print(
        json.dumps(
            {
                "quality_proven": True,
                "current_main_proven": True,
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
