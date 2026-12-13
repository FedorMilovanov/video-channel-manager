"""One-writer @lordchrist v6: frozen owner-requested release, exact ledger, no blind replay.

The source-v6 candidate and editorial/rights research records remain unchanged.
No v4 queue or state is eligible for dispatch here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from video_channel_manager.lordchrist_cross_track_effect_guard import (
    require_no_cross_track_unresolved_effects,
)
from video_channel_manager.telegram_dispatch_claim import REMOTE_CLAIM_INTENT_PREFIX, consume_dispatch_claim
from video_channel_manager.telegram_evidence import unique_json_object
from video_channel_manager.telegram_github_quality_gate import require_exact_current_main_ref
from video_channel_manager.telegram_models import DispatchEnvelope, TelegramLedger
from video_channel_manager.telegram_multichannel_cli import _require_state_origin, _state_git
from video_channel_manager.telegram_presentation import (
    TelegramTextEntity,
    _RenderBuilder,
    formatting_entities_match,
)
from video_channel_manager.telegram_retry_policy import RetryAttempt, RetryDecision, plan_recorded_retry
from video_channel_manager.telegram_state import (
    blocking_publication_id,
    daily_slot_closed_reason,
    initialize_ledger,
    load_dispatch,
    load_ledger,
    prepare_next,
    resolve_entry,
    save_ledger,
    save_model,
    strict_next_post,
    utc_now,
    verify_dispatch_against_queue,
    verify_persisted_intent,
)
from video_channel_manager.telegram_transport import (
    TelegramApiError,
    _api_call,
    preflight_target,
)

from scripts.lordchrist_quote_v6_semantic_gate import SemanticApprovalHold, bound_review, require_semantic_approval

from scripts.lordchrist_quote_v6_native_readonly import (
    SOURCE_PATH,
    QuoteV6NativeQueue,
    QuoteV6NativePost,
    build_editorial_v3_quote_v6_native_queue,
    build_editorial_v4_quote_v6_native_queue,
    build_editorial_v5_quote_v6_native_queue,
    build_attribution_spacing_v6_queue,
    SPACING_V6_CANDIDATE_PATH,
    SPACING_V6_DIGEST,
    SPACING_V6_IDS,
    QUOTE_ONLY_V5_REPLACEMENTS,
    build_quote_v6_native_queue,
    build_restyled_quote_v6_native_queue,
)

RELEASE_PATH = Path("content/telegram/lordchrist/quote-v6-owner-release.json")
PROFILE_PATH = Path("content/telegram/channels/lordchrist.json")
STATE_PATH = Path(".state/lordchrist")
STATE_LEDGER = Path("content/telegram/lordchrist/quote-v6-publication-ledger.json")
LEGACY_QUEUE = Path("content/telegram/lordchrist/verified-30-posts.json")
LEGACY_LEDGER = Path("content/telegram/lordchrist/publication-ledger.json")
PREVIOUS_V2_DIGEST = "sha256:13cac1b9630072b7929d8d96244153284779dc41961469d3f106e289df94eb0d"
PREVIOUS_V3_DIGEST = "sha256:04080166ae8d63e3ff09cc9a5b5f1ec3aa7824ed60df37b20cc9f0329627680f"
PREVIOUS_V4_DIGEST = "sha256:d51f51e467b554c83f69da245a35b7ad08f78f41e734de7c656b2030f9fe1c3f"
EXPECTED_DIGEST = "sha256:125d6164a455046c82b58fc19c4f154dd402d12e64a1d3e8ec696b53a95c6b61"
PUBLISHED_MESSAGE_IDS = {
    "lordchrist-ryle-religion-cost": 1604,
    "lordchrist-spurgeon-salvation-all-of-grace": 1605,
    "lordchrist-spurgeon-divine-sovereignty": 1606,
    "lordchrist-owen-mortification-daily": 1607,
    "lordchrist-calvin-knowledge-of-god-and-self": 1609,
    "lordchrist-augustine-restless-heart": 1612,
    "lordchrist-gurnall-cold-prayer": 1615,
    "lordchrist-baxter-dying-men-and-immortal-souls": 1618,
    "lordchrist-charnock-god-is-light": 1622,
    "lordchrist-murray-kept-by-power": 1624,
    "lordchrist-bunyan-grace-abounding": 1627,
    "lordchrist-edwards-sinners-in-hands": 1629,
    "lordchrist-matthew-henry-heart-work": 1634,
    "lordchrist-watson-divine-contentment": 1635,
}
EXPECTED_PENDING_IDS = frozenset(
    {
        "lordchrist-calvin-prayer-opens-treasures",
        "lordchrist-spurgeon-resurrection-of-the-dead",
        "lordchrist-ryle-sanctification-three-necessaries",
        "lordchrist-ryle-nature-of-sin",
        "lordchrist-ryle-christian-is-a-soldier",
        "lordchrist-ryle-assurance",
        "lordchrist-ryle-practical-holiness",
        "lordchrist-watson-contentment-nature",
        "lordchrist-flavel-keeping-the-heart",
        "lordchrist-whitefield-almost-christian",
        "lordchrist-whitefield-method-of-grace-peace",
        "lordchrist-bunyan-preaching-call",
        "lordchrist-bunyan-pilgrim-celestial-city",
        "lordchrist-kuyper-near-unto-god",
        "lordchrist-bavinck-revelation",
        "lordchrist-whitefield-self-denial",
    }
)
EXPECTED_CHAT_ID = -1001295216957
EXPECTED_BOT_ID = 8716602202
EXPECTED_BOT_USERNAME = "preaching_mp3_bot"
FIRST_ID = "lordchrist-ryle-religion-cost"
MOSCOW = ZoneInfo("Europe/Moscow")


def _read_release(root: Path) -> dict[str, object]:
    release = json.loads((root / RELEASE_PATH).read_text(encoding="utf-8"), object_pairs_hook=unique_json_object)
    if not isinstance(release, dict):
        raise ValueError("v6 owner release must be an object")
    return release


def _matches_fields(document: dict[str, object], fields: dict[str, object]) -> bool:
    # JSON booleans are not counters, nor can numbers grant owner authority.
    return all(type(document.get(k)) is type(v) and document[k] == v for k, v in fields.items())


def release_and_queue(root: Path) -> QuoteV6NativeQueue:
    return _validated_predecessor(root, _read_release(root))


def _validated_predecessor(root: Path, release: dict[str, object]) -> QuoteV6NativeQueue:
    queue = build_editorial_v5_quote_v6_native_queue(root)
    required = {
        "schema_name": "video-channel-manager.lordchrist-v6-owner-requested-release",
        "schema_version": 1,
        "release_id": "lordchrist-quote-v6-20261106",
        "project_key": "lord-god-strength",
        "channel_username": "@lordchrist",
        "candidate_digest": EXPECTED_DIGEST,
        "previous_candidate_digest": PREVIOUS_V4_DIGEST,
        "preserve_historical_publications": 14,
        "restyle_pending_publications": 16,
        "editorial_revision": 5,
        "owner_release_requested_on": "2026-11-06",
        "writes_authorized_by_owner_request": True,
        "quote_v4_replay_authorized": False,
        "retired_v4_workflow_must_remain_disabled": True,
        "first_canary_publication_id": FIRST_ID,
        "scheduled_start_moscow_date": "2026-11-08",
        "schedule_time_moscow": "10:00",
        "max_posts_per_run": 1,
        "new_state_ledger_relative_path": STATE_LEDGER.as_posix(),
    }
    if not _matches_fields(release, required) or queue.digest != EXPECTED_DIGEST:
        raise ValueError("v6 owner release and exact frozen 30-card candidate differ")
    # The v4 job and its timers must remain disabled; this checks production
    # code instead of treating the old hold as a revocable approval switch.
    workflow = (root / ".github/workflows/lordchrist-telegram-poster.yml").read_text(encoding="utf-8")
    old_job = workflow.split("\n  publish-next:\n", 1)[1].split("\n    runs-on:", 1)[0]
    if "false &&" not in old_job or '- cron: "0 7 * * *"' in workflow or '- cron: "0 18 * * 2,5,0"' in workflow:
        raise ValueError("quote v4 live dispatch route is not retired")
    if queue.release_state != "provider_inert_candidate" or queue.provider_writes_authorized:
        raise ValueError("frozen source candidate was improperly converted to a release")
    return queue


def active_release_and_queue(root: Path) -> QuoteV6NativeQueue:
    """Validate the exact reviewed successor candidate, without selecting live state."""
    release = _read_release(root)
    previous = _validated_predecessor(root, release)
    required = {
        "editorial_revision": 6,
        "owner_spacing_requested_on": "2026-12-09",
        "previous_candidate_digest": previous.digest,
        "candidate_digest": SPACING_V6_DIGEST,
        "candidate_path": SPACING_V6_CANDIDATE_PATH.as_posix(),
        "preserve_historical_publications": 23,
        "restyle_pending_publications": 7,
    }
    revision = release.get("attribution_spacing_revision")
    if not isinstance(revision, dict) or revision.keys() != required.keys() or not _matches_fields(revision, required):
        raise ValueError("missing exact owner attribution-spacing release binding")
    return build_attribution_spacing_v6_queue(root)


def dispatch_release_and_queue(root: Path) -> QuoteV6NativeQueue:
    """Select only the exact revision recorded in protected state, never a fallback."""
    path = root / STATE_PATH / STATE_LEDGER
    if not path.is_file():
        raise ValueError(f"Telegram ledger is missing: {path}; production state must never be auto-initialized")
    ledger = TelegramLedger.model_validate(json.loads(path.read_bytes(), object_pairs_hook=unique_json_object))
    if ledger.queue_digest == EXPECTED_DIGEST:
        return release_and_queue(root)
    if ledger.queue_digest == SPACING_V6_DIGEST:
        return active_release_and_queue(root)
    raise ValueError("unrecognized quote-v6 protected ledger digest")


def guard_cross_track(root: Path) -> None:
    # The active quote-v6 queue is now v5, while the channel-wide barrier must
    # still bind the immutable archived predecessor ledger. Reuse the existing
    # cross-track barrier rather than treating this pending-only migration as
    # authority to alter any historical or parallel publication state.
    predecessor = root / "content/telegram/lordchrist/archived-old-queues/verified-30-posts.json"
    ledger = root / STATE_PATH / LEGACY_LEDGER
    previous_queue = os.environ.get("LORDCHRIST_PREDECESSOR_QUEUE_PATH")
    previous_ledger = os.environ.get("LORDCHRIST_PREDECESSOR_LEDGER_PATH")
    os.environ["LORDCHRIST_PREDECESSOR_QUEUE_PATH"] = str(predecessor)
    os.environ["LORDCHRIST_PREDECESSOR_LEDGER_PATH"] = str(ledger)
    try:
        require_no_cross_track_unresolved_effects(
            profile_path=root / PROFILE_PATH,
            legacy_queue_path=root / LEGACY_QUEUE,
            legacy_ledger_path=ledger,
            research_ledger_path=root / STATE_PATH / "content/telegram/lordchrist/research-v2/publication-ledger.json",
        )
    finally:
        for key, previous in (
            ("LORDCHRIST_PREDECESSOR_QUEUE_PATH", previous_queue),
            ("LORDCHRIST_PREDECESSOR_LEDGER_PATH", previous_ledger),
        ):
            if previous is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = previous


def target_from_provider():
    token = os.environ["LORDCHRIST_TELEGRAM_BOT_TOKEN"].strip()
    if not token:
        raise RuntimeError("Telegram bot token not configured")
    proof = preflight_target(
        token=token,
        expected_chat_id=EXPECTED_CHAT_ID,
        expected_bot_id=EXPECTED_BOT_ID,
        expected_bot_username=EXPECTED_BOT_USERNAME,
    )
    return proof, token


def validate_schedule(mode: str, current: datetime) -> None:
    if mode != "scheduled":
        return
    local = current.astimezone(MOSCOW)
    if local.date().isoformat() < "2026-11-08":
        raise ValueError("scheduled v6 posts cannot begin before 2026-11-08 in Moscow")
    start = datetime.combine(local.date(), time(10), tzinfo=MOSCOW)
    # GitHub scheduled events are best-effort: the 2026-11-08 run arrived at
    # 17:03 Moscow, beyond the former 3-hour lease. Accept one late run on
    # the same Moscow date, but never an overnight catch-up or a re-run.
    # prepare_next independently enforces one verified "morning" slot/day.
    if local < start or local >= start + timedelta(minutes=660):
        raise ValueError("scheduled v6 slot is not due or is too late; no backfill")
    if os.environ.get("GITHUB_RUN_ATTEMPT") != "1":
        raise ValueError("scheduled re-run forbidden")


def require_quote_only(post: QuoteV6NativePost) -> None:
    """Reject editorial prose at the dispatch boundary, not when reading historical receipts."""
    gap = "\n\n" if post.presentation_style == "editorial_short_v6" else "\n"
    expected = f"{post.quote_text}{gap}{post.attribution_line}\n\n{post.hashtags}"
    if post.presentation_style == "editorial_l1_v3" or post.text != expected:
        raise SemanticApprovalHold(f"quote-only lane forbids editorial prose: {post.publication_id}")


def make_rendered(post: QuoteV6NativePost) -> tuple[str, str, tuple]:
    """Re-derive Telegram entities from reviewed HTML, never from guessed prose."""
    import html
    import re

    if post.presentation_style == "editorial_l1_v3":
        plain_parts: list[str] = []
        entities: list[TelegramTextEntity] = []
        stack: list[tuple[str, int]] = []
        utf16_offset = 0
        tag_map = {"b": "bold", "i": "italic", "blockquote": "blockquote"}
        for token in re.split(r"(</?(?:b|i|blockquote)>)", post.html_text):
            if not token:
                continue
            if token.startswith("</") and token.endswith(">"):
                tname = token[2:-1]
                if not stack or stack[-1][0] != tname:
                    raise ValueError("unbalanced closing tag in editorial_l1_v3 HTML")
                _, start = stack.pop()
                entities.append(TelegramTextEntity(type=tag_map[tname], offset=start, length=utf16_offset - start))
            elif token.startswith("<") and token.endswith(">"):
                tname = token[1:-1]
                if tname not in tag_map:
                    raise ValueError("unsupported tag in editorial_l1_v3 HTML")
                stack.append((tname, utf16_offset))
            else:
                if "<" in token or ">" in token:
                    raise ValueError("unescaped angle bracket in editorial_l1_v3 HTML")
                piece = html.unescape(token)
                plain_parts.append(piece)
                utf16_offset += len(piece.encode("utf-16-le")) // 2
        if stack:
            raise ValueError("unclosed tag in editorial_l1_v3 HTML")
        plain_text = "".join(plain_parts)
        if plain_text != post.text:
            raise ValueError("source-bound v6 formatting differs from canonical native rendering")
        ordered = tuple(sorted(entities, key=lambda e: (e.offset, -e.length, e.type)))
        return post.html_text, plain_text, ordered

    builder = _RenderBuilder()
    gap = "\n\n" if post.presentation_style == "editorial_short_v6" else "\n"
    if post.presentation_style in {"inline_emphasis", "editorial_short_v3", "editorial_short_v6"}:
        body, separator, _remainder = post.html_text.rpartition(gap + "<i>")
        if not separator:
            raise ValueError("reviewed inline body and attribution are not separable")
        for piece in re.split(r"(<b>.*?</b>|<i>.*?</i>)", body, flags=re.DOTALL):
            if not piece:
                continue
            if piece.startswith("<b>") and piece.endswith("</b>"):
                builder.append_styled(html.unescape(piece[3:-4]), "bold")
            elif piece.startswith("<i>") and piece.endswith("</i>"):
                builder.append_styled(html.unescape(piece[3:-4]), "italic")
            else:
                builder.append(html.unescape(piece))
    else:
        builder.append_styled(post.quote_text, "blockquote")
    builder.append(gap)
    builder.append_styled(post.attribution_line, "italic")
    builder.append("\n\n")
    builder.append(post.hashtags)
    if builder.html_text != post.html_text or builder.text != post.text:
        raise ValueError("source-bound v6 formatting differs from canonical native rendering")
    return builder.html_text, builder.text, builder.entities


def init(root: Path) -> None:
    queue = release_and_queue(root)
    guard_cross_track(root)
    path = root / STATE_PATH / STATE_LEDGER
    if path.exists():
        existing = load_ledger(path, queue)
        print(
            json.dumps(
                {"already_initialized": True, "entries": len(existing.entries), "queue_digest": existing.queue_digest}
            )
        )
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    save_ledger(path, initialize_ledger(queue))
    print(json.dumps({"initialized": True, "entries": 30, "queue_digest": queue.digest}))


def prepare(root: Path, *, mode: str, expected_id: str | None) -> int:
    if mode not in {"manual", "scheduled"}:
        raise ValueError("prepare is allowed only for the publish modes: manual or scheduled")
    queue = dispatch_release_and_queue(root)
    path = root / STATE_PATH / STATE_LEDGER
    ledger = load_ledger(path, queue)
    guard_cross_track(root)
    now = utc_now()
    post, reason = strict_next_post(queue, ledger)
    if post is None:
        if reason != "queue complete":
            raise ValueError(f"{reason}; reconcile without replay")
        print(json.dumps({"prepared": False, "reason": reason}))
        return 3
    if mode == "manual" and not expected_id:
        raise ValueError("manual dispatch requires an explicit publication ID")
    if mode == "manual" and expected_id != post.publication_id:
        raise ValueError("manual publication ID is not the strict next pending v6 publication")
    if mode == "scheduled" and expected_id is not None:
        raise ValueError("scheduled dispatch must not carry an explicit publication ID")
    closed_reason = daily_slot_closed_reason(
        ledger,
        mode=mode,
        scheduled_slot="morning" if mode == "scheduled" else None,
        now=now,
    )
    if closed_reason is not None:
        print(json.dumps({"prepared": False, "reason": closed_reason}))
        return 3
    if mode == "scheduled":
        local_now = now.astimezone(MOSCOW)
        window_start = datetime.combine(local_now.date(), time(10), tzinfo=MOSCOW)
        if local_now < window_start:
            print(
                json.dumps(
                    {
                        "prepared": False,
                        "reason": "scheduled_slot_not_open_yet",
                        "detail": f"scheduled morning slot opens at 10:00 Europe/Moscow (now {local_now.strftime('%H:%M')} MSK)",
                    }
                )
            )
            return 3
    # Expected editorial HOLD is a safe no-op, not a failed provider attempt.
    # No target lookup, intent or protected-state write occurs on this path.
    try:
        require_quote_only(post)
        require_semantic_approval(root, queue, post)
    except SemanticApprovalHold as exc:
        print(json.dumps({"prepared": False, "reason": "editorial_hold", "detail": str(exc)}, ensure_ascii=False))
        return 3
    # A blocked editorial release is never a due slot; an approved late run
    # still fails closed before any Telegram preflight or protected-state write.
    validate_schedule(mode, now)
    proof, _token = target_from_provider()
    result = prepare_next(
        queue,
        ledger,
        run_id=os.environ["GITHUB_RUN_ID"],
        run_attempt=os.environ["GITHUB_RUN_ATTEMPT"],
        github_sha=os.environ["GITHUB_SHA"],
        github_workflow_sha=os.environ["GITHUB_WORKFLOW_SHA"],
        mode=mode,
        target=proof,
        expected_publication_id=expected_id,
        scheduled_slot="morning" if mode == "scheduled" else None,
        now=now,
        remote_claim_required=True,
    )
    if result.envelope is None:
        print(json.dumps({"prepared": False, "reason": result.reason}))
        return 3
    make_rendered(post)
    save_model(root / ".runtime/lordchrist-v6-dispatch.json", result.envelope)
    save_model(root / ".runtime/lordchrist-v6-target-proof.json", proof)
    save_ledger(path, ledger)
    print(json.dumps({"prepared": True, "publication_id": post.publication_id, "payload_sha256": post.payload_sha256}))
    return 0


def _committed_v6_dispatch(
    root: Path, ledger: TelegramLedger, run: str, attempt: str
) -> tuple[Path, Path, str, DispatchEnvelope]:
    if any(not value.isascii() or not value.isdecimal() or value.startswith("0") for value in (run, attempt)):
        raise ValueError("quote-v6 intent requires exact positive numeric run provenance")
    state_root = root.resolve() / STATE_PATH
    if state_root.resolve() != state_root:
        raise ValueError("quote-v6 protected checkout must not be redirected")
    if Path(_state_git(state_root, "rev-parse", "--show-toplevel")).resolve() != state_root:
        raise ValueError("quote-v6 dispatch requires its canonical state checkout")
    _require_state_origin(state_root)
    evidence = Path("content/telegram/lordchrist/dispatches/v6") / f"{run}-{attempt}"
    dispatch_rel = evidence / "dispatch.json"
    base = _state_git(state_root, "rev-parse", "HEAD")
    for path in (STATE_LEDGER, dispatch_rel):
        relative = path.as_posix()
        if (state_root / path).resolve() != state_root / path:
            raise ValueError("quote-v6 ledger or dispatch path is redirected")
        if _state_git(state_root, "ls-files", "-v", "--", relative) != f"H {relative}":
            raise ValueError("quote-v6 requires tracked ledger and committed dispatch")
    committed_ledger = TelegramLedger.model_validate(
        json.loads(
            _state_git(state_root, "show", f"{base}:{STATE_LEDGER.as_posix()}"), object_pairs_hook=unique_json_object
        )
    )
    committed_dispatch = DispatchEnvelope.model_validate(
        json.loads(
            _state_git(state_root, "show", f"{base}:{dispatch_rel.as_posix()}"), object_pairs_hook=unique_json_object
        )
    )
    if committed_ledger != ledger or (committed_dispatch.workflow_run_id, committed_dispatch.workflow_run_attempt) != (
        run,
        attempt,
    ):
        raise ValueError("quote-v6 runtime differs from committed ledger or dispatch")
    return state_root, evidence, base, committed_dispatch


def _consume_v6_intent(
    root: Path,
    queue: QuoteV6NativeQueue,
    ledger: TelegramLedger,
    envelope: DispatchEnvelope,
) -> None:
    """Bind the existing V6 evidence directory to one protected-state CAS winner."""
    if not envelope.intent_id.startswith(REMOTE_CLAIM_INTENT_PREFIX):
        raise ValueError("legacy quote-v6 intent is recovery-only; never resend")
    run, attempt = envelope.workflow_run_id, envelope.workflow_run_attempt
    state_root, evidence, base, committed_dispatch = _committed_v6_dispatch(root, ledger, run, attempt)
    if committed_dispatch != envelope:
        raise ValueError("quote-v6 runtime differs from committed ledger or dispatch")
    verify_persisted_intent(queue, ledger, committed_dispatch)
    consume_dispatch_claim(
        state_root,
        "state/lordchrist-telegram",
        state_root / evidence / "claim.json",
        envelope.model_dump_json(),
        base,
        _state_git,
    )


def _require_current_main_before_mutation() -> None:
    require_exact_current_main_ref(
        api_url=os.environ.get("GITHUB_API_URL", "https://api.github.com"),
        repository=os.environ.get("GITHUB_REPOSITORY", ""),
        token=os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN", ""),
        head_sha=os.environ.get("GITHUB_SHA", ""),
    )


def _require_v6_send_window(envelope: DispatchEnvelope, now: datetime) -> None:
    prepared = envelope.prepared_at_utc
    if (
        not timedelta(0) <= now - prepared <= timedelta(minutes=15)
        or prepared.astimezone(MOSCOW).date() != now.astimezone(MOSCOW).date()
    ):
        raise ValueError("prepared v6 dispatch expired before provider call; reconcile without replay")
    validate_schedule(envelope.dispatch_mode, prepared)
    validate_schedule(envelope.dispatch_mode, now)


def send(root: Path) -> int:
    queue = dispatch_release_and_queue(root)
    path = root / STATE_PATH / STATE_LEDGER
    ledger = load_ledger(path, queue)
    envelope = load_dispatch(root / ".runtime/lordchrist-v6-dispatch.json")
    entry = verify_persisted_intent(queue, ledger, envelope)
    guard_cross_track(root)
    post = next(p for p in queue.posts if p.publication_id == envelope.publication_id)
    require_quote_only(post)
    rich, plain, entities = make_rendered(post)
    if envelope.text != plain or envelope.payload_sha256 != post.payload_sha256:
        raise ValueError("persisted dispatch does not bind exact native v6 content")
    # Re-check the exact approved PR and digest before the irreversible POST.
    require_semantic_approval(root, queue, post)
    _require_v6_send_window(envelope, utc_now())
    token = os.environ["LORDCHRIST_TELEGRAM_BOT_TOKEN"].strip()
    if not token:
        raise RuntimeError("missing Telegram credential")
    _require_current_main_before_mutation()
    _consume_v6_intent(root, queue, ledger, envelope)
    # The claim push is a separate mutation: re-read exact main after that
    # transaction and immediately before the provider call, without accepting ancestry.
    _require_v6_send_window(envelope, utc_now())
    _require_current_main_before_mutation()
    # Never retry sendMessage. If outcome is ambiguous, leave a blocking may_exist state.
    import httpx

    rejection = None
    try:
        with httpx.Client(timeout=httpx.Timeout(connect=15, read=45, write=30, pool=15), trust_env=False) as client:
            msg = _api_call(
                client,
                api_base="https://api.telegram.org",
                token=token,
                method="sendMessage",
                mutation=True,
                payload={
                    "chat_id": envelope.target.chat_id,
                    "text": rich,
                    "parse_mode": "HTML",
                    "link_preview_options": {"is_disabled": True},
                },
            )
        if not isinstance(msg, dict) or not isinstance(msg.get("chat"), dict):
            raise TelegramApiError("provider message identity missing", provider_effect="may_exist")
        chat = msg["chat"]
        if (
            type(chat.get("id")) is not int
            or chat.get("id") != EXPECTED_CHAT_ID
            or str(chat.get("username", "")).casefold() != "lordchrist"
            or chat.get("type") != "channel"
        ):
            raise TelegramApiError("provider target differs from exact @lordchrist", provider_effect="may_exist")
        if msg.get("text") != plain or not formatting_entities_match(entities, msg.get("entities")):
            raise TelegramApiError("provider text or formatting differs", provider_effect="may_exist")
        mid = msg.get("message_id")
        if type(mid) is not int or mid < 1 or any(other.message_id == mid for other in ledger.entries.values()):
            raise TelegramApiError("provider message id invalid", provider_effect="may_exist")
        entry.state = "published"
        entry.provider_effect = "verified"
        entry.message_id = mid
        entry.message_url = f"https://t.me/lordchrist/{mid}"
        entry.published_at_utc = utc_now()
        entry.last_error = None
    except TelegramApiError as exc:
        entry.last_error = str(exc)[:800]
        if exc.provider_effect == "may_exist":
            entry.state = "unknown"
            entry.provider_effect = "may_exist"
        else:
            entry.state = "failed"
            entry.provider_effect = exc.provider_effect
            entry.intent_id = None
            rejection = {
                "code": exc.rejection_code,
                "retryable": exc.retryable,
                "retry_after_seconds": exc.retry_after_seconds,
            }
            if exc.retryable is True:
                # Anchor the delay at the response, never at intent preparation.
                rejection["observed_at_utc"] = utc_now().isoformat()
                rejection["payload_sha256"] = envelope.payload_sha256
    except Exception as exc:
        # No duplicate after uncertain transport or provider parsing.
        entry.state = "unknown"
        entry.provider_effect = "may_exist"
        entry.last_error = f"unexpected provider outcome: {type(exc).__name__}"
    save_ledger(path, ledger)
    outcome = {
        "publication_id": post.publication_id,
        "queue_digest": queue.digest,
        "state": entry.state,
        "provider_effect": entry.provider_effect,
        "message_id": entry.message_id,
        "message_url": entry.message_url,
        "intent_id": envelope.intent_id,
        "run_id": envelope.workflow_run_id,
        "attempt": envelope.workflow_run_attempt,
    }
    if rejection is not None:
        outcome["rejection"] = rejection
    (root / ".runtime").mkdir(exist_ok=True)
    (root / ".runtime/lordchrist-v6-outcome.json").write_text(
        json.dumps(outcome, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(outcome, ensure_ascii=False))
    return 0 if entry.state == "published" else 6


def migrate_pending_restyle(root: Path) -> None:
    """One-time, exact 11-published/19-pending ledger rebinding; sends nothing.

    The existing state is loaded with the OLD source digest. Published entries
    are immutable, and any intervening publication/intent fails closed.
    """
    from scripts.lordchrist_quote_v6_restyle import V1_MANIFEST_PATH, build_restyle_preview

    old_queue = build_quote_v6_native_queue(root / SOURCE_PATH)
    proposed = build_restyle_preview(root, manifest_path=V1_MANIFEST_PATH)
    new_queue = build_restyled_quote_v6_native_queue(root, manifest_path=V1_MANIFEST_PATH)
    if (
        proposed["original_queue_digest"] != old_queue.digest
        or proposed["prospective_queue_digest"] != new_queue.digest
    ):
        raise ValueError("restyle source and release identities differ")
    path = root / STATE_PATH / STATE_LEDGER
    old_ledger = load_ledger(path, old_queue)
    # The manifest holds the identifiers, not an ordinal prefix: source #13
    # has published while #9 and #12 remain pending due to author rotation.
    published_ids = {p["publication_id"] for p in proposed["published_immutable"]}
    pending_ids = {p["publication_id"] for p in proposed["items"]}
    if set(old_ledger.entries) != published_ids | pending_ids:
        raise ValueError("migrate requires exact complete original ledger coverage")
    old_by_id = {p.publication_id: p for p in old_queue.posts}
    new_by_id = {p.publication_id: p for p in new_queue.posts}
    for publication_id, entry in old_ledger.entries.items():
        if publication_id in published_ids:
            if (
                entry.state != "published"
                or entry.provider_effect != "verified"
                or not entry.message_id
                or new_by_id[publication_id].payload_sha256 != old_by_id[publication_id].payload_sha256
            ):
                raise ValueError("published history has advanced or is not immutable: " + publication_id)
        else:
            if (
                entry.state != "pending"
                or entry.provider_effect != "impossible"
                or entry.intent_id is not None
                or entry.workflow_run_id is not None
                or entry.message_id is not None
                or new_by_id[publication_id].payload_sha256 == old_by_id[publication_id].payload_sha256
            ):
                raise ValueError("pending card is not safely rebindable: " + publication_id)
    guard_cross_track(root)
    for publication_id in pending_ids:
        old_ledger.entries[publication_id].payload_sha256 = new_by_id[publication_id].payload_sha256
    old_ledger.queue_digest = new_queue.digest
    save_ledger(path, old_ledger)
    verified = load_ledger(path, new_queue)
    if sum(x.state == "published" for x in verified.entries.values()) != 11:
        raise ValueError("rebound ledger unexpectedly changed publication history")
    print(
        json.dumps(
            {
                "migrated": True,
                "new_queue_digest": new_queue.digest,
                "published_untouched": len(published_ids),
                "pending_rebound": len(pending_ids),
                "provider_effect": "impossible",
            },
            ensure_ascii=False,
        )
    )


def migrate_editorial_revision(root: Path) -> None:
    """Rebind only pending v1 payloads; preserve published records; no API sends."""
    from scripts.lordchrist_quote_v6_restyle import V1_MANIFEST_PATH

    previous_queue = build_restyled_quote_v6_native_queue(root, manifest_path=V1_MANIFEST_PATH)
    new_queue = build_restyled_quote_v6_native_queue(root)
    if previous_queue.digest != "sha256:62a15d4b19057509fb38023847ccbdbde319f9d428a9d6463074ae11b3940b03":
        raise ValueError("editorial v2 migration lost the exact live v1 baseline")
    path = root / STATE_PATH / STATE_LEDGER
    ledger = load_ledger(path, previous_queue)
    before = {p.publication_id: p for p in previous_queue.posts}
    after = {p.publication_id: p for p in new_queue.posts}
    if before.keys() != after.keys() or len(before) != 30:
        raise ValueError("editorial migration must preserve all 30 publication IDs")
    changed = []
    published = 0
    for publication_id, entry in ledger.entries.items():
        old_post, new_post = before[publication_id], after[publication_id]
        if entry.state == "published":
            if (
                entry.provider_effect != "verified"
                or not entry.message_id
                or entry.published_at_utc is None
                or new_post.payload_sha256 != old_post.payload_sha256
            ):
                raise ValueError("protected published history changed: " + publication_id)
            published += 1
            continue
        if (
            entry.state != "pending"
            or entry.provider_effect != "impossible"
            or entry.intent_id is not None
            or entry.workflow_run_id is not None
            or entry.message_id is not None
            or entry.last_error is not None
        ):
            raise ValueError("pending editorial migration is not safe: " + publication_id)
        if old_post.payload_sha256 != new_post.payload_sha256:
            changed.append(publication_id)
    if published != 11 or len(ledger.entries) - published != 19 or not changed:
        raise ValueError("editorial v2 migration requires exactly 11 verified and 19 pending with changes")
    guard_cross_track(root)
    for publication_id in changed:
        ledger.entries[publication_id].payload_sha256 = after[publication_id].payload_sha256
    ledger.queue_digest = new_queue.digest
    save_ledger(path, ledger)
    verified = load_ledger(path, new_queue)
    if sum(e.state == "published" for e in verified.entries.values()) != 11:
        raise ValueError("editorial migration disturbed published history")
    print(
        json.dumps(
            {
                "migrated": True,
                "kind": "editorial-v2",
                "published_unchanged": 11,
                "pending_preserved": 19,
                "pending_payload_rebound": len(changed),
                "new_digest": new_queue.digest,
                "provider_send": False,
            },
            ensure_ascii=False,
        )
    )


def migrate_editorial_v3(root: Path) -> None:
    """Rebind the 18 pending PR #1148 payloads on the exact 12-published / 18-pending ledger; sends nothing."""
    from scripts.lordchrist_quote_v6_restyle import MANIFEST_PATH as V2_MANIFEST_PATH

    previous_queue = build_restyled_quote_v6_native_queue(root, manifest_path=V2_MANIFEST_PATH)
    new_queue = build_editorial_v3_quote_v6_native_queue(root)
    if previous_queue.digest != PREVIOUS_V2_DIGEST:
        raise ValueError("editorial v3 migration lost the exact live v2 baseline")
    path = root / STATE_PATH / STATE_LEDGER
    ledger = load_ledger(path, previous_queue)
    before = {p.publication_id: p for p in previous_queue.posts}
    after = {p.publication_id: p for p in new_queue.posts}
    if before.keys() != after.keys() or len(before) != 30:
        raise ValueError("editorial v3 migration must preserve all 30 publication IDs")
    changed: list[str] = []
    published = 0
    for publication_id, entry in ledger.entries.items():
        old_post, new_post = before[publication_id], after[publication_id]
        if entry.state == "published":
            if (
                entry.provider_effect != "verified"
                or not entry.message_id
                or entry.published_at_utc is None
                or new_post.payload_sha256 != old_post.payload_sha256
                or new_post.html_text != old_post.html_text
            ):
                raise ValueError("protected published history changed: " + publication_id)
            published += 1
            continue
        if (
            entry.state != "pending"
            or entry.provider_effect != "impossible"
            or entry.intent_id is not None
            or entry.workflow_run_id is not None
            or entry.message_id is not None
            or entry.last_error is not None
            or old_post.payload_sha256 == new_post.payload_sha256
        ):
            raise ValueError("pending editorial v3 migration is not safe: " + publication_id)
        changed.append(publication_id)
    if published != 12 or len(changed) != 18:
        raise ValueError("editorial v3 migration requires exactly 12 verified and 18 pending with changes")
    guard_cross_track(root)
    for publication_id in changed:
        ledger.entries[publication_id].payload_sha256 = after[publication_id].payload_sha256
    ledger.queue_digest = new_queue.digest
    save_ledger(path, ledger)
    verified = load_ledger(path, new_queue)
    if sum(e.state == "published" for e in verified.entries.values()) != 12:
        raise ValueError("editorial v3 migration disturbed published history")
    print(
        json.dumps(
            {
                "migrated": True,
                "kind": "editorial-v3",
                "published_unchanged": 12,
                "pending_preserved": 18,
                "pending_payload_rebound": len(changed),
                "new_digest": new_queue.digest,
                "provider_send": False,
            },
            ensure_ascii=False,
        )
    )


def migrate_editorial_v5(root: Path) -> None:
    """Rebind exactly six pending quote-only payloads; preserve 14 receipts; never call Telegram."""
    previous_queue = build_editorial_v4_quote_v6_native_queue(root)
    new_queue = build_editorial_v5_quote_v6_native_queue(root)
    if previous_queue.digest != PREVIOUS_V4_DIGEST or new_queue.digest != EXPECTED_DIGEST:
        raise ValueError("editorial v5 migration lost its exact v4 baseline or v5 candidate")
    path = root / STATE_PATH / STATE_LEDGER
    ledger = load_ledger(path, previous_queue)
    before = {post.publication_id: post for post in previous_queue.posts}
    after = {post.publication_id: post for post in new_queue.posts}
    if before.keys() != after.keys() or len(before) != 30 or set(ledger.entries) != set(before):
        raise ValueError("editorial v5 migration must preserve exact coverage of all 30 publication IDs")

    published_ids = {publication_id for publication_id, entry in ledger.entries.items() if entry.state == "published"}
    pending_ids = {publication_id for publication_id, entry in ledger.entries.items() if entry.state == "pending"}
    if published_ids != set(PUBLISHED_MESSAGE_IDS) or pending_ids != EXPECTED_PENDING_IDS:
        raise ValueError("editorial v5 migration requires the exact 14-published / 16-pending ledger snapshot")

    changed: list[str] = []
    for publication_id, entry in ledger.entries.items():
        old_post, new_post = before[publication_id], after[publication_id]
        if entry.payload_sha256 != old_post.payload_sha256:
            raise ValueError("ledger does not bind the exact previous v4 payload: " + publication_id)
        if publication_id in PUBLISHED_MESSAGE_IDS:
            if (
                entry.provider_effect != "verified"
                or entry.message_id != PUBLISHED_MESSAGE_IDS[publication_id]
                or entry.message_url != f"https://t.me/lordchrist/{PUBLISHED_MESSAGE_IDS[publication_id]}"
                or entry.published_at_utc is None
                or new_post.payload_sha256 != old_post.payload_sha256
                or new_post.html_text != old_post.html_text
                or new_post.text != old_post.text
            ):
                raise ValueError("published Telegram history must remain byte-for-byte immutable: " + publication_id)
            continue

        if (
            entry.state != "pending"
            or entry.provider_effect != "impossible"
            or entry.intent_id is not None
            or entry.workflow_run_id is not None
            or entry.workflow_run_attempt is not None
            or entry.dispatch_mode is not None
            or entry.scheduled_slot is not None
            or entry.github_sha is not None
            or entry.github_workflow_sha is not None
            or entry.attempted_at_utc is not None
            or entry.published_at_utc is not None
            or entry.resolved_at_utc is not None
            or entry.resolved_by is not None
            or entry.reconciliation_note is not None
            or entry.message_id is not None
            or entry.message_url is not None
            or entry.actual_chat_id is not None
            or entry.actual_chat_username is not None
            or entry.bot_id is not None
            or entry.bot_username is not None
            or entry.last_error is not None
        ):
            raise ValueError("pending card is not safely rebindable: " + publication_id)

        if publication_id in QUOTE_ONLY_V5_REPLACEMENTS:
            if (
                old_post.presentation_style != "editorial_l1_v3"
                or new_post.presentation_style != "editorial_short_v3"
                or old_post.payload_sha256 == new_post.payload_sha256
            ):
                raise ValueError(
                    "v5 replacement must convert the exact pending L1 card to quote-only: " + publication_id
                )
            changed.append(publication_id)
        elif new_post != old_post:
            raise ValueError("non-target pending payload changed during v5 migration: " + publication_id)

    if set(changed) != QUOTE_ONLY_V5_REPLACEMENTS or len(changed) != 6:
        raise ValueError("editorial v5 migration must rebind exactly the six owner-selected pending cards")

    guard_cross_track(root)
    for publication_id in changed:
        ledger.entries[publication_id].payload_sha256 = after[publication_id].payload_sha256
    ledger.queue_digest = new_queue.digest
    save_ledger(path, ledger)
    verified = load_ledger(path, new_queue)
    if (
        sum(entry.state == "published" for entry in verified.entries.values()) != 14
        or sum(entry.state == "pending" for entry in verified.entries.values()) != 16
        or {publication_id for publication_id, entry in verified.entries.items() if entry.state == "published"}
        != set(PUBLISHED_MESSAGE_IDS)
        or any(
            verified.entries[publication_id].message_id != message_id
            for publication_id, message_id in PUBLISHED_MESSAGE_IDS.items()
        )
    ):
        raise ValueError("v5 ledger verification failed: published receipts or pending coverage changed")
    print(
        json.dumps(
            {
                "migrated": True,
                "kind": "editorial-v5-pending-only",
                "published_unchanged": 14,
                "pending_preserved": 16,
                "pending_payload_rebound": len(changed),
                "rebound_publication_ids": sorted(changed),
                "unchanged_pending": sorted(EXPECTED_PENDING_IDS - QUOTE_ONLY_V5_REPLACEMENTS),
                "new_digest": new_queue.digest,
                "provider_send": False,
            },
            ensure_ascii=False,
        )
    )


SPACING_V6_PUBLISHED_IDS = {
    **PUBLISHED_MESSAGE_IDS,
    "lordchrist-calvin-prayer-opens-treasures": 1647,
    "lordchrist-ryle-sanctification-three-necessaries": 1645,
    "lordchrist-flavel-keeping-the-heart": 1638,
    "lordchrist-whitefield-almost-christian": 1640,
    "lordchrist-bunyan-preaching-call": 1648,
    "lordchrist-kuyper-near-unto-god": 1642,
    "lordchrist-bavinck-revelation": 1643,
    "lordchrist-watson-contentment-nature": 1651,
    "lordchrist-whitefield-method-of-grace-peace": 1652,
}


def migrate_attribution_spacing_v6(root: Path, *, confirm: str) -> None:
    """Rebind exactly seven pristine pending payloads, never publish or replay."""
    previous = release_and_queue(root)
    queue = active_release_and_queue(root)
    path = root / STATE_PATH / STATE_LEDGER
    if path.is_symlink() or not path.is_file():
        raise ValueError("exact existing protected quote ledger required")
    raw = path.read_bytes()
    snapshot = "sha256:" + hashlib.sha256(raw).hexdigest()
    if confirm != f"MIGRATE:attribution-spacing-v6:{queue.digest}:{snapshot}":
        raise ValueError("exact spacing candidate and ledger snapshot confirmation required")
    ledger = load_ledger(path, previous)
    before = ledger.model_copy(deep=True)
    by_id = {post.publication_id: post for post in queue.posts}
    if set(ledger.entries) != set(by_id) or set(by_id) != SPACING_V6_IDS | set(SPACING_V6_PUBLISHED_IDS):
        raise ValueError("spacing migration lost the exact 30-card coverage")
    for publication_id, entry in ledger.entries.items():
        if publication_id in SPACING_V6_IDS:
            extra = entry.model_dump(exclude={"publication_id", "payload_sha256", "state", "provider_effect"})
            if (
                entry.state != "pending"
                or entry.provider_effect != "impossible"
                or any(value is not None for value in extra.values())
                or entry.payload_sha256 == by_id[publication_id].payload_sha256
            ):
                raise ValueError("spacing migration requires a pristine pending card: " + publication_id)
        elif (
            entry.state != "published"
            or entry.provider_effect != "verified"
            or entry.message_id != SPACING_V6_PUBLISHED_IDS[publication_id]
            or entry.payload_sha256 != by_id[publication_id].payload_sha256
        ):
            raise ValueError("spacing migration must preserve the exact verified history: " + publication_id)
    guard_cross_track(root)
    for publication_id in SPACING_V6_IDS:
        ledger.entries[publication_id].payload_sha256 = by_id[publication_id].payload_sha256
    ledger.queue_digest = queue.digest
    if path.read_bytes() != raw:
        raise ValueError("protected quote ledger changed during migration preparation")
    save_ledger(path, ledger)
    verified = load_ledger(path, queue)
    if verified != ledger or any(
        verified.entries[publication_id] != before.entries[publication_id]
        for publication_id in SPACING_V6_PUBLISHED_IDS
    ):
        raise ValueError("spacing migration changed verified history")
    print(
        json.dumps(
            {
                "migrated": True,
                "kind": "attribution-spacing-v6-pending-only",
                "published_unchanged": 23,
                "pending_preserved": 7,
                "pending_payload_rebound": 7,
                "new_digest": queue.digest,
                "provider_send": False,
            }
        )
    )


REBIND_CONFIRM_PREFIX = "REBIND"


def _load_rebindable_ledger(
    path: Path,
    *,
    queue: QuoteV6NativeQueue,
    predecessor: QuoteV6NativeQueue,
    raw_snapshot: bytes | None = None,
) -> TelegramLedger:
    """Strictly load a snapshot bound to the reviewed predecessor/candidate pair."""

    if path.is_symlink() or not path.is_file():
        raise ValueError("exact existing protected quote ledger required")
    try:
        raw = path.read_bytes() if raw_snapshot is None else raw_snapshot
        payload = json.loads(raw, object_pairs_hook=unique_json_object)
        if not isinstance(payload, dict) or type(payload.get("schema_version")) is not int:
            raise ValueError("quote ledger schema_version must be an integer")
        ledger = TelegramLedger.model_validate(payload)
    except (OSError, json.JSONDecodeError, ValidationError, ValueError) as exc:
        raise ValueError(f"invalid protected quote ledger: {exc}") from exc

    if predecessor.digest != EXPECTED_DIGEST or queue.digest != SPACING_V6_DIGEST:
        raise ValueError("rebind is limited to the explicitly reviewed predecessor/candidate pair")
    if ledger.queue_digest not in {predecessor.digest, queue.digest}:
        raise ValueError("rebind ledger queue digest is not a recognized predecessor or candidate")
    previous_by_id = predecessor.post_by_id
    candidate_by_id = queue.post_by_id
    expected_ids = set(candidate_by_id)
    if set(previous_by_id) != expected_ids or set(ledger.entries) != expected_ids:
        missing = sorted(expected_ids - set(ledger.entries))
        extra = sorted(set(ledger.entries) - expected_ids)
        raise ValueError(f"rebind coverage differs from the reviewed pair; missing={missing}, extra={extra}")

    for publication_id, entry in ledger.entries.items():
        previous_hash = previous_by_id[publication_id].payload_sha256
        candidate_hash = candidate_by_id[publication_id].payload_sha256
        if entry.payload_sha256 not in {previous_hash, candidate_hash}:
            raise ValueError("ledger payload has no reviewed predecessor/candidate binding: " + publication_id)
        if entry.state == "published":
            # Published history is immutable, but a verified row may already
            # carry the reviewed candidate payload even when its predecessor
            # payload differs (for example, a candidate item published before
            # the remaining pending rows were rebound). Do not normalize that
            # row to the predecessor or rewrite its receipt; require its exact
            # persisted hash to be the candidate hash.
            if entry.payload_sha256 != candidate_hash or entry.provider_effect != "verified":
                raise ValueError("rebind must preserve the exact candidate-bound verified history: " + publication_id)
        elif entry.state != "pending":
            raise ValueError("rebind accepts only immutable verified history and pending targets: " + publication_id)
    return ledger


def rebind_pending_payloads(
    root: Path,
    *,
    pending_ids: tuple[str, ...],
    confirm: str,
    queue: QuoteV6NativeQueue | None = None,
) -> dict[str, Any]:
    """Rebind only untouched pending payloads from the reviewed predecessor.

    The ledger's published/pending split may advance, but the ledger digest and
    every payload must remain bound to the exact reviewed predecessor/candidate
    pair. No provider-attempt trace on a target is accepted.
    """

    candidate = queue or active_release_and_queue(root)
    predecessor = release_and_queue(root)
    path = root / STATE_PATH / STATE_LEDGER
    raw = path.read_bytes()
    snapshot = "sha256:" + hashlib.sha256(raw).hexdigest()
    expected_confirm = f"{REBIND_CONFIRM_PREFIX}:{candidate.digest}:{snapshot}"
    if confirm != expected_confirm:
        raise ValueError("exact candidate and ledger snapshot confirmation required")

    targets = tuple(dict.fromkeys(pending_ids))
    if not targets:
        raise ValueError("rebind requires at least one exact pending publication id")
    original = _load_rebindable_ledger(path, queue=candidate, predecessor=predecessor, raw_snapshot=raw)
    candidate_by_id = candidate.post_by_id
    unknown = [publication_id for publication_id in targets if publication_id not in candidate_by_id]
    if unknown:
        raise ValueError("rebind target is absent from the immutable candidate: " + ", ".join(unknown))

    for publication_id, entry in original.entries.items():
        candidate_hash = candidate_by_id[publication_id].payload_sha256
        if entry.state == "pending":
            if publication_id not in targets and entry.payload_sha256 != candidate_hash:
                raise ValueError("rebind must cover every pending card still carrying a predecessor payload")
            if publication_id in targets:
                if entry.provider_effect != "impossible":
                    raise ValueError("rebind target carries provider-attempt evidence: " + publication_id)
                attempt_fields = entry.model_dump(
                    exclude={"publication_id", "payload_sha256", "state", "provider_effect"}
                )
                if any(value is not None for value in attempt_fields.values()):
                    raise ValueError("rebind target carries provider-attempt evidence: " + publication_id)
        elif entry.payload_sha256 != candidate_hash:
            raise ValueError("rebind must preserve candidate-bound immutable history: " + publication_id)

    proposed = original.model_copy(deep=True)
    rebound: list[str] = []
    for publication_id in targets:
        entry = proposed.entries[publication_id]
        if entry.state != "pending":
            raise ValueError("rebind target is not pending: " + publication_id)
        candidate_hash = candidate_by_id[publication_id].payload_sha256
        if entry.payload_sha256 != candidate_hash:
            entry.payload_sha256 = candidate_hash
            rebound.append(publication_id)

    digest_rebound = proposed.queue_digest != candidate.digest
    proposed.queue_digest = candidate.digest
    # Validate the complete intended state before touching the protected file.
    proposed = TelegramLedger.model_validate(proposed.model_dump(mode="json"))
    for publication_id, entry in proposed.entries.items():
        if entry.payload_sha256 != candidate_by_id[publication_id].payload_sha256:
            raise ValueError("proposed ledger does not fully bind the candidate payload: " + publication_id)
    for publication_id, entry in proposed.entries.items():
        if publication_id not in targets and entry != original.entries[publication_id]:
            raise ValueError("proposed rebind changes immutable history: " + publication_id)

    guard_cross_track(root)
    changed = bool(rebound) or digest_rebound
    if changed:
        if path.read_bytes() != raw:
            raise ValueError("protected quote ledger changed during rebind preparation")
        save_ledger(path, proposed)

    verified = _load_rebindable_ledger(path, queue=candidate, predecessor=predecessor)
    if verified != proposed:
        raise ValueError("persisted rebind does not equal the fully validated candidate ledger")
    result = {
        "rebound": changed,
        "kind": "composable-pending-rebind",
        "candidate_digest": candidate.digest,
        "pending_payload_rebound": len(rebound),
        "rebound_publication_ids": sorted(rebound),
        "digest_rebound": digest_rebound,
        "provider_send": False,
    }
    print(json.dumps(result, ensure_ascii=False))
    return result


def skip_rights_blocked_item(root: Path, *, publication_id: str, reason: str, resolved_by: str) -> None:
    """Isolate an item with a concrete unresolved rights blocker without provider sends."""
    queue = dispatch_release_and_queue(root)
    path = root / STATE_PATH / STATE_LEDGER
    ledger = load_ledger(path, queue)
    guard_cross_track(root)
    if publication_id not in ledger.entries or ledger.entries[publication_id].state != "pending":
        raise ValueError("rights isolation requires a pending publication")
    # Rights evidence is bound to the pre-spacing candidate, just as for send.
    previous = release_and_queue(root)
    post = next((item for item in previous.posts if item.publication_id == publication_id), None)
    if post is None or bound_review(root, previous, post).get("rights_clearance") != "not_cleared":
        raise ValueError(
            f"cannot skip cleared or unknown publication {publication_id}: requires evidenced rights blocker"
        )
    entry = resolve_entry(
        ledger,
        publication_id,
        resolution="skip",
        evidence_note=reason,
        resolved_by=resolved_by,
        now=utc_now(),
    )
    save_ledger(path, ledger)
    print(
        json.dumps(
            {
                "skipped": True,
                "publication_id": publication_id,
                "state": entry.state,
                "provider_effect": entry.provider_effect,
                "reconciliation_note": entry.reconciliation_note,
            },
            ensure_ascii=False,
        )
    )


def _bound_v6_failure(
    root: Path, queue: QuoteV6NativeQueue, ledger: TelegramLedger, publication_id: str
) -> tuple[Path, Path, str, DispatchEnvelope]:
    entry = ledger.entries[publication_id]
    # The local ledger alone cannot distinguish a retryable 429 from a 400.
    # Bind the persisted outcome and dispatch to the same committed state snapshot.
    run, attempt = entry.workflow_run_id or "", entry.workflow_run_attempt or ""
    state_root, evidence, base, dispatch = _committed_v6_dispatch(root, ledger, run, attempt)
    verify_dispatch_against_queue(queue, dispatch)
    if (
        dispatch.publication_id != publication_id
        or not dispatch.intent_id.startswith(REMOTE_CLAIM_INTENT_PREFIX)
        or dispatch.github_sha != entry.github_sha
        or dispatch.github_workflow_sha != entry.github_workflow_sha
        or dispatch.dispatch_mode != entry.dispatch_mode
        or dispatch.scheduled_slot != entry.scheduled_slot
        or dispatch.target.chat_id != EXPECTED_CHAT_ID
        or dispatch.target.chat_username != entry.actual_chat_username
        or dispatch.target.bot_username.casefold() != (entry.bot_username or "").casefold()
        or dispatch.target.chat_id != entry.actual_chat_id
        or dispatch.target.bot_id != entry.bot_id
        or dispatch.prepared_at_utc != entry.attempted_at_utc
    ):
        raise ValueError("terminal dispatch evidence differs from the failed entry")
    return state_root, evidence, base, dispatch


def _retry_history(
    state_root: Path, base: str, queue: QuoteV6NativeQueue, latest: DispatchEnvelope
) -> tuple[RetryAttempt, ...]:
    """Read only committed artifacts. Missing attempts cannot reset the budget."""
    directory = "content/telegram/lordchrist/dispatches/v6"
    paths = _state_git(state_root, "ls-tree", "-r", "--name-only", base, "--", directory).splitlines()
    folders = {Path(path).parent for path in paths}
    history: list[RetryAttempt] = []

    def read(folder: Path, name: str) -> dict:
        raw = _state_git(state_root, "show", f"{base}:{folder.as_posix()}/{name}.json")
        data = json.loads(raw, object_pairs_hook=unique_json_object)
        if not isinstance(data, dict):
            raise ValueError("malformed V6 evidence")
        return data

    for folder in folders:
        raw = read(folder, "dispatch")
        if not isinstance(raw.get("publication_id"), str):
            raise ValueError("unidentified V6 dispatch")
        if raw["publication_id"] != latest.publication_id:
            continue
        dispatch = DispatchEnvelope.model_validate(raw)
        verify_dispatch_against_queue(queue, dispatch)
        if (
            folder != Path(directory) / f"{dispatch.workflow_run_id}-{dispatch.workflow_run_attempt}"
            or dispatch.dispatch_mode != "scheduled"
            or dispatch.scheduled_slot != "morning"
            or dispatch.target.chat_id != latest.target.chat_id
            or dispatch.target.bot_id != latest.target.bot_id
            or not dispatch.intent_id.startswith(REMOTE_CLAIM_INTENT_PREFIX)
            or DispatchEnvelope.model_validate(read(folder, "claim")) != dispatch
        ):
            raise ValueError("unbound scheduled dispatch")
        outcome = read(folder, "outcome")
        rejection = outcome.pop("rejection", None)
        effect = outcome.get("provider_effect")
        if (
            outcome
            != {
                "publication_id": dispatch.publication_id,
                "queue_digest": dispatch.queue_digest,
                "intent_id": dispatch.intent_id,
                "run_id": dispatch.workflow_run_id,
                "attempt": dispatch.workflow_run_attempt,
                "state": "failed",
                "provider_effect": effect,
                "message_id": None,
                "message_url": None,
            }
            or not isinstance(rejection, dict)
            or set(rejection) != {"code", "retryable", "retry_after_seconds", "observed_at_utc", "payload_sha256"}
        ):
            raise ValueError("missing exact V6 failure outcome")
        code = rejection["code"]
        if effect == "confirmed_absent":
            if type(code) is not int or code != 429:
                raise ValueError("not an explicit throttle")
        elif effect != "not_dispatched" or code is not None or rejection["retry_after_seconds"] is not None:
            raise ValueError("unproven transport failure")
        observed = rejection["observed_at_utc"]
        if rejection["payload_sha256"] != dispatch.payload_sha256 or not isinstance(observed, str):
            raise ValueError("missing retry observation or mismatched payload")
        history.append(
            RetryAttempt(
                intent_id=dispatch.intent_id,
                workflow_run_id=dispatch.workflow_run_id,
                workflow_run_attempt=dispatch.workflow_run_attempt,
                release_digest=dispatch.queue_digest,
                payload_digest=dispatch.payload_sha256,
                dispatch_mode=dispatch.dispatch_mode,
                attempted_at_utc=dispatch.prepared_at_utc,
                observed_at_utc=datetime.fromisoformat(observed),
                provider_effect=effect,
                retryable=rejection["retryable"],
                retry_after_seconds=rejection["retry_after_seconds"],
            )
        )
    history.sort(key=lambda item: item.attempted_at_utc)
    if not history or history[-1].intent_id != latest.intent_id:
        raise ValueError("ledger is not the final recorded attempt")
    return tuple(history)


def review_failed_retry(root: Path, queue: QuoteV6NativeQueue, ledger: TelegramLedger, now: datetime) -> RetryDecision:
    """Diagnostic only: every disposition leaves the writer blocked."""
    publication_id = blocking_publication_id(queue, ledger)
    if publication_id is None or ledger.entries[publication_id].state != "failed":
        return RetryDecision("RECONCILE_REQUIRED", "no proven failed head")
    try:
        state, _, base, latest = _bound_v6_failure(root, queue, ledger, publication_id)
        history = _retry_history(state, base, queue, latest)
        if _state_git(state, "rev-parse", "HEAD") != base:
            raise ValueError("state changed during review")
        start = datetime.combine(now.astimezone(MOSCOW).date(), time(10), tzinfo=MOSCOW)
        return plan_recorded_retry(
            history,
            release_digest=queue.digest,
            payload_digest=latest.payload_sha256,
            dispatch_mode="scheduled",
            provider_effect=ledger.entries[publication_id].provider_effect,
            now=now,
            window_start=start,
            window_end=start + timedelta(minutes=660),
            next_run_id=os.environ.get("GITHUB_RUN_ID", ""),
            next_run_attempt=os.environ.get("GITHUB_RUN_ATTEMPT", ""),
        )
    except (ValueError, OverflowError, OSError):
        # Do not forward untrusted evidence or Git output into Actions annotations.
        return RetryDecision("RECONCILE_REQUIRED", "missing or inconsistent committed retry evidence")


def resolve_blocked_item(
    root: Path,
    *,
    publication_id: str,
    reason: str,
    resolved_by: str,
) -> None:
    """Local skip only: no requeue, ambiguous reconciliation or implicit retry."""
    queue = dispatch_release_and_queue(root)
    path = root / STATE_PATH / STATE_LEDGER
    ledger = load_ledger(path, queue)
    guard_cross_track(root)
    entry = ledger.entries.get(publication_id)
    if entry is None:
        raise ValueError(f"unknown publication_id: {publication_id}")
    if entry.state != "failed" or entry.provider_effect != "confirmed_absent":
        raise ValueError("resolve-blocked requires a terminal entry with confirmed absence")
    if blocking_publication_id(queue, ledger) != publication_id:
        raise ValueError("resolution must name the exact strict blocker")

    state_root, evidence, base, dispatch = _bound_v6_failure(root, queue, ledger, publication_id)
    run, attempt = dispatch.workflow_run_id, dispatch.workflow_run_attempt
    outcome = json.loads(
        _state_git(state_root, "show", f"{base}:{evidence.as_posix()}/outcome.json"),
        object_pairs_hook=unique_json_object,
    )
    expected = {
        "publication_id": publication_id,
        "queue_digest": queue.digest,
        "state": "failed",
        "provider_effect": "confirmed_absent",
        "message_id": None,
        "message_url": None,
        "intent_id": dispatch.intent_id,
        "run_id": run,
        "attempt": attempt,
        "rejection": {"code": 400, "retryable": False, "retry_after_seconds": None},
    }
    if (
        outcome != expected
        or type(outcome["rejection"]["code"]) is not int
        or outcome["rejection"]["retryable"] is not False
    ):
        raise ValueError("missing exact non-retryable 400 outcome; reconcile without replay")
    if _state_git(state_root, "rev-parse", "HEAD") != base or load_ledger(path, queue) != ledger:
        raise ValueError("state changed during local reconciliation")
    entry = resolve_entry(
        ledger,
        publication_id,
        resolution="skip",
        evidence_note=reason,
        resolved_by=resolved_by,
        now=utc_now(),
    )
    save_ledger(path, ledger)
    print(
        json.dumps(
            {
                "resolved": True,
                "publication_id": publication_id,
                "state": entry.state,
                "provider_effect": entry.provider_effect,
                "reconciliation_note": entry.reconciliation_note,
            },
            ensure_ascii=False,
        )
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command",
        choices=(
            "validate",
            "init",
            "migrate",
            "migrate-editorial",
            "migrate-editorial-v3",
            "migrate-editorial-v4",
            "migrate-editorial-v5",
            "migrate-attribution-spacing-v6",
            "rebind-pending",
            "skip-blocked",
            "resolve-blocked",
            "prepare",
            "send",
        ),
    )
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--mode", choices=("manual", "scheduled"), default="scheduled")
    parser.add_argument("--publication-id")
    parser.add_argument("--pending-id", action="append", default=[])
    parser.add_argument("--all-pending", action="store_true")
    parser.add_argument("--confirm", default="")
    parser.add_argument("--reason")
    parser.add_argument("--resolved-by")
    args = parser.parse_args()
    root = args.root.resolve()
    if args.command in {
        "init",
        "migrate",
        "migrate-editorial",
        "migrate-editorial-v3",
        "migrate-editorial-v4",
        "migrate-editorial-v5",
    }:
        raise ValueError(
            "Historical v6 ledger initialization and v2-v5 migrations are retired on the advanced production ledger. "
            "Use only the exact pending-only attribution-spacing-v6 migration."
        )
    if args.command == "validate":
        queue = active_release_and_queue(root)
        for post in queue.posts:
            make_rendered(post)
        print(json.dumps({"count": len(queue.posts), "digest": queue.digest, "release_requested": True}))
        return 0
    if args.command == "migrate-attribution-spacing-v6":
        migrate_attribution_spacing_v6(root, confirm=args.confirm)
        return 0
    if args.command == "rebind-pending":
        if args.all_pending == bool(args.pending_id):
            raise ValueError("rebind-pending requires exactly one of --all-pending or explicit --pending-id values")
        if args.all_pending:
            candidate = active_release_and_queue(root)
            ledger = _load_rebindable_ledger(
                root / STATE_PATH / STATE_LEDGER, queue=candidate, predecessor=release_and_queue(root)
            )
            targets = tuple(sorted(pid for pid, entry in ledger.entries.items() if entry.state == "pending"))
        else:
            targets = tuple(args.pending_id)
        rebind_pending_payloads(root, pending_ids=targets, confirm=args.confirm)
        return 0
    if args.command == "skip-blocked":
        if not args.publication_id or not args.reason:
            raise ValueError("skip-blocked requires --publication-id and --reason")
        skip_rights_blocked_item(
            root,
            publication_id=args.publication_id,
            reason=args.reason,
            resolved_by=args.resolved_by if args.resolved_by is not None else "owner-publish-first-rights-gate",
        )
        return 0
    if args.command == "resolve-blocked":
        if not args.publication_id or not args.reason or not args.resolved_by:
            raise ValueError("resolve-blocked requires --publication-id, --reason and --resolved-by")
        resolve_blocked_item(
            root,
            publication_id=args.publication_id,
            reason=args.reason,
            resolved_by=args.resolved_by,
        )
        return 0
    if args.command == "prepare":
        return prepare(root, mode=args.mode, expected_id=args.publication_id)
    return send(root)


if __name__ == "__main__":
    raise SystemExit(main())
