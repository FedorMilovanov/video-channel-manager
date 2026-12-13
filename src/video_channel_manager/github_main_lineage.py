"""Read-only diagnostic for a checked-out commit's relation to live ``main``.

This module is deliberately not an execution or authorization gate. Live
writers must prove exact equality with the current ``commits/main`` ref at the
required checkpoints; neither ancestry nor a successful result here may
substitute for that proof. The compare API is used only to explain whether a
checked-out SHA is identical, an ancestor, ahead, or diverged.
"""

from __future__ import annotations

import argparse
import json
import os
import urllib.parse
import urllib.request
from typing import Any, Literal

Lineage = Literal["identical", "ancestor", "ahead", "diverged"]


class MainLineageError(ValueError):
    """The diagnostic response could not be safely interpreted."""


def _safe_github_json(url: str, *, token: str) -> dict[str, Any]:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in {"api.github.com", "github.com"}:
        raise MainLineageError("main lineage diagnostic requires a safe HTTPS GitHub API URL")
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read())
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise MainLineageError(f"main lineage diagnostic request failed: {exc}") from exc
    if not isinstance(payload, dict):
        raise MainLineageError("main lineage diagnostic returned a non-object payload")
    return payload


def _non_negative_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def classify_main_lineage(compare_payload: dict[str, Any]) -> Lineage:
    """Classify ``head_sha`` against ``main`` from a compare API payload."""

    ahead_by = _non_negative_int(compare_payload.get("ahead_by"))
    behind_by = _non_negative_int(compare_payload.get("behind_by"))
    if ahead_by is None or behind_by is None:
        raise MainLineageError("main lineage diagnostic lacks exact ahead_by/behind_by counts")

    if behind_by == 0 and ahead_by == 0:
        derived: Lineage = "identical"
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
            raise MainLineageError("main lineage diagnostic contradicts the compare status")
    return derived


def fetch_main_lineage(
    *,
    api_url: str,
    repository: str,
    token: str,
    head_sha: str,
) -> dict[str, Any]:
    """Fetch ``head_sha...main`` for diagnostics only."""

    if not token.strip():
        raise MainLineageError("main lineage diagnostic requires GitHub read credentials")
    url = (
        f"{api_url.rstrip('/')}/repos/{urllib.parse.quote(repository, safe='/')}"
        f"/compare/{head_sha}...{urllib.parse.quote('main', safe='')}"
    )
    return _safe_github_json(url, token=token)


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description="Print read-only commit lineage diagnostics; never gates execution")
    root.add_argument("--sha", required=True)
    root.add_argument("--ref", default=os.environ.get("GITHUB_REF", ""))
    root.add_argument("--event", default=os.environ.get("GITHUB_EVENT_NAME", ""))
    root.add_argument("--api-url", default=os.environ.get("GITHUB_API_URL", "https://api.github.com"))
    root.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY", ""))
    root.add_argument("--token", default=os.environ.get("GH_TOKEN", ""))
    return root


def main(argv: list[str] | None = None) -> int:
    """Emit diagnostics while always leaving authorization to exact-main gates."""

    args = parser().parse_args(argv)
    result: dict[str, Any] = {
        "head_sha": args.sha,
        "ref": args.ref,
        "event": args.event,
        "diagnostic_only": True,
    }
    try:
        compare = fetch_main_lineage(
            api_url=args.api_url,
            repository=args.repository,
            token=args.token,
            head_sha=args.sha,
        )
        result["main_lineage"] = classify_main_lineage(compare)
    except MainLineageError as exc:
        result["main_lineage"] = "unavailable"
        result["diagnostic_error"] = str(exc)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
