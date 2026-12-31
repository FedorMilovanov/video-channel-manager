"""Quote-v6 reader gate: no unapproved content reaches protected state or Telegram."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from scripts import lordchrist_quote_v6_publisher as publisher
from scripts.lordchrist_quote_v6_semantic_gate import (
    ACTIVATION_PATH,
    REVIEW_PATH,
    SemanticApprovalHold,
    _blob_sha,
    require_semantic_approval,
)
from video_channel_manager.telegram_state import initialize_ledger

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def example(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    queue = publisher.release_and_queue(ROOT)
    # A pending card, not one of the 14 currently verified publications.
    post = queue.posts[8]
    assert post.publication_id == "lordchrist-calvin-prayer-opens-treasures"
    for p in (REVIEW_PATH, ACTIVATION_PATH):
        dest = tmp_path / p
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes((ROOT / p).read_bytes())
    monkeypatch.setenv("GITHUB_TOKEN", "fixture-github-read-only-token")
    return tmp_path, queue, post


def test_inert_context_repair_candidates_preserve_exact_original_russian_spans():
    import html
    import re

    path = ROOT / "docs/audits/2026-11-19-lordchrist-v6-context-repair-candidates-inert.json"
    plan = json.loads(path.read_text(encoding="utf-8"))
    source = json.loads(
        (ROOT / "docs/audits/2026-11-06-lordchrist-quote-v6-provider-payload-candidate-inert.json").read_text(
            encoding="utf-8"
        )
    )
    from_source = {item["publication_id"]: item for item in source["items"]}
    assert plan["state_change"] is False
    assert plan["payload_change"] is False
    assert plan["workflow_dispatch"] is False
    assert plan["review_status"] == "editorial_proposal_only_not_approved"
    assert len(plan["candidates"]) == 6
    for item in plan["candidates"]:
        original = from_source[item["publication_id"]]
        assert original["sequence"] == item["sequence"]
        span = re.search(r"<blockquote>(.*?)</blockquote>", original["html_text"], re.DOTALL)
        assert span is not None
        quote = html.unescape(span.group(1))[1:-1]
        proposal = item["source_bound_excerpt_proposal"]
        if proposal is None:
            assert item["editorial_route"]
            continue
        start, end = proposal["start"], proposal["end"]
        assert quote.count(start) == quote.count(end) == 1
        begin = quote.index(start)
        finish = quote.index(end) + len(end)
        assert finish > begin
        assert quote[begin:finish].startswith(start)
        assert quote[begin:finish].endswith(end)


def test_review_register_and_activation_bind_30_v5_cards_with_14_published_16_pending_and_zero_blocked():
    queue = publisher.release_and_queue(ROOT)
    register = json.loads((ROOT / REVIEW_PATH).read_text(encoding="utf-8"))
    activation = json.loads((ROOT / ACTIVATION_PATH).read_text(encoding="utf-8"))
    assert register["queue_digest"] == activation["queue_digest"] == queue.digest
    assert register["publication_count"] == len(queue.posts) == 30
    assert register["published_snapshot"] == 14
    assert register["pending_snapshot"] == 16
    assert len(activation["entries"]) == 18
    assert activation["blocked_rights_publication_ids"] == []
    by_id = {card["publication_id"]: card for card in register["entries"]}
    assert len(by_id) == 30
    assert set(by_id) == {post.publication_id for post in queue.posts}
    cleared_pending = 0
    for post in queue.posts:
        card = by_id[post.publication_id]
        assert card["payload_sha256"] == post.payload_sha256
        assert card["source_russian_sha256"] == post.source.original_ru_quote_sha256
        assert card["original_english_span_sha256"] == post.source.original_english_span_sha256
        assert card["source_url"] == post.source.url
        if card["published_history"] and post.publication_id in {
            entry["publication_id"] for entry in activation["entries"]
        }:
            assert card["semantic_verdict"] == "PASS_MEANING"
            assert card["rights_clearance"] == "documented_cleared"
            assert card["observed_telegram_message_id"] is not None
        elif card["published_history"]:
            assert card["semantic_verdict"] != "PASS_MEANING"
            assert card["rights_clearance"] == "not_cleared"
        else:
            assert card["semantic_verdict"] == "PASS_MEANING"
            assert card["rights_clearance"] == "documented_cleared"
            assert card["original_collation"] == "source_collated_pre_publication"
            assert card["russian_translation_review"] == "post_publication_human_review_pending"
            cleared_pending += 1
    assert sum(card["published_history"] for card in register["entries"]) == 14
    assert cleared_pending == 16
    assert by_id["lordchrist-matthew-henry-heart-work"]["observed_telegram_message_id"] == 1634
    assert by_id["lordchrist-watson-divine-contentment"]["observed_telegram_message_id"] == 1635


def _activate(tmp_path: Path, post):
    review_path = tmp_path / REVIEW_PATH
    review = json.loads(review_path.read_text(encoding="utf-8"))
    card = next(x for x in review["entries"] if x["publication_id"] == post.publication_id)
    card.update(
        semantic_verdict="PASS_MEANING",
        reader_thesis="Человек прибегает к Божьим обетованиям в молитве.",
        reasoning_link="Молитва позволяет поверяющему обетования обращаться к Богу с нуждами.",
        reader_misreading="Читатель может ошибочно принять молитву за способ заставить Бога действовать.",
        edition_and_rights_note="Сверена оригинальная редакция; допустимость выбранного перевода документирована.",
        contiguous_source_span_verified=True,
        original_collation="independently_verified",
        russian_translation_review="independently_verified",
        rights_clearance="documented_cleared",
    )
    review_path.write_text(json.dumps(review, ensure_ascii=False) + "\n", encoding="utf-8")
    activation = json.loads((tmp_path / ACTIVATION_PATH).read_text(encoding="utf-8"))
    activation["entries"] = [
        {
            "publication_id": post.publication_id,
            "review_pr_number": 1045,
            "approved_pr_head_sha": "a" * 40,
            "reviewer_login": "independent-reader",
            "github_approval_review_id": 12345,
        }
    ]
    (tmp_path / ACTIVATION_PATH).write_text(json.dumps(activation, ensure_ascii=False) + "\n", encoding="utf-8")


def _github_receipt(tmp_path: Path, *, mode: str = "valid"):
    def get_json(url: str, token: str):
        assert token == "fixture-github-read-only-token"
        if url.endswith("/pulls/1045"):
            return {
                "merged_at": "2026-11-19T20:00:00Z",
                "base": {"ref": "main"},
                "head": {"sha": "a" * 40},
                "user": {"login": "different-review-author" if mode != "self" else "independent-reader"},
            }
        if url.endswith("/pulls/1045/files?per_page=100"):
            return (
                [{"filename": "docs/readme.md", "status": "modified"}]
                if mode == "unrelated"
                else [{"filename": REVIEW_PATH.as_posix(), "status": "modified"}]
            )
        if url.endswith("/contents/" + REVIEW_PATH.as_posix() + "?ref=" + "a" * 40):
            return {"sha": "f" * 40 if mode == "drift" else _blob_sha(tmp_path / REVIEW_PATH)}
        if url.endswith("/pulls/1045/reviews?per_page=100"):
            return [
                {
                    "id": 12345,
                    "user": {"login": "independent-reader"},
                    "state": "DISMISSED" if mode == "revoked" else "APPROVED",
                    "commit_id": "a" * 40,
                    "submitted_at": "2026-11-19T19:50:00Z",
                }
            ]
        raise AssertionError(f"unexpected read-only evidence URL: {url}")

    return get_json


def test_unapproved_original_review_register_fails_before_github_network(example):
    root, queue, _post = example
    unapproved_post = queue.posts[0]  # historical pre-v3 item has no activation grant

    def unexpected_get(_url, _token):
        raise AssertionError("must not contact GitHub before local source/rights approval")

    with pytest.raises(SemanticApprovalHold, match="no independent acceptance"):
        require_semantic_approval(root, queue, unapproved_post, github_get=unexpected_get)


@pytest.mark.parametrize("mode", ["valid", "self", "drift", "revoked", "unrelated"])
def test_approval_requires_distinct_github_reviewer_exact_merged_head_and_blob(example, mode):
    root, queue, post = example
    _activate(root, post)

    def check():
        return require_semantic_approval(root, queue, post, github_get=_github_receipt(root, mode=mode))

    if mode == "valid":
        check()
    else:
        with pytest.raises(SemanticApprovalHold):
            check()


@pytest.mark.parametrize(
    "field,value",
    [
        ("semantic_verdict", "REVIEW_REQUIRED"),
        ("original_collation", "not_verified"),
        ("russian_translation_review", "not_verified"),
        ("rights_clearance", "not_cleared"),
        ("contiguous_source_span_verified", False),
        ("payload_sha256", "sha256:" + "0" * 64),
    ],
)
def test_missing_semantic_rights_translation_or_exact_hash_denies(example, field, value):
    root, queue, post = example
    _activate(root, post)
    path = root / REVIEW_PATH
    r = json.loads(path.read_text(encoding="utf-8"))
    card = next(x for x in r["entries"] if x["publication_id"] == post.publication_id)
    card[field] = value
    path.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(SemanticApprovalHold):
        require_semantic_approval(root, queue, post, github_get=_github_receipt(root))


def test_missing_github_token_denies_even_valid_review(example, monkeypatch):
    root, queue, post = example
    _activate(root, post)
    monkeypatch.delenv("GITHUB_TOKEN")
    with pytest.raises(SemanticApprovalHold, match="token unavailable"):
        require_semantic_approval(root, queue, post, github_get=_github_receipt(root))


def test_historical_mutating_cli_commands_cannot_reinitialize_or_rebind_live_ledger(monkeypatch):
    for action in ("init", "migrate", "migrate-editorial", "migrate-editorial-v3"):
        monkeypatch.setattr("sys.argv", ["lordchrist_quote_v6_publisher", action])
        with pytest.raises(ValueError, match="retired"):
            publisher.main()


def test_workflow_refuses_deprecated_manual_state_writes() -> None:
    workflow = (ROOT / ".github/workflows/lordchrist-quote-v6-publisher.yml").read_text(encoding="utf-8")
    guard = 'if [[ "$V6_ACTION" != "publish" && "$V6_ACTION" != "migrate-attribution-spacing-v6" && "$V6_ACTION" != "skip-blocked" ]]; then'
    assert workflow.index(guard) < workflow.index('if [[ "$V6_ACTION" == "migrate-attribution-spacing-v6" ]]; then')
    for action in ("initialize", "migrate-restyle", "migrate-editorial-v2", "migrate-editorial-v3"):
        assert f'if [[ "$V6_ACTION" == "{action}" ]]; then' not in workflow
    rejected = workflow.split(guard, 1)[1].split("fi", 1)[0]
    assert "exit 2" in rejected
    assert "pull-requests: read" in workflow
    # Six pre-existing writer steps plus the append-batch step.
    assert workflow.count("GITHUB_TOKEN: ${{ github.token }}") == 7


def test_prepare_rejects_before_provider_preflight_or_ledger_write(monkeypatch, tmp_path, capsys):
    queue = publisher.release_and_queue(ROOT)
    ledger = initialize_ledger(queue)
    original = ledger.model_copy(deep=True)
    monkeypatch.setattr(publisher, "dispatch_release_and_queue", lambda _root: queue)
    monkeypatch.setattr(publisher, "load_ledger", lambda _path, _queue: ledger)
    monkeypatch.setattr(publisher, "guard_cross_track", lambda _root: None)
    monkeypatch.setattr(
        publisher, "target_from_provider", lambda: pytest.fail("target lookup reached before editorial approval")
    )
    monkeypatch.setattr(
        publisher, "save_ledger", lambda *_args: pytest.fail("protected state was written before editorial approval")
    )
    monkeypatch.setattr(
        publisher, "prepare_next", lambda *_args, **_kwargs: pytest.fail("dispatch intent before editorial approval")
    )
    assert publisher.prepare(ROOT, mode="manual", expected_id=publisher.FIRST_ID) == 3
    output = json.loads(capsys.readouterr().out)
    assert output["prepared"] is False
    assert output["reason"] == "editorial_hold"
    assert "no independent acceptance" in output["detail"]
    assert ledger == original


def test_no_telegram_http_after_prepared_intent_if_editorial_approval_revoked(monkeypatch, tmp_path):
    # Valid pending Telegram envelope is not enough: send must independently recheck.
    import test_lordchrist_quote_v6_live_publisher as original_tests

    owner, _queue, ledger_path, _envelope = original_tests._prepared_v6_fault_fixture(monkeypatch, tmp_path)
    monkeypatch.setattr(
        owner,
        "require_semantic_approval",
        lambda *_args: (_ for _ in ()).throw(SemanticApprovalHold("approval revoked after intent")),
    )
    monkeypatch.setattr(owner, "_api_call", lambda *_args, **_kwargs: pytest.fail("Telegram POST after HOLD"))
    monkeypatch.setattr(owner, "save_ledger", lambda *_args: pytest.fail("ledger changed after HOLD"))
    with pytest.raises(SemanticApprovalHold, match="revoked"):
        owner.send(tmp_path)
    assert ledger_path.exists()


@pytest.mark.parametrize("editorially_approved", [False, True])
def test_late_scheduled_quote_hold_is_not_reported_as_a_provider_failure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], editorially_approved: bool
) -> None:
    # Regression: GitHub's 07:23 UTC schedule started after 21:00 Moscow on
    # 23 Nov, when all 18 pending v6 entries were still on editorial HOLD.
    # HOLD must be a clean no-op; genuinely approved late sends must still fail.
    queue = publisher.release_and_queue(ROOT)
    ledger = initialize_ledger(queue)
    untouched = ledger.model_copy(deep=True)
    monkeypatch.setattr(publisher, "dispatch_release_and_queue", lambda _root: queue)
    monkeypatch.setattr(publisher, "load_ledger", lambda _path, _queue: ledger)
    monkeypatch.setattr(publisher, "guard_cross_track", lambda _root: None)
    monkeypatch.setattr(publisher, "utc_now", lambda: datetime(2026, 11, 23, 19, 23, tzinfo=UTC))
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    monkeypatch.setattr(
        publisher, "target_from_provider", lambda: pytest.fail("Telegram preflight on a blocked/late slot")
    )
    monkeypatch.setattr(
        publisher, "save_ledger", lambda *_args: pytest.fail("protected ledger mutated before preflight")
    )
    monkeypatch.setattr(
        publisher, "prepare_next", lambda *_args, **_kwargs: pytest.fail("dispatch envelope on blocked/late slot")
    )
    if editorially_approved:
        monkeypatch.setattr(publisher, "require_semantic_approval", lambda *_args: None)
        with pytest.raises(ValueError, match="too late"):
            publisher.prepare(ROOT, mode="scheduled", expected_id=None)
    else:
        assert publisher.prepare(ROOT, mode="scheduled", expected_id=None) == 3
        result = json.loads(capsys.readouterr().out)
        assert result["prepared"] is False
        assert result["reason"] == "editorial_hold"
    assert ledger == untouched


@pytest.mark.parametrize(
    ("dispatch_mode", "scheduled_slot", "expected_reason"),
    [
        ("manual", None, "manual publication already verified for 2026-11-30; scheduled slots are closed for the day"),
        ("scheduled", "morning", "scheduled slot morning is already verified for 2026-11-30"),
    ],
)
def test_late_scheduled_run_after_same_day_verified_publication_is_clean_noop(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    dispatch_mode: str,
    scheduled_slot: str | None,
    expected_reason: str,
) -> None:
    # Regression for run 46500568651 (2026-11-30T19:55:50Z / 22:55 MSK):
    # when today's Moscow slot is already published & verified, a delayed
    # GitHub cron arriving past 21:00 MSK must exit 3 (no-op) before
    # validate_schedule, semantic GitHub API calls, or Telegram preflight.
    queue = publisher.release_and_queue(ROOT)
    ledger = initialize_ledger(queue)
    first = ledger.entries[queue.posts[0].publication_id]
    first.state = "published"
    first.provider_effect = "verified"
    first.dispatch_mode = dispatch_mode  # type: ignore[assignment]
    first.scheduled_slot = scheduled_slot  # type: ignore[assignment]
    first.published_at_utc = datetime(2026, 11, 30, 19, 50, 11, tzinfo=UTC)
    first.message_id = 1634
    first.actual_chat_id = -1001295216957
    first.bot_id = 8716602202
    first.bot_username = "preaching_mp3_bot"
    untouched = ledger.model_copy(deep=True)

    monkeypatch.setattr(publisher, "dispatch_release_and_queue", lambda _root: queue)
    monkeypatch.setattr(publisher, "load_ledger", lambda _path, _queue: ledger)
    monkeypatch.setattr(publisher, "guard_cross_track", lambda _root: None)
    monkeypatch.setattr(publisher, "utc_now", lambda: datetime(2026, 11, 30, 19, 55, 50, tzinfo=UTC))
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    monkeypatch.setattr(
        publisher,
        "require_semantic_approval",
        lambda *_args: pytest.fail("semantic GitHub API check ran on an already-closed Moscow day"),
    )
    monkeypatch.setattr(
        publisher,
        "target_from_provider",
        lambda: pytest.fail("Telegram preflight ran on an already-closed Moscow day"),
    )
    monkeypatch.setattr(
        publisher,
        "save_ledger",
        lambda *_args: pytest.fail("protected ledger mutated on an already-closed Moscow day"),
    )
    assert publisher.prepare(ROOT, mode="scheduled", expected_id=None) == 3
    result = json.loads(capsys.readouterr().out)
    assert result == {"prepared": False, "reason": expected_reason}
    assert ledger == untouched


def test_early_scheduled_cron_before_1000_moscow_is_clean_noop(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Early UTC crons (01:07 / 03:37 / 05:13 UTC = 04:07 / 06:37 / 08:13 MSK)
    # fire intentionally early to absorb GitHub scheduler lag. When GitHub has
    # low lag and starts the job before 10:00 MSK, prepare must exit 3 cleanly
    # (no red failure, no GitHub API review probe, no Telegram preflight).
    queue = publisher.release_and_queue(ROOT)
    ledger = initialize_ledger(queue)
    untouched = ledger.model_copy(deep=True)

    monkeypatch.setattr(publisher, "dispatch_release_and_queue", lambda _root: queue)
    monkeypatch.setattr(publisher, "load_ledger", lambda _path, _queue: ledger)
    monkeypatch.setattr(publisher, "guard_cross_track", lambda _root: None)
    monkeypatch.setattr(publisher, "utc_now", lambda: datetime(2026, 12, 1, 5, 14, tzinfo=UTC))  # 08:14 MSK
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    monkeypatch.setattr(
        publisher,
        "require_semantic_approval",
        lambda *_args: pytest.fail("semantic GitHub API check ran before 10:00 MSK slot opened"),
    )
    monkeypatch.setattr(
        publisher,
        "target_from_provider",
        lambda: pytest.fail("Telegram preflight ran before 10:00 MSK slot opened"),
    )
    monkeypatch.setattr(
        publisher,
        "save_ledger",
        lambda *_args: pytest.fail("protected ledger mutated before 10:00 MSK slot opened"),
    )
    assert publisher.prepare(ROOT, mode="scheduled", expected_id=None) == 3
    result = json.loads(capsys.readouterr().out)
    assert result["prepared"] is False
    assert result["reason"] == "scheduled_slot_not_open_yet"
    assert "10:00 Europe/Moscow" in result["detail"]
    assert ledger == untouched


def test_quote_only_gate_checks_dispatchable_queue_without_rewriting_history():
    queue = publisher.release_and_queue(ROOT)
    for post in queue.posts:
        if post.presentation_style == "editorial_l1_v3":
            with pytest.raises(SemanticApprovalHold, match="quote-only lane"):
                publisher.require_quote_only(post)

    # The first still-pending short quote is eligible for the quote-only path.
    next_pending = next(
        post for post in queue.posts if post.publication_id == "lordchrist-calvin-prayer-opens-treasures"
    )
    publisher.require_quote_only(next_pending)

    # Edwards #14 is a verified historical publication, not a dispatch candidate.
    # Preserve its exact historical payload; never retroactively rewrite it.
    historical = next(post for post in queue.posts if post.publication_id == "lordchrist-edwards-sinners-in-hands")
    review = json.loads((ROOT / REVIEW_PATH).read_text(encoding="utf-8"))
    receipt = next(item for item in review["entries"] if item["publication_id"] == historical.publication_id)
    assert receipt["published_history"] is True
    assert receipt["observed_telegram_message_id"] == 1629
    assert (
        historical.payload_sha256
        == receipt["payload_sha256"]
        == ("sha256:dd1a5b48fd71f91f7f2c17748a24d30f8e9ca30b1ebbeee88a6a89c6ec7d59cd")
    )


@pytest.mark.parametrize("position", ["intro", "conclusion"])
def test_quote_only_gate_rejects_prose_even_under_short_style(position):
    post = publisher.release_and_queue(ROOT).posts[8]
    text = "Редакторское пояснение.\n\n" + post.text if position == "intro" else post.text + "\n\nРедакторский вывод."
    with pytest.raises(SemanticApprovalHold, match="quote-only lane"):
        publisher.require_quote_only(post.model_copy(update={"text": text}))


def test_quote_only_prepare_stops_before_semantic_grant_or_provider(monkeypatch, capsys):
    queue = publisher.release_and_queue(ROOT)
    ledger = initialize_ledger(queue)
    original = ledger.model_copy(deep=True)
    post = queue.posts[8].model_copy(update={"presentation_style": "editorial_l1_v3"})
    monkeypatch.setattr(publisher, "dispatch_release_and_queue", lambda _root: queue)
    monkeypatch.setattr(publisher, "load_ledger", lambda _path, _queue: ledger)
    monkeypatch.setattr(publisher, "guard_cross_track", lambda _root: None)
    monkeypatch.setattr(publisher, "strict_next_post", lambda *_args: (post, None))
    monkeypatch.setattr(
        publisher, "require_semantic_approval", lambda *_args: pytest.fail("grant cannot override quote-only HOLD")
    )
    monkeypatch.setattr(publisher, "target_from_provider", lambda: pytest.fail("provider preflight after HOLD"))
    monkeypatch.setattr(publisher, "prepare_next", lambda *_args, **_kwargs: pytest.fail("intent after HOLD"))
    monkeypatch.setattr(publisher, "save_ledger", lambda *_args: pytest.fail("state write after HOLD"))
    assert publisher.prepare(ROOT, mode="manual", expected_id=post.publication_id) == 3
    output = json.loads(capsys.readouterr().out)
    assert output["reason"] == "editorial_hold"
    assert "quote-only lane" in output["detail"]
    assert ledger == original


def test_quote_only_send_rechecks_before_provider_even_with_prepared_intent(monkeypatch, tmp_path):
    import test_lordchrist_quote_v6_live_publisher as original_tests

    owner, queue, ledger_path, envelope = original_tests._prepared_v6_fault_fixture(monkeypatch, tmp_path)
    before = ledger_path.read_bytes()
    posts = tuple(
        p.model_copy(update={"presentation_style": "editorial_l1_v3"})
        if p.publication_id == envelope.publication_id
        else p
        for p in queue.posts
    )
    monkeypatch.setattr(owner, "dispatch_release_and_queue", lambda _root: queue.model_copy(update={"posts": posts}))
    monkeypatch.setattr(owner, "_api_call", lambda *_args, **_kwargs: pytest.fail("POST after quote-only HOLD"))
    with pytest.raises(SemanticApprovalHold, match="quote-only lane"):
        owner.send(tmp_path)
    assert ledger_path.read_bytes() == before


def test_spacing_revision_reuses_only_exact_predecessor_source_and_rights_evidence(monkeypatch) -> None:
    from scripts import lordchrist_quote_v6_native_readonly as native

    queue = publisher.active_release_and_queue(ROOT)
    previous = publisher.release_and_queue(ROOT)
    monkeypatch.setattr(
        "scripts.lordchrist_quote_v6_semantic_gate.OWNER_DECISION_SHA256",
        hashlib.sha256(b"publish-first editorial acceptance").hexdigest(),
    )
    monkeypatch.setenv("GITHUB_TOKEN", "fixture-github-read-only-token")
    activation = json.loads((ROOT / ACTIVATION_PATH).read_text(encoding="utf-8"))

    def github_get(url: str, token: str):
        assert token == "fixture-github-read-only-token"
        if url.endswith("/pulls/1148"):
            return {
                "merged_at": "2026-11-30T12:00:00Z",
                "base": {"ref": "main"},
                "merge_commit_sha": activation["entries"][0]["source_preview_merged_commit_sha"],
            }
        if url.endswith("/issues/comments/7287596085"):
            return {
                "id": 7287596085,
                "user": {"login": "FedorMilovanov"},
                "html_url": "https://github.com/FedorMilovanov/video-channel-manager/pull/1148#issuecomment-7287596085",
                "body": "publish-first editorial acceptance",
            }
        pytest.fail("unexpected read-only evidence URL: " + url)

    for post in queue.posts:
        if post.publication_id in native.SPACING_V6_IDS:
            require_semantic_approval(ROOT, queue, post, github_get=github_get)
            with pytest.raises(SemanticApprovalHold, match="payload differs"):
                require_semantic_approval(
                    ROOT, queue, post.model_copy(update={"text": post.text + " "}), github_get=github_get
                )
        else:
            assert post == next(item for item in previous.posts if item.publication_id == post.publication_id)
            with pytest.raises(SemanticApprovalHold, match="pending-only"):
                require_semantic_approval(ROOT, queue, post, github_get=github_get)


@pytest.mark.parametrize("relative", [REVIEW_PATH, ACTIVATION_PATH])
@pytest.mark.parametrize("tamper", ["duplicate", "schema_bool"])
def test_semantic_json_never_discards_ambiguous_evidence(example, relative, tamper):
    root, queue, post = example
    path = root / relative
    raw = path.read_text(encoding="utf-8")
    if tamper == "duplicate":
        raw = raw.replace("{", '{"schema_version": 0,', 1)
    else:
        raw = json.dumps({**json.loads(raw), "schema_version": True})
    path.write_text(raw, encoding="utf-8")
    with pytest.raises(SemanticApprovalHold, match=r"missing/invalid semantic evidence|stale/mismatched"):
        require_semantic_approval(root, queue, post, github_get=lambda *_: pytest.fail("invalid local evidence"))


@pytest.mark.parametrize(
    "key,value",
    [
        ("writes_authorized_by_owner_request", 1),
        ("writes_authorized_by_owner_request", False),
        ("quote_v4_replay_authorized", 0),
        ("max_posts_per_run", True),
        ("schema_version", True),
        ("editorial_revision", 5.0),
        ("attribution_spacing_revision.editorial_revision", 6.0),
    ],
)
def test_active_release_revalidates_exact_json_types_after_success(monkeypatch, tmp_path, key, value):
    queue = publisher.release_and_queue(ROOT)
    active = publisher.active_release_and_queue(ROOT)
    monkeypatch.setattr(publisher, "build_editorial_v5_quote_v6_native_queue", lambda _: queue)
    monkeypatch.setattr(publisher, "build_attribution_spacing_v6_queue", lambda _: active)
    for rel in (publisher.RELEASE_PATH, Path(".github/workflows/lordchrist-telegram-poster.yml")):
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes((ROOT / rel).read_bytes())
    path = tmp_path / publisher.RELEASE_PATH
    assert publisher.active_release_and_queue(tmp_path) == active
    release = json.loads(path.read_bytes())
    parent, _, field = key.rpartition(".")
    (release[parent] if parent else release)[field] = value
    path.write_text(json.dumps(release), encoding="utf-8")
    with pytest.raises(ValueError, match="release"):
        publisher.active_release_and_queue(tmp_path)


def test_get_json_refuses_redirects_and_ambient_proxies(monkeypatch) -> None:
    from urllib.error import HTTPError
    from urllib.request import ProxyHandler, Request
    from scripts import lordchrist_quote_v6_semantic_gate as gate

    seen: list[tuple[type, ...]] = []

    class _Opener:
        def open(self, req: Request, timeout: int = 12):
            raise HTTPError(req.full_url, 302, "Found", None, None)

    def _build(*handlers: object) -> _Opener:
        seen.append(tuple(type(h) for h in handlers))
        return _Opener()

    monkeypatch.setattr(gate, "build_opener", _build)
    with pytest.raises(SemanticApprovalHold, match="review readback unavailable"):
        gate._get_json(f"{gate._GITHUB}/pulls/1148", "tok")
    assert seen == [(ProxyHandler, gate._NoRedirectHandler)]

    handler = gate._NoRedirectHandler()
    with pytest.raises(HTTPError, match="refused redirect"):
        handler.redirect_request(
            Request(f"{gate._GITHUB}/pulls/1148"),
            None,
            302,
            "Found",
            {},
            "https://evil.example/steal",
        )
