"""Fail-closed, independent reader/source/rights acceptance for @lordchrist quote-v6.

This is an additional guard, never an authorization to publish. Unreviewed cards,
stale payloads, unverifiable GitHub reviews and unavailable GitHub APIs all block.
The workflow must run the gate before any pre-send state write and immediately
before the Telegram provider call. All requests here are GET-only.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any
from collections.abc import Callable
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from video_channel_manager.telegram_evidence import unique_json_object

from scripts.lordchrist_quote_v6_native_readonly import (
    SPACING_V6_DIGEST,
    SPACING_V6_IDS,
    QuoteV6NativePost,
    QuoteV6NativeQueue,
    build_attribution_spacing_v6_queue,
    build_editorial_v5_quote_v6_native_queue,
)

REVIEW_PATH = Path("content/telegram/lordchrist/quote-v6-semantic-review-v1.json")
ACTIVATION_PATH = Path("content/telegram/lordchrist/quote-v6-semantic-activation-v1.json")
RELEASE_ID = "lordchrist-quote-v6-20261106"
REPO = "FedorMilovanov/video-channel-manager"
OWNER_LOGIN = "FedorMilovanov"
OWNER_PUBLISH_FIRST_POLICY = "owner_publish_first_post_publication_human_review"
OWNER_PUBLISH_FIRST_PR_NUMBER = 1148
OWNER_PUBLISH_FIRST_COMMENT_ID = 7287596085
# Exact UTF-8 GitHub body, not a substring that could survive a revocation.
OWNER_DECISION_SHA256 = "1047cdab73f34bb030cfe7f71e653853d2a3c7ce1898869c23488ea13fdd9676"
HEX40 = re.compile(r"^[0-9a-f]{40}$")
_GITHUB = f"https://api.github.com/repos/{REPO}"
GitHubGet = Callable[[str, str], Any]


class SemanticApprovalHold(ValueError):
    """Incomplete or unverifiable meaning/source/rights approval: do not send."""


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(
        self,
        req: Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Request | None:
        raise HTTPError(req.full_url, code, f"refused redirect ({msg})", headers, fp)


def _get_json(url: str, token: str) -> Any:
    if not url.startswith(_GITHUB + "/"):
        raise SemanticApprovalHold("unexpected GitHub evidence endpoint")
    request = Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "LordChristSemanticPreflight/1.0",
        },
        method="GET",
    )
    opener = build_opener(ProxyHandler({}), _NoRedirectHandler())
    try:
        with opener.open(request, timeout=12) as response:
            return json.load(response, object_pairs_hook=unique_json_object)
    except (HTTPError, URLError, TimeoutError, ValueError) as exc:
        raise SemanticApprovalHold("independent GitHub review readback unavailable") from exc


def _load(root: Path, path: Path) -> dict[str, Any]:
    try:
        obj = json.loads((root / path).read_text(encoding="utf-8"), object_pairs_hook=unique_json_object)
    except (OSError, ValueError) as exc:
        raise SemanticApprovalHold(f"missing/invalid semantic evidence: {path}") from exc
    if not isinstance(obj, dict):
        raise SemanticApprovalHold(f"semantic evidence is not an object: {path}")
    return obj


def _blob_sha(path: Path) -> str:
    raw = path.read_bytes()
    return hashlib.sha1(b"blob " + str(len(raw)).encode() + bytes([0]) + raw, usedforsecurity=False).hexdigest()


def _semantic_entries(root: Path, path: Path, schema: str, digest: str) -> dict[str, dict[str, Any]]:
    document = _load(root, path)
    if (
        document.get("schema_name") != schema
        or type(document.get("schema_version")) is not int
        or document.get("schema_version") != 1
        or document.get("release_id") != RELEASE_ID
        or document.get("queue_digest") != digest
        or document.get("channel_username") != "@lordchrist"
    ):
        raise SemanticApprovalHold("stale/mismatched semantic release identity")
    rows = document.get("entries")
    if not isinstance(rows, list):
        raise SemanticApprovalHold("malformed semantic review/activation lists")
    entries = {}
    for row in rows:
        key = row.get("publication_id") if isinstance(row, dict) else None
        if not isinstance(key, str) or not key.strip() or key in entries:
            raise SemanticApprovalHold("duplicate or non-object semantic review entries")
        entries[key] = row
    return entries


def bound_review(root: Path, queue: QuoteV6NativeQueue, post: QuoteV6NativePost) -> dict[str, Any]:
    """Bind the same rights record for both publication and rights-only isolation."""
    records = _semantic_entries(root, REVIEW_PATH, "lordchrist-quote-v6-semantic-review", queue.digest)
    row = records.get(post.publication_id)
    if row is None:
        raise SemanticApprovalHold(f"no independent acceptance for {post.publication_id}")
    expected = {
        "publication_id": post.publication_id,
        "payload_sha256": post.payload_sha256,
        "source_russian_sha256": post.source.original_ru_quote_sha256,
        "original_english_span_sha256": post.source.original_english_span_sha256,
        "source_url": post.source.url,
    }
    if any(row.get(k) != value for k, value in expected.items()):
        raise SemanticApprovalHold("post/source SHA binding changed since acceptance")

    return row


def require_semantic_approval(
    root: Path,
    queue: QuoteV6NativeQueue,
    post: QuoteV6NativePost,
    *,
    github_get: GitHubGet = _get_json,
) -> None:
    """Fail closed unless exact current payload has a truly independently approved PR.

    The two-file arrangement avoids an impossible self-referential PR head SHA:
    a reviewer approves the substantive review file in PR A, which is then
    referenced by exact head SHA and review ID in the separate activation file.
    GitHub readback proves the PR was merged to main and a distinct reviewer
    approved that exact commit and source blob. No local claimed 'approved_by'
    flag, passing tests, or user-requested prior release is sufficient.
    """
    if queue.digest == SPACING_V6_DIGEST:
        # The existing source/rights evidence remains exact for the predecessor.
        # Accept its binding only after proving the reviewed one-LF transformation,
        # not for arbitrary payload changes or any historical publication.
        candidate = build_attribution_spacing_v6_queue(root)
        if queue != candidate or post.publication_id not in SPACING_V6_IDS:
            raise SemanticApprovalHold("spacing revision is not the exact pending-only candidate")
        current = next(item for item in candidate.posts if item.publication_id == post.publication_id)
        if post != current:
            raise SemanticApprovalHold("spacing revision payload differs from the exact candidate")
        previous = build_editorial_v5_quote_v6_native_queue(root)
        original = next(item for item in previous.posts if item.publication_id == post.publication_id)
        require_semantic_approval(root, previous, original, github_get=github_get)
        return

    row = bound_review(root, queue, post)
    grants = _semantic_entries(root, ACTIVATION_PATH, "lordchrist-quote-v6-semantic-activation", queue.digest)
    grant = grants.get(post.publication_id)
    if grant is None:
        raise SemanticApprovalHold(f"no independent acceptance for {post.publication_id}")

    policy_mode = grant.get("acceptance_mode")
    if policy_mode == OWNER_PUBLISH_FIRST_POLICY:
        _verify_owner_publish_first_grant(row=row, grant=grant, post=post, github_get=github_get)
        return

    if (
        row.get("semantic_verdict") != "PASS_MEANING"
        or row.get("original_collation") != "independently_verified"
        or row.get("russian_translation_review") != "independently_verified"
        or row.get("rights_clearance") != "documented_cleared"
        or row.get("contiguous_source_span_verified") is not True
        or not all(
            isinstance(row.get(k), str) and len(row[k].strip()) >= 35
            for k in ("reader_thesis", "reasoning_link", "reader_misreading", "edition_and_rights_note")
        )
    ):
        raise SemanticApprovalHold(f"semantic/source/rights HOLD: {post.publication_id}")

    number = grant.get("review_pr_number")
    reviewed_head = grant.get("approved_pr_head_sha")
    reviewer = grant.get("reviewer_login")
    review_id = grant.get("github_approval_review_id")
    if (
        type(number) is not int
        or number <= 0
        or not isinstance(reviewed_head, str)
        or not HEX40.fullmatch(reviewed_head)
        or not isinstance(reviewer, str)
        or not reviewer.strip()
        or type(review_id) is not int
        or review_id <= 0
    ):
        raise SemanticApprovalHold("no exact independent GitHub PR approval receipt")
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        raise SemanticApprovalHold("GitHub read-only PR review token unavailable")

    pr = github_get(f"{_GITHUB}/pulls/{number}", token)
    if (
        not isinstance(pr, dict)
        or not pr.get("merged_at")
        or not isinstance(pr.get("base"), dict)
        or pr["base"].get("ref") != "main"
        or pr.get("head", {}).get("sha") != reviewed_head
        or not isinstance(pr.get("user", {}).get("login"), str)
        or pr["user"]["login"].casefold() == reviewer.casefold()
    ):
        raise SemanticApprovalHold("PR not merged to main or reviewer is author")

    # An unrelated approved PR must never be reused as a semantic signoff:
    # the approved PR itself must have changed this exact register.
    changed_files = github_get(f"{_GITHUB}/pulls/{number}/files?per_page=100", token)
    if (
        not isinstance(changed_files, list)
        or len(changed_files) >= 100
        or not any(
            isinstance(item, dict)
            and item.get("filename") == REVIEW_PATH.as_posix()
            and item.get("status") in {"added", "modified"}
            for item in changed_files
        )
    ):
        raise SemanticApprovalHold("approval PR did not edit the semantic source register")

    # Review the exact repository file bytes, never an assertion in the grant.
    evidence = github_get(f"{_GITHUB}/contents/{REVIEW_PATH.as_posix()}?ref={reviewed_head}", token)
    if not isinstance(evidence, dict) or evidence.get("sha") != _blob_sha(root / REVIEW_PATH):
        raise SemanticApprovalHold("approved PR did not contain the exact reviewed bytes")

    reviews = github_get(f"{_GITHUB}/pulls/{number}/reviews?per_page=100", token)
    if not isinstance(reviews, list) or len(reviews) >= 100:
        raise SemanticApprovalHold("incomplete GitHub review pagination or malformed reply")
    own = [
        r
        for r in reviews
        if isinstance(r, dict)
        and isinstance(r.get("user"), dict)
        and str(r["user"].get("login", "")).casefold() == reviewer.casefold()
        and r.get("state") in {"APPROVED", "DISMISSED", "CHANGES_REQUESTED"}
    ]
    if (
        not own
        or type(own[-1].get("id")) is not int
        or own[-1].get("id") != review_id
        or own[-1].get("state") != "APPROVED"
        or own[-1].get("commit_id") != reviewed_head
        or not own[-1].get("submitted_at")
    ):
        raise SemanticApprovalHold("approved exact-head independent review absent/revoked")


def _verify_owner_publish_first_grant(
    *,
    row: dict[str, Any],
    grant: dict[str, Any],
    post: QuoteV6NativePost,
    github_get: GitHubGet,
) -> None:
    """Enforce owner publish-first editorial policy while keeping item-specific rights fail-closed."""
    if (
        row.get("semantic_verdict") != "PASS_MEANING"
        or row.get("original_collation") != "source_collated_pre_publication"
        or row.get("russian_translation_review") != "post_publication_human_review_pending"
        or row.get("rights_clearance") != "documented_cleared"
        or row.get("contiguous_source_span_verified") is not True
        or not all(
            isinstance(row.get(k), str) and len(row[k].strip()) >= 35
            for k in ("reader_thesis", "reasoning_link", "reader_misreading", "edition_and_rights_note")
        )
    ):
        raise SemanticApprovalHold(f"publish-first rights/editorial HOLD: {post.publication_id}")

    comment_id = grant.get("owner_policy_comment_id")
    pr_number = grant.get("source_preview_pr_number")
    merged_sha = grant.get("source_preview_merged_commit_sha")
    if (
        type(comment_id) is not int
        or type(pr_number) is not int
        or comment_id != OWNER_PUBLISH_FIRST_COMMENT_ID
        or pr_number != OWNER_PUBLISH_FIRST_PR_NUMBER
        or not isinstance(merged_sha, str)
        or not HEX40.fullmatch(merged_sha)
    ):
        raise SemanticApprovalHold("invalid owner publish-first policy receipt")

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        raise SemanticApprovalHold("GitHub read-only PR review token unavailable")

    pr = github_get(f"{_GITHUB}/pulls/{pr_number}", token)
    if (
        not isinstance(pr, dict)
        or not pr.get("merged_at")
        or not isinstance(pr.get("base"), dict)
        or pr["base"].get("ref") != "main"
        or pr.get("merge_commit_sha") != merged_sha
    ):
        raise SemanticApprovalHold("source preview PR #1148 is not merged to main at expected SHA")

    comment = github_get(f"{_GITHUB}/issues/comments/{comment_id}", token)
    if not isinstance(comment, dict) or not isinstance(comment.get("user"), dict):
        raise SemanticApprovalHold("owner publish-first decision comment missing or altered")
    body = comment.get("body")
    author = comment["user"].get("login")
    if (
        type(comment.get("id")) is not int
        or comment.get("id") != comment_id
        or not isinstance(author, str)
        or author.casefold() != OWNER_LOGIN.casefold()
        or comment.get("html_url") != f"https://github.com/{REPO}/pull/{pr_number}#issuecomment-{comment_id}"
        or not isinstance(body, str)
        or hashlib.sha256(body.encode("utf-8")).hexdigest() != OWNER_DECISION_SHA256
    ):
        raise SemanticApprovalHold("owner publish-first decision comment missing or altered")
