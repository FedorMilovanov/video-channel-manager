from __future__ import annotations

import ast
import html as html_module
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
    # Rich paths fail closed; plain-only is an explicit, separately labelled canary.
    assert "✗ " in helper
    assert "✓ Clipboard API завершил запись HTML + plain" in helper
    assert "await copyPlain(transportPlain)" in helper
    assert "await copyRich(html, transportPlain)" in helper
    assert "variant === 'plain'" in helper
    assert "variant === 'markers'" in helper
    assert "это НЕ rich copy" in helper
    for forbidden in (
        "execCommand",
        "document.designMode",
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
    assert "type: 'blockquote'" in helper
    assert "type: 'b'" in helper
    assert "type: 'i'" in helper
    # The operator gets a known-good payload to isolate clipboard regressions.
    assert "Жирный текст" in helper
    assert "Настоящий блок цитаты" in helper


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[tuple[str, list[tuple[str, str | None]]]] = []
        self.data: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, attrs))

    def handle_data(self, data: str) -> None:
        self.data.append(data)


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is required for executable renderer regression tests")
def test_renderer_builds_safe_dom_and_preserves_story_transports() -> None:
    helper = _helper()
    assert "innerHTML" not in helper
    renderer = helper[helper.index("  function escapeHtml(value)"):helper.index("  function environmentReport()")]
    inputs = [
        {"text": "**[Тест](https://example.com/a_b?x=1&y=2)** #история_горельефа_метро", "story": True},
        {"text": '[x](https://example.com"data-extra="bad)', "story": False},
        {"text": "[x](javascript:bad)", "story": True},
        {
            "text": (
                "**Заголовок**\r\n\r\nПервый абзац: *курсив 😀*, ё.\n"
                "Вторая строка.\n\n⠀\n\n[Ссылка](https://telegram.org/tour/stories)\n\n"
                "#история_метро"
            ),
            "story": True,
        },
        {"text": '<img src=x onerror=bad> & "цитата"', "story": False},
        {"text": "https://example.com/_path_/*not-emphasis* #история_метро", "story": True},
        {"text": "[История](https://example.com/a_(b))", "story": True},
        {"text": "[История](https://example.com/a_(b)", "story": True},
        {"text": "**жирный 😀 текст** и *курсив 😀*", "story": True},
        {"text": "**Жирный** и *курсив*.\n\n> «Цитата»\n> *Источник*", "story": False},
        {"text": "A\n\u2060\n⠀\nB", "story": True},
    ]
    script = (
        renderer
        + """
const input = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const results = input.map(item => {
  try {
    const nodes = item.story ? storyMarkdownToNodes(item.text) : markdownToTelegramNodes(item.text);
    return {
      html: serializeNodes(nodes),
      visible: plainFromNodes(nodes, false, false),
      plain: plainFromNodes(nodes, item.story, false),
      marked: plainFromNodes(nodes, item.story, true)
    };
  } catch (error) {
    return {error: error.message};
  }
});
function fakeElement(tag) {
  return {
    tag, attrs: {}, children: [],
    setAttribute(name, value) { this.attrs[name] = value; },
    appendChild(child) {
      if (child.tag === '#fragment') this.children.push(...child.children);
      else this.children.push(child);
    }
  };
}
global.document = {
  createDocumentFragment() { return fakeElement('#fragment'); },
  createTextNode(text) { return {tag: '#text', text}; },
  createElement(tag) { return fakeElement(tag); }
};
const dom = nodesToDom(storyMarkdownToNodes('[Ссылка](https://example.com/safe)'));
console.log(JSON.stringify({results, counts: captionDiagnostics('ё😀e\\u0301'), dom}));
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
    assert parsed.data == ["Тест", " #история_горельефа_метро"]
    assert results[0]["visible"] == "Тест #история_горельефа_метро"
    assert results[0]["plain"] == "Тест (https://example.com/a_b?x=1&y=2) #история_горельефа_метро"
    assert "error" in results[1] and "error" in results[2]
    assert results[3]["html"] == (
        "<b>Заголовок</b><br><br>Первый абзац: <i>курсив 😀</i>, ё.<br>Вторая строка."
        "<br><br>⠀<br><br><a href=\"https://telegram.org/tour/stories\">Ссылка</a>"
        "<br><br>#история_метро"
    )
    assert results[3]["visible"].endswith("Ссылка\n\n#история_метро")
    assert results[3]["plain"].endswith("Ссылка (https://telegram.org/tour/stories)\n\n#история_метро")
    assert results[3]["marked"].startswith("**Заголовок**")
    assert "*курсив 😀*" not in results[3]["marked"]
    parsed = _Links()
    parsed.feed(results[4]["html"])
    assert parsed.tags == []
    assert results[4]["plain"] == '<img src=x onerror=bad> & "цитата"'
    assert results[5]["html"] == inputs[5]["text"]
    parsed = _Links()
    parsed.feed(results[6]["html"])
    assert parsed.tags == [("a", [("href", "https://example.com/a_(b)")])]
    assert "error" in results[7]
    assert results[8]["html"] == "<b>жирный 😀 текст</b> и <i>курсив 😀</i>"
    assert results[9]["html"] == (
        "<b>Жирный</b> и <i>курсив</i>.<br><br>"
        "<blockquote>«Цитата»<br><i>Источник</i></blockquote>"
    )
    assert results[9]["plain"] == "Жирный и курсив.\n\n«Цитата»\nИсточник"
    assert results[10]["html"] == "A<br>\u2060<br>⠀<br>B"
    assert results[10]["plain"] == "A\n\u2060\n⠀\nB"
    assert output["counts"] == {"codePoints": 4, "utf8Bytes": 9, "utf16Units": 5}
    assert output["dom"]["children"][0]["tag"] == "a"
    assert output["dom"]["children"][0]["attrs"] == {"href": "https://example.com/safe"}
    assert output["dom"]["children"][0]["children"][0]["text"] == "Ссылка"


def test_l2_copy_page_docstring_matches_actual_air_constant() -> None:
    renderer_path = ROOT / "scripts" / "render_l2_copy_page.py"
    source = renderer_path.read_text(encoding="utf-8")
    module = ast.parse(source)
    docstring = ast.get_docstring(module)
    assert docstring is not None
    match = re.search(r"воздух — один пустой блок \x60([^\x60]+)\x60", docstring)
    assert match is not None
    air_assignment = next(
        node
        for node in module.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "AIR" for target in node.targets)
    )
    assert html_module.unescape(match.group(1)) == ast.literal_eval(air_assignment.value)
    assert "U+00A0" in source and "U+200B" in source
