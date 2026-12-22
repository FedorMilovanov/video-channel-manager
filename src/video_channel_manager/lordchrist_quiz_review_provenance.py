"""Read-only GitHub evidence for an exact future LordChrist quiz series.

A local signoff is not evidence of a human review.  This module performs no
provider or repository writes and returns no authority on incomplete evidence.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import urllib.request
from typing import Any
from collections.abc import Callable

from video_channel_manager.telegram_evidence import unique_json_object

REPO = "FedorMilovanov/video-channel-manager"
API_ROOT = f"https://api.github.com/repos/{REPO}"
_REVIEW_URL = re.compile(
    r"^https://github\.com/FedorMilovanov/video-channel-manager/pull/([1-9][0-9]*)#pullrequestreview-([1-9][0-9]*)$"
)
_SHA = re.compile(r"^[0-9a-f]{40}$")
_SERIES = re.compile(r"^lordchrist-quiz-series-(?:0[5-9]|[1-9][0-9])$")


def github_evidence_get(path: str, token: str) -> Any:
    """GET only preconstructed paths under the canonical repository API."""
    if not token.strip() or not path.startswith("/") or ".." in path or "\\" in path:
        raise ValueError("quiz review proof requires GitHub read credentials and a safe path")
    request = urllib.request.Request(
        API_ROOT + path,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "video-channel-manager-quiz-review-proof",
        },
    )

    class RejectRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
            return None

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), RejectRedirect())
    try:
        with opener.open(request, timeout=30) as response:
            return json.load(response, object_pairs_hook=unique_json_object)
    except Exception as exc:
        raise ValueError(f"quiz review proof unavailable: {type(exc).__name__}") from None


def verify_quiz_review_provenance(
    *,
    series_id: str,
    series_bytes: bytes,
    item_reviews: list[dict[str, Any]],
    token: str,
    series_path: str | None = None,
    github_get: Callable[[str, str], Any] = github_evidence_get,
) -> None:
    """Prove every item has a current independent approval of these exact bytes.

    PR and review objects are fetched from fixed API paths. A review is valid
    only for the final merged PR head, by a GitHub User account distinct from
    the PR author, and only while it is that reviewer's latest decisive review.
    A User account is evidence of an account review, not proof of personal reading.
    The full series spec at that head must equal the current local spec bytes.
    """
    if not _SERIES.fullmatch(series_id) or not series_bytes or not item_reviews or not token.strip():
        raise ValueError("quiz review proof requires a future series, exact spec, reviews and token")
    proof_cache: dict[tuple[int, int, str], None] = {}
    for item in item_reviews:
        url, reviewer = item.get("review_url"), item.get("reviewed_by")
        match = _REVIEW_URL.fullmatch(url) if isinstance(url, str) else None
        if not match or not isinstance(reviewer, str) or not reviewer.strip():
            raise ValueError("quiz review reference or reviewer is invalid")
        number, review_id = (int(value) for value in match.groups())
        cache_key = (number, review_id, reviewer.casefold())
        if cache_key in proof_cache:
            continue
        pr = github_get(f"/pulls/{number}", token)
        if not isinstance(pr, dict):
            raise ValueError("invalid quiz review pull request")
        head, base, author = pr.get("head"), pr.get("base"), pr.get("user")
        if not isinstance(head, dict) or not isinstance(base, dict) or not isinstance(author, dict):
            raise ValueError("incomplete quiz review pull request")
        sha = head.get("sha")
        head_repo, base_repo = head.get("repo"), base.get("repo")
        if (
            pr.get("number") != number
            or pr.get("state") != "closed"
            or pr.get("merged") is not True
            or not isinstance(sha, str)
            or not _SHA.fullmatch(sha)
            or not isinstance(head_repo, dict)
            or head_repo.get("full_name") != REPO
            or not isinstance(base_repo, dict)
            or base_repo.get("full_name") != REPO
            or base.get("ref") != "main"
            or not isinstance(author.get("login"), str)
            or author["login"].casefold() == reviewer.casefold()
        ):
            raise ValueError("quiz review pull request does not bind a distinct merged main review")
        reviews = github_get(f"/pulls/{number}/reviews?per_page=100", token)
        if not isinstance(reviews, list) or len(reviews) >= 100 or any(not isinstance(row, dict) for row in reviews):
            raise ValueError("quiz review inventory incomplete or invalid")
        matching = []
        for row in reviews:
            user = row.get("user")
            if isinstance(user, dict) and isinstance(user.get("login"), str):
                if user["login"].casefold() == reviewer.casefold() and row.get("state") != "PENDING":
                    matching.append(row)
        if not matching:
            raise ValueError("quiz reviewer has no submitted review")
        # GitHub lists reviews chronologically. Fail on malformed or ambiguous IDs.
        if any(type(row.get("id")) is not int or row["id"] <= 0 for row in matching):
            raise ValueError("quiz review inventory has invalid IDs")
        if len({row["id"] for row in matching}) != len(matching):
            raise ValueError("quiz review inventory has duplicate IDs")
        # A comment does not revoke an approval. Unknown states must not be
        # silently ignored; a request for changes or dismissal supersedes it.
        if any(row.get("state") not in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED", "COMMENTED"} for row in matching):
            raise ValueError("quiz review inventory has an unknown submitted state")
        decisive = [row for row in matching if row["state"] != "COMMENTED"]
        if not decisive:
            raise ValueError("quiz reviewer has no decisive review")
        latest = decisive[-1]
        person = latest.get("user")
        if (
            latest.get("id") != review_id
            or latest.get("state") != "APPROVED"
            or latest.get("commit_id") != sha
            or not isinstance(latest.get("submitted_at"), str)
            or not latest["submitted_at"]
            or not isinstance(person, dict)
            or person.get("type") != "User"
            or latest.get("author_association") not in {"OWNER", "MEMBER", "COLLABORATOR"}
        ):
            raise ValueError("quiz review is not the latest decisive independent approval of exact PR head")
        path = series_path or f"content/telegram/lordchrist/quiz/{series_id}.json"
        files = github_get(f"/pulls/{number}/files?per_page=100", token)
        if (
            not isinstance(files, list)
            or len(files) >= 100
            or type(pr.get("changed_files")) is not int
            or pr["changed_files"] != len(files)
            or any(not isinstance(row, dict) for row in files)
        ):
            raise ValueError("quiz review file inventory incomplete or invalid")
        matching_files = [row for row in files if row.get("filename") == path]
        if len(matching_files) != 1 or matching_files[0].get("status") not in {"added", "modified"}:
            raise ValueError("quiz series was not part of the reviewed pull request")
        content = github_get(f"/contents/{path}?ref={sha}", token)
        if not isinstance(content, dict) or content.get("type") != "file" or content.get("encoding") != "base64":
            raise ValueError("quiz reviewed source is unavailable")
        if content.get("path") != path or not isinstance(content.get("content"), str):
            raise ValueError("quiz reviewed source path is invalid")
        try:
            decoded = base64.b64decode("".join(content["content"].split()), validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("quiz reviewed source encoding is invalid") from exc
        if decoded != series_bytes:
            raise ValueError("quiz reviewed source differs from the exact current series")
        proof_cache[cache_key] = None
