"""H13 reconciliation: how each Telegram runtime classifies 429 / ConnectError.

Runtime A  legacy shared `_api_call`  (quote-v6 `send`, generic CLI send-once)
Runtime B  `telegram_rich_provider`   (rich sendRichMessage)
Runtime C  Charnock `HttpxLiveTransport.post_json`

The probe records, for one identical provider condition, what the runtime
reports as provider effect and whether the caller may retry.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))

import httpx  # noqa: E402

from video_channel_manager.lordchrist_telegraph_publisher import HttpxLiveTransport  # noqa: E402
from video_channel_manager.telegram_transport import TelegramApiError, _api_call  # noqa: E402

URL = "https://api.telegram.org/botsecret/sendMessage"
HEADERS = {"content-type": "application/json"}


def response(status: int) -> httpx.Response:
    return httpx.Response(
        status,
        json={
            "ok": False,
            "error_code": 429,
            "description": "Too Many Requests: retry after 3",
            "parameters": {"retry_after": 3},
        },
        headers=HEADERS,
        request=httpx.Request("POST", URL),
    )


def client_with(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.telegram.org")


def legacy_429() -> str:
    c = client_with(lambda r: response(429))
    try:
        _api_call(
            c, api_base="https://api.telegram.org", token="secret", method="sendMessage", payload={}, mutation=True
        )
        return "no error"
    except TelegramApiError as exc:
        return f"effect={exc.provider_effect} retryable={exc.retryable} retry_after={exc.retry_after_seconds}"
    except Exception as exc:
        return f"{type(exc).__name__}"


def legacy_connect_error() -> str:
    def handler(r):
        raise httpx.ConnectError("connection refused", request=r)

    c = client_with(handler)
    try:
        _api_call(
            c, api_base="https://api.telegram.org", token="secret", method="sendMessage", payload={}, mutation=True
        )
        return "no error"
    except TelegramApiError as exc:
        return f"effect={exc.provider_effect} retryable={exc.retryable}"
    except Exception as exc:
        return f"{type(exc).__name__}"


def rich_429() -> str:
    from video_channel_manager import telegram_rich_provider as rp

    body = {"ok": False, "error_code": 429, "description": "Too Many Requests"}
    effect = rp._rejection_effect(429, body)
    return f"effect={effect}"


def rich_500() -> str:
    from video_channel_manager import telegram_rich_provider as rp

    body = {"ok": False, "error_code": 500, "description": "Internal"}
    return f"effect={rp._rejection_effect(500, body)}"


def rich_connect_error() -> str:
    from video_channel_manager.platforms.http import HttpTransportFailure

    exc = HttpTransportFailure(
        provider="telegram",
        operation=__import__(
            "video_channel_manager.platforms.http", fromlist=["HttpOperationClass"]
        ).HttpOperationClass.AMBIGUOUS_MUTATION,
        method="POST",
        resource="sendRichMessage",
        attempts=1,
        cause_type="ConnectError",
    )
    before = exc.cause_type in {"ConnectTimeout", "PoolTimeout", "ConnectError"}
    if "Timeout" in exc.cause_type:
        return f"TelegramRichProviderTimeout(may_have_been_dispatched={not before})"
    return f"TelegramRichProviderTransportError(may_have_been_dispatched={not before})"


def charnock_429() -> str:
    t = HttpxLiveTransport(http_client=client_with(lambda r: response(429)))
    try:
        t.post_json(URL, {"chat_id": -1, "text": "x"})
        return "no error"
    except TelegramApiError as exc:
        return f"TelegramApiError effect={exc.provider_effect}"
    except httpx.HTTPStatusError as exc:
        return f"raw {type(exc).__name__} status={exc.response.status_code} (no provider_effect)"


def main() -> int:
    print(f"legacy  _api_call   429        -> {legacy_429()}")
    print(f"legacy  _api_call   ConnectErr -> {legacy_connect_error()}")
    print(f"rich    sendRich    429        -> {rich_429()}")
    print(f"rich    sendRich    500        -> {rich_500()}")
    print(f"rich    sendRich    ConnectErr -> {rich_connect_error()}")
    print(f"charnock post_json  429        -> {charnock_429()}")
    print("retry budgets: MUTATION_TRANSPORT_RETRIES=0 (multichannel), RICH_MUTATION_TRANSPORT_RETRIES=0 (rich)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
