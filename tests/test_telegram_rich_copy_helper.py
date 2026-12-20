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
    renderer = helper[helper.index("  function escapeHtml(value)") : helper.index("  function environmentReport()")]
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
        '<br><br>⠀<br><br><a href="https://telegram.org/tour/stories">Ссылка</a>'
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
        "<b>Жирный</b> и <i>курсив</i>.<br><br><blockquote>«Цитата»<br><i>Источник</i></blockquote>"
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


@pytest.mark.skipif(
    shutil.which("node") is None, reason="Node.js is required for executable clipboard regression tests"
)
def test_actual_copy_handlers_and_fail_closed_story_markup() -> None:
    inline_script = _helper().split("<script>", 1)[1].split("</script>", 1)[0]
    script = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
const inlineScript = require('node:fs').readFileSync(0, 'utf8');

function harness(options = {}) {
  const elements = new Map();
  const writes = [];
  function element() {
    return {
      value: '', textContent: '', listeners: {}, children: [],
      addEventListener(name, handler) { this.listeners[name] = handler; },
      appendChild(child) { this.children.push(child); },
      replaceChildren(...children) { this.children = children; },
      setAttribute() {}
    };
  }
  function getElementById(id) {
    if (!elements.has(id)) elements.set(id, element());
    return elements.get(id);
  }
  getElementById('lane').value = options.lane || 'story';
  getElementById('story-transport').value = options.variant || 'rich';
  getElementById('story-limit').value = String(options.limit ?? 2048);
  const window = { isSecureContext: options.secure !== false };
  window.self = window;
  window.top = options.topLevel === false ? {} : window;
  class MockClipboardItem {
    constructor(parts) { this.parts = parts; }
    static supports(type) { return options.supportsHtml !== false && type === 'text/html'; }
  }
  const clipboard = {
    async writeText(plain) {
      if (options.rejectWrite) throw new Error('clipboard denied');
      writes.push({ method: 'writeText', plain });
    },
    async write(items) {
      if (options.rejectWrite) throw new Error('clipboard denied');
      assert.equal(items.length, 1);
      const parts = items[0].parts;
      assert.deepEqual(Object.keys(parts).sort(), ['text/html', 'text/plain']);
      assert.equal(parts['text/plain'].type, 'text/plain');
      assert.equal(parts['text/html'].type, 'text/html');
      writes.push({
        method: 'write',
        plain: await parts['text/plain'].text(),
        html: await parts['text/html'].text()
      });
    }
  };
  vm.runInNewContext(inlineScript, {
    window, navigator: { clipboard: options.clipboard === false ? undefined : clipboard },
    ClipboardItem: MockClipboardItem, Blob, URL, TextEncoder,
    document: {
      getElementById, createDocumentFragment: element, createElement: element,
      createTextNode(value) { return { textContent: value }; }
    }
  });
  return {
    writes,
    async click(source, button = 'copy') {
      getElementById('source').value = source;
      await getElementById(button).listeners.click();
      return getElementById('status').textContent;
    }
  };
}

async function reject(h, source) {
  const prior = h.writes.length;
  const status = await h.click(source);
  assert.match(status, /^✗ /u);
  assert.match(status, /не вставляйте старый буфер/u);
  assert.equal(h.writes.length, prior);
  return status;
}

async function main() {
  const sample = '**Тест** *курсив*';
  const semanticHtml = '<b>Тест</b> <i>курсив</i>';
  const plain = harness({variant: 'plain'});
  assert.match(await plain.click(sample), /НЕ rich copy/u);
  assert.deepEqual(plain.writes, [{method: 'writeText', plain: 'Тест курсив'}]);
  const rich = harness();
  assert.match(await rich.click(sample), /вариант B/u);
  assert.deepEqual(rich.writes, [{method: 'write', plain: 'Тест курсив', html: semanticHtml}]);
  const markers = harness({variant: 'markers'});
  assert.match(await markers.click(sample), /ЭКСПЕРИМЕНТ/u);
  assert.deepEqual(markers.writes, [{method: 'write', plain: '**Тест** курсив', html: semanticHtml}]);
  const message = harness({lane: 'message', variant: 'markers'});
  await message.click(sample);
  assert.deepEqual(message.writes, rich.writes);

  for (const options of [{secure: false}, {topLevel: false}, {supportsHtml: false},
                         {clipboard: false}, {rejectWrite: true}]) {
    await reject(harness(options), sample);
  }
  await reject(harness({variant: 'plain', secure: false}), sample);
  await reject(harness({variant: 'plain', rejectWrite: true}), sample);
  const plainWithoutHtml = harness({variant: 'plain', supportsHtml: false});
  await plainWithoutHtml.click(sample);
  assert.equal(plainWithoutHtml.writes.length, 1);

  // The same handler must fail closed even after a successful previous copy.
  for (const bad of ['**незакрытый', '_незакрытый', '*незакрытый',
                     '***слово***', '**слово *курсив***', '<b>текст</b>',
                     'строка\x00текст', '2 * 3', '[x](javascript:bad)',
                     '[x](https://example.com"data-extra="bad)']) {
    await reject(rich, bad);
  }
  await reject(message, 'строка\x00текст');

  // Story-only: marks, private use and blank fillers cannot supply the base character.
  const blankCodePoints = [
    0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x1c, 0x1d, 0x1e, 0x1f, 0x20, 0x85,
    0xa0, 0x1680, 0x2000, 0x2001, 0x2002, 0x2003, 0x2004, 0x2005, 0x2006,
    0x2007, 0x2008, 0x2009, 0x200a, 0x2028, 0x2029, 0x202f, 0x205f, 0x3000,
    0x115f, 0x1160, 0x3164, 0xffa0, 0x0301, 0x093e, 0x20dd, 0xfe0e, 0xe0100, 0xe000,
    0x01, 0x200e, 0x202e, 0x2066, 0x2069, 0x200b, 0x200c, 0x200d, 0x2060, 0x2800, 0xfeff, 0xfe0f
  ];
  for (const variant of ['plain', 'rich', 'markers']) {
    const story = harness({variant});
    for (const blank of [...blankCodePoints.map(c => String.fromCodePoint(c)), '\u200b\u2800', '']) {
      await reject(story, blank);
      await reject(story, blank.repeat(3) + '\n');
    }
    for (const visible of ['한', '7', '!', 'e\u0301', 'История', '👨‍👩‍👧‍👦', '✈️', 'А\u2060Б']) {
      const prior = story.writes.length;
      await story.click(visible);
      assert.equal(story.writes.length, prior + 1);
      assert.equal(story.writes.at(-1).plain, visible);
    }
  }
  // Existing L1/message behavior is intentionally unchanged.
  const legacy = harness({lane: 'message'});
  await legacy.click('\u200b');
  assert.equal(legacy.writes.length, 1);

  const literals = '#_метро_ https://example.com/_path_/*raw*';
  await rich.click(literals);
  assert.deepEqual(rich.writes.at(-1), {method: 'write', plain: literals, html: literals});
  await rich.click('**жирный *курсив* текст**');
  assert.equal(rich.writes.at(-1).html, '<b>жирный <i>курсив</i> текст</b>');
  await rich.click('[обычный] и [ссылка](https://example.com/)');
  assert.equal(rich.writes.at(-1).html, '[обычный] и <a href="https://example.com/">ссылка</a>');

  const link = '**[x](https://example.com/)**';
  await reject(harness({variant: 'plain', limit: 1}), link);
  const richLimit = harness({limit: 1});
  assert.match(await richLimit.click(link), /plain fallback превышает/u);
  assert.equal(richLimit.writes[0].plain, 'x (https://example.com/)');
  const markerLimit = harness({variant: 'markers', limit: 1});
  assert.match(await markerLimit.click(link), /Экспериментальный plain payload превышает/u);
  assert.equal(markerLimit.writes[0].plain, '**x (https://example.com/)**');
  const unicodeLimit = harness({limit: 2});
  assert.match(await unicodeLimit.click('ё😀'), /CP 2, UTF-8 6, UTF-16 3/u);
  await reject(harness({limit: 1}), 'ё😀');

  const canary = harness();
  assert.match(await canary.click('', 'test'), /вариант B/u);
  assert.equal(canary.writes.length, 1);
  assert.match(canary.writes[0].html, /<b>Жирный заголовок<\/b>/u);
}
main().catch(error => { console.error(error); process.exitCode = 1; });
"""
    completed = subprocess.run(
        ["node", "-e", script],
        input=inline_script,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=15,
    )
    assert completed.returncode == 0, completed.stderr
