"""H13: two Telegram runtimes classify HTTP 429 / ConnectError differently.

Runtime A: the shared `_api_call` used by quote-v6 and the generic CLI maps a
qualified 429 mutation rejection to confirmed_absent + retryable.
Runtime B: the Charnock `HttpxLiveTransport.post_json` path (execute_http_request
+ raise_for_status) surfaces a bare HTTPStatusError and no provider-effect
classification, so the send stage aborts with the receipt left in `claimed`.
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


def fake_client(status: int) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            json={
                "ok": False,
                "error_code": 429,
                "description": "Too Many Requests: retry after 3",
                "parameters": {"retry_after": 3},
            },
            headers={"content-type": "application/json", "retry-after": "3"},
            request=request,
        )

    return httpx.Client(transport=httpx.MockTransport(handler), base_url="https://api.telegram.org")


def main() -> int:
    client = fake_client(429)
    try:
        _api_call(
            client, api_base="https://api.telegram.org", token="secret", method="sendMessage", payload={}, mutation=True
        )
        print("runtime A: no error (unexpected)")
    except TelegramApiError as exc:
        print(
            f"runtime A (_api_call): effect={exc.provider_effect} retryable={exc.retryable} retry_after={exc.retry_after_seconds}"
        )

    def handler_429(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            json={"ok": False, "error_code": 429, "description": "Too Many Requests"},
            headers={"content-type": "application/json", "retry-after": "3"},
            request=request,
        )

    transport = HttpxLiveTransport(http_client=httpx.Client(transport=httpx.MockTransport(handler_429)))
    try:
        transport.post_json(URL, {"chat_id": -1, "text": "x"})
        print("runtime B: no error (unexpected)")
    except TelegramApiError as exc:
        print(f"runtime B (Charnock post_json): TelegramApiError effect={exc.provider_effect}")
    except httpx.HTTPStatusError as exc:
        print(
            f"runtime B (Charnock post_json): raw {type(exc).__name__} status={exc.response.status_code}; no provider_effect classification"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
