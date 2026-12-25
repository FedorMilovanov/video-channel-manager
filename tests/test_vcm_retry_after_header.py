"""VCM-RETRY regression: read-only transport keeps a header-only Retry-After.

Telegram may answer a 429 with the backoff delay supplied *only* in the HTTP
`Retry-After` response header (no `parameters` object in the JSON body). The
generic (read-only / non-mutation) transport must preserve that delay so the
retry policy can honor provider throttling instead of retrying immediately with
no backoff. The mutation path deliberately keeps its stricter body-only rule and
is covered by the existing
`test_mutation_429_with_ambiguous_retry_delay_is_not_retryable`.
"""

from __future__ import annotations

import httpx
import pytest

from video_channel_manager.telegram_transport import TelegramApiError, _api_call


def _read_only_429_header_only(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        429,
        json={"ok": False, "error_code": 429, "description": "Too Many Requests: retry later"},
        headers={"Retry-After": "120"},
        request=request,
    )


def test_read_only_429_honors_header_retry_after() -> None:
    with httpx.Client(transport=httpx.MockTransport(_read_only_429_header_only)) as client:
        with pytest.raises(TelegramApiError) as exc:
            _api_call(
                client,
                api_base="https://api.telegram.org",
                token="test-token",
                method="getMe",
                payload={},
                mutation=False,
            )
    # Read-only throttling is retryable and must carry the provider delay.
    assert exc.value.retryable is True
    assert exc.value.retry_after_seconds == 120


def _read_only_503(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        503,
        json={"ok": False, "error_code": 503, "description": "service unavailable"},
        request=request,
    )


def test_read_only_5xx_retryable_without_invented_delay() -> None:
    with httpx.Client(transport=httpx.MockTransport(_read_only_503)) as client:
        with pytest.raises(TelegramApiError) as exc:
            _api_call(
                client,
                api_base="https://api.telegram.org",
                token="test-token",
                method="getChat",
                payload={"chat_id": -100},
                mutation=False,
            )
    # 5xx is retryable but, with no Retry-After, must not invent a delay.
    assert exc.value.retryable is True
    assert exc.value.retry_after_seconds is None
