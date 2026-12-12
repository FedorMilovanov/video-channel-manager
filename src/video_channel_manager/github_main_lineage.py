"""Exact-main lineage proof for scheduled writers.

A scheduled GitHub Actions run checks out the commit that was the tip of the
default branch when the schedule event fired.  Requiring live equality with the
*current* tip at step execution time is a race: any push to ``main`` between the
trigger and the step fails a perfectly valid run, and the failure is silent
(``exit 3`` renders as ``success`` for the surrounding job).

The safety property that actually matters is narrower and testable:

* the run is on ``refs/heads/main``;
* the executing commit is exact ``main`` history -- never a side branch, never a
  force-pushed orphan;
* CI proved that exact commit.

``behind_by == 0`` from ``GET /repos/{owner}/{repo}/compare/{head_sha}...main``
means every commit of ``head_sha`` is contained in ``main``, i.e. ``head_sha`` is
main's tip or one of its ancestors.  That is the invariant this module enforces.

Manual ``workflow_dispatch`` keeps the historical strict rule (the operator just
chose a branch head, so live equality is meaningful and race-free to require);
scheduled execution tolerates a main that advanced after the trigger.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import urllib.parse
import urllib.request
from typing import Any, Literal

MAIN_REF = "refs/heads/main"
SHA256_RE = re.compile(r"[0-9a-f]{40}")
Lineage = Literal["identical", "ancestor", "ahead", "diverged"]


class MainLineageError(ValueError):
    """The executing commit is not provably exact main history."""


def _require_https_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise MainLineageError("main lineage proof requires a safe HTTPS API URL")
    return url


def _safe_github_json(url: str, *, token: str) -> dict[str, Any]:
    _require_https_url(url)
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "video-channel-manager-main-lineage",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.load(response)
    except Exception as exc:  # pragma: no cover - defensive network boundary
        raise MainLineageError(f"main lineage proof unavailable: {type(exc).__name__}") from exc
    if not isinstance(payload, dict):
        raise MainLineageError("main lineage proof returned a non-object response")
    return payload


def _non_negative_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def classify_main_lineage(compare_payload: dict[str, Any]) -> Lineage:
    """Classify ``head_sha`` against ``main`` from a compare API payload.

    The compare request is ``{head_sha}...main``; ``behind_by`` counts commits
    that are in ``head_sha`` but not in ``main``.
    """

    ahead_by = _non_negative_int(compare_payload.get("ahead_by"))
    behind_by = _non_negative_int(compare_payload.get("behind_by"))
    if ahead_by is None or behind_by is None:
        raise MainLineageError("main lineage proof lacks exact ahead_by/behind_by counts")

    derived: Lineage
    if behind_by == 0 and ahead_by == 0:
        derived = "identical"
    elif behind_by == 0:
        derived = "ancestor"
    elif ahead_by == 0:
        derived = "ahead"
    else:
        derived = "diverged"

    status = compare_payload.get("status")
    if status is not None:
        expected = {
            "identical": "identical",
            "ancestor": "ahead",
            "ahead": "behind",
            "diverged": "diverged",
        }[derived]
        if status != expected:
            raise MainLineageError("main lineage proof contradicts the compare status")
    return derived


def require_main_lineage(
    compare_payload: dict[str, Any],
    *,
    head_sha: str,
    ref: str,
    allow_advanced_main: bool,
) -> Lineage:
    """Prove ``head_sha`` is exact main history before a guarded execution."""

    if SHA256_RE.fullmatch(head_sha) is None:
        raise MainLineageError("main lineage proof requires an exact 40-character GitHub SHA")
    if ref != MAIN_REF:
        raise MainLineageError("guarded execution is not on refs/heads/main")
    lineage = classify_main_lineage(compare_payload)
    if lineage == "identical":
        return lineage
    if lineage == "ancestor" and allow_advanced_main:
        return lineage
    if lineage == "ancestor":
        raise MainLineageError("writer SHA is no longer the current main commit")
    if lineage == "ahead":
        raise MainLineageError("writer SHA is ahead of main and is not main history")
    raise MainLineageError("writer SHA diverged from main and is not main history")


def fetch_main_lineage(
    *,
    api_url: str,
    repository: str,
    token: str,
    head_sha: str,
) -> dict[str, Any]:
    """Fetch ``head_sha...main``; every network error fails closed."""

    if not token.strip():
        raise MainLineageError("main lineage proof requires GitHub read credentials")
    url = (
        f"{api_url.rstrip('/')}/repos/{urllib.parse.quote(repository, safe='/')}"
        f"/compare/{head_sha}...{urllib.parse.quote('main', safe='')}"
    )
    return _safe_github_json(url, token=token)


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        description="Prove the executing commit is exact main history before a guarded write"
    )
    root.add_argument("--sha", required=True)
    root.add_argument("--ref", default=os.environ.get("GITHUB_REF", ""))
    root.add_argument("--event", default=os.environ.get("GITHUB_EVENT_NAME", ""))
    root.add_argument("--api-url", default=os.environ.get("GITHUB_API_URL", "https://api.github.com"))
    root.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY", ""))
    root.add_argument("--token", default=os.environ.get("GH_TOKEN", ""))
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        compare = fetch_main_lineage(
            api_url=args.api_url,
            repository=args.repository,
            token=args.token,
            head_sha=args.sha,
        )
        lineage = require_main_lineage(
            compare,
            head_sha=args.sha,
            ref=args.ref,
            allow_advanced_main=args.event == "schedule",
        )
    except MainLineageError as exc:
        print(f"main lineage proof failed: {exc}", file=os.sys.stderr)
        return 3
    print(
        json.dumps(
            {
                "main_lineage": lineage,
                "head_sha": args.sha,
                "ref": args.ref,
                "event": args.event,
                "advanced_main_tolerated": lineage == "ancestor",
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
