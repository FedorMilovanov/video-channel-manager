from __future__ import annotations

import hashlib
import random
import re
import time
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, TypeAlias

import httpx

from video_channel_manager.editorial._project_profiles import CHANNEL_ID_TO_PROJECT_KEY
from video_channel_manager.editorial.youtube_copy import validate_youtube_description
from video_channel_manager.platforms.http import (
    HttpClientOwner,
    HttpFailureKind,
    HttpOperationClass,
    HttpTransportFailure,
    RequestRateLimiter,
    RetryPolicy,
    execute_http_request,
    redact_sensitive_text,
)
from video_channel_manager.platforms.youtube.models import InstalledClientConfig, OAuthToken
from video_channel_manager.platforms.youtube.oauth import InstalledOAuthFlow, YOUTUBE_FORCE_SSL_SCOPE
from video_channel_manager.platforms.youtube.privacy import require_current_privacy_consent
from video_channel_manager.platforms.youtube.store import (
    ProjectQuotaGuard,
    TokenStore,
    YouTubeQuotaBlocked,
    quota_exhaustion_reason,
    reserve_shared_quota,
)
from video_channel_manager.platforms.youtube.writer import YouTubeWriteError, YouTubeWriteScopeError

_API_BASE_URL = "https://www.googleapis.com/youtube/v3"
_COMMENT_TEXT_LIMIT = 8000
_MODERATION_STATES = ("published", "heldForReview", "likelySpam")
_DEFAULT_VERIFY_DELAYS_SECONDS = (0.0, 0.5, 1.0, 2.0, 3.0, 5.0, 8.0, 12.0)
QueryParam: TypeAlias = str | int
QueryParams: TypeAlias = dict[str, QueryParam]


class YouTubeCommentError(YouTubeWriteError):
    pass


class YouTubeCommentsDisabledError(YouTubeCommentError):
    pass


class YouTubeCommentConflictError(YouTubeCommentError):
    pass


@dataclass(frozen=True, slots=True)
class VideoIdentity:
    video_id: str
    channel_id: str
    title: str
    privacy_status: str | None


@dataclass(frozen=True, slots=True)
class TopLevelCommentSnapshot:
    thread_id: str
    comment_id: str
    video_id: str
    channel_id: str
    author_channel_id: str | None
    author_display_name: str
    text: str
    published_at: datetime | None
    updated_at: datetime | None
    moderation_status: str | None
    raw: dict[str, Any]

    @property
    def text_sha256(self) -> str:
        return comment_text_sha256(self.text)


def canonicalize_comment_text(value: str) -> str:
    normalized = unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n"))
    return "\n".join(line.rstrip() for line in normalized.split("\n")).strip()


def comments_equivalent(left: str, right: str) -> bool:
    return canonicalize_comment_text(left) == canonicalize_comment_text(right)


def comment_text_sha256(value: str) -> str:
    encoded = canonicalize_comment_text(value).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def validate_comment_text(value: str) -> str:
    normalized = canonicalize_comment_text(value)
    if not normalized:
        raise ValueError("YouTube comment text cannot be blank.")
    if "\ufffd" in normalized or "????" in normalized:
        raise ValueError("YouTube comment text contains probable Unicode encoding damage.")
    if len(normalized) > _COMMENT_TEXT_LIMIT:
        raise ValueError(
            f"YouTube comment text is {len(normalized)} characters; the project safety limit is {_COMMENT_TEXT_LIMIT}."
        )
    # A broken scheme can disappear from URL-based markup checks entirely.
    # Reject only obvious delimiter/spacing damage; valid URL underscores remain literal.
    if re.search(r"\bhttps?:\s*[*_]|\bhttps?:\s+//|\bhttps?:/\s+/|\bhttps?://(?=\s|$)", normalized, re.IGNORECASE):
        raise ValueError("YouTube comment contains a broken URL scheme.")
    # YouTube-native emphasis is *bold* or _italic_, not Markdown **bold**.
    # A comma/period/colon belonging to a highlighted phrase must be INSIDE
    # its closing marker. Reject bad punctuation before any provider POST/PUT;
    # never silently move punctuation because a semantic review may be needed.
    if "*" in normalized or "_" in normalized:
        blocking_emphasis_codes = {
            "punctuation_outside_emphasis",
            "duplicate_terminal_punctuation",
            "unbalanced_bold",
            "unbalanced_italic",
            "bold_edge_space",
            "italic_edge_space",
        }
        problems = [
            finding.code
            for finding in validate_youtube_description(normalized)
            if finding.severity == "error" and finding.code in blocking_emphasis_codes
        ]
        # Any emphasized link label immediately followed by a bare URL must
        # include its colon within the markers, including source labels whose
        # wording is not on the generic validator's metadata-label allowlist.
        if re.search(r"(?:\*[^*\n]+\*|(?<!\w)_[^_\n]+_(?!\w)):\s+https?://", normalized):
            problems.append("source_link_label_colon_outside_emphasis")
        if problems:
            raise ValueError(f"YouTube comment native emphasis punctuation is invalid: {', '.join(problems)}.")
    return normalized


def _dict_field(payload: dict[str, Any], key: str) -> dict[str, Any]:
    value = payload.get(key)
    return value if isinstance(value, dict) else {}


def _dict_items(payload: dict[str, Any], key: str = "items") -> list[dict[str, Any]]:
    value = payload.get(key)
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _parse_datetime(value: object) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _error_reason(payload: dict[str, Any]) -> str | None:
    error = _dict_field(payload, "error")
    errors = error.get("errors")
    if not isinstance(errors, list):
        return None
    for item in errors:
        if isinstance(item, dict) and item.get("reason"):
            return str(item["reason"])
    return None


def _author_channel_id(snippet: dict[str, Any]) -> str | None:
    raw = snippet.get("authorChannelId")
    if not isinstance(raw, dict):
        return None
    value = str(raw.get("value") or "").strip()
    return value or None


class YouTubeCommentWriter(HttpClientOwner):
    """Read and guardedly write top-level comments through YouTube Data API v3.

    The writer deliberately reads every moderation view available to the
    authenticated channel and performs bounded eventual verification after a
    successful mutation. This prevents duplicate creates when YouTube accepts a
    write before the comment is visible in the default thread listing.
    """

    def __init__(
        self,
        *,
        client_config: InstalledClientConfig,
        token_store: TokenStore,
        account_alias: str,
        http_client: httpx.Client | None = None,
        api_base_url: str = _API_BASE_URL,
        verify_delays_seconds: tuple[float, ...] = _DEFAULT_VERIFY_DELAYS_SECONDS,
        retry_policy: RetryPolicy | None = None,
        request_limiter: RequestRateLimiter | None = None,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[], float] = random.random,
    ) -> None:
        self.client_config = client_config
        self.token_store = token_store
        self.account_alias = token_store.validate_alias(account_alias)
        self._quota_guard = ProjectQuotaGuard.for_client(
            getattr(token_store, "data_dir", None), client_config.client_id, self.account_alias
        )
        self._initialize_http_client(
            http_client,
            timeout=45.0,
            follow_redirects=False,
        )
        self.api_base_url = api_base_url.rstrip("/")
        self.retry_policy = retry_policy or RetryPolicy()
        self.request_limiter = request_limiter or RequestRateLimiter()
        self._sleep = sleep
        self._jitter = jitter
        cleaned_delays = tuple(max(0.0, float(item)) for item in verify_delays_seconds)
        self.verify_delays_seconds = cleaned_delays or (0.0,)

    def require_reviewed_shared_allowance(self) -> None:
        """Check local evidence for the bounded create/verification cost, without API access."""
        if self._quota_guard is None:
            raise YouTubeCommentError("Reviewed shared YouTube quota allowance is required.")
        units = 50 + len(self.verify_delays_seconds) * (1 + len(_MODERATION_STATES)) * self.retry_policy.max_attempts
        try:
            self._quota_guard.require_reviewed_allowance(units)
        except YouTubeQuotaBlocked as exc:
            raise YouTubeCommentError(str(exc)) from exc

    @contextmanager
    def reserve_guarded_comment_wave(self, *, max_pages_per_status: int) -> Iterator[None]:
        """Reserve both exhaustive preflights, mutation and independent readback in one budget."""
        if type(max_pages_per_status) is not int or max_pages_per_status <= 0:
            raise ValueError("A positive strict inventory page limit is required.")
        if self._quota_guard is None:
            raise YouTubeCommentError("Reviewed shared YouTube quota allowance is required.")
        attempts = self.retry_policy.max_attempts
        writer_units = 50 + len(self.verify_delays_seconds) * (1 + len(_MODERATION_STATES)) * attempts
        # Owner GET, two exact video GETs, and three complete moderation inventories.
        units = writer_units + (3 + 3 * len(_MODERATION_STATES) * max_pages_per_status) * attempts
        try:
            with self._quota_guard.reserve(units, require_reviewed=True):
                yield
        except YouTubeQuotaBlocked as exc:
            raise YouTubeCommentError(str(exc)) from exc

    @contextmanager
    def reserve_guarded_reply_wave(self, *, max_pages: int) -> Iterator[None]:
        """Reserve exact parent and full reply inventories, one POST and readback."""
        if type(max_pages) is not int or max_pages <= 0 or self._quota_guard is None:
            raise YouTubeCommentError("Reviewed shared quota and positive reply page bound required.")
        # Each context reads all three moderation views, direct parent and reply pages.
        # Owner/video reads, two preflights, eventual verification and independent receipt.
        units = 50 + (3 + (3 + len(self.verify_delays_seconds)) * (4 * max_pages + 2)) * self.retry_policy.max_attempts
        try:
            with self._quota_guard.reserve(units, require_reviewed=True):
                yield
        except YouTubeQuotaBlocked as exc:
            raise YouTubeCommentError(str(exc)) from exc

    @contextmanager
    def reserve_guarded_reply_update_wave(self, *, max_pages: int) -> Iterator[None]:
        """Reserve exact parent/reply inventories, one PUT and independent readback."""
        if type(max_pages) is not int or max_pages <= 0 or self._quota_guard is None:
            raise YouTubeCommentError("Reviewed shared quota and positive reply page bound required.")
        # comments.update costs 50 units; each context includes strict parent and full reply pagination.
        units = 50 + (3 + (3 + len(self.verify_delays_seconds)) * (4 * max_pages + 2)) * self.retry_policy.max_attempts
        try:
            with self._quota_guard.reserve(units, require_reviewed=True):
                yield
        except YouTubeQuotaBlocked as exc:
            raise YouTubeCommentError(str(exc)) from exc

    def _require_privacy_consent(self) -> None:
        try:
            require_current_privacy_consent(self.token_store, self.account_alias)
        except (OSError, ValueError) as exc:
            raise YouTubeCommentError(
                f"Current privacy policy consent is required before YouTube API access: {exc}"
            ) from exc

    def _token(self, *, require_write: bool) -> OAuthToken:
        self._require_privacy_consent()
        token = self.token_store.load_token(self.account_alias)
        if token.needs_refresh():
            token = InstalledOAuthFlow(self.client_config, http_client=self._http_client).refresh(
                token, before_dispatch=self._require_privacy_consent
            )
            self.token_store.save_token(self.account_alias, token)
        if require_write and YOUTUBE_FORCE_SSL_SCOPE not in token.scopes:
            raise YouTubeWriteScopeError(
                "Stored token is read-only. Re-authorize with: "
                f"video-manager youtube login --account {self.account_alias} --write --force"
            )
        return token

    def _request(
        self,
        method: str,
        resource: str,
        *,
        params: QueryParams,
        json_body: dict[str, Any] | None = None,
        require_write: bool = False,
    ) -> dict[str, Any]:
        operation = HttpOperationClass.AMBIGUOUS_MUTATION if require_write else HttpOperationClass.SAFE_READ
        access_token = self._token(require_write=require_write).access_token
        try:
            result = execute_http_request(
                lambda: self._http_client.request(
                    method,
                    f"{self.api_base_url}/{resource.lstrip('/')}",
                    params=httpx.QueryParams(params),
                    headers={"Authorization": f"Bearer {access_token}"},
                    json=json_body,
                ),
                provider="YouTube",
                attempt_guard=self._quota_guard,
                before_dispatch=self._require_privacy_consent,
                operation=operation,
                method=method,
                resource=resource,
                retry_policy=self.retry_policy,
                limiter=self.request_limiter,
                sleep=self._sleep,
                jitter=self._jitter,
            )
        except (HttpTransportFailure, YouTubeQuotaBlocked) as exc:
            raise YouTubeCommentError(str(exc)) from exc

        response = result.response
        if response.status_code >= 400:
            message = response.text
            reason: str | None = None
            try:
                error_payload = response.json()
                if isinstance(error_payload, dict):
                    error = _dict_field(error_payload, "error")
                    message = str(error.get("message") or message)
                    reason = _error_reason(error_payload)
            except ValueError:
                pass
            safe_message = redact_sensitive_text(message, secrets=(access_token,))
            quota_reason = quota_exhaustion_reason(response)
            if quota_reason is not None:
                raise YouTubeCommentError(f"YouTube API 403 ({quota_reason}): {safe_message}") from YouTubeQuotaBlocked(
                    quota_reason
                )
            if reason == "commentsDisabled":
                raise YouTubeCommentsDisabledError(safe_message)
            kind = result.failure_kind or HttpFailureKind.PERMANENT_HTTP
            raise YouTubeCommentError(
                f"YouTube API {response.status_code}"
                + (f" ({reason})" if reason else "")
                + f": {safe_message} [kind={kind.value} attempts={result.attempts}]"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise YouTubeCommentError(
                f"YouTube API returned invalid JSON in {resource} "
                f"[kind={HttpFailureKind.INVALID_JSON.value} attempts={result.attempts}]"
            ) from exc
        if not isinstance(payload, dict):
            raise YouTubeCommentError(
                f"YouTube API returned a non-object response in {resource} "
                f"[kind={HttpFailureKind.INVALID_PAYLOAD.value} attempts={result.attempts}]"
            )
        return payload

    def read_video_identity(self, video_id: str) -> VideoIdentity:
        payload = self._request(
            "GET",
            "videos",
            params={"part": "snippet,status", "id": video_id, "maxResults": 1},
        )
        items = _dict_items(payload)
        if not items:
            raise YouTubeCommentError(f"Video not found or inaccessible: {video_id}")
        raw = items[0]
        snippet = _dict_field(raw, "snippet")
        status = _dict_field(raw, "status")
        actual_id = str(raw.get("id") or "").strip()
        channel_id = str(snippet.get("channelId") or "").strip()
        if actual_id != video_id or not channel_id:
            raise YouTubeCommentError(f"YouTube returned an invalid video record for: {video_id}")
        privacy_status = str(status.get("privacyStatus") or "").strip() or None
        return VideoIdentity(
            video_id=video_id,
            channel_id=channel_id,
            title=str(snippet.get("title") or video_id),
            privacy_status=privacy_status,
        )

    def _parse_thread(self, item: dict[str, Any]) -> TopLevelCommentSnapshot:
        thread_id = str(item.get("id") or "").strip()
        thread_snippet = _dict_field(item, "snippet")
        top_level = _dict_field(thread_snippet, "topLevelComment")
        comment_id = str(top_level.get("id") or "").strip()
        comment_snippet = _dict_field(top_level, "snippet")
        video_id = str(thread_snippet.get("videoId") or comment_snippet.get("videoId") or "").strip()
        channel_id = str(thread_snippet.get("channelId") or comment_snippet.get("channelId") or "").strip()
        text = str(comment_snippet.get("textOriginal") or comment_snippet.get("textDisplay") or "")
        if not thread_id or not comment_id or not video_id or not channel_id:
            raise YouTubeCommentError("YouTube returned an incomplete comment thread.")
        return TopLevelCommentSnapshot(
            thread_id=thread_id,
            comment_id=comment_id,
            video_id=video_id,
            channel_id=channel_id,
            author_channel_id=_author_channel_id(comment_snippet),
            author_display_name=str(comment_snippet.get("authorDisplayName") or ""),
            text=canonicalize_comment_text(text),
            published_at=_parse_datetime(comment_snippet.get("publishedAt")),
            updated_at=_parse_datetime(comment_snippet.get("updatedAt")),
            moderation_status=str(comment_snippet.get("moderationStatus") or "").strip() or None,
            raw=item,
        )

    def _parse_direct_comment(
        self,
        comment: dict[str, Any],
        *,
        video_id: str,
        channel_id: str,
    ) -> TopLevelCommentSnapshot:
        comment_id = str(comment.get("id") or "").strip()
        snippet = _dict_field(comment, "snippet")
        direct_video_id = str(snippet.get("videoId") or "").strip()
        direct_channel_id = str(snippet.get("channelId") or "").strip()
        if not comment_id:
            raise YouTubeCommentError("YouTube returned an invalid direct comment record.")
        if direct_video_id and direct_video_id != video_id:
            raise YouTubeCommentError(f"Direct comment {comment_id} belongs to unexpected video {direct_video_id}.")
        if direct_channel_id and direct_channel_id != channel_id:
            raise YouTubeCommentError(f"Direct comment {comment_id} belongs to unexpected channel {direct_channel_id}.")
        text = str(snippet.get("textOriginal") or snippet.get("textDisplay") or "")
        return TopLevelCommentSnapshot(
            thread_id=str(snippet.get("parentId") or comment_id),
            comment_id=comment_id,
            video_id=video_id,
            channel_id=channel_id,
            author_channel_id=_author_channel_id(snippet),
            author_display_name=str(snippet.get("authorDisplayName") or ""),
            text=canonicalize_comment_text(text),
            published_at=_parse_datetime(snippet.get("publishedAt")),
            updated_at=_parse_datetime(snippet.get("updatedAt")),
            moderation_status=str(snippet.get("moderationStatus") or "").strip() or None,
            raw=comment,
        )

    def list_top_level_comments(
        self, video_id: str, *, strict_moderation: bool = False, max_pages_per_status: int | None = None
    ) -> list[TopLevelCommentSnapshot]:
        return self._list_top_level_comments(
            video_id, strict_moderation=strict_moderation, max_pages_per_status=max_pages_per_status
        )

    def _list_top_level_comments(
        self, video_id: str, *, max_pages_per_status: int | None = None, strict_moderation: bool = False
    ) -> list[TopLevelCommentSnapshot]:
        """Strict bounded inventory succeeds only if all pages fit; never returns a partial result."""
        if max_pages_per_status is not None and (type(max_pages_per_status) is not int or max_pages_per_status <= 0):
            raise ValueError("A positive inventory page limit is required.")
        records: list[TopLevelCommentSnapshot] = []
        seen_comments: dict[str, TopLevelCommentSnapshot] = {}
        for moderation_status in _MODERATION_STATES:
            page_token: str | None = None
            seen_page_tokens: set[str] = set()
            pages = 0
            while True:
                params: QueryParams = {
                    "part": "snippet",
                    "videoId": video_id,
                    "maxResults": 100,
                    "textFormat": "plainText",
                    "order": "time",
                    "moderationStatus": moderation_status,
                }
                if page_token:
                    params["pageToken"] = page_token
                try:
                    payload = self._request("GET", "commentThreads", params=params)
                except YouTubeCommentError as exc:
                    if (
                        strict_moderation
                        or moderation_status == "published"
                        or isinstance(exc.__cause__, YouTubeQuotaBlocked)
                    ):
                        raise
                    break
                pages += 1
                if strict_moderation:
                    items = payload.get("items")
                    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
                        raise YouTubeCommentError("YouTube returned a malformed moderation inventory.")
                for item in _dict_items(payload):
                    snapshot = self._parse_thread(item)
                    if strict_moderation and (snapshot.video_id != video_id or not snapshot.author_channel_id):
                        raise YouTubeCommentError("YouTube moderation inventory has an unverified target or author.")
                    prior = seen_comments.get(snapshot.comment_id)
                    if prior is not None:
                        if strict_moderation and (
                            prior.video_id != snapshot.video_id
                            or prior.channel_id != snapshot.channel_id
                            or prior.author_channel_id != snapshot.author_channel_id
                            or not comments_equivalent(prior.text, snapshot.text)
                        ):
                            raise YouTubeCommentError(
                                "YouTube moderation inventory has conflicting duplicate comments."
                            )
                        continue
                    seen_comments[snapshot.comment_id] = snapshot
                    records.append(snapshot)
                raw_token = payload.get("nextPageToken")
                if (
                    strict_moderation
                    and raw_token is not None
                    and (not isinstance(raw_token, str) or not raw_token.strip())
                ):
                    raise YouTubeCommentError("YouTube returned an invalid moderation page token.")
                next_token = str(raw_token or "").strip()
                if not next_token:
                    break
                if max_pages_per_status is not None and pages >= max_pages_per_status:
                    if strict_moderation:
                        raise YouTubeCommentError("Strict moderation inventory exceeds its reserved page limit.")
                    break
                if next_token in seen_page_tokens:
                    raise YouTubeCommentError("YouTube repeated a moderation page token.")
                seen_page_tokens.add(next_token)
                page_token = next_token
        return records

    def read_comment(
        self,
        comment_id: str,
        *,
        video_id: str | None = None,
        channel_id: str | None = None,
    ) -> TopLevelCommentSnapshot:
        payload = self._request(
            "GET",
            "comments",
            params={"part": "snippet", "id": comment_id, "textFormat": "plainText"},
        )
        items = _dict_items(payload)
        if not items:
            raise YouTubeCommentError(f"Comment not found or inaccessible: {comment_id}")
        comment = items[0]
        snippet = _dict_field(comment, "snippet")
        actual_id = str(comment.get("id") or "").strip()
        resolved_video_id = str(snippet.get("videoId") or video_id or "").strip()
        resolved_channel_id = str(snippet.get("channelId") or channel_id or "").strip()
        if actual_id != comment_id or not resolved_video_id or not resolved_channel_id:
            raise YouTubeCommentError(f"YouTube returned an invalid comment record for: {comment_id}")
        return self._parse_direct_comment(
            comment,
            video_id=resolved_video_id,
            channel_id=resolved_channel_id,
        )

    def _find_top_level_comment(
        self,
        *,
        comment_id: str,
        video_id: str,
        channel_id: str,
        bounded: bool = False,
    ) -> TopLevelCommentSnapshot | None:
        try:
            direct = self.read_comment(comment_id, video_id=video_id, channel_id=channel_id)
        except YouTubeCommentError as exc:
            if isinstance(exc.__cause__, YouTubeQuotaBlocked):
                raise
            direct = None
        if direct is not None:
            return direct
        candidates = (
            self._list_top_level_comments(video_id, max_pages_per_status=1)
            if bounded
            else self.list_top_level_comments(video_id)
        )
        return next((item for item in candidates if item.comment_id == comment_id), None)

    def _verify_comment_eventually(
        self,
        *,
        video_id: str,
        channel_id: str,
        comment_id: str,
        expected_text: str,
        fallback: TopLevelCommentSnapshot,
    ) -> TopLevelCommentSnapshot:
        last_error: YouTubeCommentError | None = None
        for delay in self.verify_delays_seconds:
            if delay:
                self._sleep(delay)
            try:
                verified = self._find_top_level_comment(
                    comment_id=comment_id,
                    video_id=video_id,
                    channel_id=channel_id,
                    bounded=True,
                )
            except YouTubeCommentError as exc:
                if isinstance(exc.__cause__, YouTubeQuotaBlocked):
                    raise YouTubeCommentError(
                        f"Comment {comment_id} write response accepted but exact readback blocked by quota; "
                        "reconcile this ID, do not replay."
                    ) from exc.__cause__
                last_error = exc
                continue
            if verified is None:
                continue
            if verified.author_channel_id != channel_id:
                raise YouTubeCommentError(f"Comment {comment_id} is not authored by the expected channel.")
            if not comments_equivalent(verified.text, expected_text):
                raise YouTubeCommentError(f"Verification found unexpected text for comment {comment_id}.")
            return verified
        if fallback.author_channel_id == channel_id and comments_equivalent(fallback.text, expected_text):
            return fallback
        if last_error is not None:
            raise last_error
        raise YouTubeCommentError(f"Comment {comment_id} was not available for verification after retries.")

    def _parse_reply(
        self, item: dict[str, Any], *, parent_id: str, video_id: str, channel_id: str
    ) -> TopLevelCommentSnapshot:
        snippet = _dict_field(item, "snippet")
        if (
            snippet.get("parentId") != parent_id
            or item.get("id") == parent_id
            or not _author_channel_id(snippet)
            # YouTube exposes raw original text only to its author. Other
            # viewers' replies still belong in the complete inventory.
            or (
                not isinstance(snippet.get("textOriginal"), str)
                and (_author_channel_id(snippet) == channel_id or not isinstance(snippet.get("textDisplay"), str))
            )
        ):
            raise YouTubeCommentError("Unverified reply parent, author or original text.")
        return self._parse_direct_comment(item, video_id=video_id, channel_id=channel_id)

    def list_replies(
        self, *, parent_id: str, video_id: str, channel_id: str, max_pages: int
    ) -> list[TopLevelCommentSnapshot]:
        """Complete bounded comments.list(parentId=...) inventory; no partial result."""
        if not parent_id or type(max_pages) is not int or max_pages <= 0:
            raise ValueError("Exact parent and positive reply page limit required.")
        records: list[TopLevelCommentSnapshot] = []
        ids: set[str] = set()
        tokens: set[str] = set()
        params: QueryParams = {"part": "snippet", "parentId": parent_id, "maxResults": 100, "textFormat": "plainText"}
        for _ in range(max_pages):
            payload = self._request("GET", "comments", params=params)
            items = payload.get("items")
            if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
                raise YouTubeCommentError("Malformed reply inventory.")
            for item in items:
                reply = self._parse_reply(item, parent_id=parent_id, video_id=video_id, channel_id=channel_id)
                if reply.comment_id in ids:
                    raise YouTubeCommentError("Duplicate reply ID in inventory.")
                ids.add(reply.comment_id)
                records.append(reply)
            token = payload.get("nextPageToken")
            if token is None:
                return records
            if not isinstance(token, str) or not token.strip() or token in tokens:
                raise YouTubeCommentError("Invalid or repeated reply page token.")
            tokens.add(token)
            params["pageToken"] = token
        raise YouTubeCommentError("Complete reply inventory exceeds its reserved page limit.")

    def read_reply_context(
        self,
        *,
        parent_id: str,
        video_id: str,
        channel_id: str,
        expected_parent_author: str,
        expected_parent_text: str,
        max_pages: int,
        require_can_reply: bool = True,
    ) -> list[TopLevelCommentSnapshot]:
        """Bind the parent to this video before trusting a reply that omits videoId."""
        parents = self.list_top_level_comments(video_id, strict_moderation=True, max_pages_per_status=max_pages)
        parent = next((item for item in parents if item.comment_id == parent_id), None)
        if (
            parent is None
            or parent.channel_id != channel_id
            or parent.author_channel_id != expected_parent_author
            or not comments_equivalent(parent.text, expected_parent_text)
            or parent.moderation_status in {"heldForReview", "likelySpam", "rejected"}
            or (require_can_reply and _dict_field(parent.raw, "snippet").get("canReply") is not True)
        ):
            raise YouTubeCommentConflictError("Reviewed top-level parent changed or cannot receive replies.")
        direct = self.read_comment(parent_id, video_id=video_id, channel_id=channel_id)
        if (
            _dict_field(direct.raw, "snippet").get("parentId") is not None
            or direct.author_channel_id != expected_parent_author
            or not comments_equivalent(direct.text, expected_parent_text)
        ):
            raise YouTubeCommentConflictError("Direct parent differs from reviewed top-level comment.")
        count = _dict_field(parent.raw, "snippet").get("totalReplyCount")
        replies = self.list_replies(parent_id=parent_id, video_id=video_id, channel_id=channel_id, max_pages=max_pages)
        if type(count) is not int or count < 0 or count != len(replies):
            raise YouTubeCommentError("Reply count and complete API inventory disagree; reconcile without dispatch.")
        return replies

    def create_reply(
        self,
        *,
        parent_id: str,
        video_id: str,
        expected_channel_id: str,
        expected_video_title: str,
        expected_parent_author: str,
        expected_parent_text: str,
        expected_owned_replies: dict[str, str],
        text: str,
        max_pages: int,
        before_dispatch: Callable[[], None],
    ) -> TopLevelCommentSnapshot:
        """One reviewed reply, never a replacement top-level comment or blind retry."""
        normalized = validate_comment_text(text)
        if not all(
            (
                parent_id,
                video_id,
                expected_channel_id,
                expected_video_title,
                expected_parent_author,
                expected_parent_text,
            )
        ):
            raise ValueError("Exact reviewed reply identity required.")
        if not callable(before_dispatch) or type(max_pages) is not int or max_pages <= 0:
            raise ValueError("Durable reply intent and positive inventory bound required.")
        if not isinstance(expected_owned_replies, dict) or any(
            not isinstance(cid, str)
            or not cid
            or cid == parent_id
            or not isinstance(digest, str)
            or re.fullmatch(r"sha256:[0-9a-f]{64}", digest) is None
            for cid, digest in expected_owned_replies.items()
        ):
            raise ValueError("Exact reviewed owner reply map required.")
        identity = self.read_video_identity(video_id)
        if (
            identity.channel_id != expected_channel_id
            or identity.title != expected_video_title
            or identity.privacy_status != "public"
        ):
            raise YouTubeCommentConflictError("Video identity drifted during reply preflight; no POST sent.")

        def context() -> list[TopLevelCommentSnapshot]:
            return self.read_reply_context(
                parent_id=parent_id,
                video_id=video_id,
                channel_id=expected_channel_id,
                expected_parent_author=expected_parent_author,
                expected_parent_text=expected_parent_text,
                max_pages=max_pages,
            )

        existing = {
            item.comment_id: item.text_sha256 for item in context() if item.author_channel_id == expected_channel_id
        }
        digest = comment_text_sha256(normalized)
        if existing != expected_owned_replies or digest in existing.values():
            raise YouTubeCommentConflictError("Reviewed owner reply state changed or already contains this text.")
        units = 50 + len(self.verify_delays_seconds) * (4 * max_pages + 2) * self.retry_policy.max_attempts
        with reserve_shared_quota(self._quota_guard, units, YouTubeCommentError):
            before_dispatch()
            payload = self._request(
                "POST",
                "comments",
                params={"part": "snippet"},
                json_body={"snippet": {"parentId": parent_id, "textOriginal": normalized}},
                require_write=True,
            )
            created = self._parse_reply(payload, parent_id=parent_id, video_id=video_id, channel_id=expected_channel_id)
            if (
                created.author_channel_id != expected_channel_id
                or created.text_sha256 != digest
                or created.comment_id in expected_owned_replies
            ):
                raise YouTubeCommentError("Unexpected reply write response; reconcile without replay.")
            expected_after = {**expected_owned_replies, created.comment_id: digest}
            for delay in self.verify_delays_seconds:
                if delay:
                    self._sleep(delay)
                try:
                    direct = self.read_comment(created.comment_id, video_id=video_id, channel_id=expected_channel_id)
                    verified = self._parse_reply(
                        direct.raw, parent_id=parent_id, video_id=video_id, channel_id=expected_channel_id
                    )
                    if verified.author_channel_id != expected_channel_id or verified.text_sha256 != digest:
                        raise YouTubeCommentConflictError("Exact reply readback differs; reconcile without replay.")
                    after = {
                        item.comment_id: item.text_sha256
                        for item in context()
                        if item.author_channel_id == expected_channel_id
                    }
                    if after == expected_after:
                        return verified
                    if after != expected_owned_replies:
                        raise YouTubeCommentConflictError("Owner reply set changed; reconcile without replay.")
                except YouTubeCommentConflictError:
                    raise
                except YouTubeCommentError as exc:
                    if isinstance(exc.__cause__, YouTubeQuotaBlocked):
                        raise
            raise YouTubeCommentError(
                f"Reply {created.comment_id} not independently verified; reconcile without replay."
            )

    def update_reply(
        self,
        *,
        parent_id: str,
        reply_id: str,
        video_id: str,
        expected_channel_id: str,
        expected_video_title: str,
        expected_parent_author: str,
        expected_parent_text: str,
        expected_reply_text: str,
        expected_owned_replies: dict[str, str],
        new_text: str,
        max_pages: int,
        before_dispatch: Callable[[], None],
    ) -> TopLevelCommentSnapshot:
        """Update one exact owner-authored reply in place; never create a replacement."""
        normalized_new = validate_comment_text(new_text)
        if (
            not all(
                (
                    parent_id,
                    reply_id,
                    video_id,
                    expected_channel_id,
                    expected_video_title,
                    expected_parent_author,
                    expected_parent_text,
                    expected_reply_text,
                )
            )
            or parent_id == reply_id
        ):
            raise ValueError("Exact reviewed parent and reply identity required.")
        if expected_parent_author == expected_channel_id or expected_parent_author in CHANNEL_ID_TO_PROJECT_KEY:
            raise YouTubeCommentConflictError(
                "Reply update requires an independent viewer-authored parent; owner-managed channels are excluded; "
                "no PUT sent."
            )
        if not callable(before_dispatch) or type(max_pages) is not int or max_pages <= 0:
            raise ValueError("Durable reply-update intent and positive inventory bound required.")
        if not isinstance(expected_owned_replies, dict) or any(
            not isinstance(cid, str)
            or not cid
            or cid == parent_id
            or not isinstance(digest, str)
            or re.fullmatch(r"sha256:[0-9a-f]{64}", digest) is None
            for cid, digest in expected_owned_replies.items()
        ):
            raise ValueError("Exact reviewed owner reply map required.")
        before_digest = comment_text_sha256(expected_reply_text)
        new_digest = comment_text_sha256(normalized_new)
        if (
            expected_owned_replies.get(reply_id) != before_digest
            or new_digest == before_digest
            or any(digest == new_digest for cid, digest in expected_owned_replies.items() if cid != reply_id)
        ):
            raise ValueError("Reply update requires the exact target before digest and distinct new text.")

        identity = self.read_video_identity(video_id)
        if (
            identity.video_id != video_id
            or identity.channel_id != expected_channel_id
            or identity.title != expected_video_title
            or identity.privacy_status != "public"
        ):
            raise YouTubeCommentConflictError("Video identity drifted during reply update preflight; no PUT sent.")

        def context() -> list[TopLevelCommentSnapshot]:
            return self.read_reply_context(
                parent_id=parent_id,
                video_id=video_id,
                channel_id=expected_channel_id,
                expected_parent_author=expected_parent_author,
                expected_parent_text=expected_parent_text,
                max_pages=max_pages,
                require_can_reply=False,
            )

        replies = context()
        current = next((item for item in replies if item.comment_id == reply_id), None)
        owner_before = {
            item.comment_id: item.text_sha256 for item in replies if item.author_channel_id == expected_channel_id
        }
        if current is None or current.thread_id != parent_id or current.author_channel_id != expected_channel_id:
            raise YouTubeCommentConflictError("Exact target reply is missing, moved or not authored by the owner.")
        expected_after = {**expected_owned_replies, reply_id: new_digest}
        if owner_before == expected_after and comments_equivalent(current.text, normalized_new):
            return current
        if owner_before != expected_owned_replies:
            raise YouTubeCommentConflictError("Reviewed owner reply set changed; no PUT sent.")
        if current.text_sha256 != before_digest or not comments_equivalent(current.text, expected_reply_text):
            raise YouTubeCommentConflictError("Exact reply before-text changed after review; no PUT sent.")

        units = 50 + len(self.verify_delays_seconds) * (4 * max_pages + 2) * self.retry_policy.max_attempts
        with reserve_shared_quota(self._quota_guard, units, YouTubeCommentError):
            before_dispatch()
            payload = self._request(
                "PUT",
                "comments",
                params={"part": "snippet"},
                json_body={"id": reply_id, "snippet": {"textOriginal": normalized_new}},
                require_write=True,
            )
            updated = self._parse_reply(payload, parent_id=parent_id, video_id=video_id, channel_id=expected_channel_id)
            if (
                updated.comment_id != reply_id
                or updated.author_channel_id != expected_channel_id
                or updated.text_sha256 != new_digest
            ):
                raise YouTubeCommentError("Unexpected reply update response; reconcile without replay.")
            for delay in self.verify_delays_seconds:
                if delay:
                    self._sleep(delay)
                try:
                    direct = self.read_comment(reply_id, video_id=video_id, channel_id=expected_channel_id)
                    verified = self._parse_reply(
                        direct.raw, parent_id=parent_id, video_id=video_id, channel_id=expected_channel_id
                    )
                    if (
                        verified.comment_id != reply_id
                        or verified.author_channel_id != expected_channel_id
                        or verified.text_sha256 not in {before_digest, new_digest}
                    ):
                        raise YouTubeCommentConflictError("Exact reply readback differs; reconcile without replay.")
                    after = {
                        item.comment_id: item.text_sha256
                        for item in context()
                        if item.author_channel_id == expected_channel_id
                    }
                    # A successful PUT can propagate to the direct read and the
                    # reply inventory at different times. Only the exact reviewed
                    # before/after states may be observed while waiting. Never
                    # confirm from one surface alone or retry the mutation.
                    if after == expected_after and verified.text_sha256 == new_digest:
                        return verified
                    if after not in (expected_owned_replies, expected_after):
                        raise YouTubeCommentConflictError("Owner reply set changed; reconcile without replay.")
                except YouTubeCommentConflictError:
                    raise
                except YouTubeCommentError as exc:
                    if isinstance(exc.__cause__, YouTubeQuotaBlocked):
                        raise
            raise YouTubeCommentError(f"Reply {reply_id} update not independently verified; reconcile without replay.")

    def create_top_level_comment(
        self,
        *,
        video_id: str,
        expected_channel_id: str,
        text: str,
        strict_inventory_max_pages: int | None = None,
        before_dispatch: Callable[[], None] | None = None,
        expected_video_title: str | None = None,
        expected_privacy_status: str | None = None,
        expected_owned_comments: dict[str, str] | None = None,
    ) -> TopLevelCommentSnapshot:
        """Create once; an additional comment binds the complete reviewed owner set."""
        normalized = validate_comment_text(text)
        identity = self.read_video_identity(video_id)
        if identity.channel_id != expected_channel_id:
            raise YouTubeCommentConflictError(
                f"Channel mismatch for {video_id}: expected {expected_channel_id}, got {identity.channel_id}."
            )

        if expected_video_title is not None and identity.title != expected_video_title:
            raise YouTubeCommentConflictError("Video title drifted during guarded preflight; no dispatch.")
        if expected_privacy_status is not None and identity.privacy_status != expected_privacy_status:
            raise YouTubeCommentConflictError("Video privacy drifted during guarded preflight; no dispatch.")

        existing = (
            self.list_top_level_comments(
                video_id, strict_moderation=True, max_pages_per_status=strict_inventory_max_pages
            )
            if strict_inventory_max_pages is not None or expected_owned_comments is not None
            else self.list_top_level_comments(video_id)
        )
        owned = [item for item in existing if item.author_channel_id == expected_channel_id]
        if expected_owned_comments is not None:
            actual = {item.comment_id: item.text_sha256 for item in owned}
            matches = [item for item in owned if comments_equivalent(item.text, normalized)]
            if not expected_owned_comments or len(matches) > 1:
                raise YouTubeCommentConflictError("Reviewed owner comment state changed; no POST sent.")
            if matches:
                match = matches[0]
                if actual == {**expected_owned_comments, match.comment_id: match.text_sha256}:
                    return match
                raise YouTubeCommentConflictError("Reviewed owner comment state changed; no POST sent.")
            if actual != expected_owned_comments:
                raise YouTubeCommentConflictError("Reviewed owner comment state changed; no POST sent.")
        else:
            if strict_inventory_max_pages is not None and owned:
                raise YouTubeCommentConflictError("Owner comment appeared during guarded preflight; no dispatch.")
            for item in owned:
                if comments_equivalent(item.text, normalized):
                    return item
        if expected_owned_comments is None and owned:
            ids = ", ".join(item.comment_id for item in owned)
            raise YouTubeCommentConflictError(
                f"Video {video_id} already has {len(owned)} different top-level channel comment(s): {ids}."
            )

        with reserve_shared_quota(
            self._quota_guard,
            50 + len(self.verify_delays_seconds) * (1 + len(_MODERATION_STATES)) * self.retry_policy.max_attempts,
            YouTubeCommentError,
        ):
            if before_dispatch is not None:
                before_dispatch()
            payload = self._request(
                "POST",
                "commentThreads",
                params={"part": "snippet"},
                json_body={
                    "snippet": {
                        "channelId": expected_channel_id,
                        "videoId": video_id,
                        "topLevelComment": {"snippet": {"textOriginal": normalized}},
                    }
                },
                require_write=True,
            )
            created = self._parse_thread(payload)
            if created.video_id != video_id or created.channel_id != expected_channel_id:
                raise YouTubeCommentError(f"YouTube created a comment on an unexpected target for {video_id}.")
            if created.author_channel_id != expected_channel_id or not comments_equivalent(created.text, normalized):
                raise YouTubeCommentError(f"YouTube returned an unexpected created comment for {video_id}.")
            return self._verify_comment_eventually(
                video_id=video_id,
                channel_id=expected_channel_id,
                comment_id=created.comment_id,
                expected_text=normalized,
                fallback=created,
            )

    def update_top_level_comment(
        self,
        *,
        comment_id: str,
        video_id: str,
        expected_channel_id: str,
        expected_text: str,
        new_text: str,
        strict_inventory_max_pages: int | None = None,
        before_dispatch: Callable[[], None] | None = None,
        expected_video_title: str | None = None,
        expected_privacy_status: str | None = None,
        expected_owned_comments: dict[str, str] | None = None,
    ) -> TopLevelCommentSnapshot:
        normalized_new = validate_comment_text(new_text)
        guarded = any(
            value is not None
            for value in (
                strict_inventory_max_pages,
                before_dispatch,
                expected_video_title,
                expected_privacy_status,
                expected_owned_comments,
            )
        )
        if guarded:
            if (
                strict_inventory_max_pages is None
                or strict_inventory_max_pages <= 0
                or before_dispatch is None
                or not expected_video_title
                or expected_privacy_status != "public"
                or not expected_owned_comments
                or expected_owned_comments.get(comment_id) != comment_text_sha256(expected_text)
                or comments_equivalent(expected_text, normalized_new)
                or any(
                    digest == comment_text_sha256(normalized_new)
                    for cid, digest in expected_owned_comments.items()
                    if cid != comment_id
                )
            ):
                raise ValueError("Exact reviewed update requires full owner state and durable intent callback.")
            identity = self.read_video_identity(video_id)
            if (
                identity.video_id != video_id
                or identity.channel_id != expected_channel_id
                or identity.title != expected_video_title
                or identity.privacy_status != expected_privacy_status
            ):
                raise YouTubeCommentConflictError("Video identity drifted during guarded update; no dispatch.")
            owned = [
                item
                for item in self.list_top_level_comments(
                    video_id, strict_moderation=True, max_pages_per_status=strict_inventory_max_pages
                )
                if item.author_channel_id == expected_channel_id
            ]
            if {item.comment_id: item.text_sha256 for item in owned} != expected_owned_comments:
                raise YouTubeCommentConflictError("Reviewed owner comment state changed; no PUT sent.")
            current = next((item for item in owned if item.comment_id == comment_id), None)
        else:
            current = self._find_top_level_comment(
                comment_id=comment_id,
                video_id=video_id,
                channel_id=expected_channel_id,
            )
        if current is None:
            raise YouTubeCommentConflictError(f"Top-level comment {comment_id} was not found on video {video_id}.")
        if current.video_id != video_id or current.channel_id != expected_channel_id:
            raise YouTubeCommentConflictError(f"Comment target mismatch for {comment_id}.")
        if current.author_channel_id != expected_channel_id:
            raise YouTubeCommentConflictError(f"Comment {comment_id} is not authored by the expected channel.")
        if comments_equivalent(current.text, normalized_new):
            return current
        if not comments_equivalent(current.text, expected_text):
            raise YouTubeCommentConflictError(
                f"Comment {comment_id} text changed after review; refusing to overwrite it."
            )
        with reserve_shared_quota(
            self._quota_guard,
            50 + len(self.verify_delays_seconds) * (1 + len(_MODERATION_STATES)) * self.retry_policy.max_attempts,
            YouTubeCommentError,
        ):
            if before_dispatch is not None:
                before_dispatch()
            payload = self._request(
                "PUT",
                "comments",
                params={"part": "snippet"},
                json_body={"id": comment_id, "snippet": {"textOriginal": normalized_new}},
                require_write=True,
            )
            updated = self._parse_direct_comment(
                payload,
                video_id=video_id,
                channel_id=expected_channel_id,
            )
            if updated.comment_id != comment_id:
                raise YouTubeCommentError(f"YouTube returned an unexpected comment ID after updating {comment_id}.")
            return self._verify_comment_eventually(
                video_id=video_id,
                channel_id=expected_channel_id,
                comment_id=comment_id,
                expected_text=normalized_new,
                fallback=updated,
            )


__all__ = [
    "TopLevelCommentSnapshot",
    "VideoIdentity",
    "YouTubeCommentConflictError",
    "YouTubeCommentError",
    "YouTubeCommentWriter",
    "YouTubeCommentsDisabledError",
    "canonicalize_comment_text",
    "comment_text_sha256",
    "comments_equivalent",
    "validate_comment_text",
]
