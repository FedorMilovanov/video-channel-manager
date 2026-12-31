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
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Literal

Lineage = Literal["identical", "ancestor", "ahead", "diverged"]

# A client that attaches a Bearer token to the request must not be steerable to
# another host. Keep the allowed origin in one place so it is auditable.
ALLOWED_API_HOSTS = frozenset({"api.github.com"})
_SHA = re.compile(r"[0-9a-f]{40}")
_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


class MainLineageError(ValueError):
    """The diagnostic response could not be safely interpreted."""


def _reject_unsafe_url(url: str) -> None:
    if any(character.isspace() or ord(character) < 0x20 or ord(character) == 0x7F for character in url):
        raise MainLineageError("main lineage diagnostic received a malformed URL")
    # urllib, like browsers, can treat a backslash as a path separator on some
    # platforms; refuse it outright rather than reason about which parser wins.
    if "\\" in url:
        raise MainLineageError("main lineage diagnostic received a malformed URL")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https":
        raise MainLineageError("main lineage diagnostic requires a safe HTTPS GitHub API URL")
    if parsed.username is not None or parsed.password is not None:
        raise MainLineageError("main lineage diagnostic refuses URL credentials")
    if parsed.hostname not in ALLOWED_API_HOSTS:
        raise MainLineageError("main lineage diagnostic requires a safe HTTPS GitHub API URL")
    if parsed.port not in (None, 443):
        raise MainLineageError("main lineage diagnostic refuses an unexpected port")
    if parsed.query or parsed.fragment:
        raise MainLineageError("main lineage diagnostic refuses a query or fragment")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        raise urllib.error.HTTPError(req.full_url, code, f"refused redirect ({msg})", headers, fp)


def _safe_github_json(url: str, *, token: str) -> dict[str, Any]:
    _reject_unsafe_url(url)
    if not token.strip() or any(
        character.isspace() or ord(character) < 0x20 or ord(character) == 0x7F for character in token
    ):
        raise MainLineageError("main lineage diagnostic requires GitHub read credentials")
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())
    try:
        with opener.open(request, timeout=30) as response:
            payload = json.loads(response.read())
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise MainLineageError(f"main lineage diagnostic request failed: {exc}") from exc
    if not isinstance(payload, dict):
        raise MainLineageError("main lineage diagnostic returned a non-object payload")
    return payload


def _non_negative_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    result: int = value
    return result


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


def _require_exact_sha(value: Any) -> str:
    if not isinstance(value, str) or _SHA.fullmatch(value) is None:
        raise MainLineageError("main lineage diagnostic requires an exact 40-character commit SHA")
    return value


def _require_exact_repository(value: Any) -> str:
    if not isinstance(value, str) or _REPOSITORY.fullmatch(value) is None:
        raise MainLineageError("main lineage diagnostic requires an exact owner/repository name")
    # The pattern cannot match a path separator or percent sign, so the only
    # remaining escape is a dot-segment masquerading as the owner or the name.
    if any(part in {".", ".."} for part in value.split("/")):
        raise MainLineageError("main lineage diagnostic requires an exact owner/repository name")
    return value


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
    _require_exact_sha(head_sha)
    _require_exact_repository(repository)
    # The API host is checked when the request is built, in `_safe_github_json`,
    # so a fake host cannot acquire a token even if construction is exercised
    # with one.
    url = f"{api_url.rstrip('/')}/repos/{repository}/compare/{head_sha}...main"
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
