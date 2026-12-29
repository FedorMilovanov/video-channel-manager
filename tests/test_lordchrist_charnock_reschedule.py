"""Incident recovery: eight original posts deleted, never repeat the 2026-11-05 burst."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest

from video_channel_manager import lordchrist_charnock_reschedule as m

ARTICLE = "lordchrist-telegraph-charnock-06"
URL = "https://telegra.ph/Reviewed-Charnock-11-05"
DATE = "2026-11-10"
MESSAGE = 1596
CHAT = -1001295216957
SHA = "a" * 40
PAYLOAD_SHA = "sha256:reviewed"


def _at_noon() -> datetime:
    return datetime(2026, 11, 10, 12, 0, tzinfo=m.MOSCOW)


def setup(monkeypatch: pytest.MonkeyPatch, root: Path, *, existing_reissue: str | None = None):
    content = b"reviewed article bytes"
    blob = hashlib.sha1(f"blob {len(content)}\0".encode() + content).hexdigest()
    source = {
        "publication_id": ARTICLE,
        "scheduled_on_moscow": DATE,
        "article_git_blob_sha": blob,
        "source_article_sha256": PAYLOAD_SHA,
        "verified_telegraph_url": URL,
        "deleted_telegram_message_id": MESSAGE,
    }
    (root / m.MANIFEST).parent.mkdir(parents=True, exist_ok=True)
    (root / m.MANIFEST).write_text(
        json.dumps(
            {
                "schema_version": 1,
                "channel": "@lordchrist",
                "timezone": "Europe/Moscow",
                "release_time": "12:00",
                "items": [source]
                + [
                    {**source, "scheduled_on_moscow": f"2026-12-{j:02d}", "publication_id": f"other-{j}"}
                    for j in range(1, 8)
                ],
            }
        ),
        encoding="utf-8",
    )
    file = root / "article.json"
    file.write_bytes(content)
    item = SimpleNamespace(
        is_ready=True,
        article_path=Path("article.json"),
        article_blob=blob,
        scheduled_on=_at_noon().date(),
        channel_post=object(),
    )
    original = {
        "state": "published",
        "provider_effect": "verified",
        "telegram_message_id": MESSAGE,
        "telegram_chat_id": CHAT,
        "telegraph_url": URL,
        "article_sha256": PAYLOAD_SHA,
        "github_sha": SHA,
    }
    if existing_reissue:
        original["scheduled_reissue"] = {
            "state": existing_reissue,
            "provider_effect": "verified_by_api" if existing_reissue == "sent" else "may_exist_until_reconciled",
            "run_id": "421",
            "run_attempt": 1,
            "github_sha": SHA,
            "source_article_sha256": PAYLOAD_SHA,
            "telegraph_url": URL,
            "scheduled_on_moscow": DATE,
            "original_deleted_message_id": MESSAGE,
            "new_message_id": 1701,
        }
    if existing_reissue == "claimed":
        del original["scheduled_reissue"]["new_message_id"]
    if existing_reissue == "sent":
        original["scheduled_reissue"]["presentation_status"] = "matched"
    ledger = {"entries": {ARTICLE: original}}
    args = argparse.Namespace(
        stage="prepare",
        repo_root=root,
        ledger=root / "ledger.json",
        publication_id=ARTICLE,
        run_id="421",
        run_attempt=1,
        github_sha=SHA,
        now=None,
    )

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return _at_noon()

    monkeypatch.setattr(m, "datetime", Clock)
    monkeypatch.setattr(m, "_require_execution_context", lambda _: None)
    # This legacy synthetic-ledger fixture isolates sender behavior; real Git
    # quote-barrier and direct-stage checks are tested separately.
    monkeypatch.setattr(m, "_require_quote_batch_barrier", lambda *_: None)
    monkeypatch.setattr(m, "_ledger", lambda _: (args.ledger, ledger))
    monkeypatch.setattr(m, "load_telegraph_queue", lambda *_: [item])
    monkeypatch.setattr(m, "_find_item", lambda *_: item)
    monkeypatch.setattr(
        m, "build_telegraph_payload", lambda *a, **k: SimpleNamespace(article_sha256=PAYLOAD_SHA, title="Reviewed")
    )
    monkeypatch.setattr(m, "save_ledger", lambda *a: None)
    monkeypatch.setattr(m, "_prove_owner_deletion", lambda *_: None)
    monkeypatch.setattr(m, "_proof_page", lambda *_: None)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    return args, ledger, original, source


def test_article_13_quote_gaps_block_scheduled_release_before_any_provider_call(monkeypatch, tmp_path):
    args, _, original, _ = setup(monkeypatch, tmp_path)
    manifest_path = tmp_path / m.MANIFEST
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["items"][0]["publication_id"] = "lordchrist-telegraph-charnock-13"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    args.publication_id = "lordchrist-telegraph-charnock-13"
    monkeypatch.setattr(m, "_prove_owner_deletion", lambda *_: pytest.fail("No provider read during editorial HOLD"))
    for stage in ("prepare", "send"):
        args.stage = stage
        with pytest.raises(RuntimeError, match="TELEGRAM SEND HOLD"):
            m.execute(args)
        assert "scheduled_reissue" not in original


def test_refuses_manual_publishing_even_with_correct_future_date(monkeypatch, tmp_path):
    args, _, _, _ = setup(monkeypatch, tmp_path)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    # GitHub CI supplies the real repository owner's actor by default.
    # Explicitly simulate a different actor to exercise this negative gate.
    monkeypatch.setenv("GITHUB_ACTOR", "unapproved-external-actor")
    with pytest.raises(RuntimeError, match="owner-only dispatch"):
        m.execute(args)


def test_refuses_wrong_day_and_any_non_noon_hour(monkeypatch, tmp_path):
    args, ledger, _, _ = setup(monkeypatch, tmp_path)
    with pytest.raises(RuntimeError, match="allowed only"):
        m._select_due(args, ledger, now=datetime(2026, 11, 10, 7, tzinfo=m.MOSCOW))
    with pytest.raises(RuntimeError, match="due today"):
        m._select_due(args, ledger, now=datetime(2026, 11, 13, 12, tzinfo=m.MOSCOW))


def test_claim_preserves_original_and_prevents_duplicate(monkeypatch, tmp_path):
    args, _ledger, original, _ = setup(monkeypatch, tmp_path)
    got = m.execute(args)
    assert got["stage"] == "claimed"
    assert original["telegram_message_id"] == MESSAGE
    assert original["telegraph_url"] == URL
    assert original["scheduled_reissue"]["state"] == "claimed"
    with pytest.raises(RuntimeError, match="already exists"):
        m.execute(args)


@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        ("telegram_chat_id", CHAT + 1),
        ("telegram_chat_id", None),
        ("telegram_chat_id", str(CHAT)),
        ("telegram_message_id", str(MESSAGE)),
        ("telegram_message_id", True),
    ],
)
def test_damaged_original_delivery_identity_blocks_prepare_before_any_provider_contact(
    monkeypatch, tmp_path, field, bad_value
):
    args, ledger, original, _ = setup(monkeypatch, tmp_path)
    original[field] = bad_value
    snapshot = copy.deepcopy(ledger)
    monkeypatch.setattr(m, "_prove_owner_deletion", lambda *_: pytest.fail("No provider contact"))
    monkeypatch.setattr(m, "_proof_page", lambda *_: pytest.fail("No provider contact"))
    monkeypatch.setattr(m, "save_ledger", lambda *_: pytest.fail("No ledger mutation"))
    with pytest.raises(RuntimeError, match="Source ledger identity"):
        m.execute(args)
    assert ledger == snapshot
    assert "scheduled_reissue" not in original


def test_original_live_message_blocks_new_claim(monkeypatch, tmp_path):
    args, _, original, _ = setup(monkeypatch, tmp_path)
    monkeypatch.setattr(m, "_prove_owner_deletion", lambda *_: (_ for _ in ()).throw(RuntimeError("still visible")))
    with pytest.raises(RuntimeError, match="still visible"):
        m.execute(args)
    assert "scheduled_reissue" not in original


def test_immutable_source_blob_and_page_mismatch_blocks_claim(monkeypatch, tmp_path):
    args, ledger, original, _ = setup(monkeypatch, tmp_path)
    (tmp_path / "article.json").write_bytes(b"new unreviewed content")
    with pytest.raises(RuntimeError, match="bytes changed"):
        m._select_due(args, ledger, now=_at_noon())
    assert "scheduled_reissue" not in original


@pytest.mark.parametrize(("stage", "receipt"), [("prepare", None), ("send", "claimed")])
def test_changed_authored_heading_blocks_claim_and_send_without_mutation(monkeypatch, tmp_path, stage, receipt):
    real_proof = m._proof_page
    args, ledger, original, _ = setup(monkeypatch, tmp_path, existing_reissue=receipt)
    args.stage = stage
    payload = SimpleNamespace(
        article_sha256=PAYLOAD_SHA,
        title="Reviewed",
        author_name="A",
        author_url="https://example.invalid/author",
        nodes=[{"tag": "h3", "attrs": {"id": "reviewed"}, "children": ["Heading"]}],
    )
    page = {
        "path": URL.removeprefix("https://telegra.ph/"),
        "url": URL,
        "title": payload.title,
        "author_name": payload.author_name,
        "author_url": payload.author_url,
        "content": [{"tag": "h3", "attrs": {"id": "changed"}, "children": ["Heading"]}],
    }
    monkeypatch.setattr(m, "_proof_page", real_proof)
    monkeypatch.setattr(m, "build_telegraph_payload", lambda *a, **k: payload)
    monkeypatch.setattr(
        m.httpx,
        "get",
        lambda *a, **k: SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"ok": True, "result": page}),
    )
    monkeypatch.setattr(m, "HttpxLiveTransport", lambda: pytest.fail("Telegram must not be contacted"))
    monkeypatch.setattr(m, "save_ledger", lambda *a: pytest.fail("Ledger must not be written"))
    before = copy.deepcopy(ledger)
    with pytest.raises(RuntimeError, match="entire reviewed latest"):
        m.execute(args)
    assert ledger == before
    if receipt is None:
        assert "scheduled_reissue" not in original
    else:
        assert original["scheduled_reissue"]["state"] == "claimed"


@pytest.mark.parametrize("effect", ["verified_by_api", "verified", "unknown_until_reconciled", None])
def test_send_refuses_corrupt_claimed_provider_effect_without_any_telegram_io(monkeypatch, tmp_path, effect):
    args, ledger, original, _ = setup(monkeypatch, tmp_path, existing_reissue="claimed")
    args.stage = "send"
    original["scheduled_reissue"]["provider_effect"] = effect
    snapshot = copy.deepcopy(ledger)
    monkeypatch.setattr(m, "_prove_owner_deletion", lambda *_: pytest.fail("No provider GET for corrupt claim"))
    monkeypatch.setattr(m, "HttpxLiveTransport", lambda: pytest.fail("No Telegram POST for corrupt claim"))
    monkeypatch.setattr(m, "save_ledger", lambda *_: pytest.fail("No state write for corrupt claim"))
    with pytest.raises(RuntimeError, match="Claimed Telegram provider effect drifted"):
        m.execute(args)
    assert ledger == snapshot


@pytest.mark.parametrize("stage", ["send", "verify"])
@pytest.mark.parametrize("original_id", [MESSAGE + 1, None, True])
def test_claim_original_deleted_message_id_must_match_source_before_provider_call(
    monkeypatch, tmp_path, stage, original_id
):
    args, ledger, original, _ = setup(monkeypatch, tmp_path, existing_reissue="claimed" if stage == "send" else "sent")
    args.stage = stage
    original["scheduled_reissue"]["original_deleted_message_id"] = original_id
    snapshot = copy.deepcopy(ledger)
    monkeypatch.setattr(m, "_prove_owner_deletion", lambda *_: pytest.fail("No provider read for drifted old ID"))
    monkeypatch.setattr(m, "_prove_new_public_post", lambda **_: pytest.fail("No public proof for drifted old ID"))
    monkeypatch.setattr(m, "HttpxLiveTransport", lambda: pytest.fail("No provider POST for drifted old ID"))
    monkeypatch.setattr(m, "save_ledger", lambda *_: pytest.fail("No ledger write for drifted old ID"))
    with pytest.raises(RuntimeError, match="intent/reviewed payload drift"):
        m.execute(args)
    assert ledger == snapshot


def _announcement_fixture():
    # Literal emoji in headline exercises the UTF-16 offset, not Python codepoint count.
    return m.RenderedChannelPost(
        html_text=f"<b>📖 Review</b>\n\n<blockquote>Quote</blockquote>\n— <i>Author</i>\n\n"
        f'<blockquote expandable><b>Details</b></blockquote>\n\n<a href="{URL}">Read →</a>',
        plain_text="📖 Review\n\nQuote\n— Author\n\nDetails\n\nRead →",
        visible_char_count=42,
        telegraph_url=URL,
    )


def _announcement_result(rendered, defect=None):
    text = rendered.plain_text

    def span(kind, value, **extra):
        index = text.index(value)
        return {
            "type": kind,
            "offset": len(text[:index].encode("utf-16-le")) // 2,
            "length": len(value.encode("utf-16-le")) // 2,
            **extra,
        }

    entities = [
        span("bold", "📖 Review"),
        span("blockquote", "Quote"),
        span("italic", "Author"),
        span("expandable_blockquote", "Details"),
        span("bold", "Details"),
        span("text_link", "Read →", url=URL),
    ]
    if defect == "body":
        text = "X"
    elif defect == "bold":
        entities.pop(0)
    elif defect == "link":
        entities[-1]["url"] = URL + "-wrong"
    elif defect == "link_offset":
        entities[-1]["offset"] -= 1
    elif defect == "expandable":
        entities[3]["type"] = "blockquote"
    elif defect == "missing_entities":
        entities = []
    return {"message_id": 1701, "chat": {"id": CHAT}, "text": text, "entities": entities}


@pytest.mark.parametrize("defect", [None, "body", "bold", "link", "link_offset", "expandable", "missing_entities"])
@pytest.mark.parametrize("duplicate_receipt", [False, True])
def test_one_verified_telegram_send_and_no_replay(monkeypatch, tmp_path, duplicate_receipt, defect):
    args, ledger, original, _ = setup(monkeypatch, tmp_path, existing_reissue="claimed")
    args.stage = "send"
    if duplicate_receipt:
        ledger["entries"]["other"] = {"telegram_message_id": 1701}
    monkeypatch.setenv("LORDCHRIST_TELEGRAM_BOT_TOKEN", "test-only-token")
    monkeypatch.setattr(
        m,
        "load_channel_profile",
        lambda *_: SimpleNamespace(bot_token_env="LORDCHRIST_TELEGRAM_BOT_TOKEN"),
    )
    monkeypatch.setattr(
        m,
        "load_target_binding",
        lambda *a, **k: SimpleNamespace(bot_id=8716602202, chat_id=CHAT),
    )
    rendered = _announcement_fixture()
    monkeypatch.setattr(m, "render_channel_post", lambda *a, **k: rendered)
    calls = []
    writes = []
    monkeypatch.setattr(m, "save_ledger", lambda *a: writes.append(copy.deepcopy(a[1])))
    result = _announcement_result(rendered, defect)

    class Transport:
        def read_json(self, url, body):
            if url.endswith("/getMe"):
                return {"ok": True, "result": {"id": 8716602202, "username": "preaching_mp3_bot"}}
            if url.endswith("/getChat"):
                return {"ok": True, "result": {"id": CHAT, "username": "lordchrist", "type": "channel"}}
            raise AssertionError(url)

        def post_json(self, url, body):
            calls.append((url, body))
            return {
                "ok": True,
                "result": result,
            }

    monkeypatch.setattr(m, "HttpxLiveTransport", Transport)
    if duplicate_receipt:
        monkeypatch.setattr(m, "save_ledger", lambda *a: pytest.fail("No false acknowledgement"))
        with pytest.raises(RuntimeError, match="belongs to another receipt"):
            m.execute(args)
        assert original["scheduled_reissue"]["state"] == "claimed"
        assert len(calls) == 1
        return
    outcome = m.execute(args)
    assert outcome["message_id"] == 1701
    status = "matched" if defect is None else "mismatch"
    assert outcome["presentation_status"] == status
    assert original["telegram_message_id"] == MESSAGE
    assert original["scheduled_reissue"]["state"] == "sent"
    assert writes[0]["entries"][ARTICLE]["scheduled_reissue"]["new_message_id"] == 1701
    assert writes[0]["entries"][ARTICLE]["scheduled_reissue"]["presentation_status"] == status
    if defect:
        args.stage = "verify"
        monkeypatch.setattr(m, "_prove_new_public_post", lambda **_: pytest.fail("Link alone cannot prove content"))
        with pytest.raises(RuntimeError, match="inspect or repair its existing message ID"):
            m.execute(args)
        assert original["scheduled_reissue"]["state"] == "sent"
        assert len(writes) == 1
        args.stage = "send"
    assert calls[0][0].endswith("/sendMessage")
    assert calls[0][1]["link_preview_options"]["url"] == URL
    with pytest.raises(RuntimeError, match="already attempted"):
        m.execute(args)
    assert len(calls) == 1


@pytest.mark.parametrize("envelope", [{"ok": "false"}, {"ok": True, "error_code": 429}, {"ok": False}, {}])
@pytest.mark.parametrize("chat_id", [CHAT, str(CHAT), float(CHAT), CHAT + 1])
def test_contradictory_acknowledgement_preserves_id_without_verifying(monkeypatch, tmp_path, envelope, chat_id):
    args, _ledger, original, _ = setup(monkeypatch, tmp_path, existing_reissue="claimed")
    args.stage = "send"
    monkeypatch.setenv("LORDCHRIST_TELEGRAM_BOT_TOKEN", "test-only-token")
    monkeypatch.setattr(
        m,
        "load_channel_profile",
        lambda *_: SimpleNamespace(bot_token_env="LORDCHRIST_TELEGRAM_BOT_TOKEN"),
    )
    monkeypatch.setattr(
        m,
        "load_target_binding",
        lambda *a, **k: SimpleNamespace(bot_id=8716602202, chat_id=CHAT),
    )
    rendered = _announcement_fixture()
    monkeypatch.setattr(m, "render_channel_post", lambda *a, **k: rendered)
    calls = []
    writes = []
    monkeypatch.setattr(m, "save_ledger", lambda *a: writes.append(copy.deepcopy(a[1])))
    result = _announcement_result(rendered)
    result["chat"]["id"] = chat_id

    class Transport:
        def read_json(self, url, body):
            if url.endswith("/getMe"):
                return {"ok": True, "result": {"id": 8716602202, "username": "preaching_mp3_bot"}}
            if url.endswith("/getChat"):
                return {"ok": True, "result": {"id": CHAT, "username": "lordchrist", "type": "channel"}}
            raise AssertionError(url)

        def post_json(self, url, body):
            calls.append((url, body))
            return {**envelope, "result": result}

    monkeypatch.setattr(m, "HttpxLiveTransport", Transport)
    if type(chat_id) is not int or chat_id != CHAT:
        with pytest.raises(RuntimeError, match="mismatched message identity"):
            m.execute(args)
        assert not writes
        assert original["scheduled_reissue"]["state"] == "claimed"
        assert len(calls) == 1
        return

    outcome = m.execute(args)
    receipt = original["scheduled_reissue"]
    assert outcome["stage"] == "unknown"
    assert receipt["state"] == "unknown"
    assert receipt["provider_effect"] == "may_exist_until_reconciled"
    assert receipt["new_message_id"] == 1701
    assert receipt["presentation_status"] == "unconfirmed"
    assert writes[0]["entries"][ARTICLE]["scheduled_reissue"] == receipt
    monkeypatch.setattr(m, "_prove_new_public_post", lambda **_: pytest.fail("No false public verification"))
    args.stage = "verify"
    with pytest.raises(RuntimeError, match="provider-acknowledged"):
        m.execute(args)
    args.stage = "send"
    with pytest.raises(RuntimeError, match="already attempted"):
        m.execute(args)
    assert len(calls) == 1 and len(writes) == 1


@pytest.mark.parametrize(
    ("effect", "message_id"),
    [
        ("may_exist_until_reconciled", 1701),
        ("unverified", 1701),
        (None, 1701),
        ("verified_by_api", MESSAGE),
        ("verified_by_api", True),
        ("verified_by_api", 0),
    ],
)
def test_verify_requires_api_ack_and_distinct_numeric_id_before_any_public_read(
    monkeypatch, tmp_path, effect, message_id
):
    args, ledger, original, _ = setup(monkeypatch, tmp_path, existing_reissue="sent")
    args.stage = "verify"
    receipt = original["scheduled_reissue"]
    receipt["provider_effect"] = effect
    receipt["new_message_id"] = message_id
    snapshot = copy.deepcopy(ledger)
    monkeypatch.setattr(m, "_prove_new_public_post", lambda **_: pytest.fail("No provider readback on invalid receipt"))
    monkeypatch.setattr(m, "save_ledger", lambda *a: pytest.fail("No durable ledger write on invalid receipt"))
    with pytest.raises(RuntimeError, match="provider-acknowledged"):
        m.execute(args)
    assert ledger == snapshot


def test_verification_requires_public_readback_and_no_resend(monkeypatch, tmp_path):
    args, _ledger, original, _ = setup(monkeypatch, tmp_path, existing_reissue="sent")
    args.stage = "verify"
    calls = []

    class Response:
        status_code = 200
        headers: ClassVar[dict[str, str]] = {"content-type": "text/html"}
        text = f'<div class="tgme_widget_message" data-post="lordchrist/1701"><a href="{URL}">Read article</a></div>'

        def raise_for_status(self):
            pass

    def public_get(url, **kwargs):
        calls.append(url)
        return Response()

    monkeypatch.setattr(m.httpx, "get", public_get)
    monkeypatch.setattr(m, "HttpxLiveTransport", lambda: pytest.fail("Unexpected provider send"))
    assert m.execute(args)["stage"] == "verified"
    assert original["scheduled_reissue"]["state"] == "verified"
    assert calls == ["https://t.me/lordchrist/1701?embed=1"]


def test_verification_failure_keeps_sent_without_replay(monkeypatch, tmp_path):
    args, _, original, _ = setup(monkeypatch, tmp_path, existing_reissue="sent")
    args.stage = "verify"
    calls = []
    delays = []
    monkeypatch.setattr(m.time, "sleep", delays.append)

    def stale(url, **kwargs):
        calls.append(url)
        return SimpleNamespace(
            text="Unavailable", status_code=200, headers={"content-type": "text/html"}, raise_for_status=lambda: None
        )

    monkeypatch.setattr(m.httpx, "get", stale)
    monkeypatch.setattr(m, "HttpxLiveTransport", lambda: pytest.fail("Never replay sendMessage"))
    with pytest.raises(RuntimeError, match="reconcile the existing send receipt"):
        m.execute(args)
    assert original["scheduled_reissue"]["state"] == "sent"
    assert calls == ["https://t.me/lordchrist/1701?embed=1"] * len(m.NEW_POST_PUBLIC_READBACK_DELAYS)
    assert delays == list(m.NEW_POST_PUBLIC_READBACK_DELAYS[1:])


def test_no_write_before_live_schedule_and_no_forged_clock(monkeypatch, tmp_path):
    args, _, _, _ = setup(monkeypatch, tmp_path)
    args.now = "2026-11-10T12:00:00+03:00"
    with pytest.raises(RuntimeError, match="Forged clock forbidden"):
        m.execute(args)
    args.stage = "preview"
    result = m.execute(args)
    assert result["date"] == DATE
    assert result["article_sha256"] == PAYLOAD_SHA


def test_telegraph_readback_normalization_preserves_all_words_and_nodes():
    source = [
        {"tag": "h3", "children": ["Heading"]},
        {"tag": "blockquote", "children": ["A", {"tag": "em", "children": ["B"]}, " C", " D", {"tag": "br"}, "E"]},
    ]
    provider = [
        {"tag": "h3", "attrs": {"id": "Heading"}, "children": ["Heading"]},
        {"tag": "blockquote", "children": ["A", {"tag": "em", "children": ["B"]}, " C D", {"tag": "br"}, "E"]},
    ]
    assert m._normalized_telegraph_node(source) == m._normalized_telegraph_node(provider)
    provider[1]["children"][-1] = "Changed"
    assert m._normalized_telegraph_node(source) != m._normalized_telegraph_node(provider)


def test_telegra_ph_api_must_match_entire_last_reviewed_page(monkeypatch):
    source = {"verified_telegraph_url": URL}
    document = SimpleNamespace(
        title="Reviewed",
        author_name="Господь Бог",
        author_url="https://t.me/lordchrist",
        nodes=[{"tag": "p", "children": ["Full approved text"]}],
    )

    def fake_page(url, **kwargs):
        assert url == "https://api.telegra.ph/getPage/Reviewed-Charnock-11-05?return_content=true"
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "ok": True,
                "result": {
                    "path": "Reviewed-Charnock-11-05",
                    "url": URL,
                    "title": "Reviewed",
                    "author_name": "Господь Бог",
                    "author_url": "https://t.me/lordchrist",
                    "content": [{"tag": "p", "children": ["Full approved text"]}],
                },
            },
        )

    monkeypatch.setattr(m.httpx, "get", fake_page)
    m._proof_page(source, document)
    document.nodes[0]["children"] = ["A different revision"]
    with pytest.raises(RuntimeError, match="entire reviewed latest"):
        m._proof_page(source, document)


@pytest.mark.parametrize("field", ["path", "url", "title", "author_name", "author_url"])
def test_page_proof_refuses_wrong_or_missing_identity(monkeypatch, field):
    source = {"verified_telegraph_url": URL}
    payload = SimpleNamespace(
        title="Reviewed",
        author_name="Господь Бог",
        author_url="https://t.me/lordchrist",
        nodes=[{"tag": "p", "children": ["Exact"]}],
    )
    page = {
        "path": "Reviewed-Charnock-11-05",
        "url": URL,
        "title": payload.title,
        "author_name": payload.author_name,
        "author_url": payload.author_url,
        "content": payload.nodes,
    }
    monkeypatch.setattr(
        m.httpx,
        "get",
        lambda *a, **k: SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"ok": True, "result": page}),
    )
    m._proof_page(source, payload)
    page[field] = "unexpected"
    with pytest.raises(RuntimeError, match="entire reviewed latest"):
        m._proof_page(source, payload)
    del page[field]
    with pytest.raises(RuntimeError, match="entire reviewed latest"):
        m._proof_page(source, payload)


def test_normalized_page_digest_checks_json_types_and_only_provider_normalizations():
    reviewed = [{"tag": "h3", "children": ["A", " B"]}, {"tag": "img", "attrs": {"src": "https://a", "v": 1}}]
    live = [
        {"tag": "h3", "attrs": {"id": "A-B"}, "children": ["A B"]},
        {"tag": "img", "attrs": {"src": "https://a", "v": 1}},
    ]
    assert m._normalized_telegraph_digest(live) == m._normalized_telegraph_digest(reviewed)
    live[1]["attrs"]["v"] = True
    assert m._normalized_telegraph_node(live) == m._normalized_telegraph_node(reviewed)
    assert m._normalized_telegraph_digest(live) != m._normalized_telegraph_digest(reviewed)
    live[1]["attrs"]["v"] = float("nan")
    with pytest.raises(RuntimeError, match="Malformed normalized Telegraph"):
        m._normalized_telegraph_digest(live)


def test_normalization_does_not_erase_attribute_values_or_mutate_input():
    reviewed = [
        {
            "tag": "h3",
            "attrs": {"id": "authored-id", "data": ["one", "two"], "nested": {"tag": "h3", "attrs": {"id": "x"}}},
            "children": ["A", " B"],
        }
    ]
    original = copy.deepcopy(reviewed)
    normalized = m._normalized_telegraph_node(reviewed)
    assert reviewed == original
    assert normalized[0]["attrs"] == {"data": ["one", "two"], "nested": {"tag": "h3", "attrs": {"id": "x"}}}
    assert normalized[0]["children"] == ["A B"]

    altered = copy.deepcopy(reviewed)
    altered[0]["attrs"]["data"] = ["onetwo"]
    assert m._normalized_telegraph_digest(reviewed) != m._normalized_telegraph_digest(altered)
    altered = copy.deepcopy(reviewed)
    altered[0]["attrs"]["nested"]["attrs"]["id"] = "changed"
    assert m._normalized_telegraph_digest(reviewed) != m._normalized_telegraph_digest(altered)
    assert m._normalized_telegraph_digest([{"tag": "h3", "attrs": {}}]) != m._normalized_telegraph_digest(
        [{"tag": "h3"}]
    )
    # An authored heading ID is indistinguishable from a provider-generated one.
    altered = copy.deepcopy(reviewed)
    altered[0]["attrs"]["id"] = "another-heading-id"
    assert m._normalized_telegraph_digest(reviewed) == m._normalized_telegraph_digest(altered)


def test_page_proof_refuses_python_equal_but_json_distinct_attributes(monkeypatch):
    source = {"verified_telegraph_url": URL}
    nodes = [{"tag": "p", "attrs": {"hidden": 1}, "children": ["Exact"]}]
    payload = SimpleNamespace(title="Reviewed", author_name="A", author_url="https://a", nodes=nodes)
    page = {
        "path": "Reviewed-Charnock-11-05",
        "url": URL,
        "title": payload.title,
        "author_name": payload.author_name,
        "author_url": payload.author_url,
        "content": [{"tag": "p", "attrs": {"hidden": True}, "children": ["Exact"]}],
    }
    monkeypatch.setattr(
        m.httpx,
        "get",
        lambda *a, **k: SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"ok": True, "result": page}),
    )
    with pytest.raises(RuntimeError, match="entire reviewed latest"):
        m._proof_page(source, payload)


def test_delayed_public_telegram_message_is_verified_without_second_send(monkeypatch, tmp_path):
    args, _, original, _ = setup(monkeypatch, tmp_path, existing_reissue="sent")
    args.stage = "verify"
    attempts = []
    delays = []

    def delayed(url, **kwargs):
        attempts.append((url, kwargs))
        if len(attempts) < 4:
            return SimpleNamespace(
                text="Temporarily unavailable",
                status_code=200,
                headers={"content-type": "text/html"},
                raise_for_status=lambda: None,
            )
        return SimpleNamespace(
            status_code=200,
            headers={"content-type": "text/html"},
            text=f'<div class="tgme_widget_message" data-post="lordchrist/1701"><a href="{URL}">Full article</a></div>',
            raise_for_status=lambda: None,
        )

    monkeypatch.setattr(m.httpx, "get", delayed)
    monkeypatch.setattr(m.time, "sleep", delays.append)
    monkeypatch.setattr(m, "HttpxLiveTransport", lambda: pytest.fail("No Telegram writes on verify"))
    assert m.execute(args)["stage"] == "verified"
    assert original["scheduled_reissue"]["new_message_id"] == 1701
    assert original["scheduled_reissue"]["state"] == "verified"
    assert len(attempts) == 4
    assert delays == [2, 4, 8]


def test_public_verification_recovers_from_temporary_http_failure(monkeypatch, tmp_path):
    args, _, original, _ = setup(monkeypatch, tmp_path, existing_reissue="sent")
    args.stage = "verify"
    reads = []

    def public_get(url, **kwargs):
        reads.append(url)
        if len(reads) == 1:
            raise m.httpx.TimeoutException("Telegram widget did not respond")
        return SimpleNamespace(
            status_code=200,
            headers={"content-type": "text/html"},
            text=f'<div class="tgme_widget_message" data-post="lordchrist/1701"><a href="{URL}">Full article</a></div>',
            raise_for_status=lambda: None,
        )

    monkeypatch.setattr(m.httpx, "get", public_get)
    monkeypatch.setattr(m.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(m, "HttpxLiveTransport", lambda: pytest.fail("No provider call after acknowledged send"))
    assert m.execute(args)["stage"] == "verified"
    assert len(reads) == 2
    assert original["scheduled_reissue"]["state"] == "verified"


def test_public_verification_refuses_wrong_telegraph_revision(monkeypatch, tmp_path):
    args, _, original, _ = setup(monkeypatch, tmp_path, existing_reissue="sent")
    args.stage = "verify"
    calls = []

    def wrong_url(url, **kwargs):
        calls.append(url)
        return SimpleNamespace(
            status_code=200,
            headers={"content-type": "text/html"},
            text='<div class="tgme_widget_message" data-post="lordchrist/1701"><a href="https://telegra.ph/Old-stale-revision">Old</a></div>',
            raise_for_status=lambda: None,
        )

    monkeypatch.setattr(m.httpx, "get", wrong_url)
    monkeypatch.setattr(m.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(m, "HttpxLiveTransport", lambda: pytest.fail("Never repeat provider send"))
    with pytest.raises(RuntimeError, match="reconcile the existing send receipt"):
        m.execute(args)
    assert original["scheduled_reissue"]["state"] == "sent"
    assert len(calls) == len(m.NEW_POST_PUBLIC_READBACK_DELAYS)


def test_redundant_schedule_readback_is_idempotent_and_fail_closed(monkeypatch, tmp_path):
    _, ledger, original, source = setup(monkeypatch, tmp_path)
    assert m.scheduled_reissue_preflight_status(ledger, source) == "unclaimed"
    original["scheduled_reissue"] = {
        "state": "verified",
        "provider_effect": "verified",
        "new_message_id": 1701,
        "scheduled_on_moscow": source["scheduled_on_moscow"],
        "original_deleted_message_id": source["deleted_telegram_message_id"],
        "source_article_sha256": source["source_article_sha256"],
        "telegraph_url": source["verified_telegraph_url"],
    }
    assert m.scheduled_reissue_preflight_status(ledger, source) == "verified"
    original["scheduled_reissue"]["state"] = "sent"
    with pytest.raises(RuntimeError, match="reconcile without resend"):
        m.scheduled_reissue_preflight_status(ledger, source)
    original["scheduled_reissue"]["state"] = "verified"
    original["scheduled_reissue"]["telegraph_url"] = "https://telegra.ph/Other-revision"
    with pytest.raises(RuntimeError, match="reconcile without resend"):
        m.scheduled_reissue_preflight_status(ledger, source)
    del ledger["entries"][ARTICLE]
    with pytest.raises(RuntimeError, match="original publication receipt missing"):
        m.scheduled_reissue_preflight_status(ledger, source)


@pytest.mark.parametrize(
    ("field", "wrong"),
    [
        ("state", "unknown"),
        ("provider_effect", "unverified"),
        ("telegram_message_id", MESSAGE + 1),
        ("telegram_chat_id", CHAT + 1),
        ("telegraph_url", "https://telegra.ph/Wrong-original"),
        ("article_sha256", "sha256:wrong-original"),
    ],
)
def test_verified_reissue_does_not_hide_damaged_original_receipt(monkeypatch, tmp_path, field, wrong):
    _, ledger, original, source = setup(monkeypatch, tmp_path)
    original["scheduled_reissue"] = {
        "state": "verified",
        "provider_effect": "verified",
        "new_message_id": 1701,
        "scheduled_on_moscow": source["scheduled_on_moscow"],
        "original_deleted_message_id": source["deleted_telegram_message_id"],
        "source_article_sha256": source["source_article_sha256"],
        "telegraph_url": source["verified_telegraph_url"],
    }
    assert m.scheduled_reissue_preflight_status(ledger, source) == "verified"
    original[field] = wrong
    snapshot = copy.deepcopy(ledger)
    with pytest.raises(RuntimeError, match="reconcile without resend"):
        m.scheduled_reissue_preflight_status(ledger, source)
    assert ledger == snapshot


@pytest.mark.parametrize("replacement_message_id", [MESSAGE, 0, True])
def test_terminal_reissue_requires_distinct_real_new_message_id(monkeypatch, tmp_path, replacement_message_id):
    _, ledger, original, source = setup(monkeypatch, tmp_path)
    original["scheduled_reissue"] = {
        "state": "verified",
        "provider_effect": "verified",
        "new_message_id": replacement_message_id,
        "scheduled_on_moscow": source["scheduled_on_moscow"],
        "original_deleted_message_id": source["deleted_telegram_message_id"],
        "source_article_sha256": source["source_article_sha256"],
        "telegraph_url": source["verified_telegraph_url"],
    }
    snapshot = copy.deepcopy(ledger)
    with pytest.raises(RuntimeError, match="reconcile without resend"):
        m.scheduled_reissue_preflight_status(ledger, source)
    assert ledger == snapshot


def test_late_same_day_readback_finishes_without_any_second_send(monkeypatch, tmp_path):
    args, _ledger, original, _ = setup(monkeypatch, tmp_path, existing_reissue="sent")
    args.stage = "verify"
    late = datetime(2026, 11, 10, 14, 2, tzinfo=m.MOSCOW)

    class AfterWindowClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return late

    monkeypatch.setattr(m, "datetime", AfterWindowClock)
    reads = []

    def read_public(url, **kwargs):
        reads.append(url)
        return SimpleNamespace(
            status_code=200,
            headers={"content-type": "text/html"},
            text=f'<div class="tgme_widget_message" data-post="lordchrist/1701"><a href="{URL}">Read article</a></div>',
            raise_for_status=lambda: None,
        )

    monkeypatch.setattr(m.httpx, "get", read_public)
    monkeypatch.setattr(m, "HttpxLiveTransport", lambda: pytest.fail("No POST permitted after 13:59"))
    assert m.execute(args)["stage"] == "verified"
    assert original["scheduled_reissue"]["state"] == "verified"
    assert reads == ["https://t.me/lordchrist/1701?embed=1"]

    # Late duplicate verification may not rewrite even the protected state.
    with pytest.raises(RuntimeError, match="existing sent receipt"):
        m.execute(args)


def test_post_window_lease_still_blocks_prepare_and_send(monkeypatch, tmp_path):
    args, ledger, original, _ = setup(monkeypatch, tmp_path, existing_reissue="sent")
    late = datetime(2026, 11, 10, 14, 1, tzinfo=m.MOSCOW)
    for stage in ("prepare", "send"):
        args.stage = stage
        with pytest.raises(RuntimeError, match="allowed only between"):
            m._select_due(args, ledger, now=late)
    assert original["scheduled_reissue"]["state"] == "sent"
    args.stage = "verify"
    original["scheduled_reissue"]["state"] = "claimed"
    with pytest.raises(RuntimeError, match="existing sent receipt"):
        m._select_due(args, ledger, now=late)
    original["scheduled_reissue"]["state"] = "sent"
    with pytest.raises(RuntimeError, match="allowed only between"):
        m._select_due(args, ledger, now=datetime(2026, 11, 10, 11, 59, tzinfo=m.MOSCOW))
    with pytest.raises(RuntimeError, match="due today"):
        m._select_due(args, ledger, now=datetime(2026, 11, 11, 14, 2, tzinfo=m.MOSCOW))


def test_send_refuses_if_network_preflight_crosses_1400(monkeypatch, tmp_path):
    args, _, original, _ = setup(monkeypatch, tmp_path, existing_reissue="claimed")
    args.stage = "send"
    monkeypatch.setenv("LORDCHRIST_TELEGRAM_BOT_TOKEN", "test-only-token")
    monkeypatch.setattr(
        m,
        "load_channel_profile",
        lambda *_: SimpleNamespace(bot_token_env="LORDCHRIST_TELEGRAM_BOT_TOKEN"),
    )
    monkeypatch.setattr(
        m,
        "load_target_binding",
        lambda *a, **k: SimpleNamespace(bot_id=8716602202, chat_id=CHAT),
    )
    monkeypatch.setattr(m, "render_channel_post", lambda *a, **k: _announcement_fixture())
    clock = [_at_noon()]

    class AdvanceClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    monkeypatch.setattr(m, "datetime", AdvanceClock)

    class SlowReads:
        def read_json(self, url, body):
            if url.endswith("/getMe"):
                return {"ok": True, "result": {"id": 8716602202, "username": "preaching_mp3_bot"}}
            if url.endswith("/getChat"):
                clock[0] = datetime(2026, 11, 10, 14, 0, tzinfo=m.MOSCOW)
                return {"ok": True, "result": {"id": CHAT, "username": "lordchrist", "type": "channel"}}
            raise AssertionError(url)

        def post_json(self, *_):
            pytest.fail("Provider POST must never start after the live Moscow window")

    monkeypatch.setattr(m, "HttpxLiveTransport", SlowReads)
    with pytest.raises(RuntimeError, match="send window expired before provider POST"):
        m.execute(args)
    assert original["scheduled_reissue"]["state"] == "claimed"


def test_calendar_version_selector_binds_cli_flags_to_workflow_environment(monkeypatch):
    args = argparse.Namespace(calendar_v3=False, calendar_v4=False)
    monkeypatch.delenv("RECOVERY_CALENDAR_VERSION", raising=False)
    assert m._selected_calendar_version(args) is None

    monkeypatch.setenv("RECOVERY_CALENDAR_VERSION", "4")
    assert m._selected_calendar_version(args) == 4
    args.calendar_v3 = True
    with pytest.raises(RuntimeError, match="Conflicting"):
        m._selected_calendar_version(args)

    args.calendar_v3 = False
    args.calendar_v4 = True
    assert m._selected_calendar_version(args) == 4
    monkeypatch.setenv("RECOVERY_CALENDAR_VERSION", "3")
    with pytest.raises(RuntimeError, match="Conflicting"):
        m._selected_calendar_version(args)
    args.calendar_v3 = True
    with pytest.raises(RuntimeError, match="Conflicting"):
        m._selected_calendar_version(args)

    args.calendar_v3 = False
    monkeypatch.setenv("RECOVERY_CALENDAR_VERSION", "5")
    with pytest.raises(RuntimeError, match="Unsupported"):
        m._selected_calendar_version(args)


@pytest.mark.parametrize("number", ["10", "11", "12"])
def test_owner_dispatch_requires_real_event_payload_and_exact_approved_future_id(monkeypatch, tmp_path, number):
    monkeypatch.delenv("RECOVERY_CALENDAR_VERSION", raising=False)
    article = "lordchrist-telegraph-charnock-" + number
    args = argparse.Namespace(publication_id=article)
    event_file = tmp_path / "github-event.json"
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("GITHUB_ACTOR", "FedorMilovanov")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_file))
    good = {"inputs": {"publication_id": article, "confirm": m.OWNER_DISPATCH_CONFIRM}}
    event_file.write_text(json.dumps(good), encoding="utf-8")
    m._require_approved_recovery_trigger(args)

    for invalid_id in ("06", "07", "08", "09", "13"):
        args.publication_id = "lordchrist-telegraph-charnock-" + invalid_id
        with pytest.raises(RuntimeError, match="cannot restore"):
            m._require_approved_recovery_trigger(args)
    args.publication_id = article

    monkeypatch.setenv("GITHUB_ACTOR", "another-actor")
    with pytest.raises(RuntimeError, match="owner-only"):
        m._require_approved_recovery_trigger(args)
    monkeypatch.setenv("GITHUB_ACTOR", "FedorMilovanov")

    bad = [
        {"inputs": {"publication_id": article, "confirm": "other"}},
        {"inputs": {"publication_id": "lordchrist-telegraph-charnock-09", "confirm": m.OWNER_DISPATCH_CONFIRM}},
        {"inputs": {}},
        {"not_inputs": True},
    ]
    for payload in bad:
        event_file.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(RuntimeError, match="inputs do not bind"):
            m._require_approved_recovery_trigger(args)
    event_file.write_text("{broken", encoding="utf-8")
    with pytest.raises(RuntimeError, match="invalid GitHub dispatch payload"):
        m._require_approved_recovery_trigger(args)
    monkeypatch.delenv("GITHUB_EVENT_PATH")
    with pytest.raises(RuntimeError, match="Missing authenticated"):
        m._require_approved_recovery_trigger(args)


@pytest.mark.parametrize("number", ["06", "07", "08", "10", "11", "12"])
def test_v4_owner_dispatch_requires_versioned_confirmation_and_exact_slot(monkeypatch, tmp_path, number):
    article = "lordchrist-telegraph-charnock-" + number
    args = argparse.Namespace(publication_id=article, calendar_v3=False, calendar_v4=True)
    event_file = tmp_path / "github-event-v4.json"
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("GITHUB_ACTOR", "FedorMilovanov")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_file))
    payload = {"inputs": {"publication_id": article, "confirm": m.V4_OWNER_DISPATCH_CONFIRM}}
    event_file.write_text(json.dumps(payload), encoding="utf-8")
    m._require_approved_recovery_trigger(args)

    for invalid_id in ("09", "13"):
        args.publication_id = "lordchrist-telegraph-charnock-" + invalid_id
        payload["inputs"]["publication_id"] = args.publication_id
        event_file.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(RuntimeError, match="V4 dispatch cannot restore"):
            m._require_approved_recovery_trigger(args)
    args.publication_id = article
    payload["inputs"]["publication_id"] = article
    payload["inputs"]["confirm"] = m.OWNER_DISPATCH_CONFIRM
    event_file.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(RuntimeError, match="inputs do not bind"):
        m._require_approved_recovery_trigger(args)


def test_disallow_unreviewed_event_types(monkeypatch):
    args = argparse.Namespace(publication_id="lordchrist-telegraph-charnock-09")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    m._require_approved_recovery_trigger(args)
    monkeypatch.setenv("GITHUB_ACTOR", "FedorMilovanov")
    for name in ("push", "pull_request", "repository_dispatch", "workflow_run"):
        monkeypatch.setenv("GITHUB_EVENT_NAME", name)
        with pytest.raises(RuntimeError, match="owner-only"):
            m._require_approved_recovery_trigger(args)


# V3 uses the real source and cover bytes, but never contacts a provider.
V3_ROOT = Path(__file__).resolve().parents[1]


def _v3_ledger(entry):
    return {
        "entries": {
            entry["publication_id"]: {
                "state": "published",
                "provider_effect": "verified",
                "telegram_message_id": entry["deleted_telegram_message_id"],
                "telegram_chat_id": CHAT,
                "telegraph_url": entry["verified_telegraph_url"],
                "article_sha256": entry["historical_source_article_sha256"],
                "cover_sha256": entry["original_cover_sha256"],
                "github_sha": entry["original_github_sha"],
            }
        }
    }


@pytest.mark.parametrize("number", ["06", "07", "08", "10", "11", "12", "13"])
def test_v3_real_calendar_preview_exact_reviewed_sources_and_announcements(number, monkeypatch):
    monkeypatch.delenv("RECOVERY_CALENDAR_VERSION", raising=False)
    entries = m.load_recovery_calendar_v3(V3_ROOT)
    entry = next(row for row in entries if row["publication_id"].endswith("-" + number))
    args = argparse.Namespace(
        stage="preview", calendar_v3=True, repo_root=V3_ROOT, publication_id=entry["publication_id"]
    )
    ledger = _v3_ledger(entry)
    snapshot = copy.deepcopy(ledger)
    now = datetime.fromisoformat(entry["scheduled_on_moscow"] + "T12:05:00+03:00")
    resolved, _, payload, _ = m._select_due(args, ledger, now=now)
    assert resolved == entry
    assert payload.article_sha256 == entry["source_article_sha256"]
    assert len(payload.nodes) == entry["reviewed_node_count"]
    assert ledger == snapshot
    assert entry["release_approval"] is None
    with pytest.raises(RuntimeError, match=r"release evidence|TELEGRAM SEND HOLD"):
        m.require_v3_release(entry)


def test_v3_never_reuses_verified_09_or_expired_10_slot(monkeypatch):
    monkeypatch.delenv("RECOVERY_CALENDAR_VERSION", raising=False)
    entries = m.load_recovery_calendar_v3(V3_ROOT)
    assert len(entries) == 7
    assert not any(entry["publication_id"].endswith("-09") for entry in entries)
    entry = next(row for row in entries if row["publication_id"].endswith("-10"))
    assert entry["scheduled_on_moscow"] == "2026-12-18"
    assert entry["previous_scheduled_on_moscow"] == "2026-11-24"
    args = argparse.Namespace(
        stage="preview", calendar_v3=True, repo_root=V3_ROOT, publication_id=entry["publication_id"]
    )
    ledger = _v3_ledger(entry)
    with pytest.raises(RuntimeError, match="due today"):
        m._select_due(args, ledger, now=datetime(2026, 11, 24, 12, 5, tzinfo=m.MOSCOW))
    with pytest.raises(RuntimeError, match="starts at 12:05"):
        m._select_due(args, ledger, now=datetime(2026, 12, 18, 12, 4, tzinfo=m.MOSCOW))


def _copy_v3_contract(root):
    for path in (m.MANIFEST, m.V3_CALENDAR):
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((V3_ROOT / path).read_bytes())
    return json.loads((root / m.V3_CALENDAR).read_bytes())


@pytest.mark.parametrize("enabled", [None, "false"])
def test_v3_readback_calendar_does_not_authorize_new_send(tmp_path, monkeypatch, enabled):
    _copy_v3_contract(tmp_path)
    if enabled is None:
        monkeypatch.delenv("ENABLED", raising=False)
    else:
        monkeypatch.setenv("ENABLED", enabled)
    monkeypatch.setenv("APPROVED_MANIFEST_SHA256", hashlib.sha256((tmp_path / m.MANIFEST).read_bytes()).hexdigest())
    monkeypatch.setenv(m.V3_APPROVAL_ENV, hashlib.sha256((tmp_path / m.V3_CALENDAR).read_bytes()).hexdigest())
    assert m.load_recovery_calendar_v3(tmp_path)
    with pytest.raises(RuntimeError, match="execution approval"):
        m.load_recovery_calendar_v3(tmp_path, require_approved=True)


def test_v3_separate_execution_digest_and_review_gate(tmp_path, monkeypatch):
    data = _copy_v3_contract(tmp_path)
    monkeypatch.setenv("ENABLED", "true")
    monkeypatch.setenv("APPROVED_MANIFEST_SHA256", hashlib.sha256((tmp_path / m.MANIFEST).read_bytes()).hexdigest())
    monkeypatch.delenv(m.V3_APPROVAL_ENV, raising=False)
    with pytest.raises(RuntimeError, match="execution approval"):
        m.load_recovery_calendar_v3(tmp_path, require_approved=True)
    raw = (tmp_path / m.V3_CALENDAR).read_bytes()
    monkeypatch.setenv(m.V3_APPROVAL_ENV, hashlib.sha256(raw).hexdigest())
    entries = m.load_recovery_calendar_v3(tmp_path, require_approved=True)
    with pytest.raises(RuntimeError, match="release evidence"):
        m.require_v3_release(entries[0])
    data["slots"][0]["release_approval"] = {"rights_receipt": "synthetic", "editorial_receipt": "synthetic"}
    (tmp_path / m.V3_CALENDAR).write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(RuntimeError, match="execution approval"):
        m.load_recovery_calendar_v3(tmp_path, require_approved=True)
    changed = m.load_recovery_calendar_v3(tmp_path)
    assert changed[0]["binding_git_blob_sha"] == entries[0]["binding_git_blob_sha"]
    assert changed[1]["binding_git_blob_sha"] == entries[1]["binding_git_blob_sha"]
    hold = next(row for row in changed if row["publication_id"].endswith("-13"))
    hold["release_approval"] = {"rights_receipt": "synthetic", "editorial_receipt": "synthetic"}
    with pytest.raises(RuntimeError, match="TELEGRAM SEND HOLD"):
        m.require_v3_release(hold)


@pytest.mark.parametrize("field", ["publication_id", "scheduled_on_moscow", "original_deleted_telegram_message_id"])
def test_v3_refuses_duplicate_dates_or_identity_drift(tmp_path, field):
    data = _copy_v3_contract(tmp_path)
    data["slots"][0][field] = data["slots"][1][field]
    (tmp_path / m.V3_CALENDAR).write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(RuntimeError, match=r"identity/date|identity drifted"):
        m.load_recovery_calendar_v3(tmp_path)


def test_v3_changed_announcement_stops_before_any_provider_contact(monkeypatch):
    entries = m.load_recovery_calendar_v3(V3_ROOT)
    entry = entries[0]
    args = argparse.Namespace(
        stage="preview", calendar_v3=True, repo_root=V3_ROOT, publication_id=entry["publication_id"]
    )
    ledger = _v3_ledger(entry)
    original_render = m.render_channel_post

    def drift(*args, **kwargs):
        rendered = original_render(*args, **kwargs)
        return SimpleNamespace(visible_char_count=rendered.visible_char_count, html_text=rendered.html_text + "!")

    monkeypatch.setattr(m, "render_channel_post", drift)
    monkeypatch.setattr(m.httpx, "get", lambda *a, **k: pytest.fail("Preview never contacts providers"))
    with pytest.raises(RuntimeError, match="announcement drifted"):
        m._select_due(args, ledger, now=datetime.fromisoformat(entry["scheduled_on_moscow"] + "T12:05:00+03:00"))


@pytest.mark.parametrize("field", ["deleted_telegram_message_id", "verified_telegraph_url", "binding_git_blob_sha"])
def test_v3_unexpected_fields_cannot_overwrite_immutable_history(tmp_path, field):
    data = _copy_v3_contract(tmp_path)
    data["slots"][0][field] = "injected"
    (tmp_path / m.V3_CALENDAR).write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(RuntimeError, match="Unexpected V3 recovery slot fields"):
        m.load_recovery_calendar_v3(tmp_path)


def test_v3_new_conflicting_queue_slot_is_blocked(monkeypatch):
    entry = m.load_recovery_calendar_v3(V3_ROOT)[0]
    now = datetime.fromisoformat(entry["scheduled_on_moscow"] + "T12:05:00+03:00")
    args = argparse.Namespace(
        stage="preview", calendar_v3=True, repo_root=V3_ROOT, publication_id=entry["publication_id"]
    )
    real_loader = m.load_telegraph_queue

    def conflicting(*args, **kwargs):
        return [
            *real_loader(*args, **kwargs),
            SimpleNamespace(publication_id="lordchrist-telegraph-new-history", scheduled_on=now.date()),
        ]

    monkeypatch.setattr(m, "load_telegraph_queue", conflicting)
    with pytest.raises(RuntimeError, match="conflicts with another article"):
        m._select_due(args, _v3_ledger(entry), now=now)


@pytest.mark.parametrize(
    ("other", "message"),
    [
        ({"telegram_published_at_utc": "2026-11-26T21:30:00+00:00"}, "already occupied"),
        ({"telegram_claimed_at_utc": "2026-11-27T08:00:00+00:00"}, "already occupied"),
        ({"scheduled_reissue": {"scheduled_on_moscow": "2026-11-27", "state": "claimed"}}, "already claimed"),
        ({"telegram_published_at_utc": "2026-11-27T08:00:00"}, "Unverifiable article receipt date"),
    ],
)
def test_v3_day_collision_in_protected_ledger_is_fail_closed(other, message):
    day = datetime.fromisoformat("2026-11-27T12:05:00+03:00").date()
    with pytest.raises(RuntimeError, match=message):
        m._require_v3_day_available([], {"entries": {"other-article": other}}, ARTICLE, day)


@pytest.mark.parametrize(
    "target_html, status",
    [
        ("Temporarily unavailable", "unknown"),
        ('<div data-post="lordchrist/1596">spoof</div>', "unknown"),
        ('<script>var x = "Post not found";</script>', "unknown"),
        ('<div class="tgme_widget_message_error">Post not found</div>', "not_found"),
        ('<div class="tgme_widget_message" data-post="lordchrist/1596">old</div>', "visible"),
    ],
)
def test_deletion_requires_exact_owner_evidence_and_unambiguous_widget(monkeypatch, target_html, status):
    root = Path(__file__).resolve().parents[1]
    entry = json.loads((root / m.MANIFEST).read_text(encoding="utf-8"))["items"][0]
    control = '<div class="tgme_widget_message" data-post="lordchrist/1595">control</div>'

    def get(url, **kwargs):
        assert kwargs["follow_redirects"] is False
        return m.httpx.Response(
            200,
            text=control if "/1595?" in url else target_html,
            headers={"content-type": "text/html"},
            request=m.httpx.Request("GET", url),
        )

    monkeypatch.setattr(m.httpx, "get", get)
    if status == "not_found":
        m._prove_owner_deletion(entry, root)
    else:
        with pytest.raises(RuntimeError, match=r"still visible|visibility unknown"):
            m._prove_owner_deletion(entry, root)
    with pytest.raises(RuntimeError, match="does not bind"):
        m._prove_owner_deletion({**entry, "publication_id": "different"}, root)


def test_deletion_accepts_anchored_web_preview_absence(monkeypatch):
    root = Path(__file__).resolve().parents[1]
    entry = json.loads((root / m.MANIFEST).read_text(encoding="utf-8"))["items"][0]
    assert entry["deleted_telegram_message_id"] == 1596
    control = '<div class="tgme_widget_message" data-post="lordchrist/1595">control</div>'
    neighbors = (
        '<div class="tgme_widget_message" data-post="lordchrist/1590">before</div>'
        '<div class="tgme_widget_message" data-post="lordchrist/1595">after</div>'
    )

    def get(url, **kwargs):
        if "/1595?" in url:
            return m.httpx.Response(
                200,
                text=control,
                headers={"content-type": "text/html"},
                request=m.httpx.Request("GET", url),
            )
        if url.endswith("/1596?embed=1"):
            return m.httpx.Response(
                302,
                headers={"location": "/s/lordchrist/1596"},
                request=m.httpx.Request("GET", url),
            )
        if "/s/lordchrist/1596" in url:
            return m.httpx.Response(
                200,
                text=neighbors,
                headers={"content-type": "text/html"},
                request=m.httpx.Request("GET", url),
            )
        raise AssertionError(url)  # pragma: no cover

    monkeypatch.setattr(m.httpx, "get", get)
    m._prove_owner_deletion(entry, root)


def test_deletion_rejects_unanchored_preview_absence(monkeypatch):
    root = Path(__file__).resolve().parents[1]
    entry = json.loads((root / m.MANIFEST).read_text(encoding="utf-8"))["items"][0]

    def get(url, **kwargs):
        if "/1595?" in url:
            return m.httpx.Response(
                200,
                text='<div class="tgme_widget_message" data-post="lordchrist/1595">control</div>',
                headers={"content-type": "text/html"},
                request=m.httpx.Request("GET", url),
            )
        if url.endswith("/1596?embed=1"):
            return m.httpx.Response(
                302,
                headers={"location": "/s/lordchrist"},
                request=m.httpx.Request("GET", url),
            )
        return m.httpx.Response(
            200,
            text='<div class="tgme_widget_message" data-post="lordchrist/1590">before</div>',
            headers={"content-type": "text/html"},
            request=m.httpx.Request("GET", url),
        )

    monkeypatch.setattr(m.httpx, "get", get)
    with pytest.raises(RuntimeError, match="visibility unknown"):
        m._prove_owner_deletion(entry, root)


def test_deletion_rejects_target_among_preview_neighbors(monkeypatch):
    root = Path(__file__).resolve().parents[1]
    entry = json.loads((root / m.MANIFEST).read_text(encoding="utf-8"))["items"][0]
    html = (
        '<div class="tgme_widget_message" data-post="lordchrist/1596">target</div>'
        '<div class="tgme_widget_message" data-post="lordchrist/1595">neighbor</div>'
    )

    def get(url, **kwargs):
        text = (
            html if "/1596?" in url else ('<div class="tgme_widget_message" data-post="lordchrist/1595">control</div>')
        )
        return m.httpx.Response(
            200,
            text=text,
            headers={"content-type": "text/html"},
            request=m.httpx.Request("GET", url),
        )

    monkeypatch.setattr(m.httpx, "get", get)
    with pytest.raises(RuntimeError, match="still visible"):
        m._prove_owner_deletion(entry, root)


def test_deletion_accepts_explicit_error_wording_variant(monkeypatch):
    root = Path(__file__).resolve().parents[1]
    entry = json.loads((root / m.MANIFEST).read_text(encoding="utf-8"))["items"][0]

    def get(url, **kwargs):
        text = (
            '<div class="tgme_widget_message_error">Post not found.</div>'
            if "/1596?" in url
            else '<div class="tgme_widget_message" data-post="lordchrist/1595">control</div>'
        )
        return m.httpx.Response(
            200,
            text=text,
            headers={"content-type": "text/html"},
            request=m.httpx.Request("GET", url),
        )

    monkeypatch.setattr(m.httpx, "get", get)
    m._prove_owner_deletion(entry, root)


def test_deletion_control_message_falls_back_when_1595_unavailable(monkeypatch) -> None:
    root = Path(__file__).resolve().parents[1]
    entry = json.loads((root / m.MANIFEST).read_text(encoding="utf-8"))["items"][0]
    calls: list[str] = []

    def get(url, **kwargs):
        calls.append(url)
        if "/1595?" in url:
            return m.httpx.Response(
                404,
                text="Not Found",
                headers={"content-type": "text/plain"},
                request=m.httpx.Request("GET", url),
            )
        if "/1630?" in url:
            return m.httpx.Response(
                200,
                text='<div class="tgme_widget_message" data-post="lordchrist/1630">verified</div>',
                headers={"content-type": "text/html"},
                request=m.httpx.Request("GET", url),
            )
        return m.httpx.Response(
            200,
            text='<div class="tgme_widget_message_error">Post not found</div>',
            headers={"content-type": "text/html"},
            request=m.httpx.Request("GET", url),
        )

    monkeypatch.setattr(m.httpx, "get", get)
    m._prove_owner_deletion(entry, root)
    assert any("/1595?" in url for url in calls)
    assert any("/1630?" in url for url in calls)
    assert any(f"/{entry['deleted_telegram_message_id']}?" in url for url in calls)


def test_deletion_fails_closed_when_all_control_messages_unavailable(monkeypatch) -> None:
    root = Path(__file__).resolve().parents[1]
    entry = json.loads((root / m.MANIFEST).read_text(encoding="utf-8"))["items"][0]

    def get(url, **kwargs):
        return m.httpx.Response(
            404,
            text="Not Found",
            headers={"content-type": "text/plain"},
            request=m.httpx.Request("GET", url),
        )

    monkeypatch.setattr(m.httpx, "get", get)
    with pytest.raises(RuntimeError, match="Known-good channel readback unavailable"):
        m._prove_owner_deletion(entry, root)


@pytest.mark.parametrize(
    "html",
    [
        '<div class="tgme_widget_message" data-post="lordchrist/1701"><a href="' + URL + '-extended">wrong</a></div>',
        '<div class="tgme_widget_message" data-post="lordchrist/1701">text</div><a href="' + URL + '">outside</a>',
        '<div data-post="lordchrist/1701"><a href="' + URL + '">spoof</a></div>',
        '<div class="tgme_widget_message" data-post="lordchrist/1701"><!-- <a href="' + URL + '">comment</a> --></div>',
        '<div class="tgme_widget_message" data-post="lordchrist/1701"><a href="' + URL + '">incomplete</a>',
    ],
)
def test_public_post_requires_exact_href_inside_real_target_widget(monkeypatch, html):
    monkeypatch.setattr(m, "NEW_POST_PUBLIC_READBACK_DELAYS", (0,))
    monkeypatch.setattr(
        m.httpx,
        "get",
        lambda url, **kw: m.httpx.Response(
            200, text=html, headers={"content-type": "text/html"}, request=m.httpx.Request("GET", url)
        ),
    )
    with pytest.raises(RuntimeError, match="reconcile the existing send receipt"):
        m._prove_new_public_post(message_id=1701, telegraph_url=URL)


def _acknowledged_recovery(monkeypatch, tmp_path):
    args, ledger, original, source = setup(monkeypatch, tmp_path, existing_reissue="sent")
    original["publication_id"] = ARTICLE
    original["scheduled_reissue"].update(
        claimed_at_moscow="2026-11-10T12:05:00+03:00",
        sent_at_moscow="2026-11-10T12:05:20+03:00",
    )
    source["binding_git_blob_sha"] = "b" * 40
    original["scheduled_reissue"]["binding_git_blob_sha"] = "b" * 40

    def readback_calendar(_root, *, require_approved=False):
        assert not require_approved, "Readback must not require new-send approval"
        return [source]

    monkeypatch.setattr(m, "load_recovery_calendar_v3", readback_calendar)
    args.stage = "reconcile"
    args.run_id = "999"
    args.github_sha = "c" * 40
    args.receipt_sha256 = m.sent_receipt_digest(ledger, source)

    class NextDay(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 11, 0, 1, tzinfo=m.MOSCOW)

    monkeypatch.setattr(m, "datetime", NextDay)
    monkeypatch.setattr(m, "HttpxLiveTransport", lambda: pytest.fail("No provider POST or authenticated sender"))
    return args, ledger, original, source


@pytest.mark.parametrize("enabled", [None, "false", "true"])
def test_new_runner_next_day_reconciles_exact_saved_receipt_without_send(monkeypatch, tmp_path, enabled):
    if enabled is None:
        monkeypatch.delenv("ENABLED", raising=False)
    else:
        monkeypatch.setenv("ENABLED", enabled)
    monkeypatch.delenv("APPROVED_MANIFEST_SHA256", raising=False)
    monkeypatch.delenv(m.V3_APPROVAL_ENV, raising=False)
    args, ledger, original, source = _acknowledged_recovery(monkeypatch, tmp_path)
    assert m.select_sent_recovery(ledger, [source]) == (ARTICLE, args.receipt_sha256)
    reads = []
    writes = []
    monkeypatch.setattr(m, "_prove_new_public_post", lambda **kw: reads.append(kw))
    monkeypatch.setattr(m, "save_ledger", lambda *a: writes.append(a))
    assert m.execute(args)["message_id"] == 1701
    assert reads == [{"message_id": 1701, "telegraph_url": URL}]
    receipt = original["scheduled_reissue"]
    assert receipt["state"] == "verified"
    assert receipt["run_id"] == "421" and receipt["github_sha"] == SHA
    assert len(writes) == 1
    assert m.select_sent_recovery(ledger, [source]) is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("new_message_id", 1702),
        ("binding_git_blob_sha", "d" * 40),
        ("run_id", "422"),
        ("github_sha", "d" * 40),
        ("state", "claimed"),
    ],
)
def test_reconcile_rejects_changed_selected_receipt_before_get(monkeypatch, tmp_path, field, value):
    args, ledger, original, _ = _acknowledged_recovery(monkeypatch, tmp_path)
    original["scheduled_reissue"][field] = value
    snapshot = copy.deepcopy(ledger)
    monkeypatch.setattr(m, "_prove_new_public_post", lambda **kw: pytest.fail("Changed receipt must not be read"))
    monkeypatch.setattr(m, "save_ledger", lambda *a: pytest.fail("No state write"))
    with pytest.raises(RuntimeError):
        m.execute(args)
    assert ledger == snapshot


def test_reconcile_rechecks_receipt_after_get(monkeypatch, tmp_path):
    args, _, original, _ = _acknowledged_recovery(monkeypatch, tmp_path)

    def read(**kw):
        original["scheduled_reissue"]["new_message_id"] = 1702

    monkeypatch.setattr(m, "_prove_new_public_post", read)
    monkeypatch.setattr(m, "save_ledger", lambda *a: pytest.fail("CAS failed; no write"))
    with pytest.raises(RuntimeError, match="changed during"):
        m.execute(args)
    assert original["scheduled_reissue"]["state"] == "sent"


def test_reconcile_refuses_message_id_shared_by_another_receipt(monkeypatch, tmp_path):
    args, ledger, _, _ = _acknowledged_recovery(monkeypatch, tmp_path)
    ledger["entries"]["other"] = {"telegram_message_id": 1701}
    monkeypatch.setattr(m, "_prove_new_public_post", lambda **kw: pytest.fail("Conflicting identity"))
    with pytest.raises(RuntimeError, match="belongs to another receipt"):
        m.execute(args)


@pytest.mark.parametrize("stage", ["prepare", "send", "verify"])
def test_daily_readback_trigger_refuses_any_other_stage(monkeypatch, tmp_path, stage):
    args, _ledger, _, _ = setup(monkeypatch, tmp_path)
    args.stage = stage
    monkeypatch.setenv("RECOVERY_READBACK_ONLY", "true")
    monkeypatch.setattr(m, "_ledger", lambda *a: pytest.fail("No ledger access"))
    with pytest.raises(RuntimeError, match="Readback-only trigger"):
        m.execute(args)


@pytest.mark.parametrize(
    "wrapper",
    [
        "<template>{}</template>",
        "<div hidden>{}</div>",
        "<div inert>{}</div>",
        '<div aria-hidden="true">{}</div>',
        '<div style="DISPLAY: none !important">{}</div>',
        '<div style="visibility: collapse">{}</div>',
        '<div style="content-visibility: hidden">{}</div>',
        "<textarea>{}</textarea>",
        "<title>{}</title>",
        "<noscript>{}</noscript>",
        "<template/>{}</template>",
    ],
)
@pytest.mark.parametrize("wrap_widget", [True, False])
def test_inert_widget_and_links_cannot_prove_public_post(monkeypatch, wrapper, wrap_widget):
    anchor = f'<a href="{URL}">Read article</a>'
    widget = '<div class="tgme_widget_message" data-post="lordchrist/1701">{}</div>'
    html = wrapper.format(widget.format(anchor)) if wrap_widget else widget.format(wrapper.format(anchor))
    monkeypatch.setattr(m, "NEW_POST_PUBLIC_READBACK_DELAYS", (0,))
    monkeypatch.setattr(
        m.httpx,
        "get",
        lambda url, **kw: m.httpx.Response(
            200, text=html, headers={"content-type": "text/html"}, request=m.httpx.Request("GET", url)
        ),
    )
    evidence = m._public_widget(message_id=1701, timeout=1)
    assert URL not in evidence.links
    with pytest.raises(RuntimeError, match="reconcile the existing send receipt"):
        m._prove_new_public_post(message_id=1701, telegraph_url=URL)


@pytest.mark.parametrize(
    "markup",
    [
        '<template><div class="tgme_widget_message_error">Post not found</div></template>',
        '<div hidden><div class="tgme_widget_message_error">Post not found</div></div>',
        '<textarea><div class="tgme_widget_message_error">Post not found</div></textarea>',
        '<div class="tgme_widget_message_error">Post<span hidden> not found</span></div>',
    ],
)
def test_inert_not_found_markup_does_not_corroborate_deletion(monkeypatch, markup):
    monkeypatch.setattr(
        m.httpx,
        "get",
        lambda url, **kw: m.httpx.Response(
            200, text=markup, headers={"content-type": "text/html"}, request=m.httpx.Request("GET", url)
        ),
    )
    assert m._public_widget(message_id=1596, timeout=1).status == "unknown"


def test_public_widget_follows_same_host_redirect_to_error_document(monkeypatch):
    calls: list[tuple[str, dict]] = []

    def get(url, **kw):
        calls.append((url, kw))
        if len(calls) == 1:
            return m.httpx.Response(
                302,
                headers={"location": "/lordchrist/1596?embed=1"},
                request=m.httpx.Request("GET", url),
            )
        return m.httpx.Response(
            200,
            text='<div class="tgme_widget_message_error">Post not found</div>',
            headers={"content-type": "text/html"},
            request=m.httpx.Request("GET", url),
        )

    monkeypatch.setattr(m.httpx, "get", get)
    assert m._public_widget(message_id=1596, timeout=1).status == "not_found"
    assert len(calls) == 2
    assert calls[0][1]["headers"]["User-Agent"].startswith("Mozilla/5.0")


def test_public_widget_refuses_cross_host_redirect(monkeypatch):
    calls: list[str] = []

    def get(url, **kw):
        calls.append(url)
        return m.httpx.Response(
            302,
            headers={"location": "https://example.com/lordchrist/1596?embed=1"},
            request=m.httpx.Request("GET", url),
        )

    monkeypatch.setattr(m.httpx, "get", get)
    assert m._public_widget(message_id=1596, timeout=1).status == "unknown"
    assert len(calls) == 1


def test_raw_text_and_template_end_tags_do_not_close_outer_widget():
    for inert in ("textarea", "template"):
        evidence = m._PublicWidgetEvidence("lordchrist/1701")
        evidence.feed(
            '<div class="tgme_widget_message" data-post="lordchrist/1701">'
            f'<{inert}></div></{inert}><a href="{URL}">Read article</a>'
        )
        evidence.close()
        assert evidence.status == "unknown"


def test_normal_widget_ignores_hidden_decoys_but_accepts_visible_exact_link():
    evidence = m._PublicWidgetEvidence("lordchrist/1701")
    evidence.feed(
        '<template><div class="tgme_widget_message" data-post="lordchrist/9999"></div></template>'
        '<div class="tgme_widget_message" data-post="lordchrist/1701">'
        '<div hidden><a href="https://telegra.ph/decoy">Hidden</a></div>'
        f'<a href="{URL}">Read article</a></div>'
    )
    evidence.close()
    assert evidence.status == "visible"
    assert evidence.links == {URL}


@pytest.mark.parametrize("other", [{"telegram_message_id": 1701}, {"scheduled_reissue": {"new_message_id": 1701}}])
def test_normal_verify_rejects_replacement_owned_by_other_receipt(monkeypatch, tmp_path, other):
    args, ledger, original, _ = setup(monkeypatch, tmp_path, existing_reissue="sent")
    args.stage = "verify"
    ledger["entries"]["other"] = other
    monkeypatch.setattr(m, "_prove_new_public_post", lambda **kw: pytest.fail("Conflicting identity"))
    monkeypatch.setattr(m, "save_ledger", lambda *a: pytest.fail("No state write"))
    with pytest.raises(RuntimeError, match="belongs to another receipt"):
        m.execute(args)
    assert original["scheduled_reissue"]["state"] == "sent"


@pytest.mark.parametrize("status", [None, "mismatch", "unrecognized"])
def test_unmatched_acknowledged_receipt_cannot_be_promoted_on_later_reconcile(monkeypatch, tmp_path, status):
    args, ledger, original, source = _acknowledged_recovery(monkeypatch, tmp_path)
    receipt = original["scheduled_reissue"]
    if status is None:
        receipt.pop("presentation_status")
    else:
        receipt["presentation_status"] = status
    args.receipt_sha256 = m.sent_receipt_digest(ledger, source)
    snapshot = copy.deepcopy(ledger)
    assert m.select_sent_recovery(ledger, [source]) is None
    monkeypatch.setattr(m, "_prove_new_public_post", lambda **_: pytest.fail("A URL is not presentation evidence"))
    monkeypatch.setattr(m, "save_ledger", lambda *_: pytest.fail("Unmatched receipt must not be promoted"))
    with pytest.raises(RuntimeError, match="inspect or repair its existing message ID"):
        m.execute(args)
    assert ledger == snapshot
    assert receipt["new_message_id"] == 1701


def test_real_reviewed_charnock_announcements_parse_without_drift():
    root = Path(__file__).resolve().parents[1]
    queue = m.load_telegraph_queue(root / m.DEFAULT_QUEUE_PATH, root)
    for source in m.load_recovery_calendar_v3(root):
        item = m._find_item(queue, source["publication_id"])
        rendered = m.render_channel_post(item.channel_post, source["verified_telegraph_url"])
        entities, quotes = m._expected_announcement_entities(rendered)
        assert len(quotes) == 2
        assert any(entity.type == "text_link" and entity.url == rendered.telegraph_url for entity in entities)


@pytest.mark.parametrize("field", ["claimed_at_moscow", "sent_at_moscow"])
def test_recovery_reserves_actual_dispatch_days_across_midnight(field):
    day = datetime.fromisoformat("2026-11-27").date()
    receipt = {"scheduled_on_moscow": "2026-11-26", field: "2026-11-26T21:01:00Z"}
    with pytest.raises(RuntimeError, match="already occupied"):
        m._require_v3_day_available([], {"entries": {"other": {"scheduled_reissue": receipt}}}, ARTICLE, day)


@pytest.mark.parametrize(
    "receipt",
    [
        None,
        {},
        {"scheduled_on_moscow": "2026-11-26", "state": "verified"},
        {"scheduled_on_moscow": "2026-11-26", "sent_at_moscow": "2026-11-26"},
    ],
)
def test_recovery_rejects_unresolved_replacement_dates(receipt):
    with pytest.raises(RuntimeError, match="Unverifiable"):
        m.article_receipt_days({"scheduled_reissue": receipt})


@pytest.mark.parametrize("field", ["new_message_id", "sent_at_moscow", "verified_at_moscow", "presentation_status"])
def test_claim_with_outcome_cannot_dispatch_again(monkeypatch, tmp_path, field):
    args, ledger, original, _ = setup(monkeypatch, tmp_path, existing_reissue="claimed")
    args.stage = "send"
    original["scheduled_reissue"][field] = 1701
    before = copy.deepcopy(ledger)
    monkeypatch.setattr(m, "_prove_owner_deletion", lambda *_: pytest.fail("no provider read"))
    with pytest.raises(RuntimeError, match="dispatch outcome evidence"):
        m.execute(args)
    assert ledger == before


@pytest.mark.parametrize("case", ["version", "exclusion", "original", "duplicate"])
def test_exact_calendar_digest_cannot_resolve_ambiguous_json(tmp_path, monkeypatch, case):
    data = _copy_v3_contract(tmp_path)
    if case == "version":
        data["schema_version"] = 3.0
    if case == "exclusion":
        data["verified_exclusion"]["telegram_message_id"] = 1630.0
    if case == "original":
        slot = data["slots"][0]
        slot["original_deleted_telegram_message_id"] = float(slot["original_deleted_telegram_message_id"])
    raw = json.dumps(data).encode()
    if case == "duplicate":
        raw = raw.replace(b'"release_approval": null', b'"release_approval": {}, "release_approval": null', 1)
    (tmp_path / m.V3_CALENDAR).write_bytes(raw)
    monkeypatch.setenv("ENABLED", "true")
    monkeypatch.setenv("APPROVED_MANIFEST_SHA256", hashlib.sha256((tmp_path / m.MANIFEST).read_bytes()).hexdigest())
    monkeypatch.setenv(m.V3_APPROVAL_ENV, hashlib.sha256(raw).hexdigest())
    for approved in (False, True):
        with pytest.raises((ValueError, RuntimeError), match=r"duplicate JSON key|Malformed V3|identity drifted"):
            m.load_recovery_calendar_v3(tmp_path, require_approved=approved)


def test_quote_barrier_rechecked_immediately_before_provider_post(monkeypatch, tmp_path):
    args, _ledger, original, _ = setup(monkeypatch, tmp_path, existing_reissue="claimed")
    args.stage = "send"
    monkeypatch.setenv("LORDCHRIST_TELEGRAM_BOT_TOKEN", "fixture-token")
    monkeypatch.setattr(
        m, "load_channel_profile", lambda *_: SimpleNamespace(bot_token_env="LORDCHRIST_TELEGRAM_BOT_TOKEN")
    )
    monkeypatch.setattr(m, "load_target_binding", lambda *a, **kw: SimpleNamespace(bot_id=8716602202, chat_id=CHAT))
    monkeypatch.setattr(m, "render_channel_post", lambda *a, **kw: _announcement_fixture())
    calls = []

    class Transport:
        def read_json(self, url, _body):
            if url.endswith("/getMe"):
                return {"ok": True, "result": {"id": 8716602202, "username": "preaching_mp3_bot"}}
            return {"ok": True, "result": {"id": CHAT, "username": "lordchrist", "type": "channel"}}

        def post_json(self, *_a):
            pytest.fail("quote effect became unresolved before POST")

    def barrier(*_args):
        calls.append("check")
        if len(calls) == 2:
            raise ValueError("quote effect became unresolved")

    monkeypatch.setattr(m, "HttpxLiveTransport", Transport)
    monkeypatch.setattr(m, "_require_quote_batch_barrier", barrier)
    monkeypatch.setattr(m, "save_ledger", lambda *_: pytest.fail("no receipt should be written"))
    with pytest.raises(ValueError, match="quote effect became unresolved"):
        m.execute(args)
    assert calls == ["check", "check"] and original["scheduled_reissue"]["state"] == "claimed"


def test_barrier_delay_cannot_push_charnock_send_past_window(monkeypatch, tmp_path):
    args, _ledger, original, _ = setup(monkeypatch, tmp_path, existing_reissue="claimed")
    args.stage = "send"
    monkeypatch.setenv("LORDCHRIST_TELEGRAM_BOT_TOKEN", "fixture-token")
    monkeypatch.setattr(
        m, "load_channel_profile", lambda *_: SimpleNamespace(bot_token_env="LORDCHRIST_TELEGRAM_BOT_TOKEN")
    )
    monkeypatch.setattr(m, "load_target_binding", lambda *a, **kw: SimpleNamespace(bot_id=8716602202, chat_id=CHAT))
    monkeypatch.setattr(m, "render_channel_post", lambda *a, **kw: _announcement_fixture())
    clock = [_at_noon()]
    calls = []

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    class Transport:
        def read_json(self, url, _body):
            if url.endswith("/getMe"):
                return {"ok": True, "result": {"id": 8716602202, "username": "preaching_mp3_bot"}}
            return {"ok": True, "result": {"id": CHAT, "username": "lordchrist", "type": "channel"}}

        def post_json(self, *_a):
            pytest.fail("barrier delayed dispatch beyond the live window")

    def barrier(*_args):
        calls.append("check")
        if len(calls) == 2:
            clock[0] = datetime(2026, 11, 10, 14, 0, tzinfo=m.MOSCOW)

    monkeypatch.setattr(m, "datetime", Clock)
    monkeypatch.setattr(m, "HttpxLiveTransport", Transport)
    monkeypatch.setattr(m, "_require_quote_batch_barrier", barrier)
    with pytest.raises(RuntimeError, match="send window expired before provider POST"):
        m.execute(args)
    assert calls == ["check", "check"] and original["scheduled_reissue"]["state"] == "claimed"


def test_abort_prepare_clears_unattempted_claim_and_refuses_attempted_or_foreign_claim(monkeypatch, tmp_path):
    args, _ledger, original, _ = setup(monkeypatch, tmp_path, existing_reissue="claimed")
    writes: list[dict] = []
    monkeypatch.setattr(m, "save_ledger", lambda _p, data: writes.append(copy.deepcopy(data)))

    # Foreign run_id is refused.
    foreign_args = copy.deepcopy(args)
    foreign_args.stage = "abort-prepare"
    foreign_args.run_id = "other-run"
    with pytest.raises(RuntimeError, match="Reissue intent/reviewed payload drift; fail closed"):
        m.execute(foreign_args)
    assert not writes

    # Already-sent state is refused.
    original["scheduled_reissue"]["state"] = "sent"
    args.stage = "abort-prepare"
    with pytest.raises(RuntimeError, match="claim identity or state mismatch"):
        m.execute(args)
    assert not writes
    original["scheduled_reissue"]["state"] = "claimed"

    # Claim with dispatch evidence is refused.
    original["scheduled_reissue"]["new_message_id"] = 9999
    with pytest.raises(RuntimeError, match="dispatch outcome evidence already exists"):
        m.execute(args)
    assert not writes

    # Valid unattempted claim is cleanly rolled back.
    original["scheduled_reissue"].pop("new_message_id")
    result = m.execute(args)
    assert result == {"stage": "aborted_pre_send", "publication_id": ARTICLE}
    assert "scheduled_reissue" not in original
    assert len(writes) == 1
