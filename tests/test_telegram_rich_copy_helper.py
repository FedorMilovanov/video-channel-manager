from __future__ import annotations

import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "tools" / "telegram-rich-copy" / "index.html"
MANUAL_STANDARD = ROOT / "content" / "telegram" / "lordchrist" / "MANUAL_RICH_COPY.md"
LORCHRIST_README = ROOT / "content" / "telegram" / "lordchrist" / "README.md"


def _helper() -> str:
    return HELPER.read_text(encoding="utf-8")


def test_manual_rich_copy_helper_is_present_and_documented() -> None:
    """The manual rich-copy path is a repository asset, not a chat bookmark."""

    assert HELPER.is_file()
    manual = MANUAL_STANDARD.read_text(encoding="utf-8")
    readme = LORCHRIST_README.read_text(encoding="utf-8")

    assert "tools/telegram-rich-copy/index.html" in manual
    assert "MANUAL_RICH_COPY.md" in readme

    # The manual lane never becomes provider authority by itself.
    assert "does **not** authorize a provider write" in manual
    assert "Saved Messages" in manual
    assert "top-level" in manual and "HTTPS" in manual
    # Both clipboard lanes stay distinct and discoverable from the contract.
    assert "DIRECT_COPY_TO_TELEGRAM.md" in manual
    assert "RICH_EDITOR_ARTICLE_STANDARD.md" in manual


def test_helper_refuses_an_unverified_environment_instead_of_silent_fallback() -> None:
    """Silent plain-text fallback is the defect this helper exists to prevent."""

    helper = _helper()

    assert "isSecureContext" in helper
    assert "window.top === window.self" in helper
    assert "ClipboardItem.supports" in helper
    assert "text/html" in helper
    # Every path either succeeds with a rich write or reports a hard failure.
    assert "✗ " in helper
    assert "✓ Clipboard API подтвердил rich write" in helper
    for forbidden in (
        "execCommand",
        "document.designMode",
        "fallback",
        "text/plain only",
    ):
        assert forbidden not in helper, forbidden


def test_helper_writes_one_clipboard_item_with_both_representations() -> None:
    helper = _helper()

    item = re.search(r"new ClipboardItem\(\{(?P<body>.*?)\}\);", helper, re.DOTALL)
    assert item is not None, "the helper must build one ClipboardItem"
    body = item.group("body")

    assert "'text/plain'" in body
    assert "'text/html'" in body
    assert "navigator.clipboard.write" in helper


def test_helper_performs_no_network_or_provider_mutation() -> None:
    helper = _helper()

    for forbidden in (
        "fetch(",
        "XMLHttpRequest",
        "sendBeacon",
        "WebSocket",
        "EventSource",
        "api.telegram.org",
    ):
        assert forbidden not in helper, forbidden

    # No remote assets: a third-party script or stylesheet would leak the article.
    for tag in re.findall(r"<(?:script|link)[^>]*>", helper):
        assert "http://" not in tag and "https://" not in tag, tag


def test_helper_rejects_code_fences_and_renders_supported_constructs() -> None:
    helper = _helper()

    assert "Кодовые блоки" in helper
    assert "<blockquote>" in helper
    assert "<b>$1</b>" in helper
    assert "<i>$1</i>" in helper
    # The operator gets a known-good payload to isolate clipboard regressions.
    assert "Жирный текст" in helper
    assert "Настоящий блок цитаты" in helper


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[tuple[str, list[tuple[str, str | None]]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, attrs))


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is required for executable renderer regression tests")
def test_renderer_preserves_safe_links_and_rejects_attribute_injection() -> None:
    helper = _helper()
    start = helper.index("  function escapeHtml(value)")
    end = helper.index("  function environmentReport()")
    renderer = helper[start:end]
    inputs = [
        {"text": "**[Тест](https://example.com/a_b?x=1&y=2)** #история_горельефа_метро", "story": False},
        {"text": '[x](https://example.com"data-extra="bad)', "story": False},
        {"text": "[x](javascript:bad)", "story": True},
        {"text": "**Заголовок**\r\n\r\n*Курсив*\n\n⠀\n\n#история_метро", "story": True},
        {"text": '<img src=x onerror=bad> & "цитата"', "story": False},
        {"text": "https://example.com/_path_/page #история_метро", "story": True},
        {"text": "[История](https://example.com/a_(b))", "story": True},
        {"text": "[История](https://example.com/a_(b)", "story": True},
    ]
    script = (
        renderer
        + """
const input = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const results = input.map(item => {
  try {
    return {html: item.story ? storyMarkdownToHtml(item.text) : markdownToTelegramHtml(item.text)};
  } catch (error) {
    return {error: error.message};
  }
});
console.log(JSON.stringify({results, counts: captionDiagnostics('ё😀e\\u0301')}));
"""
    )
    completed = subprocess.run(
        ["node", "-e", script],
        input=json.dumps(inputs, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=15,
    )
    output = json.loads(completed.stdout)
    results = output["results"]
    parsed = _Links()
    parsed.feed(results[0]["html"])
    assert parsed.tags == [("b", []), ("a", [("href", "https://example.com/a_b?x=1&y=2")])]
    assert "#история_горельефа_метро" in results[0]["html"]
    assert "error" in results[1] and "error" in results[2]
    assert results[3]["html"] == "<b>Заголовок</b><br><br><i>Курсив</i><br><br>⠀<br><br>#история_метро"
    parsed = _Links()
    parsed.feed(results[4]["html"])
    assert parsed.tags == []
    assert results[5]["html"] == inputs[5]["text"]
    parsed = _Links()
    parsed.feed(results[6]["html"])
    assert parsed.tags == [("a", [("href", "https://example.com/a_(b)")])]
    assert "error" in results[7]
    assert output["counts"] == {"codePoints": 4, "utf8Bytes": 9, "utf16Units": 5}
