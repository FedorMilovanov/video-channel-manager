"""Regression proof for durable claim -> provider -> durable receipt ordering."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any
from collections.abc import Mapping

import pytest

from video_channel_manager import lordchrist_telegraph_staged as staged
from video_channel_manager.lordchrist_telegraph_publisher import JPEG_MAGIC, save_ledger

ROOT = Path(__file__).resolve().parents[1]
PUB_ID = "lordchrist-telegraph-charnock-05"
MEDIA = "https://raw.githubusercontent.com/FedorMilovanov/video-channel-manager/" + "a" * 40


class FakeTransport:
    def __init__(
        self, *, page_error: bool = False, telegram_error: bool = False, content_too_big: bool = False
    ) -> None:
        self.page_error = page_error
        self.telegram_error = telegram_error
        self.content_too_big = content_too_big
        self.pages = 0
        self.messages = 0

    def get_status(self, url: str) -> tuple[int, bytes]:
        if url.endswith(".jpg"):
            return 200, JPEG_MAGIC + b"JFIF"
        return 200, b"<html>Telegraph</html>"

    def post_multipart(self, url: str, fields: Mapping[str, bytes]) -> dict[str, Any]:
        _ = fields
        if url.endswith("/getAccountInfo"):
            return {"ok": True, "result": {"short_name": "lordchrist"}}
        if url.endswith("/createPage"):
            self.pages += 1
            if self.page_error:
                raise RuntimeError("ambiguous timeout after Telegraph page mutation")
            if self.content_too_big:
                return {"ok": False, "error": "CONTENT_TOO_BIG"}
            return {
                "ok": True,
                "result": {"url": "https://telegra.ph/Verified-Charnock-05", "path": "Verified-Charnock-05"},
            }
        raise AssertionError(f"Unexpected Telegraph mutation: {url}")

    def read_json(self, url: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        return self.post_json(url, payload)

    def post_json(self, url: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        _ = payload
        if url.endswith("/getMe"):
            return {"ok": True, "result": {"id": 8716602202}}
        if url.endswith("/getChat"):
            return {"ok": True, "result": {"id": -1001295216957}}
        if url.endswith("/sendMessage"):
            self.messages += 1
            if self.telegram_error:
                raise RuntimeError("ambiguous timeout after Telegram send mutation")
            return {
                "ok": True,
                "result": {
                    "message_id": 1777,
                    "chat": {"id": -1001295216957},
                    "link_preview_options": {"prefer_large_media": True},
                },
            }
        raise AssertionError(f"Unexpected Telegram mutation: {url}")


@pytest.fixture
def execution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> argparse.Namespace:
    ledger_path = tmp_path / "ledger.json"
    save_ledger(
        ledger_path,
        {
            "schema_name": "video-channel-manager.lordchrist-telegraph-ledger",
            "schema_version": 1,
            "project_key": "lord-god-strength",
            "entries": {},
        },
    )
    monkeypatch.setenv("GITHUB_REPOSITORY", "FedorMilovanov/video-channel-manager")
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    monkeypatch.setenv("GITHUB_RUN_ID", "123456789")
    monkeypatch.setenv("GITHUB_SHA", "a" * 40)
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    return argparse.Namespace(
        stage="prepare-page",
        publication_id=PUB_ID,
        media_base_url=MEDIA,
        repo_root=ROOT,
        queue=staged.DEFAULT_QUEUE_PATH,
        ledger=ledger_path,
        run_id="123456789",
        run_attempt=1,
        github_sha="a" * 40,
    )


def _state(args: argparse.Namespace) -> dict[str, Any]:
    return json.loads(args.ledger.read_text(encoding="utf-8"))["entries"][PUB_ID]


def test_exact_reconciled_jude_claim_is_provider_inert_and_cannot_be_replayed(
    execution: argparse.Namespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    execution.publication_id = staged.JUDE_PUBLICATION_ID
    monkeypatch.setattr(staged, "HttpxLiveTransport", lambda: pytest.fail("Prepare must never reach a provider"))
    result = staged.execute(execution)
    assert result["state"] == "page_dispatch_claimed"
    ledger = json.loads(execution.ledger.read_text(encoding="utf-8"))
    entry = ledger["entries"][staged.JUDE_PUBLICATION_ID]
    assert entry["provider_effect"] == "unknown_until_reconciled"
    assert entry["run_id"] == execution.run_id
    assert entry["github_sha"] == execution.github_sha
    assert entry["article_sha256"].startswith("sha256:")
    assert entry["cover_sha256"].startswith("sha256:")
    before = execution.ledger.read_bytes()
    with pytest.raises(RuntimeError, match="already exists in durable state"):
        staged.execute(execution)
    assert execution.ledger.read_bytes() == before


@pytest.mark.parametrize(
    ("stage", "existing_state"),
    [
        ("send-page", "page_dispatch_claimed"),
        ("prepare-telegram", "page_published"),
        ("send-telegram", "telegram_dispatch_claimed"),
    ],
)
def test_reconciled_jude_rejects_unverified_or_incomplete_claims(
    execution: argparse.Namespace,
    monkeypatch: pytest.MonkeyPatch,
    stage: str,
    existing_state: str,
) -> None:
    execution.stage = stage
    execution.publication_id = staged.JUDE_PUBLICATION_ID
    ledger = json.loads(execution.ledger.read_text(encoding="utf-8"))
    ledger["entries"][execution.publication_id] = {
        "publication_id": execution.publication_id,
        "state": existing_state,
        "run_id": execution.run_id,
        "run_attempt": 1,
        "github_sha": execution.github_sha,
        "provider_effect": "unknown_until_reconciled",
    }
    save_ledger(execution.ledger, ledger)
    before = execution.ledger.read_bytes()
    monkeypatch.setattr(staged, "HttpxLiveTransport", lambda: pytest.fail("Unverified claim must not reach provider"))
    with pytest.raises(RuntimeError, match="Article or cover changed after durable intent"):
        staged.execute(execution)
    assert execution.ledger.read_bytes() == before


@pytest.mark.parametrize("stage", ["prepare-page", "send-page", "prepare-telegram", "send-telegram"])
def test_renaming_exact_jude_article_cannot_bypass_staged_hold(
    execution: argparse.Namespace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, stage: str
) -> None:
    queue = json.loads((ROOT / execution.queue).read_text(encoding="utf-8"))
    item = next(item for item in queue["items"] if item["publication_id"] == staged.JUDE_PUBLICATION_ID)
    assert item["article"]["git_blob_sha"] == staged.JUDE_ARTICLE_GIT_BLOB
    item["publication_id"] = "lordchrist-renamed-jude-test"
    queue_path = tmp_path / "renamed-queue.json"
    queue_path.write_text(json.dumps(queue, ensure_ascii=False), encoding="utf-8")
    execution.queue = queue_path
    execution.publication_id = item["publication_id"]
    execution.stage = stage
    before = execution.ledger.read_bytes()
    monkeypatch.setattr(staged, "build_telegraph_payload", lambda *a, **kw: pytest.fail("Held blob must not render"))
    monkeypatch.setattr(staged, "HttpxLiveTransport", lambda: pytest.fail("Hold must stop before provider access"))
    with pytest.raises(RuntimeError, match="Jude article identity is immutable"):
        staged.execute(execution)
    assert execution.ledger.read_bytes() == before


@pytest.mark.parametrize("stage", ["prepare-page", "send-page", "prepare-telegram", "send-telegram"])
@pytest.mark.parametrize(
    "publication_id",
    ["lordchrist-telegraph-history-reformation-1517-01", "lordchrist-telegraph-charnock-history-02"],
)
def test_reformation_retired_ids_cannot_enter_any_stage(
    execution: argparse.Namespace, monkeypatch: pytest.MonkeyPatch, stage: str, publication_id: str
) -> None:
    execution.stage = stage
    execution.publication_id = publication_id
    before = execution.ledger.read_bytes()
    monkeypatch.setattr(staged, "_ledger", lambda *_: pytest.fail("Retired ID must not access the ledger"))
    monkeypatch.setattr(staged, "HttpxLiveTransport", lambda: pytest.fail("Retired ID must not access providers"))
    with pytest.raises(RuntimeError, match="staged replay prohibited"):
        staged.execute(execution)
    assert execution.ledger.read_bytes() == before


@pytest.mark.parametrize("stage", ["prepare-page", "send-page", "prepare-telegram", "send-telegram"])
def test_renaming_exact_reformation_queue_article_cannot_bypass_no_replay(
    execution: argparse.Namespace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, stage: str
) -> None:
    queue = json.loads((ROOT / execution.queue).read_text(encoding="utf-8"))
    item = next(item for item in queue["items"] if item["publication_id"] == "lordchrist-telegraph-charnock-history-02")
    assert item["article"]["git_blob_sha"] in staged.REFORMATION_RETIRED_BLOBS
    item["publication_id"] = "lordchrist-renamed-reformation-test"
    queue_path = tmp_path / "renamed-queue.json"
    queue_path.write_text(json.dumps(queue, ensure_ascii=False), encoding="utf-8")
    execution.queue = queue_path
    execution.publication_id = item["publication_id"]
    execution.stage = stage
    before = execution.ledger.read_bytes()
    monkeypatch.setattr(staged, "build_telegraph_payload", lambda *a, **kw: pytest.fail("Retired blob must not render"))
    monkeypatch.setattr(staged, "HttpxLiveTransport", lambda: pytest.fail("Retired blob must not access providers"))
    with pytest.raises(RuntimeError, match="staged replay prohibited"):
        staged.execute(execution)
    assert execution.ledger.read_bytes() == before


def test_jude_hold_matches_readonly_planner_and_account_probe() -> None:
    from scripts import lordchrist_telegraph_backlog as backlog
    from video_channel_manager import lordchrist_jude_telegraph_readonly as probe

    assert backlog.PROPOSAL_ONLY_HOLDS[staged.JUDE_PUBLICATION_ID] == staged.JUDE_HOLD_REASON
    assert probe.PUBLICATION_ID == staged.JUDE_PUBLICATION_ID
    assert probe.ARTICLE_BLOB == staged.JUDE_ARTICLE_GIT_BLOB


@pytest.mark.parametrize(
    "corruption",
    [
        {"schema_name": "another-project-ledger"},
        {"schema_version": 2},
        {"project_key": "unrelated-project"},
        {"entries": []},
        {"entries": {"incorrect-entry": None}},
    ],
)
def test_staged_release_rejects_invalid_durable_ledger_before_any_provider_call(
    execution: argparse.Namespace, monkeypatch: pytest.MonkeyPatch, corruption: dict[str, Any]
) -> None:
    raw = json.loads(execution.ledger.read_text(encoding="utf-8"))
    raw.update(corruption)
    execution.ledger.write_text(json.dumps(raw), encoding="utf-8")
    monkeypatch.setattr(staged, "HttpxLiveTransport", lambda: pytest.fail("Invalid ledger must not reach provider"))
    with pytest.raises(RuntimeError, match="ledger schema, project or entry integrity mismatch"):
        staged.execute(execution)
    assert json.loads(execution.ledger.read_text(encoding="utf-8")) == raw


def test_staged_complete_release_requires_both_persisted_claims(
    execution: argparse.Namespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = FakeTransport()
    monkeypatch.setattr(staged, "HttpxLiveTransport", lambda: first)
    monkeypatch.setenv("LORDCHRIST_TELEGRAPH_ACCESS_TOKEN", "original-persistent-account")
    monkeypatch.setenv("LORDCHRIST_TELEGRAM_BOT_TOKEN", "test-bot-token")

    staged.execute(execution)
    assert _state(execution)["state"] == "page_dispatch_claimed"
    with pytest.raises(RuntimeError, match="no reinitialization"):
        staged.execute(execution)

    execution.stage = "send-page"
    staged.execute(execution)
    assert _state(execution)["state"] == "page_published"
    assert first.pages == 1

    execution.stage = "prepare-telegram"
    staged.execute(execution)
    assert _state(execution)["state"] == "telegram_dispatch_claimed"

    execution.stage = "send-telegram"
    staged.execute(execution)
    assert _state(execution)["state"] == "published"
    assert _state(execution)["telegram_message_id"] == 1777
    assert first.messages == 1
    with pytest.raises(RuntimeError, match="no replay or skipped stage"):
        staged.execute(execution)
    assert first.messages == 1


def test_ambiguous_page_response_preserves_blocking_claim(
    execution: argparse.Namespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport = FakeTransport(page_error=True)
    monkeypatch.setattr(staged, "HttpxLiveTransport", lambda: transport)
    monkeypatch.setenv("LORDCHRIST_TELEGRAPH_ACCESS_TOKEN", "original-persistent-account")
    staged.execute(execution)
    execution.stage = "send-page"
    with pytest.raises(RuntimeError, match="ambiguous timeout"):
        staged.execute(execution)
    with pytest.raises(RuntimeError, match="no replay"):
        staged.execute(execution)
    assert transport.pages == 1
    assert _state(execution)["state"] == "page_dispatch_claimed"
    execution.stage = "prepare-page"
    with pytest.raises(RuntimeError, match="no reinitialization"):
        staged.execute(execution)
    assert transport.pages == 1


def test_split_failure_never_makes_second_telegraph_page(
    execution: argparse.Namespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport = FakeTransport(content_too_big=True)
    monkeypatch.setattr(staged, "HttpxLiveTransport", lambda: transport)
    monkeypatch.setenv("LORDCHRIST_TELEGRAPH_ACCESS_TOKEN", "original-persistent-account")
    staged.execute(execution)
    execution.stage = "send-page"
    with pytest.raises(RuntimeError, match="refuses a second createPage"):
        staged.execute(execution)
    assert transport.pages == 1
    assert _state(execution)["state"] == "page_dispatch_claimed"


def test_ambiguous_telegram_response_preserves_blocking_claim(
    execution: argparse.Namespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport = FakeTransport(telegram_error=True)
    monkeypatch.setattr(staged, "HttpxLiveTransport", lambda: transport)
    monkeypatch.setenv("LORDCHRIST_TELEGRAPH_ACCESS_TOKEN", "original-persistent-account")
    monkeypatch.setenv("LORDCHRIST_TELEGRAM_BOT_TOKEN", "test-bot-token")
    staged.execute(execution)
    execution.stage = "send-page"
    staged.execute(execution)
    execution.stage = "prepare-telegram"
    staged.execute(execution)
    execution.stage = "send-telegram"
    with pytest.raises(RuntimeError, match="ambiguous timeout"):
        staged.execute(execution)
    with pytest.raises(RuntimeError, match="no replay"):
        staged.execute(execution)
    assert transport.messages == 1
    assert _state(execution)["state"] == "telegram_dispatch_claimed"
    execution.stage = "prepare-page"
    with pytest.raises(RuntimeError, match="no reinitialization"):
        staged.execute(execution)


def test_rerun_attempt_fails_before_accessing_state(
    execution: argparse.Namespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")
    execution.run_attempt = 2
    with pytest.raises(RuntimeError, match="Exact first-attempt"):
        staged.execute(execution)
    assert PUB_ID not in json.loads(execution.ledger.read_text(encoding="utf-8"))["entries"]


def test_telegraph_workflow_persists_each_claim_before_provider_mutation() -> None:
    text = (ROOT / ".github/workflows/lordchrist-telegraph-poster.yml").read_text(encoding="utf-8")
    ordered = (
        "Prepare exact durable Telegraph dispatch claim",
        "Persist and verify claimed Telegraph intent before public mutation",
        "Send exactly one claimed Telegraph page",
        "Persist and verify Telegraph receipt before Telegram preparation",
        "Prepare durable Telegram dispatch claim",
        "Persist and verify Telegram dispatch claim before public mutation",
        "Send exactly one claimed Telegram post",
        "Persist verified terminal Telegram receipt",
    )
    offsets = [text.index(name) for name in ordered]
    assert offsets == sorted(offsets)
    assert text.count('git -C "$state_dir" push origin HEAD:state/lordchrist-telegram') == 4
    assert text.count("  queue: max") == 1
    assert text.count("STATE_BRANCH: state/lordchrist-telegram") == 1
    assert "          - publish-telegraph-only" not in text
    assert "      revision_confirm:" not in text
    assert "GITHUB_RUN_ATTEMPT" in text
    assert "LORDCHRIST_TELEGRAPH_POSTING_ENABLED" in text
    assert "inputs.confirm" in text


@pytest.mark.parametrize(
    "entries",
    [
        '{"other":{"publication_id":"other"},"other":{}}',
        '{"other":{"publication_id":"other","state":"claimed","state":"pending"}}',
        '{"other":{"publication_id":"renamed"}}',
        '{"other":{"publication_id":"other","scheduled_reissue":null}}',
        '{"other":{"publication_id":"other","telegram_message_id":true}}',
        '{"first":{"publication_id":"first","telegram_message_id":7},"second":{"publication_id":"second","scheduled_reissue":{"new_message_id":7}}}',
    ],
)
def test_ambiguous_history_cannot_create_a_fresh_intent(execution, entries, monkeypatch):
    raw = json.loads(execution.ledger.read_text())
    raw.pop("entries")
    execution.ledger.write_text(json.dumps(raw)[:-1] + ',"entries":' + entries + "}")
    before = execution.ledger.read_bytes()
    monkeypatch.setattr(staged, "_release", lambda *_: pytest.fail("invalid history reached release"))
    with pytest.raises(RuntimeError, match="integrity mismatch"):
        staged.execute(execution)
    assert execution.ledger.read_bytes() == before


def test_failed_serialization_preserves_previous_ledger(execution):
    before = execution.ledger.read_bytes()
    with pytest.raises(ValueError):
        save_ledger(execution.ledger, {"broken": float("nan")})
    assert execution.ledger.read_bytes() == before


def test_abort_page_and_abort_telegram_revert_unattempted_claims_only(execution: argparse.Namespace) -> None:
    execution.stage = "prepare-page"
    assert staged.execute(execution)["state"] == "page_dispatch_claimed"

    # Aborting before any Telegraph HTTP call removes the unclaimed entry.
    execution.stage = "abort-page"
    assert staged.execute(execution)["state"] == "unclaimed"
    assert PUB_ID not in json.loads(execution.ledger.read_text(encoding="utf-8"))["entries"]

    # If page_attempted_at_utc was already recorded, abort-page refuses to erase evidence.
    execution.stage = "prepare-page"
    staged.execute(execution)
    ledger = json.loads(execution.ledger.read_text(encoding="utf-8"))
    ledger["entries"][PUB_ID]["page_attempted_at_utc"] = "2026-12-29T00:00:00+00:00"
    execution.ledger.write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8")
    execution.stage = "abort-page"
    with pytest.raises(RuntimeError, match="abort refused"):
        staged.execute(execution)

    # Set up page_published -> prepare-telegram -> abort-telegram preserves Telegraph receipt.
    ledger["entries"][PUB_ID] = {
        **ledger["entries"][PUB_ID],
        "state": "page_published",
        "provider_effect": "verified",
        "telegraph_url": "https://telegra.ph/test-page-01",
        "telegraph_path": "test-page-01",
        "telegraph_updated_at_utc": "2026-12-29T00:00:01+00:00",
    }
    ledger["entries"][PUB_ID].pop("page_attempted_at_utc", None)
    execution.ledger.write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8")

    execution.stage = "prepare-telegram"
    assert staged.execute(execution)["state"] == "telegram_dispatch_claimed"
    execution.stage = "abort-telegram"
    assert staged.execute(execution)["state"] == "page_published"
    restored = json.loads(execution.ledger.read_text(encoding="utf-8"))["entries"][PUB_ID]
    assert restored["state"] == "page_published"
    assert restored["telegraph_url"] == "https://telegra.ph/test-page-01"
    assert "telegram_provider_effect" not in restored

    # If telegram_attempted_at_utc was recorded, abort-telegram refuses.
    execution.stage = "prepare-telegram"
    staged.execute(execution)
    ledger = json.loads(execution.ledger.read_text(encoding="utf-8"))
    ledger["entries"][PUB_ID]["telegram_attempted_at_utc"] = "2026-12-29T00:01:00+00:00"
    execution.ledger.write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8")
    execution.stage = "abort-telegram"
    with pytest.raises(RuntimeError, match="abort refused"):
        staged.execute(execution)
