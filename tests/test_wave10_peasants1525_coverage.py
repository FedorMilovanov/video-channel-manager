from __future__ import annotations

import copy
from argparse import Namespace
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from video_channel_manager import lordchrist_peasants1525_inplace as inplace
from video_channel_manager import lordchrist_peasants1525_readability as readability
from video_channel_manager import lordchrist_peasants1525_term_pages as terms
from video_channel_manager.lordchrist_telegraph_publisher import (
    DEFAULT_QUEUE_PATH,
    _find_item,
    build_telegraph_payload,
    load_telegraph_queue,
)

ROOT = Path(__file__).resolve().parents[1]
MEDIA_BASE = f"https://raw.githubusercontent.com/FedorMilovanov/video-channel-manager/{inplace.ORIGINAL_GITHUB_SHA}"


def _real_item_and_baseline():
    queue = load_telegraph_queue(ROOT / DEFAULT_QUEUE_PATH, ROOT)
    item = _find_item(queue, inplace.PUBLICATION_ID)
    baseline = build_telegraph_payload(ROOT, item, media_base_url=MEDIA_BASE)
    return item, baseline


def test_readability_children_text_and_improve_nodes_guards() -> None:
    assert readability._children_text("plain") == "plain"
    assert readability._children_text(["a", {"children": ["b", 123]}]) == "ab"
    assert readability._children_text(None) == ""

    item, baseline = _real_item_and_baseline()

    # Missing scroll instructions fail closed
    stripped_nodes = copy.deepcopy(baseline.nodes)
    for node in stripped_nodes:
        if isinstance(node, dict) and node.get("tag") == "p":
            node["children"] = [
                c.replace("Непривычные названия можно нажать:", "X") if isinstance(c, str) else c
                for c in node.get("children", [])
            ]
    with pytest.raises(ValueError, match="Expected both misleading scroll instructions"):
        readability.improve_nodes(replace(baseline, nodes=stripped_nodes))

    # Byte limit guard
    huge_nodes = copy.deepcopy(baseline.nodes)
    huge_nodes.append({"tag": "p", "children": ["x" * (readability.MAX_TELEGRAPH_CONTENT_UTF8_BYTES + 1000)]})
    with pytest.raises(ValueError, match="exceeds Telegraph byte limit"):
        readability.improve_nodes(replace(baseline, nodes=huge_nodes))

    # CTA drift guard (duplicate cta_prefix inside lead paragraph makes text.count(old_cta) != 1)
    assert item.channel_post is not None
    bad_cta = SimpleNamespace(**vars(item.channel_post))
    bad_cta.lead_paragraphs = (
        item.channel_post.lead_paragraphs[0] + " " + item.channel_post.cta_prefix,
        item.channel_post.lead_paragraphs[1],
    )
    with pytest.raises(ValueError, match="Historical article CTA changed"):
        readability.rich_html_for_existing_post(bad_cta)


def test_readability_stage_progression_failure_paths_and_cli(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    item, baseline = _real_item_and_baseline()
    target, _ = readability.improve_nodes(baseline)
    rich = readability.rich_html_for_existing_post(item.channel_post)

    args = Namespace(
        stage="edit-page",
        repo_root=ROOT,
        ledger=Path("state.json"),
        publication_id=inplace.PUBLICATION_ID,
        media_base_url=MEDIA_BASE,
        run_id="run-101",
        run_attempt=1,
        github_sha="c" * 40,
    )
    entry: dict[str, Any] = {"peasants1525_glossary_v2_revision": {"state": "pending"}}
    ledger = {"entries": {inplace.PUBLICATION_ID: entry}}

    monkeypatch.setattr(readability, "_require_execution_context", lambda _a: None)
    monkeypatch.setattr(inplace, "_target", lambda _a: (Path("state.json"), ledger, entry, item, baseline))
    monkeypatch.setenv("LORDCHRIST_TELEGRAPH_ACCESS_TOKEN", "test-tok")

    with pytest.raises(RuntimeError, match="Previous publication revision is not verified"):
        readability.execute(args)

    entry["peasants1525_glossary_v2_revision"] = {
        "state": "verified",
        "page_provider_effect": "verified",
        "telegram_provider_effect": "verified",
    }
    with pytest.raises(RuntimeError, match="not durably claimed"):
        readability.execute(args)

    entry[readability.RECEIPT_KEY] = {
        "state": "page_claimed",
        "run_id": "other-run",
        "run_attempt": 1,
        "github_sha": args.github_sha,
        "page_url": inplace.PAGE_URL,
        "message_id": inplace.MESSAGE_ID,
        "target_page_sha256": readability._digest(target.compact_content_json),
        "target_post_sha256": readability._digest(rich),
    }
    with pytest.raises(RuntimeError, match="claim identity changed"):
        readability.execute(args)

    entry[readability.RECEIPT_KEY]["run_id"] = args.run_id
    monkeypatch.setattr(inplace, "_proof_reconciled_page", lambda _p: None)
    monkeypatch.setattr(inplace, "_prove_owner", lambda *_a, **_k: None)
    monkeypatch.setattr(inplace, "_post_readback", lambda *_a, **_k: None)
    monkeypatch.setattr(
        inplace,
        "_telegram_authority",
        lambda _a: ("bot-tok", SimpleNamespace(chat_id=readability.CHAT_ID)),
    )
    monkeypatch.setattr(readability, "save_ledger", lambda *_a: None)
    monkeypatch.setattr(readability, "HttpxLiveTransport", SimpleNamespace)

    # edit-page URL mismatch
    monkeypatch.setattr(
        readability,
        "publish_telegraph_page",
        lambda *_a, **_k: ("https://telegra.ph/other", "other"),
    )
    with pytest.raises(RuntimeError, match="returned a different Telegraph page"):
        readability.execute(args)

    # edit-page success
    monkeypatch.setattr(
        readability,
        "publish_telegraph_page",
        lambda *_a, **_k: (inplace.PAGE_URL, inplace.PAGE_PATH),
    )
    assert readability.execute(args)["page_url"] == inplace.PAGE_URL
    assert entry[readability.RECEIPT_KEY]["state"] == "page_verified"

    # prepare-telegram success
    args.stage = "prepare-telegram"
    assert readability.execute(args)["claim_persist_required"] is True
    assert entry[readability.RECEIPT_KEY]["state"] == "telegram_claimed"

    # edit-telegram failure branches
    args.stage = "edit-telegram"
    monkeypatch.setattr(
        inplace,
        "_telegram_authority",
        lambda _a: ("bot-tok", SimpleNamespace(chat_id=-999)),
    )
    with pytest.raises(RuntimeError, match="channel identity changed"):
        readability.execute(args)

    monkeypatch.setattr(
        inplace,
        "_telegram_authority",
        lambda _a: ("bot-tok", SimpleNamespace(chat_id=readability.CHAT_ID)),
    )
    monkeypatch.setattr(
        readability,
        "HttpxLiveTransport",
        lambda: SimpleNamespace(post_json=lambda *_a: {"ok": False}),
    )
    with pytest.raises(RuntimeError, match="did not confirm original message identity"):
        readability.execute(args)

    monkeypatch.setattr(
        readability,
        "HttpxLiveTransport",
        lambda: SimpleNamespace(
            post_json=lambda *_a: {
                "ok": True,
                "result": {"message_id": inplace.MESSAGE_ID, "chat": {"id": readability.CHAT_ID}, "rich_message": {}},
            }
        ),
    )
    with pytest.raises(RuntimeError, match="lacks expected footnote structures"):
        readability.execute(args)

    args.stage = "unsupported"
    with pytest.raises(RuntimeError, match="Unsupported readability stage"):
        readability.execute(args)

    # CLI main()
    monkeypatch.setattr(
        readability,
        "execute",
        lambda parsed: {"stage": parsed.stage, "ok": True},
    )
    monkeypatch.setattr(
        "sys.argv",
        [
            "prog",
            "prepare-page",
            "--ledger",
            "state.json",
            "--media-base-url",
            MEDIA_BASE,
            "--run-id",
            "run-101",
            "--run-attempt",
            "1",
            "--github-sha",
            "c" * 40,
        ],
    )
    assert readability.main() == 0
    assert '"ok": true' in capsys.readouterr().out.lower()


def test_term_pages_validation_context_and_execution_guards(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    item, baseline = _real_item_and_baseline()
    assert item.channel_post is not None
    spec = item.channel_post

    # validate_page guards
    assert terms.validate_page("swabia", "http://insecure.example/x") is False

    def raise_http(*_a: object, **_k: object) -> Any:
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(terms.httpx, "get", raise_http)
    assert terms.validate_page("swabia", "https://telegra.ph/swabia-11-16") is False

    monkeypatch.setattr(
        terms.httpx,
        "get",
        lambda *_a, **_k: SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "ok": True,
                "result": {"url": "https://telegra.ph/swabia-11-16", "title": "Wrong", "content": []},
            },
        ),
    )
    assert terms.validate_page("swabia", "https://telegra.ph/swabia-11-16") is False

    monkeypatch.setattr(
        terms.httpx,
        "get",
        lambda *_a, **_k: SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "ok": True,
                "result": {"url": "https://telegra.ph/swabia-11-16", "title": terms.PAGES["swabia"][0], "content": []},
            },
        ),
    )
    assert terms.validate_page("swabia", "https://telegra.ph/swabia-11-16") is False

    # _wait_exact_page false return
    monkeypatch.setattr(terms.time, "sleep", lambda _s: None)
    monkeypatch.setattr(terms, "validate_page", lambda *_a: False)
    assert terms._wait_exact_page("swabia", "https://telegra.ph/swabia-11-16") is False

    # _find_one_owned_page failure modes
    monkeypatch.setattr(
        terms.httpx,
        "post",
        lambda *_a, **_k: SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"ok": False}),
    )
    with pytest.raises(RuntimeError, match="listing unavailable"):
        terms._find_one_owned_page("tok", "swabia")

    monkeypatch.setattr(
        terms.httpx,
        "post",
        lambda *_a, **_k: SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "ok": True,
                "result": {"pages": [{"title": terms.PAGES["swabia"][0], "url": "bad", "path": "x"}]},
            },
        ),
    )
    with pytest.raises(RuntimeError, match="identity not canonical"):
        terms._find_one_owned_page("tok", "swabia")

    monkeypatch.setattr(
        terms.httpx,
        "post",
        lambda *_a, **_k: SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"ok": True, "result": {"pages": []}},
        ),
    )
    with pytest.raises(RuntimeError, match="Expected exactly one owned"):
        terms._find_one_owned_page("tok", "swabia")

    # render_post structural guards
    urls = {k: f"https://telegra.ph/def-{k}" for k in terms.PAGE_KEYS}
    bad_spec = SimpleNamespace(**vars(spec))
    bad_spec.lead_paragraphs = ("only one",)
    with pytest.raises(ValueError, match="editorial structure changed"):
        terms.render_post(bad_spec, urls)

    bad_term = SimpleNamespace(**vars(spec))
    bad_term.lead_paragraphs = ("Другой текст", spec.lead_paragraphs[1])
    with pytest.raises(ValueError, match="glossary term occurrence drifted"):
        terms.render_post(bad_term, urls)

    long_head = SimpleNamespace(**vars(spec))
    long_head.headline = "А" * 160
    with pytest.raises(ValueError, match="exceeds approved length"):
        terms.render_post(long_head, urls)

    # _context check
    entry: dict[str, Any] = {}
    ledger = {"entries": {inplace.PUBLICATION_ID: entry}}
    monkeypatch.setattr(inplace, "_target", lambda _a: (Path("ledger.json"), ledger, entry, item, baseline))
    with pytest.raises(RuntimeError, match="post #1619 is not proven"):
        terms._context(Namespace())

    entry["peasants1525_rich_layout_repair_v1"] = {"state": "verified", "provider_effect": "verified"}
    monkeypatch.setattr(inplace, "_proof_reconciled_page", lambda _p: None)
    ctx_path, _, _, ctx_spec = terms._context(Namespace())
    assert ctx_path == Path("ledger.json")
    assert ctx_spec == spec

    # _owner schema mismatch
    with pytest.raises(RuntimeError, match="content identity changed"):
        terms._owner(
            Namespace(run_id="1", run_attempt=1, github_sha="a" * 40),
            {
                terms.RECEIPT_KEY: {
                    "schema": 2,
                    "run_id": "1",
                    "run_attempt": 1,
                    "github_sha": "a" * 40,
                    "source_page": "x",
                }
            },
        )

    # CLI main()
    monkeypatch.setattr(terms, "execute", lambda parsed: {"stage": parsed.stage, "key": parsed.key})
    monkeypatch.setattr(
        "sys.argv",
        [
            "prog",
            "claim-page",
            "--key",
            "swabia",
            "--ledger",
            "state.json",
            "--media-base-url",
            MEDIA_BASE,
            "--run-id",
            "r1",
            "--run-attempt",
            "1",
            "--github-sha",
            "d" * 40,
        ],
    )
    assert terms.main() == 0
    assert '"key": "swabia"' in capsys.readouterr().out


def test_inplace_api_owner_readback_authority_and_edit_telegram(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    item, baseline = _real_item_and_baseline()

    # _api_post failure branches
    def fail_post(*_a: object, **_k: object) -> Any:
        raise httpx.ConnectError("down")

    monkeypatch.setattr(inplace.httpx, "post", fail_post)
    with pytest.raises(RuntimeError, match="authenticated read failed"):
        inplace._api_post("https://api.telegra.ph/getPage/x", {})

    monkeypatch.setattr(
        inplace.httpx,
        "post",
        lambda *_a, **_k: SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"ok": False}),
    )
    with pytest.raises(RuntimeError, match="authenticated read rejected"):
        inplace._api_post("https://api.telegra.ph/getPage/x", {})

    monkeypatch.setattr(
        inplace.httpx,
        "post",
        lambda *_a, **_k: SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"ok": True, "result": "bad"}),
    )
    with pytest.raises(RuntimeError, match="lacked a result"):
        inplace._api_post("https://api.telegra.ph/getPage/x", {})

    # _prove_owner fallback to getPageList
    with pytest.raises(RuntimeError, match="author secret required"):
        inplace._prove_owner("")

    calls: list[str] = []

    def fake_api_post(url: str, _form: dict[str, str]) -> dict[str, Any]:
        calls.append(url)
        if "getPage/" in url:
            return {"path": inplace.PAGE_PATH, "url": inplace.PAGE_URL, "title": inplace.OLD_TITLE}
        return {"pages": [{"path": inplace.PAGE_PATH}]}

    monkeypatch.setattr(inplace, "_api_post", fake_api_post)
    inplace._prove_owner("tok")
    assert len(calls) == 2

    monkeypatch.setattr(
        inplace,
        "_api_post",
        lambda url, _f: (
            {"path": inplace.PAGE_PATH, "url": inplace.PAGE_URL, "title": inplace.OLD_TITLE}
            if "getPage/" in url
            else {"pages": []}
        ),
    )
    with pytest.raises(RuntimeError, match="ownership not proved"):
        inplace._prove_owner("tok")

    # _normalize_telegraph_readback & _proof_reconciled_page
    normalized = inplace._normalize_telegraph_readback(
        [
            {"tag": "a", "attrs": {"href": f"/{inplace.PAGE_PATH}#sec", "target": "_blank"}, "children": ["x"]},
            {"tag": "a", "attrs": {"href": "https://example.org/doc", "target": "_blank"}, "children": ["y"]},
        ]
    )
    assert normalized[0]["attrs"]["href"] == f"{inplace.PAGE_URL}#sec"
    assert "target" not in normalized[1]["attrs"]

    monkeypatch.setattr(
        inplace.httpx,
        "get",
        lambda *_a, **_k: SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "ok": True,
                "result": {
                    "title": baseline.title,
                    "path": inplace.PAGE_PATH,
                    "url": inplace.PAGE_URL,
                    "content": baseline.nodes,
                },
            },
        ),
    )
    inplace._proof_reconciled_page(baseline)

    # _post_readback
    monkeypatch.setattr(
        inplace.httpx,
        "get",
        lambda *_a, **_k: SimpleNamespace(
            raise_for_status=lambda: None,
            text=f'<div data-post="lordchrist/{inplace.MESSAGE_ID}"><a href="{inplace.PAGE_URL}">x</a>{inplace.ORIGINAL_TELEGRAM_HEADLINE}</div>',
        ),
    )
    inplace._post_readback(inplace.ORIGINAL_TELEGRAM_HEADLINE)
    with pytest.raises(RuntimeError, match="headline not verified"):
        inplace._post_readback("MISSING HEADLINE")

    # _telegram_authority
    args = Namespace(
        stage="edit-telegram",
        repo_root=ROOT,
        ledger=Path("ledger.json"),
        publication_id=inplace.PUBLICATION_ID,
        media_base_url=MEDIA_BASE,
        run_id=inplace.ORIGINAL_RUN_ID,
        run_attempt=1,
        github_sha=inplace.ORIGINAL_GITHUB_SHA,
    )
    monkeypatch.delenv("LORDCHRIST_TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="bot secret required"):
        inplace._telegram_authority(args)

    # edit-telegram stage success
    entry: dict[str, Any] = {
        "peasants1525_glossary_v2_revision": {
            "state": "telegram_claimed",
            "run_id": args.run_id,
            "run_attempt": 1,
            "github_sha": args.github_sha,
            "article_sha256": baseline.article_sha256,
            "cover_sha256": baseline.cover_sha256,
        }
    }
    ledger = {"entries": {inplace.PUBLICATION_ID: entry}}
    monkeypatch.setattr(inplace, "_require_execution_context", lambda _a: None)
    monkeypatch.setattr(inplace, "_target", lambda _a: (Path("ledger.json"), ledger, entry, item, baseline))
    monkeypatch.setattr(inplace, "_proof_reconciled_page", lambda _p: None)
    monkeypatch.setattr(
        inplace,
        "_telegram_authority",
        lambda _a: ("bot-tok", SimpleNamespace(chat_id=-1001295216957)),
    )
    monkeypatch.setattr(inplace, "_post_readback", lambda *_a: None)
    monkeypatch.setattr(inplace, "save_ledger", lambda *_a: None)
    monkeypatch.setattr(
        inplace,
        "HttpxLiveTransport",
        lambda: SimpleNamespace(
            post_json=lambda *_a: {
                "ok": True,
                "result": {"message_id": inplace.MESSAGE_ID, "chat": {"id": -1001295216957}},
            }
        ),
    )
    out = inplace.execute(args)
    assert out["stage"] == "edit-telegram"
    assert entry["peasants1525_glossary_v2_revision"]["state"] == "verified"

    args.stage = "invalid"
    with pytest.raises(RuntimeError, match="Unsupported in-place revision stage"):
        inplace.execute(args)

    monkeypatch.setattr(inplace, "execute", lambda parsed: {"stage": parsed.stage, "ok": True})
    monkeypatch.setattr(
        "sys.argv",
        [
            "prog",
            "prepare-page",
            "--ledger",
            "ledger.json",
            "--media-base-url",
            MEDIA_BASE,
            "--run-id",
            "r1",
            "--run-attempt",
            "1",
            "--github-sha",
            "e" * 40,
        ],
    )
    assert inplace.main() == 0
    assert '"ok": true' in capsys.readouterr().out.lower()
