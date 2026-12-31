"""One-writer @lordchrist v6: frozen owner-requested release, exact ledger, no blind replay.

The source-v6 candidate and editorial/rights research records remain unchanged.
No v4 queue or state is eligible for dispatch here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal
from zoneinfo import ZoneInfo

from video_channel_manager.lordchrist_quote_batch import (
    CANONICAL_BATCH_SCHEDULE_CRONS,
    QuoteBatchActivation,
    QuoteBatchCalendar,
    QuoteBatchLedger,
    QuoteBatchPost,
    QuoteBatchQueue,
    QuoteChainNoReplayProof,
    preview_batch_next,
    preview_chained_batch_next,
    preview_planned_batch_next,
    preview_reviewed_quote_batch_append,
    quote_daily_slot_closed_reason,
    require_quote_send_window,
    require_reviewed_calendar_binding,
    require_successor_item_admission,
    resolve_quote_slot,
    sha256_prefixed,
    validate_batch_calendar,
    validate_format_a_html,
    verify_predecessor_terminal,
    verify_quote_chain_no_replay,
)
from video_channel_manager.lordchrist_cross_track_effect_guard import (
    QUOTE_BATCH_DISPATCH_SUBDIR,
    QUOTE_BATCH_LEDGER_FILENAME,
    QUOTE_BATCH_V8_DISPATCH_SUBDIR,
    QUOTE_BATCH_V8_LEDGER_FILENAME,
    QUOTE_BATCH_V9_DISPATCH_SUBDIR,
    QUOTE_BATCH_V9_LEDGER_FILENAME,
    QUOTE_BATCH_V10_DISPATCH_SUBDIR,
    QUOTE_BATCH_V10_LEDGER_FILENAME,
    QUOTE_BATCH_V11_DISPATCH_SUBDIR,
    QUOTE_BATCH_V11_LEDGER_FILENAME,
    QUOTE_BATCH_V12_DISPATCH_SUBDIR,
    QUOTE_BATCH_V12_LEDGER_FILENAME,
    QUOTE_BATCH_V13_DISPATCH_SUBDIR,
    QUOTE_BATCH_V13_LEDGER_FILENAME,
    require_no_cross_track_unresolved_effects,
)
from video_channel_manager.telegram_dispatch_claim import (
    REMOTE_CLAIM_INTENT_PREFIX,
    claim_lease_path,
    consume_dispatch_claim,
    verify_committed_dispatch_claim,
)
from video_channel_manager.telegram_evidence import unique_json_object
from video_channel_manager.telegram_github_quality_gate import require_successful_quality_run
from video_channel_manager.telegram_models import (
    DispatchEnvelope,
    DispatchMode,
    LedgerEntry,
    ScheduledSlot,
    TargetProof,
    TelegramLedger,
)
from video_channel_manager.telegram_quote_runtime import prepare_with_history
from video_channel_manager.telegram_multichannel_cli import _require_state_origin, _state_git
from video_channel_manager.telegram_presentation import (
    TelegramTextEntity,
    _RenderBuilder,
    formatting_entities_match,
)
from video_channel_manager.telegram_retry_policy import RetryAttempt, RetryDecision, plan_recorded_retry
from video_channel_manager.telegram_state import (
    _prepare_next_with_daily_guard,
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

from scripts.lordchrist_quote_v6_semantic_gate import (
    SemanticApprovalHold,
    _get_json,
    bound_review,
    require_semantic_approval,
)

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
BATCH_STATE_LEDGER = Path("content/telegram/lordchrist") / QUOTE_BATCH_LEDGER_FILENAME
BATCH_DISPATCH_DIR = Path("content/telegram/lordchrist/dispatches") / QUOTE_BATCH_DISPATCH_SUBDIR
BATCH_ACTIVATION_PATH = Path("content/telegram/lordchrist/quote-batch-activation.json")
BATCH_QUEUE_PATH = Path("content/telegram/lordchrist/quote-batch-queue.json")
BATCH_REVIEW_PATH = Path("content/telegram/lordchrist/quote-batch-review.json")
V8_CANDIDATE_PATH = Path("content/telegram/lordchrist/quote-batch-v8-candidate.json")
V8_STATE_LEDGER = Path("content/telegram/lordchrist") / QUOTE_BATCH_V8_LEDGER_FILENAME
V8_DISPATCH_DIR = Path("content/telegram/lordchrist/dispatches") / QUOTE_BATCH_V8_DISPATCH_SUBDIR
V8_ACTIVATION_PATH = Path("content/telegram/lordchrist/quote-batch-v8-activation.json")
V8_QUEUE_PATH = Path("content/telegram/lordchrist/quote-batch-v8-queue.json")
V8_REVIEW_PATH = Path("content/telegram/lordchrist/quote-batch-v8-review.json")
V8_REQUIRED_PREDECESSOR_PUBLICATIONS = ("lordchrist-christmas-a01", "lordchrist-christmas-a47")
# V9-V13 are live chained tracks once their exact activation files are present;
# the staged candidates/proposals themselves stay provider-inert. V11/V12 bind
# to continuation proposals (posts carry dated slots inline) instead of
# staged candidates with a separate calendar_slots list.
V10_CANDIDATE_PATH = Path("content/telegram/lordchrist/quote-batch-v10-candidate.json")
V10_ACTIVATION_PATH = Path("content/telegram/lordchrist/quote-batch-v10-activation.json")
V10_QUEUE_PATH = Path("content/telegram/lordchrist/quote-batch-v10-queue.json")
V10_REVIEW_PATH = Path("content/telegram/lordchrist/quote-batch-v10-review.json")
V10_STATE_LEDGER = Path("content/telegram/lordchrist") / QUOTE_BATCH_V10_LEDGER_FILENAME
V10_DISPATCH_DIR = Path("content/telegram/lordchrist/dispatches") / QUOTE_BATCH_V10_DISPATCH_SUBDIR
V10_RELEASE_ID = "lordchrist-quote-v10-christmas-2026"
V10_EXPECTED_RESEARCH_IDS = ("A18", "A33")
V11_PROPOSAL_PATH = Path("content/telegram/lordchrist/quote-batch-v11-proposal.json")
V11_ACTIVATION_PATH = Path("content/telegram/lordchrist/quote-batch-v11-activation.json")
V11_QUEUE_PATH = Path("content/telegram/lordchrist/quote-batch-v11-queue.json")
V11_REVIEW_PATH = Path("content/telegram/lordchrist/quote-batch-v11-review.json")
V11_STATE_LEDGER = Path("content/telegram/lordchrist") / QUOTE_BATCH_V11_LEDGER_FILENAME
V11_DISPATCH_DIR = Path("content/telegram/lordchrist/dispatches") / QUOTE_BATCH_V11_DISPATCH_SUBDIR
V11_RELEASE_ID = "lordchrist-quote-v11-christmas-2026"
V11_PROPOSAL_RELEASE_ID = "lordchrist-quote-v11-proposal-2026"
V11_EXPECTED_RESEARCH_IDS = ("A04", "A08", "A05", "A10", "A06", "A11")
V12_PROPOSAL_PATH = Path("content/telegram/lordchrist/quote-batch-v12-proposal.json")
V12_ACTIVATION_PATH = Path("content/telegram/lordchrist/quote-batch-v12-activation.json")
V12_QUEUE_PATH = Path("content/telegram/lordchrist/quote-batch-v12-queue.json")
V12_REVIEW_PATH = Path("content/telegram/lordchrist/quote-batch-v12-review.json")
V12_STATE_LEDGER = Path("content/telegram/lordchrist") / QUOTE_BATCH_V12_LEDGER_FILENAME
V12_DISPATCH_DIR = Path("content/telegram/lordchrist/dispatches") / QUOTE_BATCH_V12_DISPATCH_SUBDIR
V12_RELEASE_ID = "lordchrist-quote-v12-christmas-2027"
V12_PROPOSAL_RELEASE_ID = "lordchrist-quote-v12-proposal-2027"
V12_EXPECTED_RESEARCH_IDS = ("A07", "A14", "A19", "A15", "A20", "A16")
V13_PROPOSAL_PATH = Path("content/telegram/lordchrist/quote-batch-v13-proposal.json")
V13_ACTIVATION_PATH = Path("content/telegram/lordchrist/quote-batch-v13-activation.json")
V13_QUEUE_PATH = Path("content/telegram/lordchrist/quote-batch-v13-queue.json")
V13_REVIEW_PATH = Path("content/telegram/lordchrist/quote-batch-v13-review.json")
V13_STATE_LEDGER = Path("content/telegram/lordchrist") / QUOTE_BATCH_V13_LEDGER_FILENAME
V13_DISPATCH_DIR = Path("content/telegram/lordchrist/dispatches") / QUOTE_BATCH_V13_DISPATCH_SUBDIR
V13_RELEASE_ID = "lordchrist-quote-v13-christmas-2027"
V13_PROPOSAL_RELEASE_ID = "lordchrist-quote-v13-proposal-2027"
V13_EXPECTED_RESEARCH_IDS = (
    "A21",
    "A24",
    "A22",
    "A26",
    "A27",
    "A28",
    "A31",
    "A30",
    "A32",
    "A34",
    "A36",
    "A35",
    "A37",
    "A38",
    "A39",
    "A40",
    "A42",
    "A41",
    "A43",
    "A45",
    "A44",
    "A46",
    "A53",
    "A48",
    "A60",
    "A49",
    "A62",
    "A51",
    "A64",
    "A54",
    "A65",
    "A55",
    "A57",
    "A59",
    "A61",
    "A63",
    "A03",
)
V9_CANDIDATE_PATH = Path("content/telegram/lordchrist/quote-batch-v9-candidate.json")
V9_ACTIVATION_PATH = Path("content/telegram/lordchrist/quote-batch-v9-activation.json")
V9_QUEUE_PATH = Path("content/telegram/lordchrist/quote-batch-v9-queue.json")
V9_REVIEW_PATH = Path("content/telegram/lordchrist/quote-batch-v9-review.json")
V9_STATE_LEDGER = Path("content/telegram/lordchrist") / QUOTE_BATCH_V9_LEDGER_FILENAME
V9_DISPATCH_DIR = Path("content/telegram/lordchrist/dispatches") / QUOTE_BATCH_V9_DISPATCH_SUBDIR
V9_RELEASE_ID = "lordchrist-quote-v9-christmas-2026"
V9_EXPECTED_RESEARCH_IDS = ("A25", "A17", "A09", "A52", "A13", "A50")
V8_RELEASE_ID = "lordchrist-quote-v8-christmas-2026"
V8_EXPECTED_RESEARCH_IDS = ("A12", "A58", "A29", "A02", "A56", "A23")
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


@dataclass(frozen=True)
class BatchReleaseContext:
    """Loaded release inputs only; this is not publication authorization."""

    queue: QuoteBatchQueue
    calendar: QuoteBatchCalendar
    review_bytes: bytes
    items: dict[str, dict[str, Any]]
    activation_version: Literal[1, 2] = 1


def _read_batch_release_file(root: Path, relative: Path, *, optional: bool = False) -> bytes | None:
    root = root.resolve()
    path = root / relative
    if path.resolve() != path:
        raise ValueError(f"batch release path is redirected: {relative}")
    try:
        info = path.lstat()
    except FileNotFoundError:
        if optional:
            return None
        raise ValueError(f"required batch release file is missing: {relative}") from None
    except OSError as exc:
        raise ValueError(f"batch release file cannot be inspected: {relative}") from exc
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"batch release file is not regular: {relative}")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise ValueError(f"batch release file cannot be read: {relative}") from exc


@dataclass(frozen=True)
class _BatchTrackSpec:
    """Canonical path pairing for one successor quote-batch release."""

    name: Literal["v7", "v8", "v9", "v10", "v11", "v12", "v13"]
    activation_path: Path
    queue_path: Path
    review_path: Path
    state_ledger_path: Path
    predecessor_ledger_path: Path
    dispatch_dir: Path
    ledger_filename: str


_V7_BATCH_TRACK = _BatchTrackSpec(
    name="v7",
    activation_path=BATCH_ACTIVATION_PATH,
    queue_path=BATCH_QUEUE_PATH,
    review_path=BATCH_REVIEW_PATH,
    state_ledger_path=BATCH_STATE_LEDGER,
    predecessor_ledger_path=STATE_LEDGER,
    dispatch_dir=BATCH_DISPATCH_DIR,
    ledger_filename=QUOTE_BATCH_LEDGER_FILENAME,
)
_V8_BATCH_TRACK = _BatchTrackSpec(
    name="v8",
    activation_path=V8_ACTIVATION_PATH,
    queue_path=V8_QUEUE_PATH,
    review_path=V8_REVIEW_PATH,
    state_ledger_path=V8_STATE_LEDGER,
    predecessor_ledger_path=BATCH_STATE_LEDGER,
    dispatch_dir=V8_DISPATCH_DIR,
    ledger_filename=QUOTE_BATCH_V8_LEDGER_FILENAME,
)


_V9_INTENT_TRACK = _BatchTrackSpec(
    name="v9",
    activation_path=V9_ACTIVATION_PATH,
    queue_path=V9_QUEUE_PATH,
    review_path=V9_REVIEW_PATH,
    state_ledger_path=V9_STATE_LEDGER,
    predecessor_ledger_path=V8_STATE_LEDGER,
    dispatch_dir=V9_DISPATCH_DIR,
    ledger_filename=QUOTE_BATCH_V9_LEDGER_FILENAME,
)
_V10_INTENT_TRACK = _BatchTrackSpec(
    name="v10",
    activation_path=V10_ACTIVATION_PATH,
    queue_path=V10_QUEUE_PATH,
    review_path=V10_REVIEW_PATH,
    state_ledger_path=V10_STATE_LEDGER,
    predecessor_ledger_path=V9_STATE_LEDGER,
    dispatch_dir=V10_DISPATCH_DIR,
    ledger_filename=QUOTE_BATCH_V10_LEDGER_FILENAME,
)
_V11_INTENT_TRACK = _BatchTrackSpec(
    name="v11",
    activation_path=V11_ACTIVATION_PATH,
    queue_path=V11_QUEUE_PATH,
    review_path=V11_REVIEW_PATH,
    state_ledger_path=V11_STATE_LEDGER,
    predecessor_ledger_path=V10_STATE_LEDGER,
    dispatch_dir=V11_DISPATCH_DIR,
    ledger_filename=QUOTE_BATCH_V11_LEDGER_FILENAME,
)
_V12_INTENT_TRACK = _BatchTrackSpec(
    name="v12",
    activation_path=V12_ACTIVATION_PATH,
    queue_path=V12_QUEUE_PATH,
    review_path=V12_REVIEW_PATH,
    state_ledger_path=V12_STATE_LEDGER,
    predecessor_ledger_path=V11_STATE_LEDGER,
    dispatch_dir=V12_DISPATCH_DIR,
    ledger_filename=QUOTE_BATCH_V12_LEDGER_FILENAME,
)
_V13_INTENT_TRACK = _BatchTrackSpec(
    name="v13",
    activation_path=V13_ACTIVATION_PATH,
    queue_path=V13_QUEUE_PATH,
    review_path=V13_REVIEW_PATH,
    state_ledger_path=V13_STATE_LEDGER,
    predecessor_ledger_path=V12_STATE_LEDGER,
    dispatch_dir=V13_DISPATCH_DIR,
    ledger_filename=QUOTE_BATCH_V13_LEDGER_FILENAME,
)
# Ordered protected-ledger paths for the v6 -> v7 -> ... -> v13 chain.
_CHAIN_LEDGER_PATHS = (
    STATE_LEDGER,
    BATCH_STATE_LEDGER,
    V8_STATE_LEDGER,
    V9_STATE_LEDGER,
    V10_STATE_LEDGER,
    V11_STATE_LEDGER,
    V12_STATE_LEDGER,
    V13_STATE_LEDGER,
)
_CHAINED_TRACKS = (_V9_INTENT_TRACK, _V10_INTENT_TRACK, _V11_INTENT_TRACK, _V12_INTENT_TRACK, _V13_INTENT_TRACK)


def _triple_root(root: Path, activation_path: Path) -> Path | None:
    """Return the checkout holding a track's activation triple, if any.

    The main checkout wins. When the triple is absent there, the protected
    state checkout is consulted: the scheduled writer materializes successor
    triples into protected state (the only branch it may push) after proving
    the predecessor terminal, and the inspectors re-derive those bytes from
    the main-tracked proposal/candidate plus exact intakes before trusting
    them, so derivation provenance is preserved either way.
    """
    if (root / activation_path).is_file():
        return root
    state_root = root / STATE_PATH
    if (state_root / activation_path).is_file():
        return state_root
    return None


def _require_exact_tracked_inputs(root: Path, track: _BatchTrackSpec) -> None:
    """Require every release input tracked in an exact checkout.

    Inputs live on the main checkout, except a writer-prepared successor
    triple which is tracked in the protected-state checkout instead. A path
    present in neither checkout, or untracked in the checkout holding it,
    fails closed.
    """
    root = root.resolve()
    state_root = root / STATE_PATH
    state_used = False
    for path in _tracked_release_inputs_for(track):
        relative = path.as_posix()
        if (root / path).is_file():
            if _state_git(root, "ls-files", "-v", "--", relative) != f"H {relative}":
                raise ValueError(f"batch release input is not tracked in exact source: {relative}")
        elif (state_root / path).is_file():
            state_used = True
            if _state_git(state_root, "ls-files", "-v", "--", relative) != f"H {relative}":
                raise ValueError(f"batch release input is not tracked in protected state: {relative}")
        else:
            raise ValueError(f"batch release input is missing: {relative}")
    if state_used and _state_git(state_root, "status", "--porcelain=v1", "--untracked-files=no"):
        raise ValueError("protected state checkout must be clean for tracked release inputs")


def _chain_ancestor_count(track: _BatchTrackSpec) -> int:
    """Number of ancestor snapshots (v6..immediate predecessor) for a chained track."""
    return {"v9": 3, "v10": 4, "v11": 5, "v12": 6, "v13": 7}[track.name]


def _resolve_chain_ancestors(
    track: _BatchTrackSpec,
    v9_ancestors: Sequence[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]] | None,
    ancestors: Sequence[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]] | None = None,
) -> Sequence[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]] | None:
    """Accept the generic ``ancestors`` name plus the legacy ``v9_ancestors`` alias."""
    if ancestors is not None and v9_ancestors is not None and ancestors != v9_ancestors:
        raise ValueError("conflicting chain ancestor snapshots")
    return ancestors if ancestors is not None else v9_ancestors


def _verify_chain_no_replay(
    queue: QuoteBatchQueue,
    ledger: QuoteBatchLedger,
    ancestors: Sequence[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]],
) -> QuoteChainNoReplayProof:
    """Generic transitive no-replay proof; every non-root ancestor must be fully verified."""
    required = tuple(post.publication_id for _q, _l, _b in ancestors[1:] for post in _q.posts)
    return verify_quote_chain_no_replay(queue, ledger, ancestors=ancestors, require_verified_publications=required)


def _validate_chain_ancestors(
    track: _BatchTrackSpec,
    ancestors: Sequence[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]] | None,
    *,
    predecessor_ledger_bytes: bytes | None = None,
) -> Sequence[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]]:
    if ancestors is None or len(ancestors) != _chain_ancestor_count(track):
        ancestor_names = ["v6", *(f"v{number}" for number in range(7, int(track.name[1:])))]
        expected = (
            "exact " + ", ".join(ancestor_names[:-1]) + f" and {ancestor_names[-1]} ancestor snapshots"
            if len(ancestor_names) > 2
            else f"exact {ancestor_names[0]} and {ancestor_names[1]} ancestor snapshots"
        )
        raise ValueError(f"{track.name} chain requires {expected}")
    first_q, first_l, _ = ancestors[0]
    if not isinstance(first_q, QuoteV6NativeQueue) or not isinstance(first_l, TelegramLedger):
        raise ValueError(f"{track.name} chain requires correctly typed exact ancestor snapshots")
    for anc_q, anc_l, _anc_b in ancestors[1:]:
        if not isinstance(anc_q, QuoteBatchQueue) or not isinstance(anc_l, QuoteBatchLedger):
            raise ValueError(f"{track.name} chain requires correctly typed exact ancestor snapshots")
    if predecessor_ledger_bytes is not None and ancestors[-1][2] != predecessor_ledger_bytes:
        raise ValueError(f"{track.name} chain predecessor bytes differ from exact ancestor snapshot")
    return ancestors


def _require_canonical_batch_track(track: _BatchTrackSpec) -> _BatchTrackSpec:
    if track not in (
        _V7_BATCH_TRACK,
        _V8_BATCH_TRACK,
        _V9_INTENT_TRACK,
        _V10_INTENT_TRACK,
        _V11_INTENT_TRACK,
        _V12_INTENT_TRACK,
        _V13_INTENT_TRACK,
    ):
        raise ValueError("unsupported quote batch track binding")
    return track


def _load_release_context_for_track(root: Path, track: _BatchTrackSpec) -> BatchReleaseContext | None:
    """Read exact optional activation, queue and review; no state or network writes.

    V1 approval or V2 upstream acceptance is checked later for selected items.
    A missing activation means no batch is selected, never implicit authorization.
    """
    _require_canonical_batch_track(track)
    raw_activation = _read_batch_release_file(root, track.activation_path, optional=True)
    if raw_activation is None:
        return None
    raw_queue = _read_batch_release_file(root, track.queue_path)
    raw_review = _read_batch_release_file(root, track.review_path)
    assert raw_queue is not None and raw_review is not None
    return parse_batch_release_context(raw_activation, raw_queue, raw_review)


def parse_batch_release_context(raw_activation: bytes, raw_queue: bytes, raw_review: bytes) -> BatchReleaseContext:
    """Validate release bytes only; never selects a target or authorizes a write."""
    try:
        activation = QuoteBatchActivation.model_validate(
            json.loads(raw_activation, object_pairs_hook=unique_json_object)
        )
        queue = QuoteBatchQueue.model_validate(json.loads(raw_queue, object_pairs_hook=unique_json_object))
        review = json.loads(raw_review, object_pairs_hook=unique_json_object)
        if not isinstance(review, dict):
            raise ValueError("review is not an object")
        calendar = QuoteBatchCalendar.model_validate(review.get("calendar"))
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid batch activation, queue or review") from exc
    if (
        activation.release_id != queue.release_id
        or activation.queue_digest != queue.digest
        or activation.review_sha256 != sha256_prefixed(raw_review)
        or (
            activation.schema_version == 1
            and (
                activation.approvals is None
                or set(activation.approvals) != {post.publication_id for post in queue.posts}
            )
        )
    ):
        raise ValueError("batch activation differs from exact queue, review bytes or approval coverage")
    validate_batch_calendar(calendar, queue)
    require_reviewed_calendar_binding(calendar, queue, raw_review)
    rows = review.get("items")
    if not isinstance(rows, list) or len(rows) != len(queue.posts):
        raise ValueError("batch review does not cover the exact queue")
    items: dict[str, dict[str, Any]] = {}
    for post, row in zip(queue.posts, rows, strict=True):
        if not isinstance(row, dict) or row.get("research_id") != post.research_id:
            raise ValueError("batch review is not in exact queue order")
        if activation.schema_version == 1:
            if row.get("intake_acceptance") is not None or activation.approvals is None:
                raise ValueError("version 1 cannot mix preaccepted intake and approval pointers")
            pointer = activation.approvals[post.publication_id]
            if (
                pointer.release_id != queue.release_id
                or pointer.source_span_sha256 != post.source_span_sha256
                or pointer.translation_sha256 != post.translation_sha256
                or pointer.html_preview_sha256 != post.preview_html_sha256
            ):
                raise ValueError("batch approval pointer differs from exact post")
            items[post.publication_id] = {**row, "independent_review": pointer.model_dump(mode="json")}
        else:
            if row.get("intake_acceptance") is None or row.get("independent_review") is not None:
                raise ValueError("version 2 requires preaccepted intake without legacy approval")
            items[post.publication_id] = row
    return BatchReleaseContext(
        queue=queue,
        calendar=calendar,
        review_bytes=raw_review,
        items=items,
        activation_version=activation.schema_version,
    )


def load_batch_release_context(root: Path) -> BatchReleaseContext | None:
    """Read exact optional v7 activation, queue and review; no state or network writes."""
    return _load_release_context_for_track(root, _V7_BATCH_TRACK)


def load_v8_release_context(root: Path) -> BatchReleaseContext | None:
    """Read optional v8 activation bound to frozen v8 candidate and active v7.

    A missing ``quote-batch-v8-activation.json`` keeps v7 unchanged.
    Once present, v8 must match ``quote-batch-v8-candidate.json`` verbatim while
    that candidate stays provider-inert, and must chain directly from active v7.
    """
    v8 = _load_release_context_for_track(root, _V8_BATCH_TRACK)
    if v8 is None:
        return None
    v7 = load_batch_release_context(root)
    if v7 is None:
        raise ValueError("v8 batch activation requires active intact v7 predecessor inputs")
    raw_candidate = _read_batch_release_file(root, V8_CANDIDATE_PATH)
    assert raw_candidate is not None
    try:
        candidate = json.loads(raw_candidate, object_pairs_hook=unique_json_object)
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid staged v8 candidate") from exc
    if (
        not isinstance(candidate, dict)
        or candidate.get("release_state") != "provider_inert_candidate"
        or candidate.get("release_authorized") is not False
        or candidate.get("provider_writes_authorized") is not False
    ):
        raise ValueError("staged v8 candidate must remain provider_inert_candidate")
    if (
        v8.queue.release_id != candidate.get("release_id")
        or candidate.get("predecessor_release_id") != v7.queue.release_id
        or candidate.get("predecessor_queue_digest") != v7.queue.digest
        or v8.queue.predecessor_queue_digest != v7.queue.digest
        or [post.model_dump(mode="json") for post in v8.queue.posts] != candidate.get("posts")
        or [slot.model_dump(mode="json") for slot in v8.calendar.slots] != candidate.get("calendar_slots")
    ):
        raise ValueError("v8 batch activation differs from staged v8 candidate or active v7")
    return v8


def inspect_v9_release_context(root: Path) -> BatchReleaseContext | None:
    """Inspect V9 release bytes bound to the inert staged candidate and intact V8.

    This is not state proof: live selection additionally requires the verified
    terminal V8 protected ledger, live calendar checks, cross-track barriers,
    and the existing single-writer lock (enforced by the scheduled writer).
    """
    raw_activation = _read_batch_release_file(root, V9_ACTIVATION_PATH, optional=True)
    if raw_activation is None:
        return None
    raw_queue = _read_batch_release_file(root, V9_QUEUE_PATH)
    raw_review = _read_batch_release_file(root, V9_REVIEW_PATH)
    raw_candidate = _read_batch_release_file(root, V9_CANDIDATE_PATH)
    assert raw_queue is not None and raw_review is not None and raw_candidate is not None
    v9 = parse_batch_release_context(raw_activation, raw_queue, raw_review)
    v8 = load_v8_release_context(root)
    if v8 is None:
        raise ValueError("v9 batch inspection requires intact v8 predecessor inputs")
    try:
        candidate = json.loads(raw_candidate, object_pairs_hook=unique_json_object)
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid staged v9 candidate") from exc
    if (
        not isinstance(candidate, dict)
        or candidate.get("schema_name") != "video-channel-manager.lordchrist-quote-batch-staged-candidate"
        or type(candidate.get("schema_version")) is not int
        or candidate.get("schema_version") != 1
        or candidate.get("release_state") != "provider_inert_candidate"
        or candidate.get("release_authorized") is not False
        or candidate.get("provider_writes_authorized") is not False
        or candidate.get("predecessor_ledger_sha256") is not None
    ):
        raise ValueError("staged v9 candidate must remain provider-inert")
    candidate_posts = candidate.get("posts") if isinstance(candidate.get("posts"), list) else []
    candidate_slots = candidate.get("calendar_slots") if isinstance(candidate.get("calendar_slots"), list) else []
    # Append mode (see _inspect_proposal_release_context): the staged
    # candidate must describe the exact queue/calendar prefix; appended
    # posts beyond it are bound by review/activation digests.
    if (
        v9.queue.release_id != V9_RELEASE_ID
        or v9.queue.release_id != candidate.get("release_id")
        or candidate.get("predecessor_release_id") != v8.queue.release_id
        or candidate.get("predecessor_queue_digest") != v8.queue.digest
        or v9.queue.predecessor_queue_digest != v8.queue.digest
        or len(candidate_posts) != len(V9_EXPECTED_RESEARCH_IDS)
        or tuple(post.research_id for post in v9.queue.posts[: len(V9_EXPECTED_RESEARCH_IDS)])
        != V9_EXPECTED_RESEARCH_IDS
        or [post.model_dump(mode="json") for post in v9.queue.posts[: len(candidate_posts)]] != candidate_posts
        or [slot.model_dump(mode="json") for slot in v9.calendar.slots[: len(candidate_slots)]] != candidate_slots
    ):
        raise ValueError("v9 batch inspection differs from staged candidate or v8")
    return v9


def load_v9_release_context(root: Path) -> BatchReleaseContext | None:
    """Read optional live v9 activation bound to the staged candidate and active v8."""
    return inspect_v9_release_context(root)


def inspect_v10_release_context(root: Path) -> BatchReleaseContext | None:
    """Inspect V10 release bytes bound to the inert staged candidate and intact V9."""
    triple_root = _triple_root(root, V10_ACTIVATION_PATH)
    if triple_root is None:
        return None
    raw_activation = _read_batch_release_file(triple_root, V10_ACTIVATION_PATH, optional=True)
    raw_queue = _read_batch_release_file(triple_root, V10_QUEUE_PATH)
    raw_review = _read_batch_release_file(triple_root, V10_REVIEW_PATH)
    raw_candidate = _read_batch_release_file(root, V10_CANDIDATE_PATH)
    assert raw_queue is not None and raw_review is not None and raw_candidate is not None
    v10 = parse_batch_release_context(raw_activation, raw_queue, raw_review)
    v9 = load_v9_release_context(root)
    if v9 is None:
        raise ValueError("v10 batch inspection requires intact v9 predecessor inputs")
    try:
        candidate = json.loads(raw_candidate, object_pairs_hook=unique_json_object)
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid staged v10 candidate") from exc
    if (
        not isinstance(candidate, dict)
        or candidate.get("schema_name") != "video-channel-manager.lordchrist-quote-batch-staged-candidate"
        or type(candidate.get("schema_version")) is not int
        or candidate.get("schema_version") != 1
        or candidate.get("release_state") != "provider_inert_candidate"
        or candidate.get("release_authorized") is not False
        or candidate.get("provider_writes_authorized") is not False
        or candidate.get("predecessor_ledger_sha256") is not None
    ):
        raise ValueError("staged v10 candidate must remain provider-inert")
    candidate_posts = candidate.get("posts") if isinstance(candidate.get("posts"), list) else []
    candidate_slots = candidate.get("calendar_slots") if isinstance(candidate.get("calendar_slots"), list) else []
    # Append mode (see _inspect_proposal_release_context): the staged
    # candidate must describe the exact queue/calendar prefix; appended
    # posts beyond it are bound by review/activation digests.
    if (
        v10.queue.release_id != V10_RELEASE_ID
        or v10.queue.release_id != candidate.get("release_id")
        or candidate.get("predecessor_release_id") != v9.queue.release_id
        or candidate.get("predecessor_queue_digest") != v9.queue.digest
        or v10.queue.predecessor_queue_digest != v9.queue.digest
        or len(candidate_posts) != len(V10_EXPECTED_RESEARCH_IDS)
        or tuple(post.research_id for post in v10.queue.posts[: len(V10_EXPECTED_RESEARCH_IDS)])
        != V10_EXPECTED_RESEARCH_IDS
        or [post.model_dump(mode="json") for post in v10.queue.posts[: len(candidate_posts)]] != candidate_posts
        or [slot.model_dump(mode="json") for slot in v10.calendar.slots[: len(candidate_slots)]] != candidate_slots
    ):
        raise ValueError("v10 batch inspection differs from staged candidate or v9")
    return v10


def load_v10_release_context(root: Path) -> BatchReleaseContext | None:
    """Read optional live v10 activation bound to the staged candidate and active v9."""
    return inspect_v10_release_context(root)


_PROPOSAL_QUEUE_POST_FIELDS = (
    "publication_id",
    "research_id",
    "sequence",
    "author",
    "work",
    "source_url",
    "source_span_sha256",
    "translation_sha256",
    "html_text",
    "preview_html_sha256",
)


def proposal_derived_queue_posts(root: Path, proposal: dict[str, Any]) -> list[dict[str, Any]]:
    """Derive exact queue posts from a continuation proposal and its intake files.

    Proposal posts carry dated slots inline and no format_code; the queue post
    drops the scheduling/intake fields and binds format_code to the exact
    verified intake entry named by the proposal post itself.
    """
    derived: list[dict[str, Any]] = []
    intake_cache: dict[str, dict[str, Any]] = {}
    for post in proposal["posts"]:
        queue_post = {field: post[field] for field in _PROPOSAL_QUEUE_POST_FIELDS}
        intake_path = str(post["intake_path"])
        if intake_path not in intake_cache:
            intake_cache[intake_path] = json.loads(
                (root / intake_path).read_text(encoding="utf-8"), object_pairs_hook=unique_json_object
            )
        intake_items = intake_cache[intake_path].get("items")
        item = next(
            (row for row in intake_items if isinstance(row, dict) and row.get("research_id") == post["research_id"]),
            None,
        )
        if item is None:
            raise ValueError("proposal post intake entry is missing")
        if (
            item.get("publication_id") != post["publication_id"]
            or item.get("source_span_sha256") != post["source_span_sha256"]
            or item.get("translation_sha256") != post["translation_sha256"]
            or item.get("preview_html_sha256") != post["preview_html_sha256"]
            or item.get("html_text") != post["html_text"]
        ):
            raise ValueError("proposal post differs from its exact intake entry")
        queue_post["format_code"] = item["format_code"]
        derived.append(queue_post)
    return derived


def proposal_derived_slots(proposal: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "scheduled_on": post["scheduled_on"],
            "slot": post["slot"],
            "publication_id": post["publication_id"],
        }
        for post in proposal["posts"]
    ]


def _inspect_proposal_release_context(
    root: Path,
    *,
    label: str,
    activation_path: Path,
    queue_path: Path,
    review_path: Path,
    proposal_path: Path,
    proposal_release_id: str,
    release_id: str,
    expected_research_ids: tuple[str, ...],
    predecessor: BatchReleaseContext,
    predecessor_release_ids: tuple[str, ...],
    triple_root: Path,
) -> BatchReleaseContext | None:
    """Inspect a v11/v12/v13 activation bound to its inert continuation proposal.

    The activation triple is read from ``triple_root`` (main checkout, or the
    protected-state checkout for a writer-prepared successor); the proposal
    and intake derivation roots always come from the main checkout ``root``.
    """
    raw_activation = _read_batch_release_file(triple_root, activation_path, optional=True)
    if raw_activation is None:
        return None
    raw_queue = _read_batch_release_file(triple_root, queue_path)
    raw_review = _read_batch_release_file(triple_root, review_path)
    raw_proposal = _read_batch_release_file(root, proposal_path)
    assert raw_queue is not None and raw_review is not None and raw_proposal is not None
    context = parse_batch_release_context(raw_activation, raw_queue, raw_review)
    try:
        proposal = json.loads(raw_proposal, object_pairs_hook=unique_json_object)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid staged {label} proposal") from exc
    if (
        not isinstance(proposal, dict)
        or proposal.get("schema_name") != "video-channel-manager.lordchrist-quote-continuation-proposal"
        or type(proposal.get("schema_version")) is not int
        or proposal.get("schema_version") != 1
        or proposal.get("release_state") != "provider_inert_proposal_not_a_queue"
        or proposal.get("release_authorized") is not False
        or proposal.get("provider_writes_authorized") is not False
        or proposal.get("predecessor_ledger_sha256") is not None
        or proposal.get("release_id") != proposal_release_id
    ):
        raise ValueError(f"staged {label} proposal must remain provider-inert")
    derived_posts = proposal_derived_queue_posts(root, proposal)
    derived_slots = proposal_derived_slots(proposal)
    # Append mode: the proposal-derived posts/slots must match the queue and
    # calendar prefix exactly; posts beyond the proposal prefix are bound by
    # the reviewed register and activation digests (parse_batch_release_context)
    # and admitted per-item at send time. Exact pre-append files are the
    # zero-append special case of this prefix rule.
    if (
        context.queue.release_id != release_id
        or proposal.get("predecessor_release_id") not in predecessor_release_ids
        or proposal.get("predecessor_queue_digest") not in (None, predecessor.queue.digest)
        or context.queue.predecessor_queue_digest != predecessor.queue.digest
        or tuple(post.research_id for post in context.queue.posts[: len(expected_research_ids)])
        != expected_research_ids
        or [post.model_dump(mode="json") for post in context.queue.posts[: len(derived_posts)]] != derived_posts
        or [slot.model_dump(mode="json") for slot in context.calendar.slots[: len(derived_slots)]] != derived_slots
    ):
        raise ValueError(f"{label} batch activation differs from staged proposal or predecessor")
    return context


def inspect_v11_release_context(root: Path) -> BatchReleaseContext | None:
    """Inspect V11 release bytes bound to the inert continuation proposal and intact V10."""
    triple_root = _triple_root(root, V11_ACTIVATION_PATH)
    if triple_root is None:
        return None
    v10 = load_v10_release_context(root)
    if v10 is None:
        raise ValueError("v11 batch inspection requires intact v10 predecessor inputs")
    return _inspect_proposal_release_context(
        root,
        label="v11",
        activation_path=V11_ACTIVATION_PATH,
        queue_path=V11_QUEUE_PATH,
        review_path=V11_REVIEW_PATH,
        proposal_path=V11_PROPOSAL_PATH,
        proposal_release_id=V11_PROPOSAL_RELEASE_ID,
        release_id=V11_RELEASE_ID,
        expected_research_ids=V11_EXPECTED_RESEARCH_IDS,
        predecessor=v10,
        predecessor_release_ids=(V10_RELEASE_ID,),
        triple_root=triple_root,
    )


def load_v11_release_context(root: Path) -> BatchReleaseContext | None:
    """Read optional live v11 activation bound to the staged proposal and active v10."""
    return inspect_v11_release_context(root)


def inspect_v12_release_context(root: Path) -> BatchReleaseContext | None:
    """Inspect V12 release bytes bound to the inert continuation proposal and intact V11."""
    triple_root = _triple_root(root, V12_ACTIVATION_PATH)
    if triple_root is None:
        return None
    v11 = load_v11_release_context(root)
    if v11 is None:
        raise ValueError("v12 batch inspection requires intact v11 predecessor inputs")
    return _inspect_proposal_release_context(
        root,
        label="v12",
        activation_path=V12_ACTIVATION_PATH,
        queue_path=V12_QUEUE_PATH,
        review_path=V12_REVIEW_PATH,
        proposal_path=V12_PROPOSAL_PATH,
        proposal_release_id=V12_PROPOSAL_RELEASE_ID,
        release_id=V12_RELEASE_ID,
        expected_research_ids=V12_EXPECTED_RESEARCH_IDS,
        predecessor=v11,
        # The v12 proposal names its predecessor by the inert v11 proposal id.
        predecessor_release_ids=(V11_RELEASE_ID, V11_PROPOSAL_RELEASE_ID),
        triple_root=triple_root,
    )


def load_v12_release_context(root: Path) -> BatchReleaseContext | None:
    """Read optional live v12 activation bound to the staged proposal and active v11."""
    return inspect_v12_release_context(root)


def inspect_v13_release_context(root: Path) -> BatchReleaseContext | None:
    """Inspect V13 release bytes bound to the inert continuation proposal and intact V12."""
    triple_root = _triple_root(root, V13_ACTIVATION_PATH)
    if triple_root is None:
        return None
    v12 = load_v12_release_context(root)
    if v12 is None:
        raise ValueError("v13 batch inspection requires intact v12 predecessor inputs")
    return _inspect_proposal_release_context(
        root,
        label="v13",
        activation_path=V13_ACTIVATION_PATH,
        queue_path=V13_QUEUE_PATH,
        review_path=V13_REVIEW_PATH,
        proposal_path=V13_PROPOSAL_PATH,
        proposal_release_id=V13_PROPOSAL_RELEASE_ID,
        release_id=V13_RELEASE_ID,
        expected_research_ids=V13_EXPECTED_RESEARCH_IDS,
        predecessor=v12,
        # The v13 proposal names its predecessor by the inert v12 proposal id.
        predecessor_release_ids=(V12_RELEASE_ID, V12_PROPOSAL_RELEASE_ID),
        triple_root=triple_root,
    )


def load_v13_release_context(root: Path) -> BatchReleaseContext | None:
    """Read optional live v13 activation bound to the staged proposal and active v12."""
    return inspect_v13_release_context(root)


def _verify_v8_chain_or_raise(
    v8_queue: QuoteBatchQueue,
    v8_ledger: QuoteBatchLedger,
    *,
    v6_queue: QuoteV6NativeQueue,
    v6_ledger: TelegramLedger,
    raw_v6: bytes,
    v7_queue: QuoteBatchQueue,
    v7_ledger: QuoteBatchLedger,
    raw_v7: bytes,
) -> QuoteChainNoReplayProof:
    """Enforce full transitive v6 -> v7 -> v8 no-replay and verified A01/A47 receipts."""
    return verify_quote_chain_no_replay(
        v8_queue,
        v8_ledger,
        ancestors=(
            (v6_queue, v6_ledger, raw_v6),
            (v7_queue, v7_ledger, raw_v7),
        ),
        require_verified_publications=V8_REQUIRED_PREDECESSOR_PUBLICATIONS,
    )


def verify_v9_chain_no_replay(
    v9_queue: QuoteBatchQueue,
    v9_ledger: QuoteBatchLedger,
    *,
    v6_queue: QuoteV6NativeQueue,
    v6_ledger: TelegramLedger,
    raw_v6: bytes,
    v7_queue: QuoteBatchQueue,
    v7_ledger: QuoteBatchLedger,
    raw_v7: bytes,
    v8_queue: QuoteBatchQueue,
    v8_ledger: QuoteBatchLedger,
    raw_v8: bytes,
) -> QuoteChainNoReplayProof:
    """Check V6-V8 no-replay and all V8 receipts; never authorize or send.

    The live writer does not yet call this helper. Future use must bind its
    inputs to fresh protected state under the shared lock, separately validate
    active release/admission, and repeat calendar and cross-track guards.
    """
    if (
        v9_queue.release_id != V9_RELEASE_ID
        or tuple(post.research_id for post in v9_queue.posts) != V9_EXPECTED_RESEARCH_IDS
        or v8_queue.release_id != V8_RELEASE_ID
        or tuple(post.research_id for post in v8_queue.posts) != V8_EXPECTED_RESEARCH_IDS
    ):
        raise ValueError("v9 chain requires the exact v8 and v9 releases")
    return verify_quote_chain_no_replay(
        v9_queue,
        v9_ledger,
        ancestors=((v6_queue, v6_ledger, raw_v6), (v7_queue, v7_ledger, raw_v7), (v8_queue, v8_ledger, raw_v8)),
        require_verified_publications=(
            *V8_REQUIRED_PREDECESSOR_PUBLICATIONS,
            *(post.publication_id for post in v8_queue.posts),
        ),
    )


def _load_active_batch_target(
    root: Path,
) -> tuple[_BatchTrackSpec, BatchReleaseContext, BatchReleaseContext | None] | None:
    """Return the highest activated track; third element is its immediate predecessor context.

    Missing activation for a successor keeps the predecessor unchanged. Once a
    successor activation is present its loader requires every predecessor
    release input to be intact, so a successor can never bypass the chain.
    """
    v13 = load_v13_release_context(root)
    if v13 is not None:
        v12 = load_v12_release_context(root)
        assert v12 is not None
        return _V13_INTENT_TRACK, v13, v12
    v12 = load_v12_release_context(root)
    if v12 is not None:
        v11 = load_v11_release_context(root)
        assert v11 is not None
        return _V12_INTENT_TRACK, v12, v11
    v11 = load_v11_release_context(root)
    if v11 is not None:
        v10 = load_v10_release_context(root)
        assert v10 is not None
        return _V11_INTENT_TRACK, v11, v10
    v10 = load_v10_release_context(root)
    if v10 is not None:
        v9 = load_v9_release_context(root)
        assert v9 is not None
        return _V10_INTENT_TRACK, v10, v9
    v9 = load_v9_release_context(root)
    if v9 is not None:
        v8 = load_v8_release_context(root)
        assert v8 is not None
        return _V9_INTENT_TRACK, v9, v8
    v8 = load_v8_release_context(root)
    if v8 is not None:
        v7 = load_batch_release_context(root)
        assert v7 is not None
        return _V8_BATCH_TRACK, v8, v7
    v7 = load_batch_release_context(root)
    if v7 is None:
        return None
    return _V7_BATCH_TRACK, v7, None


_CHAIN_ORDER = (_V9_INTENT_TRACK, _V10_INTENT_TRACK, _V11_INTENT_TRACK, _V12_INTENT_TRACK, _V13_INTENT_TRACK)


def successor_preparation(root: Path) -> dict[str, Any] | None:
    """Read-only hint: the chained successor whose predecessor ledger is terminal.

    Returns None unless the active track is a chained v9..v12, its immediate
    successor activation is absent from both checkouts, and the predecessor
    ledger in protected state proves terminal against the intact predecessor
    release. The scheduled writer revalidates under the shared lock before
    materializing; this hint never authorizes a write by itself, and a
    non-terminal or malformed predecessor simply yields None here (the batch
    preview then reports the blocking state loudly).
    """
    root = root.resolve()
    target = _load_active_batch_target(root)
    if target is None:
        return None
    track, context, _v7_context = target
    if track not in _CHAIN_ORDER or track is _CHAIN_ORDER[-1]:
        return None
    successor = _CHAIN_ORDER[_CHAIN_ORDER.index(track) + 1]
    if _triple_root(root, successor.activation_path) is not None:
        return None
    raw_ledger = _read_batch_release_file(root / STATE_PATH, track.state_ledger_path, optional=True)
    if raw_ledger is None:
        return None
    try:
        ledger = QuoteBatchLedger.model_validate(json.loads(raw_ledger, object_pairs_hook=unique_json_object))
        proof = verify_predecessor_terminal(context.queue, ledger, raw_ledger_bytes=raw_ledger)
    except (TypeError, ValueError):
        return None
    return {
        "track": successor.name,
        "predecessor_release_id": context.queue.release_id,
        "predecessor_ledger_path": track.state_ledger_path.as_posix(),
        "predecessor_published_count": proof.published_count,
        "predecessor_skipped_count": proof.skipped_count,
    }


def _tracked_release_inputs_for(track: _BatchTrackSpec) -> tuple[Path, ...]:
    """Exact tracked source inputs that must accompany a track's activation."""
    tracked = (track.activation_path, track.queue_path, track.review_path)
    # Cumulative predecessor triples in chain order: every chained track also
    # requires the exact activation triple of each predecessor track from v7
    # up to its own candidate/proposal. Depth preserves the historical v7-v10
    # input sets exactly and extends them to v11/v12/v13.
    predecessor_triples = (
        (BATCH_ACTIVATION_PATH, BATCH_QUEUE_PATH, BATCH_REVIEW_PATH),
        (V8_ACTIVATION_PATH, V8_QUEUE_PATH, V8_REVIEW_PATH),
        (V9_ACTIVATION_PATH, V9_QUEUE_PATH, V9_REVIEW_PATH),
        (V10_ACTIVATION_PATH, V10_QUEUE_PATH, V10_REVIEW_PATH),
        (V11_ACTIVATION_PATH, V11_QUEUE_PATH, V11_REVIEW_PATH),
        (V12_ACTIVATION_PATH, V12_QUEUE_PATH, V12_REVIEW_PATH),
    )
    predecessor_candidates = (
        V8_CANDIDATE_PATH,
        V9_CANDIDATE_PATH,
        V10_CANDIDATE_PATH,
        V11_PROPOSAL_PATH,
        V12_PROPOSAL_PATH,
        V13_PROPOSAL_PATH,
    )
    depth = {"v7": 0, "v8": 1, "v9": 2, "v10": 3, "v11": 4, "v12": 5, "v13": 6}[track.name]
    for index in range(depth):
        tracked += predecessor_triples[index] + (predecessor_candidates[index],)
    return tracked


def _load_chain_ancestors(
    root: Path, track: _BatchTrackSpec
) -> tuple[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes], ...]:
    """Load exact v6..immediate-predecessor snapshots from protected state for a chained track."""
    if track not in _CHAINED_TRACKS:
        raise ValueError("chain ancestors are only defined for chained v9+ tracks")
    state_root = root.resolve() / STATE_PATH
    raw_v6 = _read_batch_release_file(state_root, STATE_LEDGER)
    assert raw_v6 is not None
    v6_ledger = TelegramLedger.model_validate(json.loads(raw_v6, object_pairs_hook=unique_json_object))
    ancestors: list[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]] = [
        (dispatch_release_and_queue(root), v6_ledger, raw_v6)
    ]
    loaders = [
        (load_batch_release_context, BATCH_STATE_LEDGER),
        (load_v8_release_context, V8_STATE_LEDGER),
        (load_v9_release_context, V9_STATE_LEDGER),
        (load_v10_release_context, V10_STATE_LEDGER),
        (load_v11_release_context, V11_STATE_LEDGER),
        (load_v12_release_context, V12_STATE_LEDGER),
    ][: _chain_ancestor_count(track) - 1]
    for loader, ledger_path in loaders:
        context = loader(root)
        if context is None:
            raise ValueError(f"{track.name} chain requires intact predecessor release inputs")
        raw = _read_batch_release_file(state_root, ledger_path)
        assert raw is not None
        ledger = QuoteBatchLedger.model_validate(json.loads(raw, object_pairs_hook=unique_json_object))
        ancestors.append((context.queue, ledger, raw))
    return tuple(ancestors)


def _load_exact_preaccepted_source(
    root: Path, sha: str, *, track: _BatchTrackSpec = _V7_BATCH_TRACK
) -> BatchReleaseContext:
    """Rebind the upstream acceptance to the clean, tracked scheduled checkout."""
    _require_canonical_batch_track(track)
    root = root.resolve()
    if (
        Path(_state_git(root, "rev-parse", "--show-toplevel")).resolve() != root
        or _state_git(root, "rev-parse", "HEAD") != sha
        or _state_git(root, "status", "--porcelain=v1", "--untracked-files=no")
    ):
        raise ValueError("preaccepted batch requires clean exact source checkout")
    _require_exact_tracked_inputs(root, track)
    if track == _V13_INTENT_TRACK:
        active = inspect_v13_release_context(root)
    elif track == _V12_INTENT_TRACK:
        active = inspect_v12_release_context(root)
    elif track == _V11_INTENT_TRACK:
        active = inspect_v11_release_context(root)
    elif track == _V10_INTENT_TRACK:
        active = inspect_v10_release_context(root)
    elif track == _V9_INTENT_TRACK:
        active = inspect_v9_release_context(root)
    elif track == _V8_BATCH_TRACK:
        active = load_v8_release_context(root)
    else:
        active = load_batch_release_context(root)
    if active is None or active.activation_version != 2:
        raise ValueError("preaccepted batch requires an exact version 2 activation")
    return active


def require_resolved_charnock_reissues(state_root: Path) -> None:
    """Block quote batches while a Charnock reissue may have a Telegram effect.

    This is a read-only, one-direction barrier. The shared writer lock and the
    committed-state checks remain mandatory; receipt-only reconciliation does
    not call this function. Missing, redirected and malformed state fail closed.
    """
    path = Path("content/telegram/lordchrist/telegraph-v1/publication-ledger.json")
    raw = _read_batch_release_file(state_root, path)
    assert raw is not None
    try:
        data = json.loads(raw, object_pairs_hook=unique_json_object)
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid Charnock reissue ledger") from exc
    if (
        not isinstance(data, dict)
        or data.get("schema_name") != "video-channel-manager.lordchrist-telegraph-ledger"
        or type(data.get("schema_version")) is not int
        or data["schema_version"] != 1
        or data.get("project_key") != "lord-god-strength"
        or not isinstance(data.get("entries"), dict)
        or not data["entries"]
    ):
        raise ValueError("invalid Charnock reissue ledger identity or entries")
    for publication_id, entry in data["entries"].items():
        if (
            not isinstance(publication_id, str)
            or not isinstance(entry, dict)
            or entry.get("publication_id") != publication_id
        ):
            raise ValueError("invalid Charnock reissue ledger entry")
        if "scheduled_reissue" not in entry:
            continue
        receipt = entry["scheduled_reissue"]
        if not isinstance(receipt, dict):
            raise ValueError(f"invalid Charnock reissue receipt: {publication_id}")
        if (receipt.get("state"), receipt.get("provider_effect")) != ("verified", "verified"):
            raise ValueError(f"unresolved Charnock reissue blocks quote batch: {publication_id}")
        if (
            entry.get("telegram_chat_id") != EXPECTED_CHAT_ID
            or type(receipt.get("new_message_id")) is not int
            or receipt["new_message_id"] <= 0
            or not isinstance(receipt.get("verified_at_moscow"), str)
            or not receipt["verified_at_moscow"].strip()
        ):
            raise ValueError(f"invalid verified Charnock reissue receipt: {publication_id}")


def _pending_batch_ledger(queue: QuoteBatchQueue) -> QuoteBatchLedger:
    """Construct a pending candidate only; never proves that state is absent."""
    return QuoteBatchLedger(
        schema_name="video-channel-manager.telegram-quote-batch-ledger",
        schema_version=1,
        release_id=queue.release_id,
        predecessor_queue_digest=queue.predecessor_queue_digest,
        predecessor_ledger_sha256=queue.predecessor_ledger_sha256,
        queue_digest=queue.digest,
        entries={
            post.publication_id: LedgerEntry(publication_id=post.publication_id, payload_sha256=post.payload_sha256)
            for post in queue.posts
        },
    )


def preview_batch_schedule(root: Path, *, now: datetime, github_get: Any, github_token: str) -> dict[str, Any]:
    """Read-only scheduling hint, not a send decision or state transaction.

    The writer must repeat all checks under the shared lock against fresh state.
    Missing activation is inactive; invalid or inaccessible evidence fails closed.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("batch schedule preview requires a timezone-aware timestamp")
    target = _load_active_batch_target(root)
    if target is None:
        return {"status": "inactive", "publication_id": None, "advisory_only": True}
    track, context, v7_context = target
    state_root = root.resolve() / STATE_PATH
    raw_v6 = _read_batch_release_file(state_root, STATE_LEDGER)
    assert raw_v6 is not None
    v6_queue = dispatch_release_and_queue(root)
    guard_cross_track(root)
    require_resolved_charnock_reissues(state_root)
    ancestors: tuple[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes], ...] | None = None
    try:
        v6_ledger = TelegramLedger.model_validate(json.loads(raw_v6, object_pairs_hook=unique_json_object))
        if track in _CHAINED_TRACKS:
            ancestors = _validate_chain_ancestors(track, _load_chain_ancestors(root, track))
            predecessor_queue, predecessor, raw_predecessor = ancestors[-1]
            raw_batch = _read_batch_release_file(state_root, track.state_ledger_path, optional=True)
            ledger = (
                _pending_batch_ledger(context.queue)
                if raw_batch is None
                else QuoteBatchLedger.model_validate(json.loads(raw_batch, object_pairs_hook=unique_json_object))
            )
        elif track == _V8_BATCH_TRACK:
            assert v7_context is not None
            raw_v7 = _read_batch_release_file(state_root, BATCH_STATE_LEDGER)
            raw_v8 = _read_batch_release_file(state_root, V8_STATE_LEDGER, optional=True)
            assert raw_v7 is not None
            v7_ledger = QuoteBatchLedger.model_validate(json.loads(raw_v7, object_pairs_hook=unique_json_object))
            ledger = (
                _pending_batch_ledger(context.queue)
                if raw_v8 is None
                else QuoteBatchLedger.model_validate(json.loads(raw_v8, object_pairs_hook=unique_json_object))
            )
            raw_predecessor = raw_v7
            predecessor_queue: Any = v7_context.queue
            predecessor: TelegramLedger | QuoteBatchLedger = v7_ledger
            raw_batch = raw_v8
        else:
            raw_batch = _read_batch_release_file(state_root, BATCH_STATE_LEDGER, optional=True)
            # A missing file is only an advisory candidate, not proof that the
            # protected history is clear. The locked initializer checks full history.
            ledger = (
                _pending_batch_ledger(context.queue)
                if raw_batch is None
                else QuoteBatchLedger.model_validate(json.loads(raw_batch, object_pairs_hook=unique_json_object))
            )
            raw_predecessor = raw_v6
            predecessor_queue = v6_queue
            predecessor = v6_ledger
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid protected quote ledger in batch schedule preview") from exc
    if track in _CHAINED_TRACKS:
        assert ancestors is not None
        _verify_chain_no_replay(context.queue, ledger, ancestors)
        required_verified = tuple(
            post.publication_id for anc_queue, _anc_ledger, _anc_bytes in ancestors[1:] for post in anc_queue.posts
        )
        selection = preview_chained_batch_next(
            context.calendar,
            context.queue,
            ledger,
            ancestors=ancestors,
            required_verified_publications=required_verified,
            now=now,
        )
    else:
        if track == _V8_BATCH_TRACK:
            assert v7_context is not None and isinstance(predecessor, QuoteBatchLedger)
            _verify_v8_chain_or_raise(
                context.queue,
                ledger,
                v6_queue=v6_queue,
                v6_ledger=v6_ledger,
                raw_v6=raw_v6,
                v7_queue=v7_context.queue,
                v7_ledger=predecessor,
                raw_v7=raw_predecessor,
            )
        selection = preview_planned_batch_next(
            context.calendar,
            context.queue,
            ledger,
            predecessor_queue=predecessor_queue,
            predecessor_ledger=predecessor,
            predecessor_ledger_bytes=raw_predecessor,
            now=now,
            additional_ledgers=(v6_ledger,) if track == _V8_BATCH_TRACK else (),
        )
    if selection.publication_id is None:
        return {
            "status": "closed",
            "publication_id": None,
            "reason": selection.reason,
            "advisory_only": True,
        }
    post = next(post for post in context.queue.posts if post.publication_id == selection.publication_id)
    require_successor_item_admission(
        context.items[post.publication_id],
        expected_release_id=context.queue.release_id,
        github_get=github_get,
        github_token=github_token,
        review_path=track.review_path.as_posix(),
        review_bytes=context.review_bytes,
        expected_post=post,
        activation_version=context.activation_version,
    )
    return {
        "status": "candidate",
        "publication_id": post.publication_id,
        "release_id": context.queue.release_id,
        "needs_initialization": raw_batch is None,
        "reason": "read-only hint; lock, target, main CI and durable transaction still required",
        "advisory_only": True,
    }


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


def guard_cross_track(
    root: Path,
    *,
    own_quote_batch_intent: DispatchEnvelope | None = None,
    own_quote_batch_ledger_filename: str = QUOTE_BATCH_LEDGER_FILENAME,
    require_quote_batch_claim: bool = False,
) -> None:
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
            own_quote_batch_intent=own_quote_batch_intent,
            own_quote_batch_ledger_filename=own_quote_batch_ledger_filename,
            require_quote_batch_claim=require_quote_batch_claim,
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


def _render_exact_html(html_text: str, text: str) -> tuple[str, str, tuple[TelegramTextEntity, ...]]:
    """Derive native entities from validated HTML using the existing V6 renderer."""
    import html
    import re

    plain_parts: list[str] = []
    entities: list[TelegramTextEntity] = []
    stack: list[tuple[str, int]] = []
    utf16_offset = 0
    tag_map = {"b": "bold", "i": "italic", "blockquote": "blockquote"}
    for token in re.split(r"(</?(?:b|i|blockquote)>)", html_text):
        if not token:
            continue
        if token.startswith("</") and token.endswith(">"):
            tname = token[2:-1]
            if not stack or stack[-1][0] != tname:
                raise ValueError("unbalanced closing tag in editorial_l1_v3 HTML")
            _, start = stack.pop()
            if utf16_offset == start:
                raise ValueError("empty formatting entity in reviewed HTML")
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
    if plain_text != text:
        raise ValueError("source-bound v6 formatting differs from canonical native rendering")
    ordered = tuple(sorted(entities, key=lambda e: (e.offset, -e.length, e.type)))
    return html_text, plain_text, ordered


def make_rendered_batch(post: QuoteBatchPost) -> tuple[str, str, tuple[TelegramTextEntity, ...]]:
    """Render a compact quote candidate without authorizing or dispatching it."""
    post = QuoteBatchPost.model_validate(post.model_dump(mode="json"))
    return _render_exact_html(post.html_text, validate_format_a_html(post.html_text).plain_text)


def _batch_runtime_queue(queue: QuoteBatchQueue) -> Any:
    """Project a validated batch into the existing dispatch verifier shape."""
    queue = QuoteBatchQueue.model_validate(queue.model_dump(mode="json"))
    return SimpleNamespace(
        digest=queue.digest,
        posts=tuple(
            SimpleNamespace(
                publication_id=entry.publication_id,
                sequence=entry.sequence,
                payload_sha256=entry.payload_sha256,
                text=validate_format_a_html(entry.html_text).plain_text,
                source=SimpleNamespace(author=entry.author),
            )
            for entry in queue.posts
        ),
    )


def prepare_batch_intent_preview(
    queue: QuoteBatchQueue,
    ledger: QuoteBatchLedger,
    *,
    predecessor_queue: QuoteV6NativeQueue | QuoteBatchQueue,
    predecessor_ledger: TelegramLedger | QuoteBatchLedger,
    predecessor_ledger_bytes: bytes,
    item: dict[str, Any],
    review_path: str,
    review_bytes: bytes,
    github_get: Any,
    github_token: str,
    target: TargetProof,
    mode: DispatchMode,
    scheduled_slot: ScheduledSlot | None,
    expected_id: str | None,
    now: datetime,
    run_id: str,
    run_attempt: str,
    github_sha: str,
    github_workflow_sha: str,
    calendar: QuoteBatchCalendar | None = None,
    activation_version: Literal[1, 2] = 1,
    root_queue: QuoteV6NativeQueue | None = None,
    root_ledger: TelegramLedger | None = None,
    root_ledger_bytes: bytes | None = None,
) -> tuple[DispatchEnvelope, QuoteBatchLedger]:
    """Build an offline intent preview through the existing state preparer.

    The returned copy is NOT a durable intent or permission to send. It never
    mutates the input ledger, writes protected state, claims a dispatch, contacts
    Telegram, or checks the complete historical/manual and cross-track inventory.
    Live use requires a separate reviewed release and transaction integration.
    """
    has_root = any(value is not None for value in (root_queue, root_ledger, root_ledger_bytes))
    if has_root and not all(value is not None for value in (root_queue, root_ledger, root_ledger_bytes)):
        raise ValueError("batch preview root ancestor arguments must be supplied together")
    if isinstance(predecessor_queue, QuoteBatchQueue):
        if not has_root or not isinstance(predecessor_ledger, QuoteBatchLedger):
            raise ValueError("chained quote batch preview requires exact root v6 and v7 ancestors")
        assert root_queue is not None and root_ledger is not None and root_ledger_bytes is not None
        _verify_v8_chain_or_raise(
            queue,
            ledger,
            v6_queue=root_queue,
            v6_ledger=root_ledger,
            raw_v6=root_ledger_bytes,
            v7_queue=predecessor_queue,
            v7_ledger=predecessor_ledger,
            raw_v7=predecessor_ledger_bytes,
        )
    elif has_root:
        raise ValueError("root ancestor arguments are only valid for chained quote batches")
    for value in (run_id, run_attempt):
        if not value.isascii() or not value.isdecimal() or value.startswith("0"):
            raise ValueError("batch preview requires exact positive numeric run provenance")
    target = TargetProof.model_validate(target.model_dump(mode="json"))
    if (
        target.chat_id != EXPECTED_CHAT_ID
        or target.bot_id != EXPECTED_BOT_ID
        or target.bot_username.casefold() != EXPECTED_BOT_USERNAME
    ):
        raise ValueError("batch preview target differs from the exact production binding")
    if mode == "scheduled":
        if calendar is None or scheduled_slot is None:
            raise ValueError("scheduled batch preview requires an exact calendar and slot")
        require_reviewed_calendar_binding(calendar, queue, review_bytes)
        selection = preview_planned_batch_next(
            calendar,
            queue,
            ledger,
            predecessor_queue=predecessor_queue,
            predecessor_ledger=predecessor_ledger,
            predecessor_ledger_bytes=predecessor_ledger_bytes,
            now=now,
            additional_ledgers=(root_ledger,) if root_ledger is not None else (),
        )
        if resolve_quote_slot(now) != scheduled_slot:
            raise ValueError("scheduled batch preview slot does not match the current window")
    else:
        if calendar is not None:
            raise ValueError("manual batch preview does not accept a scheduled calendar")
        selection = preview_batch_next(
            queue,
            ledger,
            predecessor_queue=predecessor_queue,
            predecessor_ledger=predecessor_ledger,
            predecessor_ledger_bytes=predecessor_ledger_bytes,
            now=now,
            mode=mode,
            scheduled_slot=scheduled_slot,
            additional_ledgers=(root_ledger,) if root_ledger is not None else (),
        )
    if selection.publication_id is None:
        raise ValueError(f"batch preview blocked: {selection.reason}")
    post = next(post for post in queue.posts if post.publication_id == selection.publication_id)
    require_successor_item_admission(
        item,
        expected_release_id=queue.release_id,
        github_get=github_get,
        github_token=github_token,
        review_path=review_path,
        review_bytes=review_bytes,
        expected_post=post,
        activation_version=activation_version,
    )
    require_quote_send_window(
        prepared_at_utc=now,
        dispatch_mode=mode,
        scheduled_slot=scheduled_slot,
        now=now,
        run_attempt=run_attempt,
    )
    make_rendered_batch(post)
    runtime_queue = _batch_runtime_queue(queue)
    shadow = TelegramLedger(
        schema_name="video-channel-manager.telegram-publication-ledger",
        schema_version=3,
        project_key=ledger.project_key,
        channel_username=ledger.channel_username,
        queue_digest=ledger.queue_digest,
        entries={key: entry.model_copy(deep=True) for key, entry in ledger.entries.items()},
    )
    if root_ledger is not None:
        overlap = set(root_ledger.entries).intersection(predecessor_ledger.entries)
        if overlap:
            raise ValueError(f"upstream quote ledgers overlap publication IDs: {sorted(overlap)}")
        history_entries = {
            **{key: value.model_copy(deep=True) for key, value in root_ledger.entries.items()},
            **{key: value.model_copy(deep=True) for key, value in predecessor_ledger.entries.items()},
        }
        history_ledger = TelegramLedger(
            schema_name="video-channel-manager.telegram-publication-ledger",
            schema_version=3,
            project_key=root_ledger.project_key,
            channel_username=root_ledger.channel_username,
            queue_digest=root_ledger.queue_digest,
            entries=history_entries,
        )
        daily_ledgers: list[TelegramLedger | QuoteBatchLedger] = [root_ledger, predecessor_ledger, ledger]
    else:
        history_entries = dict(predecessor_ledger.entries)
        history_ledger = predecessor_ledger
        daily_ledgers = [predecessor_ledger, ledger]
    prepare_callable: Any = prepare_next
    if mode == "scheduled":
        from functools import partial

        def batch_daily_guard(
            combined: TelegramLedger,
            *,
            mode: DispatchMode,
            scheduled_slot: ScheduledSlot | None,
            publication_timezone: str,
            now: datetime,
        ) -> str | None:
            # Never let a caller use this policy for arbitrary state or a
            # different time/slot. This is still only an in-memory preview.
            expected_entries = {**history_entries, **ledger.entries}
            if (
                combined.entries != expected_entries
                or mode != "scheduled"
                or scheduled_slot != selection_slot
                or publication_timezone != "Europe/Moscow"
                or now != preview_time
            ):
                raise ValueError("batch daily guard differs from exact validated preview")
            return quote_daily_slot_closed_reason(
                daily_ledgers,
                mode=mode,
                scheduled_slot=scheduled_slot,
                publication_timezone=publication_timezone,
                now=now,
                max_daily_quotes=3,
                predecessor_queue=predecessor_queue,
                predecessor_ledger_bytes=predecessor_ledger_bytes,
            )

        selection_slot = scheduled_slot
        preview_time = now
        prepare_callable = partial(_prepare_next_with_daily_guard, daily_guard=batch_daily_guard)

    prepared = prepare_with_history(
        runtime_queue,
        shadow,
        history_ledger,
        prepare_callable,
        run_id=run_id,
        run_attempt=run_attempt,
        github_sha=github_sha,
        github_workflow_sha=github_workflow_sha,
        mode=mode,
        target=target,
        expected_publication_id=expected_id,
        scheduled_slot=scheduled_slot,
        now=now,
        remote_claim_required=True,
    )
    if prepared.envelope is None or prepared.envelope.publication_id != selection.publication_id:
        raise ValueError(f"batch state preparer refused exact selection: {prepared.reason}")
    preview_ledger = QuoteBatchLedger.model_validate(
        {
            **ledger.model_dump(mode="json"),
            "entries": {key: value.model_dump(mode="json") for key, value in shadow.entries.items()},
        }
    )
    return prepared.envelope, preview_ledger


def prepare_chained_scheduled_intent_preview(
    queue: QuoteBatchQueue,
    ledger: QuoteBatchLedger,
    calendar: QuoteBatchCalendar,
    *,
    ancestors: Sequence[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]],
    item: dict[str, Any],
    review_path: str,
    review_bytes: bytes,
    github_get: Any,
    github_token: str,
    target: TargetProof,
    now: datetime,
    scheduled_slot: ScheduledSlot,
    run_id: str,
    run_attempt: str,
    github_sha: str,
    github_workflow_sha: str,
    activation_version: Literal[1, 2] = 1,
) -> tuple[DispatchEnvelope, QuoteBatchLedger]:
    """Draft one scheduled chained (v9..v13) intent in memory; never persist or send.

    This does not establish source or protected-state provenance, a channel lock,
    other channel tracks, live target/main/CI, or authority to send. The caller
    must revalidate all of those, including the complete history, under the lock.
    """
    track = {
        V9_RELEASE_ID: _V9_INTENT_TRACK,
        V10_RELEASE_ID: _V10_INTENT_TRACK,
        V11_RELEASE_ID: _V11_INTENT_TRACK,
        V12_RELEASE_ID: _V12_INTENT_TRACK,
        V13_RELEASE_ID: _V13_INTENT_TRACK,
    }.get(queue.release_id)
    if track is None:
        raise ValueError("chained preview requires the exact v9..v13 release")
    label = track.name
    ancestors = _validate_chain_ancestors(track, ancestors)
    queue = QuoteBatchQueue.model_validate(queue.model_dump(mode="json"))
    ledger = QuoteBatchLedger.model_validate(ledger.model_dump(mode="json"))
    _verify_chain_no_replay(queue, ledger, ancestors)
    if any(not x.isascii() or not x.isdecimal() or x.startswith("0") for x in (run_id, run_attempt)):
        raise ValueError(f"{label} preview requires exact positive numeric run provenance")
    target = TargetProof.model_validate(target.model_dump(mode="json"))
    if (
        target.chat_id != EXPECTED_CHAT_ID
        or target.bot_id != EXPECTED_BOT_ID
        or target.bot_username.casefold() != EXPECTED_BOT_USERNAME
    ):
        raise ValueError(f"{label} preview target differs from the exact production binding")
    require_reviewed_calendar_binding(calendar, queue, review_bytes)
    if resolve_quote_slot(now) != scheduled_slot:
        raise ValueError(f"{label} preview slot does not match the current window")
    required = tuple(post.publication_id for anc_q, _anc_l, _anc_b in ancestors[1:] for post in anc_q.posts)

    def select() -> Any:
        return preview_chained_batch_next(
            calendar, queue, ledger, ancestors=ancestors, required_verified_publications=required, now=now
        )

    selection = select()
    if selection.publication_id is None:
        raise ValueError(f"{label} preview blocked: {selection.reason}")
    post = next(post for post in queue.posts if post.publication_id == selection.publication_id)
    require_successor_item_admission(
        item,
        expected_release_id=queue.release_id,
        github_get=github_get,
        github_token=github_token,
        review_path=review_path,
        review_bytes=review_bytes,
        expected_post=post,
        activation_version=activation_version,
    )
    require_quote_send_window(
        prepared_at_utc=now, dispatch_mode="scheduled", scheduled_slot=scheduled_slot, now=now, run_attempt=run_attempt
    )
    make_rendered_batch(post)
    history_entries = {
        key: value.model_copy(deep=True) for _, ancestor, _ in ancestors for key, value in ancestor.entries.items()
    }
    history = TelegramLedger(
        schema_name="video-channel-manager.telegram-publication-ledger",
        schema_version=3,
        project_key=ancestors[0][1].project_key,
        channel_username=ancestors[0][1].channel_username,
        queue_digest=ancestors[0][1].queue_digest,
        entries=history_entries,
    )
    shadow = TelegramLedger(
        schema_name="video-channel-manager.telegram-publication-ledger",
        schema_version=3,
        project_key=ledger.project_key,
        channel_username=ledger.channel_username,
        queue_digest=ledger.queue_digest,
        entries={key: value.model_copy(deep=True) for key, value in ledger.entries.items()},
    )
    from functools import partial

    def daily_guard(
        combined: TelegramLedger,
        *,
        mode: DispatchMode,
        scheduled_slot: ScheduledSlot | None,
        publication_timezone: str,
        now: datetime,
    ) -> str | None:
        if (
            combined.entries != {**history_entries, **ledger.entries}
            or mode != "scheduled"
            or scheduled_slot != selected_slot
            or publication_timezone != "Europe/Moscow"
            or now != selected_time
        ):
            raise ValueError(f"{label} daily guard differs from exact validated preview")
        refreshed = select()
        if refreshed.publication_id != selection.publication_id:
            return refreshed.reason
        return None

    selected_slot, selected_time = scheduled_slot, now
    prepared = prepare_with_history(
        _batch_runtime_queue(queue),
        shadow,
        history,
        partial(_prepare_next_with_daily_guard, daily_guard=daily_guard),
        run_id=run_id,
        run_attempt=run_attempt,
        github_sha=github_sha,
        github_workflow_sha=github_workflow_sha,
        mode="scheduled",
        target=target,
        expected_publication_id=None,
        scheduled_slot=scheduled_slot,
        now=now,
        remote_claim_required=True,
    )
    if prepared.envelope is None or prepared.envelope.publication_id != selection.publication_id:
        raise ValueError(f"{label} state preparer refused exact selection: {prepared.reason}")
    result = QuoteBatchLedger.model_validate(
        {
            **ledger.model_dump(mode="json"),
            "entries": {key: value.model_dump(mode="json") for key, value in shadow.entries.items()},
        }
    )
    _validate_batch_intent(queue, result, prepared.envelope)
    return prepared.envelope, result


def prepare_v9_scheduled_intent_preview(*args: Any, **kwargs: Any) -> tuple[DispatchEnvelope, QuoteBatchLedger]:
    """Backward-compatible v9 entry point delegating to the generic chained preview."""
    return prepare_chained_scheduled_intent_preview(*args, **kwargs)


def make_rendered(post: QuoteV6NativePost) -> tuple[str, str, tuple]:
    """Re-derive Telegram entities from reviewed HTML, never from guessed prose."""
    import html
    import re

    if post.presentation_style == "editorial_l1_v3":
        return _render_exact_html(post.html_text, post.text)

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


def _validate_batch_intent(
    queue: QuoteBatchQueue, ledger: QuoteBatchLedger, envelope: DispatchEnvelope
) -> tuple[QuoteBatchQueue, QuoteBatchLedger, DispatchEnvelope]:
    """Validate an exact batch dispatch before claim or outcome processing."""
    import re

    queue = QuoteBatchQueue.model_validate(queue.model_dump(mode="json"))
    ledger = QuoteBatchLedger.model_validate(ledger.model_dump(mode="json"))
    envelope = DispatchEnvelope.model_validate(envelope.model_dump(mode="json"))
    if not re.fullmatch(re.escape(REMOTE_CLAIM_INTENT_PREFIX) + r"[0-9a-f]{32}", envelope.intent_id):
        raise ValueError("batch intent must use exact protected-claim provenance")
    run, attempt = envelope.workflow_run_id, envelope.workflow_run_attempt
    if any(not value.isascii() or not value.isdecimal() or value.startswith("0") for value in (run, attempt)):
        raise ValueError("batch intent requires exact positive numeric run provenance")
    if envelope.dispatch_mode == "scheduled" and attempt != "1":
        raise ValueError("batch scheduled re-run is forbidden")
    if (
        ledger.release_id != queue.release_id
        or ledger.queue_digest != queue.digest
        or ledger.predecessor_queue_digest != queue.predecessor_queue_digest
        or ledger.predecessor_ledger_sha256 != queue.predecessor_ledger_sha256
        or set(ledger.entries) != {post.publication_id for post in queue.posts}
        or any(ledger.entries[post.publication_id].payload_sha256 != post.payload_sha256 for post in queue.posts)
    ):
        raise ValueError("batch ledger does not match the exact queue and predecessor")
    if (
        envelope.target.chat_id != EXPECTED_CHAT_ID
        or envelope.target.bot_id != EXPECTED_BOT_ID
        or envelope.target.bot_username.casefold() != EXPECTED_BOT_USERNAME
    ):
        raise ValueError("batch dispatch differs from the exact production target")
    target_index = next(
        (index for index, post in enumerate(queue.posts) if post.publication_id == envelope.publication_id), None
    )
    if (
        target_index is None
        or any(
            ledger.entries[post.publication_id].state not in {"published", "skipped"}
            for post in queue.posts[:target_index]
        )
        or any(ledger.entries[post.publication_id].state != "pending" for post in queue.posts[target_index + 1 :])
    ):
        raise ValueError("batch intent is not the unique strict-next dispatch")
    shadow = TelegramLedger(
        schema_name="video-channel-manager.telegram-publication-ledger",
        schema_version=3,
        project_key=ledger.project_key,
        channel_username=ledger.channel_username,
        queue_digest=ledger.queue_digest,
        entries=ledger.entries,
    )
    verify_persisted_intent(_batch_runtime_queue(queue), shadow, envelope)

    return queue, ledger, envelope


def _write_unique_atomic_json(path: Path, text: str) -> None:
    """Atomically replace ``path`` via a unique exclusive temp file.

    A fixed ``.tmp`` filename with ``O_EXCL`` protects against symlink clobber
    but turns a mid-write crash leftover into a permanent ``FileExistsError``
    on retry. Using a UUID suffix preserves ``O_EXCL`` safety and cleans up
    its own temp file on pre-replace failure.
    """
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _persist_batch_intent(
    root: Path,
    queue: QuoteBatchQueue,
    before: QuoteBatchLedger,
    prepared: QuoteBatchLedger,
    envelope: DispatchEnvelope,
    *,
    predecessor_ledger_bytes: bytes,
    track: _BatchTrackSpec = _V7_BATCH_TRACK,
    root_ledger_bytes: bytes | None = None,
    v9_ancestors: Sequence[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]] | None = None,
    ancestors: Sequence[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]] | None = None,
) -> str:
    """Persist a prepared intent with a non-force CAS; never call Telegram.

    This primitive does not authorize a release or acquire the channel lock.
    Its caller must perform all admission, clock, target, main, CI and cross-track
    checks under that lock, both before this call and again before sending.
    A push/readback failure is ambiguous and must be reconciled, not retried.
    """
    chain = _resolve_chain_ancestors(track, v9_ancestors, ancestors)
    if track not in _CHAINED_TRACKS:
        _require_canonical_batch_track(track)
        if chain is not None:
            raise ValueError("chain ancestor snapshots are only valid for the chained intent path")
    if track != _V8_BATCH_TRACK and track not in _CHAINED_TRACKS and root_ledger_bytes is not None:
        raise ValueError("root v6 ledger bytes are only valid for chained quote batches")
    queue, prepared, envelope = _validate_batch_intent(queue, prepared, envelope)
    before = QuoteBatchLedger.model_validate(before.model_dump(mode="json"))
    if track in _CHAINED_TRACKS:
        chain = _validate_chain_ancestors(track, chain, predecessor_ledger_bytes=predecessor_ledger_bytes)
        if root_ledger_bytes is not None and root_ledger_bytes != chain[0][2]:
            raise ValueError(f"{track.name} intent root v6 ledger bytes differ from exact ancestor snapshot")
        _verify_chain_no_replay(queue, before, chain)
    publication_id = envelope.publication_id
    if (
        before.model_dump(exclude={"entries"}) != prepared.model_dump(exclude={"entries"})
        or set(before.entries) != set(prepared.entries)
        or any(before.entries[key] != prepared.entries[key] for key in before.entries if key != publication_id)
        or before.entries.get(publication_id)
        != LedgerEntry(publication_id=publication_id, payload_sha256=prepared.entries[publication_id].payload_sha256)
    ):
        raise ValueError("batch intent must change only the exact pristine pending entry")
    if sha256_prefixed(predecessor_ledger_bytes) != queue.predecessor_ledger_sha256:
        raise ValueError("batch intent predecessor bytes differ from exact bound snapshot")
    state_root = root.resolve() / STATE_PATH
    if (
        state_root.resolve() != state_root
        or Path(_state_git(state_root, "rev-parse", "--show-toplevel")).resolve() != state_root
    ):
        raise ValueError("batch intent requires its canonical state checkout")
    _require_state_origin(state_root)
    if _state_git(state_root, "status", "--porcelain=v1", "--untracked-files=all"):
        raise ValueError("batch intent requires a clean protected checkout")
    base = _state_git(state_root, "rev-parse", "HEAD")
    ref = "refs/heads/state/lordchrist-telegram"
    if _state_git(state_root, "ls-remote", "--exit-code", "origin", ref).split() != [base, ref]:
        raise ValueError("batch intent checkout is not the exact current remote state")
    if track == _V8_BATCH_TRACK and root_ledger_bytes is None:
        raise ValueError("v8 batch intent requires exact root v6 ledger bytes")
    checked_paths: tuple[Path, ...] = (track.predecessor_ledger_path, track.state_ledger_path)
    if track == _V8_BATCH_TRACK:
        checked_paths = (STATE_LEDGER, *checked_paths)
    elif track in _CHAINED_TRACKS:
        assert chain is not None
        checked_paths = (*_CHAIN_LEDGER_PATHS[: len(chain) - 1], *checked_paths)
    for path in checked_paths:
        if (state_root / path).resolve() != state_root / path or _state_git(
            state_root, "ls-files", "-v", "--", path.as_posix()
        ) != f"H {path.as_posix()}":
            raise ValueError("batch intent requires tracked exact state ledgers")
    recorded = QuoteBatchLedger.model_validate(
        json.loads(
            _state_git(state_root, "show", f"{base}:{track.state_ledger_path.as_posix()}"),
            object_pairs_hook=unique_json_object,
        )
    )
    if (
        recorded != before
        or (state_root / track.predecessor_ledger_path).read_bytes() != predecessor_ledger_bytes
        or (track == _V8_BATCH_TRACK and (state_root / STATE_LEDGER).read_bytes() != root_ledger_bytes)
        or (
            track in _CHAINED_TRACKS
            and (
                chain is None
                or any(
                    (state_root / path).read_bytes() != ancestor[2]
                    for path, ancestor in zip(_CHAIN_LEDGER_PATHS[: len(chain)], chain, strict=True)
                )
            )
        )
    ):
        raise ValueError("batch intent differs from exact committed ledgers")
    evidence = track.dispatch_dir / f"{envelope.workflow_run_id}-{envelope.workflow_run_attempt}"
    dispatch_rel = evidence / "dispatch.json"
    evidence_path = state_root / evidence
    if evidence_path.resolve() != evidence_path or evidence_path.exists() or evidence_path.is_symlink():
        raise ValueError("batch intent evidence already exists or is redirected; reconcile without replay")
    evidence_path.mkdir(parents=True, exist_ok=False)
    ledger_path = state_root / track.state_ledger_path
    _write_unique_atomic_json(ledger_path, prepared.model_dump_json(indent=2) + "\n")
    with (state_root / dispatch_rel).open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(envelope.model_dump_json(indent=2) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    paths = (track.state_ledger_path.as_posix(), dispatch_rel.as_posix())
    _state_git(state_root, "add", "--", *paths)
    if set(_state_git(state_root, "diff", "--cached", "--name-only").splitlines()) != set(paths):
        raise ValueError("batch intent staged unexpected files")
    _state_git(
        state_root,
        "-c",
        "user.name=telegram-dispatch-state",
        "-c",
        "user.email=telegram-dispatch-state@users.noreply.github.com",
        "commit",
        "--only",
        "-m",
        f"Record batch intent {envelope.workflow_run_id}/{envelope.workflow_run_attempt}",
        "--",
        *paths,
    )
    committed = _state_git(state_root, "rev-parse", "HEAD")
    if _state_git(state_root, "rev-list", "--parents", "-n", "1", committed).split() != [committed, base]:
        raise ValueError("batch intent commit does not extend exact state")
    _state_git(state_root, "push", "--no-force", "--no-follow-tags", "origin", f"{committed}:{ref}")
    if _state_git(state_root, "ls-remote", "--exit-code", "origin", ref).split() != [committed, ref]:
        raise ValueError("batch intent remote readback failed; reconcile without replay")
    return committed


def _consume_batch_intent(
    root: Path,
    queue: QuoteBatchQueue,
    ledger: QuoteBatchLedger,
    envelope: DispatchEnvelope,
    *,
    track: _BatchTrackSpec = _V7_BATCH_TRACK,
    v9_ancestors: Sequence[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]] | None = None,
    ancestors: Sequence[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]] | None = None,
) -> None:
    """Claim an exact committed batch intent; never contact the provider.

    This low-level primitive is not a complete live writer: callers must still
    independently enforce admission, calendar, fresh target/clock, all other
    channel effects, current-main CI and receipt persistence. It is not wired
    to a CLI or workflow and is not permission to send.
    """
    chain = _resolve_chain_ancestors(track, v9_ancestors, ancestors)
    if track not in _CHAINED_TRACKS:
        _require_canonical_batch_track(track)
        if chain is not None:
            raise ValueError("chain ancestor snapshots are only valid for the chained claim path")
    queue, ledger, envelope = _validate_batch_intent(queue, ledger, envelope)
    if track in _CHAINED_TRACKS:
        chain = _validate_chain_ancestors(track, chain)
        _verify_chain_no_replay(queue, ledger, chain)
    run, attempt = envelope.workflow_run_id, envelope.workflow_run_attempt

    state_root = root.resolve() / STATE_PATH
    if state_root.resolve() != state_root:
        raise ValueError("batch protected checkout must not be redirected")
    if Path(_state_git(state_root, "rev-parse", "--show-toplevel")).resolve() != state_root:
        raise ValueError("batch dispatch requires its canonical state checkout")
    _require_state_origin(state_root)
    evidence = track.dispatch_dir / f"{run}-{attempt}"
    dispatch_rel = evidence / "dispatch.json"
    base = _state_git(state_root, "rev-parse", "HEAD")
    for path in (track.state_ledger_path, dispatch_rel):
        relative = path.as_posix()
        if (state_root / path).resolve() != state_root / path:
            raise ValueError("batch ledger or dispatch path is redirected")
        if _state_git(state_root, "ls-files", "-v", "--", relative) != f"H {relative}":
            raise ValueError("batch requires tracked ledger and committed dispatch")
    committed_ledger = QuoteBatchLedger.model_validate(
        json.loads(
            _state_git(state_root, "show", f"{base}:{track.state_ledger_path.as_posix()}"),
            object_pairs_hook=unique_json_object,
        )
    )
    committed_dispatch = DispatchEnvelope.model_validate(
        json.loads(
            _state_git(state_root, "show", f"{base}:{dispatch_rel.as_posix()}"), object_pairs_hook=unique_json_object
        )
    )
    if committed_ledger != ledger or committed_dispatch != envelope:
        raise ValueError("batch runtime differs from committed ledger or dispatch")
    if track in _CHAINED_TRACKS:
        assert chain is not None
        for path, (_, _, raw) in zip(_CHAIN_LEDGER_PATHS[: len(chain)], chain, strict=True):
            relative = path.as_posix()
            if (
                (state_root / path).resolve() != state_root / path
                or _state_git(state_root, "ls-files", "-v", "--", relative) != f"H {relative}"
                or (state_root / path).read_bytes() != raw
            ):
                raise ValueError(f"{track.name} claim differs from exact tracked ancestor ledgers")
    consume_dispatch_claim(
        state_root,
        "state/lordchrist-telegram",
        state_root / evidence / "claim.json",
        envelope.model_dump_json(),
        base,
        _state_git,
    )


def _prepare_batch_provider_outcome(
    queue: QuoteBatchQueue,
    ledger: QuoteBatchLedger,
    envelope: DispatchEnvelope,
    *,
    predecessor_queue: QuoteV6NativeQueue | QuoteBatchQueue,
    predecessor_ledger: TelegramLedger | QuoteBatchLedger,
    predecessor_ledger_bytes: bytes,
    message: Any,
    observed_at: datetime,
    root_ledger: TelegramLedger | None = None,
    root_ledger_bytes: bytes | None = None,
    v9_ancestors: Sequence[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]] | None = None,
    ancestors: Sequence[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]] | None = None,
) -> tuple[QuoteBatchLedger, dict[str, Any]]:
    """Validate a provider response into a local outcome; never send or persist it.

    Missing or inconsistent provider evidence is conservative unknown/may_exist.
    A caller must prove the exact protected claim and durably commit this result.
    """
    queue, ledger, envelope = _validate_batch_intent(queue, ledger, envelope)
    chained_track = {
        V9_RELEASE_ID: _V9_INTENT_TRACK,
        V10_RELEASE_ID: _V10_INTENT_TRACK,
        V11_RELEASE_ID: _V11_INTENT_TRACK,
        V12_RELEASE_ID: _V12_INTENT_TRACK,
        V13_RELEASE_ID: _V13_INTENT_TRACK,
    }.get(queue.release_id)
    chain = _resolve_chain_ancestors(chained_track or _V9_INTENT_TRACK, v9_ancestors, ancestors)
    if chained_track is not None:
        chain = _validate_chain_ancestors(chained_track, chain)
        if (
            chain[-1] != (predecessor_queue, predecessor_ledger, predecessor_ledger_bytes)
            or chain[0][1] != root_ledger
            or chain[0][2] != root_ledger_bytes
        ):
            raise ValueError(f"{chained_track.name} outcome requires correctly typed exact ancestor snapshots")
        _verify_chain_no_replay(queue, ledger, chain)
    elif chain is not None:
        raise ValueError("chain ancestor snapshots are only valid for a chained outcome")
    if isinstance(predecessor_queue, QuoteBatchQueue):
        if root_ledger is None or root_ledger_bytes is None:
            raise ValueError("chained quote batch outcome requires exact root v6 ledger and bytes")
    elif root_ledger is not None or root_ledger_bytes is not None:
        raise ValueError("root v6 ledger arguments are only valid for chained quote batches")
    if root_ledger_bytes is not None:
        if root_ledger is None:
            raise ValueError("root v6 ledger bytes require root v6 ledger")
        try:
            parsed_root = TelegramLedger.model_validate(
                json.loads(root_ledger_bytes, object_pairs_hook=unique_json_object)
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("invalid root v6 ledger bytes") from exc
        if parsed_root != root_ledger:
            raise ValueError("root v6 ledger differs from exact root ledger bytes")
    proof = verify_predecessor_terminal(
        predecessor_queue, predecessor_ledger, raw_ledger_bytes=predecessor_ledger_bytes
    )
    if (
        proof.predecessor_queue_digest != queue.predecessor_queue_digest
        or proof.predecessor_ledger_sha256 != queue.predecessor_ledger_sha256
    ):
        raise ValueError("batch outcome predecessor binding differs")
    if observed_at.tzinfo is None or observed_at.utcoffset() is None or observed_at < envelope.prepared_at_utc:
        raise ValueError("batch outcome requires an aware observation after preparation")
    post = next(post for post in queue.posts if post.publication_id == envelope.publication_id)
    _, plain, entities = make_rendered_batch(post)
    tracks: tuple[TelegramLedger | QuoteBatchLedger, ...] = (
        (ledger, predecessor_ledger, root_ledger) if root_ledger is not None else (ledger, predecessor_ledger)
    )
    if chain is not None:
        tracks = (ledger, *(ancestor[1] for ancestor in chain))
    known_ids = {
        entry.message_id for track in tracks for entry in track.entries.values() if entry.message_id is not None
    }
    chat = message.get("chat") if isinstance(message, dict) else None
    mid = message.get("message_id") if isinstance(message, dict) else None
    valid = (
        isinstance(message, dict)
        and isinstance(chat, dict)
        and type(chat.get("id")) is int
        and chat["id"] == EXPECTED_CHAT_ID
        and isinstance(chat.get("username"), str)
        and chat["username"].casefold() == "lordchrist"
        and chat.get("type") == "channel"
        and message.get("text") == plain
        and formatting_entities_match(entities, message.get("entities"))
        and type(mid) is int
        and mid > 0
        and mid not in known_ids
        and observed_at.astimezone(MOSCOW).date() == envelope.prepared_at_utc.astimezone(MOSCOW).date()
    )
    updated = ledger.model_copy(deep=True)
    entry = updated.entries[envelope.publication_id]
    if valid:
        entry.state = "published"
        entry.provider_effect = "verified"
        entry.message_id = mid
        entry.message_url = f"https://t.me/lordchrist/{mid}"
        entry.published_at_utc = observed_at
        entry.last_error = None
    else:
        entry.state = "unknown"
        entry.provider_effect = "may_exist"
        entry.last_error = (
            "provider response missing or did not verify exact target, text, entities, date, and message id"
        )
    updated = QuoteBatchLedger.model_validate(updated.model_dump(mode="json"))
    return updated, {
        "publication_id": envelope.publication_id,
        "queue_digest": envelope.queue_digest,
        "state": entry.state,
        "provider_effect": entry.provider_effect,
        "message_id": entry.message_id,
        "message_url": entry.message_url,
        "intent_id": envelope.intent_id,
        "run_id": envelope.workflow_run_id,
        "attempt": envelope.workflow_run_attempt,
    }


def _persist_batch_provider_outcome(
    root: Path,
    queue: QuoteBatchQueue,
    ledger: QuoteBatchLedger,
    envelope: DispatchEnvelope,
    *,
    predecessor_queue: QuoteV6NativeQueue | QuoteBatchQueue,
    predecessor_ledger: TelegramLedger | QuoteBatchLedger,
    predecessor_ledger_bytes: bytes,
    message: Any,
    observed_at: datetime,
    track: _BatchTrackSpec = _V7_BATCH_TRACK,
    root_ledger: TelegramLedger | None = None,
    root_ledger_bytes: bytes | None = None,
    v9_ancestors: Sequence[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]] | None = None,
    ancestors: Sequence[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]] | None = None,
) -> dict[str, Any]:
    """Persist one claimed outcome on the protected state ref; no provider call.

    A failure at any point requires reconciliation, never another send. This
    primitive alone is not an admission check or a complete live writer.
    """
    chain = _resolve_chain_ancestors(track, v9_ancestors, ancestors)
    if track not in _CHAINED_TRACKS:
        _require_canonical_batch_track(track)
        if chain is not None:
            raise ValueError("chain ancestor snapshots are only valid for the chained outcome path")
    if track == _V8_BATCH_TRACK or track in _CHAINED_TRACKS:
        if root_ledger is None or root_ledger_bytes is None or not isinstance(predecessor_queue, QuoteBatchQueue):
            raise ValueError(f"{track.name} batch outcome requires exact root v6 ledger and bytes")
    elif isinstance(predecessor_queue, QuoteBatchQueue) or root_ledger is not None or root_ledger_bytes is not None:
        raise ValueError("root v6 ledger arguments are only valid for chained quote batches")
    _chained_release_id = {
        _V9_INTENT_TRACK: V9_RELEASE_ID,
        _V10_INTENT_TRACK: V10_RELEASE_ID,
        _V11_INTENT_TRACK: V11_RELEASE_ID,
        _V12_INTENT_TRACK: V12_RELEASE_ID,
        _V13_INTENT_TRACK: V13_RELEASE_ID,
    }.get(track)
    if _chained_release_id is not None and queue.release_id != _chained_release_id:
        raise ValueError(f"{track.name} outcome track requires exact {track.name} release")
    queue, ledger, envelope = _validate_batch_intent(queue, ledger, envelope)
    updated, outcome = _prepare_batch_provider_outcome(
        queue,
        ledger,
        envelope,
        predecessor_queue=predecessor_queue,
        predecessor_ledger=predecessor_ledger,
        predecessor_ledger_bytes=predecessor_ledger_bytes,
        message=message,
        observed_at=observed_at,
        root_ledger=root_ledger,
        root_ledger_bytes=root_ledger_bytes,
        v9_ancestors=v9_ancestors,
        ancestors=ancestors,
    )
    state_root = root.resolve() / STATE_PATH
    if state_root.resolve() != state_root:
        raise ValueError("batch protected checkout must not be redirected")
    if Path(_state_git(state_root, "rev-parse", "--show-toplevel")).resolve() != state_root:
        raise ValueError("batch outcome requires its canonical state checkout")
    _require_state_origin(state_root)
    if _state_git(state_root, "status", "--porcelain=v1", "--untracked-files=all"):
        raise ValueError("batch outcome requires a clean protected checkout")
    base = _state_git(state_root, "rev-parse", "HEAD")
    ref = "refs/heads/state/lordchrist-telegram"
    remote = _state_git(state_root, "ls-remote", "--exit-code", "origin", ref).split()
    if remote != [base, ref]:
        raise ValueError("batch outcome checkout is not the exact current remote state")
    evidence = track.dispatch_dir / f"{envelope.workflow_run_id}-{envelope.workflow_run_attempt}"
    dispatch_rel, claim_rel, outcome_rel = (evidence / name for name in ("dispatch.json", "claim.json", "outcome.json"))
    lease_rel = claim_lease_path(state_root / claim_rel).relative_to(state_root)
    if track == _V8_BATCH_TRACK and root_ledger_bytes is None:
        raise ValueError("v8 batch outcome requires exact root v6 ledger bytes")
    checked_outcome_paths: tuple[Path, ...] = (
        track.predecessor_ledger_path,
        track.state_ledger_path,
        dispatch_rel,
        claim_rel,
        lease_rel,
    )
    if track == _V8_BATCH_TRACK:
        checked_outcome_paths = (STATE_LEDGER, *checked_outcome_paths)
    elif track in _CHAINED_TRACKS:
        assert chain is not None
        checked_outcome_paths = (*_CHAIN_LEDGER_PATHS[: len(chain) - 1], *checked_outcome_paths)
    for path in checked_outcome_paths:
        relative = path.as_posix()
        if (state_root / path).resolve() != state_root / path:
            raise ValueError("batch outcome evidence path is redirected")
        if _state_git(state_root, "ls-files", "-v", "--", relative) != f"H {relative}":
            raise ValueError("batch outcome requires tracked exact state and claim")
    target_path = state_root / outcome_rel
    if target_path.exists() or target_path.is_symlink() or target_path.resolve() != target_path:
        raise ValueError("batch outcome already exists or is redirected; reconcile without replay")
    verify_committed_dispatch_claim(
        state_root,
        state_root / claim_rel,
        envelope.model_dump_json(),
        base,
        _state_git,
    )
    committed_ledger = QuoteBatchLedger.model_validate(
        json.loads(
            _state_git(state_root, "show", f"{base}:{track.state_ledger_path.as_posix()}"),
            object_pairs_hook=unique_json_object,
        )
    )
    for path in (dispatch_rel, claim_rel):
        recorded = DispatchEnvelope.model_validate(
            json.loads(
                _state_git(state_root, "show", f"{base}:{path.as_posix()}"), object_pairs_hook=unique_json_object
            )
        )
        if recorded != envelope:
            raise ValueError("batch outcome dispatch or claim differs from exact intent")
    if (
        committed_ledger != ledger
        or (state_root / track.predecessor_ledger_path).read_bytes() != predecessor_ledger_bytes
        or (
            (track == _V8_BATCH_TRACK or track in _CHAINED_TRACKS)
            and (state_root / STATE_LEDGER).read_bytes() != root_ledger_bytes
        )
        or (
            track in _CHAINED_TRACKS
            and (
                chain is None
                or any(
                    (state_root / path).read_bytes() != ancestor[2]
                    for path, ancestor in zip(_CHAIN_LEDGER_PATHS[: len(chain) - 1], chain[:-1], strict=True)
                )
            )
        )
    ):
        raise ValueError("batch outcome differs from exact committed ledgers")

    # From here on a failure leaves the remote claim as the durable no-replay
    # barrier, even if a local file or the subsequent push is interrupted.
    ledger_path = state_root / track.state_ledger_path
    _write_unique_atomic_json(ledger_path, updated.model_dump_json(indent=2) + "\n")
    with target_path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(outcome, ensure_ascii=False, indent=2) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    _state_git(state_root, "add", "--", track.state_ledger_path.as_posix(), outcome_rel.as_posix())
    staged = _state_git(state_root, "diff", "--cached", "--name-only").splitlines()
    if set(staged) != {track.state_ledger_path.as_posix(), outcome_rel.as_posix()}:
        raise ValueError("batch outcome staged unexpected files")
    _state_git(
        state_root,
        "-c",
        "user.name=telegram-dispatch-state",
        "-c",
        "user.email=telegram-dispatch-state@users.noreply.github.com",
        "commit",
        "--only",
        "-m",
        f"Record batch outcome {envelope.workflow_run_id}/{envelope.workflow_run_attempt}",
        "--",
        track.state_ledger_path.as_posix(),
        outcome_rel.as_posix(),
    )
    committed = _state_git(state_root, "rev-parse", "HEAD")
    parents = _state_git(state_root, "rev-list", "--parents", "-n", "1", committed).split()
    if parents != [committed, base]:
        raise ValueError("batch outcome commit does not extend exact claim")
    _state_git(state_root, "push", "--no-force", "--no-follow-tags", "origin", f"{committed}:{ref}")
    if _state_git(state_root, "ls-remote", "--exit-code", "origin", ref).split() != [committed, ref]:
        raise ValueError("batch outcome remote readback failed; reconcile without replay")
    return outcome


def _telegram_send_client() -> Any:
    """Own one bounded HTTP client per single-attempt Telegram send."""
    import httpx

    return httpx.Client(
        timeout=httpx.Timeout(connect=15, read=45, write=30, pool=15),
        follow_redirects=False,
        trust_env=False,
    )


def _send_committed_batch(
    root: Path,
    queue: QuoteBatchQueue,
    ledger: QuoteBatchLedger,
    envelope: DispatchEnvelope,
    *,
    calendar: QuoteBatchCalendar,
    predecessor_queue: QuoteV6NativeQueue | QuoteBatchQueue,
    predecessor_ledger: TelegramLedger | QuoteBatchLedger,
    predecessor_ledger_bytes: bytes,
    item: dict[str, Any],
    review_path: str,
    review_bytes: bytes,
    github_get: Any,
    github_token: str,
    activation_version: Literal[1, 2] = 1,
    manual_owner_trigger: bool = False,
    track: _BatchTrackSpec = _V7_BATCH_TRACK,
    root_queue: QuoteV6NativeQueue | None = None,
    root_ledger: TelegramLedger | None = None,
    root_ledger_bytes: bytes | None = None,
    v9_ancestors: Sequence[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]] | None = None,
    ancestors: Sequence[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes]] | None = None,
) -> dict[str, Any]:
    """Dispatch one committed scheduled batch item under the shared writer lock.

    The caller must hold the shared channel writer lock and create the exact
    pre-send intent on the protected state ref. This method never authorizes a
    package: it rechecks release admission, calendar and quality immediately
    before the single provider call. Any post-claim failure requires reconciliation.
    """
    chain = _resolve_chain_ancestors(track, v9_ancestors, ancestors)
    if track not in _CHAINED_TRACKS:
        _require_canonical_batch_track(track)
        if chain is not None:
            raise ValueError("chain ancestors are only valid for the chained send path")
    if track in _CHAINED_TRACKS:
        chain = _validate_chain_ancestors(track, chain)
        if chain[0] != (root_queue, root_ledger, root_ledger_bytes) or chain[-1] != (
            predecessor_queue,
            predecessor_ledger,
            predecessor_ledger_bytes,
        ):
            raise ValueError(f"{track.name} batch dispatch requires correctly typed exact ancestors")
    elif track == _V8_BATCH_TRACK:
        if (
            root_queue is None
            or root_ledger is None
            or root_ledger_bytes is None
            or not isinstance(predecessor_queue, QuoteBatchQueue)
            or not isinstance(predecessor_ledger, QuoteBatchLedger)
        ):
            raise ValueError("v8 batch dispatch requires exact root v6 and v7 ancestors")
    elif any(value is not None for value in (root_queue, root_ledger, root_ledger_bytes)):
        raise ValueError("root ancestor arguments are only valid for chained quote batches")
    queue, ledger, envelope = _validate_batch_intent(queue, ledger, envelope)
    if envelope.dispatch_mode != "scheduled" or envelope.scheduled_slot is None:
        raise ValueError("batch dispatch requires one explicit scheduled slot")
    if manual_owner_trigger:
        if os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch":
            raise ValueError("manual batch trigger requires workflow_dispatch provenance")
        if os.environ.get("GITHUB_ACTOR") != "FedorMilovanov":
            raise ValueError("manual batch trigger is owner-only")
        expected_event = "workflow_dispatch"
    else:
        if os.environ.get("BATCH_TRIGGER_SCHEDULE") not in CANONICAL_BATCH_SCHEDULE_CRONS:
            raise ValueError("batch dispatch trigger does not match the canonical workflow schedule")
        expected_event = "schedule"
    expected_env = {
        "GITHUB_EVENT_NAME": expected_event,
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_RUN_ID": envelope.workflow_run_id,
        "GITHUB_RUN_ATTEMPT": envelope.workflow_run_attempt,
        "GITHUB_SHA": envelope.github_sha,
        "GITHUB_WORKFLOW_SHA": envelope.github_workflow_sha,
    }
    if any(os.environ.get(key) != value for key, value in expected_env.items()):
        raise ValueError("batch dispatch requires exact scheduled main workflow provenance")
    if os.environ.get("GITHUB_REPOSITORY", "").casefold() != "fedormilovanov/video-channel-manager":
        raise ValueError("batch dispatch requires the exact canonical repository")
    token = os.environ.get("LORDCHRIST_TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("missing Telegram credential")
    require_reviewed_calendar_binding(calendar, queue, review_bytes)
    post = next(post for post in queue.posts if post.publication_id == envelope.publication_id)
    snapshot = ledger.model_copy(deep=True)
    snapshot.entries[post.publication_id] = LedgerEntry(
        publication_id=post.publication_id, payload_sha256=post.payload_sha256
    )

    # Selection is evaluated on the state immediately before this exact intent;
    # other unresolved entries and the historical ledger are never removed.
    def check_selection(now: datetime) -> None:
        if track == _V8_BATCH_TRACK:
            assert (
                root_queue is not None
                and root_ledger is not None
                and root_ledger_bytes is not None
                and isinstance(predecessor_queue, QuoteBatchQueue)
                and isinstance(predecessor_ledger, QuoteBatchLedger)
            )
            _verify_v8_chain_or_raise(
                queue,
                snapshot,
                v6_queue=root_queue,
                v6_ledger=root_ledger,
                raw_v6=root_ledger_bytes,
                v7_queue=predecessor_queue,
                v7_ledger=predecessor_ledger,
                raw_v7=predecessor_ledger_bytes,
            )
            if (root.resolve() / STATE_PATH / STATE_LEDGER).read_bytes() != root_ledger_bytes:
                raise ValueError("v8 batch dispatch root v6 ledger differs from protected state")
        if track in _CHAINED_TRACKS:
            assert chain is not None
            _verify_chain_no_replay(queue, snapshot, chain)
            state_root = root.resolve() / STATE_PATH
            for path, (_, _, raw) in zip(_CHAIN_LEDGER_PATHS[: len(chain)], chain, strict=True):
                if (state_root / path).resolve() != state_root / path or (state_root / path).read_bytes() != raw:
                    raise ValueError(f"{track.name} batch dispatch differs from exact protected ancestors")
            selection = preview_chained_batch_next(
                calendar,
                queue,
                snapshot,
                ancestors=chain,
                required_verified_publications=tuple(
                    post.publication_id for _q, _l, _b in chain[1:] for post in _q.posts
                ),
                now=now,
            )
        else:
            selection = preview_planned_batch_next(
                calendar,
                queue,
                snapshot,
                predecessor_queue=predecessor_queue,
                predecessor_ledger=predecessor_ledger,
                predecessor_ledger_bytes=predecessor_ledger_bytes,
                now=now,
                additional_ledgers=(root_ledger,) if root_ledger is not None else (),
            )
        if selection.publication_id != envelope.publication_id:
            raise ValueError(f"batch dispatch is not the planned strict-next item: {selection.reason}")
        require_quote_send_window(
            prepared_at_utc=envelope.prepared_at_utc,
            dispatch_mode=envelope.dispatch_mode,
            scheduled_slot=envelope.scheduled_slot,
            now=now,
            run_attempt=envelope.workflow_run_attempt,
        )
        age = now - envelope.target.checked_at_utc
        if not -timedelta(minutes=1) <= age <= timedelta(minutes=15):
            raise ValueError("batch dispatch target proof is stale")
        if (root.resolve() / STATE_PATH / track.predecessor_ledger_path).read_bytes() != predecessor_ledger_bytes:
            raise ValueError("batch dispatch predecessor differs from protected state")
        canary_tracks: tuple[TelegramLedger | QuoteBatchLedger, ...] = (
            (root_ledger, predecessor_ledger, ledger) if root_ledger is not None else (predecessor_ledger, ledger)
        )
        if track in _CHAINED_TRACKS:
            assert chain is not None
            canary_tracks = (*(ancestor[1] for ancestor in chain), ledger)
        if not any(
            entry.state == "published"
            and entry.provider_effect == "verified"
            and entry.dispatch_mode == "manual"
            and entry.message_id is not None
            and entry.actual_chat_id == envelope.target.chat_id
            and entry.bot_id == envelope.target.bot_id
            for canary_track in canary_tracks
            for entry in canary_track.entries.values()
        ):
            raise ValueError("scheduled batch dispatch requires an exact verified manual canary")

    def check_admission() -> None:
        require_successor_item_admission(
            item,
            expected_release_id=queue.release_id,
            github_get=github_get,
            github_token=github_token,
            review_path=review_path,
            review_bytes=review_bytes,
            expected_post=post,
            activation_version=activation_version,
        )

    def check_quality() -> None:
        require_successful_quality_run(
            api_url="https://api.github.com",
            repository="FedorMilovanov/video-channel-manager",
            token=github_token,
            workflow_file="ci.yml",
            head_sha=envelope.github_sha,
            wait_seconds=0,
        )

    def check_preaccepted_binding() -> None:
        if activation_version != 2:
            return
        active = _load_exact_preaccepted_source(root, envelope.github_sha, track=track)
        if (
            active.queue != queue
            or active.review_bytes != review_bytes
            or active.calendar != calendar
            or active.items.get(post.publication_id) != item
            or review_path != track.review_path.as_posix()
        ):
            raise ValueError("preaccepted batch differs from exact active source inputs")

    check_selection(utc_now())
    check_preaccepted_binding()
    check_admission()
    check_quality()
    guard_cross_track(
        root,
        own_quote_batch_intent=envelope,
        own_quote_batch_ledger_filename=track.ledger_filename,
    )
    require_resolved_charnock_reissues(root.resolve() / STATE_PATH)
    if track in _CHAINED_TRACKS:
        _consume_batch_intent(root, queue, ledger, envelope, track=track, ancestors=chain)
    else:
        _consume_batch_intent(root, queue, ledger, envelope, track=track)
    check_preaccepted_binding()
    check_admission()
    check_quality()
    guard_cross_track(
        root,
        own_quote_batch_intent=envelope,
        own_quote_batch_ledger_filename=track.ledger_filename,
        require_quote_batch_claim=True,
    )
    require_resolved_charnock_reissues(root.resolve() / STATE_PATH)
    check_selection(utc_now())
    rich, plain, _entities = make_rendered_batch(post)
    if envelope.text != plain:
        raise ValueError("batch dispatch differs from exact reviewed render")
    message: Any = None
    try:
        with _telegram_send_client() as client:
            message = _api_call(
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
    except Exception:
        # No retry: a timeout or other exception can hide a successful send.
        message = None
    outcome_kwargs: dict[str, Any] = {}
    if track in _CHAINED_TRACKS:
        outcome_kwargs["ancestors"] = chain
    return _persist_batch_provider_outcome(
        root,
        queue,
        ledger,
        envelope,
        predecessor_queue=predecessor_queue,
        predecessor_ledger=predecessor_ledger,
        predecessor_ledger_bytes=predecessor_ledger_bytes,
        message=message,
        observed_at=utc_now(),
        track=track,
        root_ledger=root_ledger,
        root_ledger_bytes=root_ledger_bytes,
        **outcome_kwargs,
    )


def initialize_batch_ledger(
    root: Path, *, confirm: str, github_get: Any, github_token: str, automatic: bool = False
) -> dict[str, Any]:
    """Create the first protected batch ledger, once, without contacting Telegram.

    The caller must hold the shared channel lock. Manual initialization requires
    an owner-bound confirmation; scheduled initialization additionally proves
    the exact open slot, due item, target and canary before any state write.
    Initialization itself does not send or authorize a later provider call.
    Any ambiguous push/readback needs reconciliation.
    """
    import re

    root = root.resolve()
    sha = os.environ.get("GITHUB_SHA", "")
    expected = {
        "GITHUB_EVENT_NAME": "schedule" if automatic else "workflow_dispatch",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_REPOSITORY": "FedorMilovanov/video-channel-manager",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_WORKFLOW_REF": "FedorMilovanov/video-channel-manager/.github/workflows/lordchrist-quote-v6-publisher.yml@refs/heads/main",
    }
    if not automatic:
        expected["GITHUB_ACTOR"] = "FedorMilovanov"
    if any(os.environ.get(key) != value for key, value in expected.items()) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("batch initialization requires the exact permitted main workflow")
    if automatic and confirm:
        raise ValueError("scheduled batch initialization cannot accept a manual confirmation")
    if os.environ.get("GITHUB_WORKFLOW_SHA") != sha:
        raise ValueError("batch initialization workflow SHA differs from main")
    if (
        Path(_state_git(root, "rev-parse", "--show-toplevel")).resolve() != root
        or _state_git(root, "rev-parse", "HEAD") != sha
    ):
        raise ValueError("batch initialization requires the exact main source checkout")
    if _state_git(root, "status", "--porcelain=v1", "--untracked-files=no"):
        raise ValueError("batch initialization requires clean tracked source")
    target = _load_active_batch_target(root)
    if target is None:
        raise ValueError("batch initialization requires an exact active release")
    track, context, v7_context = target
    for path in _tracked_release_inputs_for(track):
        if _state_git(root, "ls-files", "-v", "--", path.as_posix()) != f"H {path.as_posix()}":
            raise ValueError("batch initialization requires tracked exact release inputs")
    state_root = root / STATE_PATH
    if (
        state_root.resolve() != state_root
        or Path(_state_git(state_root, "rev-parse", "--show-toplevel")).resolve() != state_root
    ):
        raise ValueError("batch initialization requires the canonical protected checkout")
    _require_state_origin(state_root)
    if _state_git(state_root, "status", "--porcelain=v1", "--untracked-files=all"):
        raise ValueError("batch initialization requires clean protected state")
    if _state_git(state_root, "rev-parse", "--is-shallow-repository") != "false":
        raise ValueError("batch initialization requires complete protected state history")
    base = _state_git(state_root, "rev-parse", "HEAD")
    ref = "refs/heads/state/lordchrist-telegram"
    if _state_git(state_root, "ls-remote", "--exit-code", "origin", ref).split() != [base, ref]:
        raise ValueError("batch initialization state is not the exact current remote")
    expected_confirmation = f"INIT-BATCH:{context.queue.digest}:{sha256_prefixed(context.review_bytes)}:{base}"
    if not automatic and confirm != expected_confirmation:
        raise ValueError("batch initialization requires exact queue, review and protected-state confirmation")
    ledger_path = state_root / track.state_ledger_path
    evidence_dir = state_root / track.dispatch_dir
    if (
        ledger_path.resolve() != ledger_path
        or ledger_path.exists()
        or ledger_path.is_symlink()
        or evidence_dir.resolve() != evidence_dir
        or evidence_dir.exists()
        or evidence_dir.is_symlink()
    ):
        raise ValueError("batch ledger or dispatch history already exists; never reinitialize")
    if _state_git(
        state_root,
        "log",
        "--format=%H",
        base,
        "--",
        track.state_ledger_path.as_posix(),
        track.dispatch_dir.as_posix(),
    ):
        raise ValueError("batch state existed in protected history; never reinitialize")
    if _state_git(state_root, "ls-files", "-v", "--", STATE_LEDGER.as_posix()) != f"H {STATE_LEDGER.as_posix()}":
        raise ValueError("batch initialization requires tracked predecessor ledger")
    raw_v6 = _read_batch_release_file(state_root, STATE_LEDGER)
    assert raw_v6 is not None
    v6_ledger = TelegramLedger.model_validate(json.loads(raw_v6, object_pairs_hook=unique_json_object))
    v6_queue = dispatch_release_and_queue(root)
    ledger = _pending_batch_ledger(context.queue)
    chain_ancestors: tuple[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes], ...] | None = None
    if track in _CHAINED_TRACKS:
        chain_ancestors = _validate_chain_ancestors(track, _load_chain_ancestors(root, track))
        for path in _CHAIN_LEDGER_PATHS[: len(chain_ancestors)]:
            if _state_git(state_root, "ls-files", "-v", "--", path.as_posix()) != f"H {path.as_posix()}":
                raise ValueError("batch initialization requires tracked exact ancestor ledgers")
        _verify_chain_no_replay(context.queue, ledger, chain_ancestors)
        predecessor_queue, predecessor, raw_predecessor = chain_ancestors[-1]
    elif track == _V8_BATCH_TRACK:
        assert v7_context is not None
        if (
            _state_git(state_root, "ls-files", "-v", "--", BATCH_STATE_LEDGER.as_posix())
            != f"H {BATCH_STATE_LEDGER.as_posix()}"
        ):
            raise ValueError("batch initialization requires tracked v7 predecessor ledger")
        raw_v7 = _read_batch_release_file(state_root, BATCH_STATE_LEDGER)
        assert raw_v7 is not None
        v7_ledger = QuoteBatchLedger.model_validate(json.loads(raw_v7, object_pairs_hook=unique_json_object))
        _verify_v8_chain_or_raise(
            context.queue,
            ledger,
            v6_queue=v6_queue,
            v6_ledger=v6_ledger,
            raw_v6=raw_v6,
            v7_queue=v7_context.queue,
            v7_ledger=v7_ledger,
            raw_v7=raw_v7,
        )
        raw_predecessor = raw_v7
        predecessor: TelegramLedger | QuoteBatchLedger = v7_ledger
        predecessor_queue: QuoteV6NativeQueue | QuoteBatchQueue = v7_context.queue
    else:
        raw_predecessor = raw_v6
        predecessor = v6_ledger
        predecessor_queue = v6_queue
    proof = verify_predecessor_terminal(predecessor_queue, predecessor, raw_ledger_bytes=raw_predecessor)
    if (context.queue.predecessor_queue_digest, context.queue.predecessor_ledger_sha256) != (
        proof.predecessor_queue_digest,
        proof.predecessor_ledger_sha256,
    ):
        raise ValueError("batch initialization predecessor differs from reviewed queue")

    def _strict_next(now: datetime) -> Any:
        if chain_ancestors is not None:
            return preview_chained_batch_next(
                context.calendar,
                context.queue,
                ledger,
                ancestors=chain_ancestors,
                required_verified_publications=tuple(
                    post.publication_id for anc_q, _anc_l, _anc_b in chain_ancestors[1:] for post in anc_q.posts
                ),
                now=now,
            )
        return preview_planned_batch_next(
            context.calendar,
            context.queue,
            ledger,
            predecessor_queue=predecessor_queue,
            predecessor_ledger=predecessor,
            predecessor_ledger_bytes=raw_predecessor,
            now=now,
            additional_ledgers=(v6_ledger,) if track == _V8_BATCH_TRACK else (),
        )

    # Validate full queue coverage and deduplication, regardless of whether the
    # current daily slot happens to be closed; this is not a dispatch preview.
    preview_batch_next(
        context.queue,
        ledger,
        predecessor_queue=predecessor_queue,
        predecessor_ledger=predecessor,
        predecessor_ledger_bytes=raw_predecessor,
        now=utc_now(),
        mode="manual",
        max_daily_quotes=3,
    )
    for post in context.queue.posts:
        require_successor_item_admission(
            context.items[post.publication_id],
            expected_release_id=context.queue.release_id,
            github_get=github_get,
            github_token=github_token,
            review_path=track.review_path.as_posix(),
            review_bytes=context.review_bytes,
            expected_post=post,
            activation_version=context.activation_version,
        )
    guard_cross_track(root)
    if automatic:
        # Eligibility is proved on the exact terminal predecessor and first
        # calendar item, not inferred from a missing successor file.
        now = utc_now()
        slot = resolve_quote_slot(now)
        if slot is None or os.environ.get("BATCH_TRIGGER_SCHEDULE") not in CANONICAL_BATCH_SCHEDULE_CRONS:
            raise ValueError("scheduled batch initialization requires the exact open slot trigger")
        selection = _strict_next(now)
        if selection.publication_id != context.queue.posts[0].publication_id:
            raise ValueError("scheduled batch initialization requires the planned strict-next item")
        if not any(
            entry.state == "published"
            and entry.provider_effect == "verified"
            and entry.dispatch_mode == "manual"
            and entry.message_id is not None
            and entry.actual_chat_id == EXPECTED_CHAT_ID
            and entry.bot_id == EXPECTED_BOT_ID
            for entry in v6_ledger.entries.values()
        ):
            raise ValueError("scheduled batch initialization requires an exact verified manual canary")
        require_resolved_charnock_reissues(state_root)
        target_from_provider()  # Read-only exact bot/channel target preflight.
    quality_args = dict(
        api_url="https://api.github.com",
        repository="FedorMilovanov/video-channel-manager",
        token=github_token,
        workflow_file="ci.yml",
        head_sha=sha,
        wait_seconds=0,
    )
    require_successful_quality_run(**quality_args)
    if _state_git(state_root, "ls-remote", "--exit-code", "origin", ref).split() != [base, ref]:
        raise ValueError("batch initialization state advanced during review")
    if (state_root / STATE_LEDGER).read_bytes() != raw_v6 or (
        state_root / track.predecessor_ledger_path
    ).read_bytes() != raw_predecessor:
        raise ValueError("batch initialization predecessor changed during review")
    if chain_ancestors is not None and any(
        (state_root / path).read_bytes() != ancestor[2]
        for path, ancestor in zip(_CHAIN_LEDGER_PATHS[: len(chain_ancestors)], chain_ancestors, strict=True)
        if path not in (STATE_LEDGER, track.predecessor_ledger_path)
    ):
        raise ValueError("batch initialization ancestor changed during review")
    guard_cross_track(root)
    require_successful_quality_run(**quality_args)
    if automatic:
        now = utc_now()
        slot = resolve_quote_slot(now)
        if slot is None or os.environ.get("BATCH_TRIGGER_SCHEDULE") not in CANONICAL_BATCH_SCHEDULE_CRONS:
            raise ValueError("scheduled batch initialization slot expired before state write")
        selected = _strict_next(now)
        if selected.publication_id != context.queue.posts[0].publication_id:
            raise ValueError("scheduled batch initialization selection changed before state write")
        require_resolved_charnock_reissues(state_root)
    if context.activation_version == 2 and _load_exact_preaccepted_source(root, sha, track=track) != context:
        raise ValueError("preaccepted batch source changed before initialization")
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with ledger_path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(ledger.model_dump_json(indent=2) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    relative = track.state_ledger_path.as_posix()
    _state_git(state_root, "add", "--", relative)
    if _state_git(state_root, "diff", "--cached", "--name-only").splitlines() != [relative]:
        raise ValueError("batch initialization staged unexpected files")
    _state_git(
        state_root,
        "-c",
        "user.name=telegram-dispatch-state",
        "-c",
        "user.email=telegram-dispatch-state@users.noreply.github.com",
        "commit",
        "--only",
        "-m",
        "Initialize exact reviewed quote batch ledger",
        "--",
        relative,
    )
    committed = _state_git(state_root, "rev-parse", "HEAD")
    if _state_git(state_root, "rev-list", "--parents", "-n", "1", committed).split() != [committed, base]:
        raise ValueError("batch initialization commit does not extend exact state")
    _state_git(state_root, "push", "--no-force", "--no-follow-tags", "origin", f"{committed}:{ref}")
    if _state_git(state_root, "ls-remote", "--exit-code", "origin", ref).split() != [committed, ref]:
        raise ValueError("batch initialization remote readback failed; reconcile without replay")
    recorded = QuoteBatchLedger.model_validate(
        json.loads(_state_git(state_root, "show", f"{committed}:{relative}"), object_pairs_hook=unique_json_object)
    )
    if (
        recorded != ledger
        or (state_root / STATE_LEDGER).read_bytes() != raw_v6
        or (state_root / track.predecessor_ledger_path).read_bytes() != raw_predecessor
    ):
        raise ValueError("batch initialization readback differs; reconcile without replay")
    return {
        "initialized": True,
        "release_id": context.queue.release_id,
        "queue_digest": context.queue.digest,
        "state_commit": committed,
    }


def append_batch_ledger(root: Path, *, confirm: str, github_get: Any, github_token: str) -> dict[str, Any]:
    """Atomically transition a chained batch ledger to an appended queue, once.

    The caller must hold the shared channel lock and use the owner-only manual
    trigger. The tracked main checkout already carries the appended queue,
    review and activation (produced offline by the chain materializer's append
    mode); this function proves, against fresh protected state, that the
    protected ledger is the exact predecessor of that appended release:
    existing posts, payloads, receipts and slots are preserved byte-for-byte,
    review evidence extends verbatim, and the full ancestor chain has no
    replay. Only then is the ledger replaced atomically (temp file + rename)
    and pushed non-forced with a remote readback witness. It never sends.
    Re-running after a successful transition fails closed: the protected
    ledger then already binds the appended queue digest.
    """
    import re

    root = root.resolve()
    sha = os.environ.get("GITHUB_SHA", "")
    expected = {
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_REPOSITORY": "FedorMilovanov/video-channel-manager",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_WORKFLOW_REF": "FedorMilovanov/video-channel-manager/.github/workflows/lordchrist-quote-v6-publisher.yml@refs/heads/main",
        "GITHUB_ACTOR": "FedorMilovanov",
    }
    if any(os.environ.get(key) != value for key, value in expected.items()) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("batch append requires the exact permitted main workflow")
    if os.environ.get("GITHUB_WORKFLOW_SHA") != sha:
        raise ValueError("batch append workflow SHA differs from main")
    if (
        Path(_state_git(root, "rev-parse", "--show-toplevel")).resolve() != root
        or _state_git(root, "rev-parse", "HEAD") != sha
    ):
        raise ValueError("batch append requires the exact main source checkout")
    if _state_git(root, "status", "--porcelain=v1", "--untracked-files=no"):
        raise ValueError("batch append requires clean tracked source")
    target = _load_active_batch_target(root)
    if target is None:
        raise ValueError("batch append requires an exact active release")
    track, context, _v7_context = target
    if track not in _CHAINED_TRACKS:
        raise ValueError("batch append is only defined for chained v9+ tracks")
    for path in _tracked_release_inputs_for(track):
        if _state_git(root, "ls-files", "-v", "--", path.as_posix()) != f"H {path.as_posix()}":
            raise ValueError("batch append requires tracked exact release inputs")
    state_root = root / STATE_PATH
    if (
        state_root.resolve() != state_root
        or Path(_state_git(state_root, "rev-parse", "--show-toplevel")).resolve() != state_root
    ):
        raise ValueError("batch append requires the canonical protected checkout")
    _require_state_origin(state_root)
    if _state_git(state_root, "status", "--porcelain=v1", "--untracked-files=all"):
        raise ValueError("batch append requires clean protected state")
    if _state_git(state_root, "rev-parse", "--is-shallow-repository") != "false":
        raise ValueError("batch append requires complete protected state history")
    base = _state_git(state_root, "rev-parse", "HEAD")
    ref = "refs/heads/state/lordchrist-telegram"
    if _state_git(state_root, "ls-remote", "--exit-code", "origin", ref).split() != [base, ref]:
        raise ValueError("batch append state is not the exact current remote")
    ledger_path = state_root / track.state_ledger_path
    if ledger_path.resolve() != ledger_path or not ledger_path.is_file() or ledger_path.is_symlink():
        raise ValueError("batch append requires the existing protected batch ledger")
    if _state_git(state_root, "ls-files", "-v", "--", track.state_ledger_path.as_posix()) != (
        f"H {track.state_ledger_path.as_posix()}"
    ):
        raise ValueError("batch append requires a tracked exact batch ledger")
    raw_old = _read_batch_release_file(state_root, track.state_ledger_path)
    assert raw_old is not None
    old_ledger = QuoteBatchLedger.model_validate(json.loads(raw_old, object_pairs_hook=unique_json_object))
    expected_confirmation = (
        f"APPEND-BATCH:{context.queue.digest}:{sha256_prefixed(context.review_bytes)}:{sha256_prefixed(raw_old)}:{base}"
    )
    if confirm != expected_confirmation:
        raise ValueError("batch append requires exact queue, review, old-ledger and protected-state confirmation")

    size = len(old_ledger.entries)
    if not 0 < size < len(context.queue.posts):
        raise ValueError("batch append requires a non-empty existing prefix and at least one new post")
    old_queue = context.queue.model_copy(update={"posts": tuple(context.queue.posts[:size])})
    if old_queue.digest != old_ledger.queue_digest:
        raise ValueError("batch append existing prefix does not reproduce the protected ledger digest")
    old_calendar = context.calendar.model_copy(
        update={"slots": tuple(context.calendar.slots[:size]), "queue_digest": old_queue.digest}
    )
    # Reconstruct the exact pre-append review register: the appended register
    # may only change calendar, items and queue_digest (enforced by the
    # reviewed preview below), so its verbatim prefix is the old evidence.
    new_review = json.loads(context.review_bytes, object_pairs_hook=unique_json_object)
    if not isinstance(new_review, dict) or not isinstance(new_review.get("items"), list):
        raise ValueError("batch append requires an exact reviewed register")
    if len(new_review["items"]) != len(context.queue.posts):
        raise ValueError("batch append review does not cover the appended queue")
    old_review = {
        **new_review,
        "queue_digest": old_queue.digest,
        "calendar": old_calendar.model_dump(mode="json"),
        "items": new_review["items"][:size],
    }
    old_review_bytes = (json.dumps(old_review, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    ancestors = _validate_chain_ancestors(track, _load_chain_ancestors(root, track))
    for path in _CHAIN_LEDGER_PATHS[: len(ancestors)]:
        if _state_git(state_root, "ls-files", "-v", "--", path.as_posix()) != f"H {path.as_posix()}":
            raise ValueError("batch append requires tracked exact ancestor ledgers")
    result = preview_reviewed_quote_batch_append(
        old_queue,
        old_calendar,
        old_ledger,
        old_review_bytes,
        context.queue,
        context.calendar,
        context.review_bytes,
        ancestors=ancestors,
        now=utc_now(),
    )
    for post in context.queue.posts[size:]:
        require_successor_item_admission(
            context.items[post.publication_id],
            expected_release_id=context.queue.release_id,
            github_get=github_get,
            github_token=github_token,
            review_path=track.review_path.as_posix(),
            review_bytes=context.review_bytes,
            expected_post=post,
            activation_version=context.activation_version,
        )
    guard_cross_track(root)
    quality_args = dict(
        api_url="https://api.github.com",
        repository="FedorMilovanov/video-channel-manager",
        token=github_token,
        workflow_file="ci.yml",
        head_sha=sha,
        wait_seconds=0,
    )
    require_successful_quality_run(**quality_args)
    if _state_git(state_root, "ls-remote", "--exit-code", "origin", ref).split() != [base, ref]:
        raise ValueError("batch append state advanced during review")
    if (state_root / track.state_ledger_path).read_bytes() != raw_old:
        raise ValueError("batch append ledger changed during review")
    if any(
        (state_root / path).read_bytes() != ancestor[2]
        for path, ancestor in zip(_CHAIN_LEDGER_PATHS[: len(ancestors)], ancestors, strict=True)
    ):
        raise ValueError("batch append ancestor changed during review")
    guard_cross_track(root)
    require_successful_quality_run(**quality_args)
    if context.activation_version == 2 and _load_exact_preaccepted_source(root, sha, track=track) != context:
        raise ValueError("preaccepted batch source changed before append")

    data = result.model_dump_json(indent=2) + "\n"
    tmp_path = ledger_path.with_suffix(ledger_path.suffix + ".append.tmp")
    with tmp_path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp_path, ledger_path)
    dir_fd = os.open(ledger_path.parent, os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)
    relative = track.state_ledger_path.as_posix()
    _state_git(state_root, "add", "--", relative)
    if _state_git(state_root, "diff", "--cached", "--name-only").splitlines() != [relative]:
        raise ValueError("batch append staged unexpected files")
    _state_git(
        state_root,
        "-c",
        "user.name=telegram-dispatch-state",
        "-c",
        "user.email=telegram-dispatch-state@users.noreply.github.com",
        "commit",
        "--only",
        "-m",
        "Append exact reviewed quote batch ledger",
        "--",
        relative,
    )
    committed = _state_git(state_root, "rev-parse", "HEAD")
    if _state_git(state_root, "rev-list", "--parents", "-n", "1", committed).split() != [committed, base]:
        raise ValueError("batch append commit does not extend exact state")
    _state_git(state_root, "push", "--no-force", "--no-follow-tags", "origin", f"{committed}:{ref}")
    if _state_git(state_root, "ls-remote", "--exit-code", "origin", ref).split() != [committed, ref]:
        raise ValueError("batch append remote readback failed; reconcile without replay")
    recorded = QuoteBatchLedger.model_validate(
        json.loads(_state_git(state_root, "show", f"{committed}:{relative}"), object_pairs_hook=unique_json_object)
    )
    if recorded != result:
        raise ValueError("batch append readback differs; reconcile without replay")
    return {
        "appended": True,
        "release_id": context.queue.release_id,
        "queue_digest": context.queue.digest,
        "previous_posts": size,
        "total_posts": len(context.queue.posts),
        "state_commit": committed,
    }


def run_scheduled_batch(
    root: Path,
    *,
    github_get: Any,
    github_token: str,
    manual_publication_id: str | None = None,
    manual_confirm: str | None = None,
) -> dict[str, Any]:
    """Run one planned successor under the workflow's shared channel lock.

    Accepts either the exact scheduled main workflow trigger or the guarded
    owner-only ``publish-batch`` manual fallback while a planned slot is open.
    Trigger provenance is separated from slot eligibility; both paths share the
    exact same idempotent writer, lock, claim, receipt and no-replay checks.
    """
    import re

    manual_owner_trigger = manual_publication_id is not None or manual_confirm is not None
    if manual_owner_trigger:
        if not manual_publication_id or not re.fullmatch(r"lordchrist-[a-z0-9][a-z0-9-]{4,100}", manual_publication_id):
            raise ValueError("publish-batch requires an exact valid publication_id")
        if manual_confirm != f"PUBLISH-BATCH:{manual_publication_id}":
            raise ValueError("publish-batch confirmation mismatch")
        if os.environ.get("GITHUB_ACTOR") != "FedorMilovanov":
            raise ValueError("publish-batch is owner-only")
    expected_event = "workflow_dispatch" if manual_owner_trigger else "schedule"

    root = root.resolve()
    sha = os.environ.get("GITHUB_SHA", "")
    expected = {
        "GITHUB_EVENT_NAME": expected_event,
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_REPOSITORY": "FedorMilovanov/video-channel-manager",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_WORKFLOW_REF": "FedorMilovanov/video-channel-manager/.github/workflows/lordchrist-quote-v6-publisher.yml@refs/heads/main",
    }
    if any(os.environ.get(key) != value for key, value in expected.items()) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("batch writer requires the exact canonical main workflow")
    if os.environ.get("GITHUB_WORKFLOW_SHA") != sha:
        raise ValueError("batch writer workflow SHA differs from scheduled main")
    if (
        Path(_state_git(root, "rev-parse", "--show-toplevel")).resolve() != root
        or _state_git(root, "rev-parse", "HEAD") != sha
    ):
        raise ValueError("batch writer requires the exact scheduled checkout")
    # The nested protected checkout is deliberately untracked in the source
    # tree. Reject changes to tracked source, then require every active release
    # input to be a tracked, ordinary index entry in this exact commit.
    if _state_git(root, "status", "--porcelain=v1", "--untracked-files=no"):
        raise ValueError("batch writer requires a clean tracked source checkout")
    target = _load_active_batch_target(root)
    if target is not None:
        track, context, v7_context = target
        _require_exact_tracked_inputs(root, track)
    now = utc_now()
    current_slot = resolve_quote_slot(now)
    if current_slot is None:
        return {"sent": False, "status": "closed", "reason": "no planned batch slot is currently open"}
    if not manual_owner_trigger and os.environ.get("BATCH_TRIGGER_SCHEDULE") not in CANONICAL_BATCH_SCHEDULE_CRONS:
        return {"sent": False, "status": "closed", "reason": "trigger does not match the canonical workflow schedule"}
    hint = preview_batch_schedule(root, now=now, github_get=github_get, github_token=github_token)
    if hint["status"] != "candidate":
        return {"sent": False, "status": hint["status"], "reason": hint.get("reason")}
    if manual_owner_trigger and hint.get("publication_id") != manual_publication_id:
        raise ValueError("publish-batch target does not match the exact due strict-next item")
    target = _load_active_batch_target(root)
    if target is None:
        raise ValueError("batch activation disappeared after preview")
    track, context, v7_context = target
    if hint.get("needs_initialization") is True:
        if manual_owner_trigger:
            raise ValueError("publish-batch requires an already-initialized batch ledger")
        initialize_batch_ledger(root, confirm="", github_get=github_get, github_token=github_token, automatic=True)
    state_root = root / STATE_PATH
    raw_v6 = _read_batch_release_file(state_root, STATE_LEDGER)
    raw_batch = _read_batch_release_file(state_root, track.state_ledger_path)
    assert raw_v6 is not None and raw_batch is not None
    v6_ledger = TelegramLedger.model_validate(json.loads(raw_v6, object_pairs_hook=unique_json_object))
    ledger = QuoteBatchLedger.model_validate(json.loads(raw_batch, object_pairs_hook=unique_json_object))
    v6_queue = dispatch_release_and_queue(root)
    chain_ancestors: tuple[tuple[Any, TelegramLedger | QuoteBatchLedger, bytes], ...] | None = None
    if track in _CHAINED_TRACKS:
        chain_ancestors = _validate_chain_ancestors(track, _load_chain_ancestors(root, track))
        _verify_chain_no_replay(context.queue, ledger, chain_ancestors)
        predecessor_queue, predecessor, raw_predecessor = chain_ancestors[-1]
        root_queue = chain_ancestors[0][0]
        root_ledger = chain_ancestors[0][1]
        root_ledger_bytes = chain_ancestors[0][2]
    elif track == _V8_BATCH_TRACK:
        assert v7_context is not None
        raw_v7 = _read_batch_release_file(state_root, BATCH_STATE_LEDGER)
        assert raw_v7 is not None
        v7_ledger = QuoteBatchLedger.model_validate(json.loads(raw_v7, object_pairs_hook=unique_json_object))
        _verify_v8_chain_or_raise(
            context.queue,
            ledger,
            v6_queue=v6_queue,
            v6_ledger=v6_ledger,
            raw_v6=raw_v6,
            v7_queue=v7_context.queue,
            v7_ledger=v7_ledger,
            raw_v7=raw_v7,
        )
        predecessor_queue = v7_context.queue
        predecessor = v7_ledger
        raw_predecessor = raw_v7
        root_queue = v6_queue
        root_ledger = v6_ledger
        root_ledger_bytes = raw_v6
    else:
        predecessor_queue = v6_queue
        predecessor = v6_ledger
        raw_predecessor = raw_v6
        root_queue = None
        root_ledger = None
        root_ledger_bytes = None
    slot = resolve_quote_slot(now)
    if slot is None:
        raise ValueError("batch schedule closed after preview")
    if not any(
        entry.state == "published"
        and entry.provider_effect == "verified"
        and entry.dispatch_mode == "manual"
        and entry.message_id is not None
        and entry.actual_chat_id == EXPECTED_CHAT_ID
        and entry.bot_id == EXPECTED_BOT_ID
        for canary_track in (
            (*(ancestor[1] for ancestor in chain_ancestors), ledger)
            if chain_ancestors is not None
            else (v6_ledger, predecessor, ledger)
        )
        for entry in canary_track.entries.values()
    ):
        raise ValueError("scheduled batch dispatch requires an exact verified manual canary")
    require_successful_quality_run(
        api_url="https://api.github.com",
        repository="FedorMilovanov/video-channel-manager",
        token=github_token,
        workflow_file="ci.yml",
        head_sha=sha,
        wait_seconds=0,
    )
    guard_cross_track(root)
    proof, _token = target_from_provider()
    now = utc_now()
    selected_id = hint["publication_id"]
    if selected_id not in context.items:
        raise ValueError("batch candidate changed after preview")
    if chain_ancestors is not None:
        envelope, prepared = prepare_chained_scheduled_intent_preview(
            context.queue,
            ledger,
            context.calendar,
            ancestors=chain_ancestors,
            item=context.items[selected_id],
            review_path=track.review_path.as_posix(),
            review_bytes=context.review_bytes,
            github_get=github_get,
            github_token=github_token,
            target=proof,
            now=now,
            scheduled_slot=slot,
            run_id=os.environ["GITHUB_RUN_ID"],
            run_attempt=os.environ["GITHUB_RUN_ATTEMPT"],
            github_sha=sha,
            github_workflow_sha=os.environ["GITHUB_WORKFLOW_SHA"],
            activation_version=context.activation_version,
        )
    else:
        envelope, prepared = prepare_batch_intent_preview(
            context.queue,
            ledger,
            predecessor_queue=predecessor_queue,
            predecessor_ledger=predecessor,
            predecessor_ledger_bytes=raw_predecessor,
            item=context.items[selected_id],
            review_path=track.review_path.as_posix(),
            review_bytes=context.review_bytes,
            github_get=github_get,
            github_token=github_token,
            target=proof,
            mode="scheduled",
            scheduled_slot=slot,
            expected_id=None,
            now=now,
            run_id=os.environ["GITHUB_RUN_ID"],
            run_attempt=os.environ["GITHUB_RUN_ATTEMPT"],
            github_sha=sha,
            github_workflow_sha=os.environ["GITHUB_WORKFLOW_SHA"],
            calendar=context.calendar,
            activation_version=context.activation_version,
            root_queue=root_queue,
            root_ledger=root_ledger,
            root_ledger_bytes=root_ledger_bytes,
        )
    if envelope.publication_id != selected_id:
        raise ValueError("batch candidate changed while preparing intent")
    require_successful_quality_run(
        api_url="https://api.github.com",
        repository="FedorMilovanov/video-channel-manager",
        token=github_token,
        workflow_file="ci.yml",
        head_sha=sha,
        wait_seconds=0,
    )
    guard_cross_track(root)
    if context.activation_version == 2 and _load_exact_preaccepted_source(root, sha, track=track) != context:
        raise ValueError("preaccepted batch source changed before intent")
    _persist_batch_intent(
        root,
        context.queue,
        ledger,
        prepared,
        envelope,
        predecessor_ledger_bytes=raw_predecessor,
        track=track,
        root_ledger_bytes=root_ledger_bytes,
        ancestors=chain_ancestors,
    )
    outcome = _send_committed_batch(
        root,
        context.queue,
        prepared,
        envelope,
        calendar=context.calendar,
        predecessor_queue=predecessor_queue,
        predecessor_ledger=predecessor,
        predecessor_ledger_bytes=raw_predecessor,
        item=context.items[selected_id],
        review_path=track.review_path.as_posix(),
        review_bytes=context.review_bytes,
        github_get=github_get,
        github_token=github_token,
        activation_version=context.activation_version,
        manual_owner_trigger=manual_owner_trigger,
        track=track,
        root_queue=root_queue,
        root_ledger=root_ledger,
        root_ledger_bytes=root_ledger_bytes,
        ancestors=chain_ancestors,
    )
    return {
        "sent": outcome.get("state") == "published" and outcome.get("provider_effect") == "verified",
        "outcome": outcome,
    }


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
    _consume_v6_intent(root, queue, ledger, envelope)
    # A slow state transaction must not extend the publication lease.
    _require_v6_send_window(envelope, utc_now())
    # Never retry sendMessage. If outcome is ambiguous, leave a blocking may_exist state.
    rejection = None
    try:
        with _telegram_send_client() as client:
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
    }
    rejection = outcome.get("rejection")
    code = rejection.get("code") if isinstance(rejection, dict) else None
    # A non-retryable client rejection lands in `failed`: transport classifies every 4xx
    # other than a 429 with valid explicit retry_after evidence as confirmed_absent and
    # non-retryable (qualified 429 stays pending; >=500 becomes may_exist/unknown). Pinning this to 400 left an operator
    # with a `403 bot was blocked` entry permanently unresolvable, which is the wedge
    # this command exists to clear. The code stays a positive int and must be a
    # 4xx, so a provider/network ambiguity can never be skipped as if it were absent.
    if (
        {k: v for k, v in outcome.items() if k != "rejection"} != expected
        or type(code) is not int
        or not 400 <= code < 500
        or code == 429
        or rejection.get("retryable") is not False
        or rejection.get("retry_after_seconds") is not None
    ):
        raise ValueError("missing exact non-retryable client rejection outcome; reconcile without replay")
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
            "skip-blocked",
            "resolve-blocked",
            "prepare",
            "send",
            "scheduled-batch",
            "publish-batch",
            "initialize-batch",
            "append-batch",
        ),
    )
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--mode", choices=("manual", "scheduled"), default="scheduled")
    parser.add_argument("--publication-id")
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
    if args.command == "initialize-batch":
        result = initialize_batch_ledger(
            root, confirm=args.confirm, github_get=_get_json, github_token=os.environ.get("GITHUB_TOKEN", "")
        )
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if args.command == "append-batch":
        result = append_batch_ledger(
            root, confirm=args.confirm, github_get=_get_json, github_token=os.environ.get("GITHUB_TOKEN", "")
        )
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if args.command == "scheduled-batch":
        result = run_scheduled_batch(root, github_get=_get_json, github_token=os.environ.get("GITHUB_TOKEN", ""))
        print(json.dumps(result, ensure_ascii=False))
        return 2 if "outcome" in result and not result["sent"] else 0
    if args.command == "publish-batch":
        result = run_scheduled_batch(
            root,
            github_get=_get_json,
            github_token=os.environ.get("GITHUB_TOKEN", ""),
            manual_publication_id=args.publication_id,
            manual_confirm=args.confirm,
        )
        print(json.dumps(result, ensure_ascii=False))
        return 2 if "outcome" in result and not result["sent"] else 0
    return send(root)


if __name__ == "__main__":
    raise SystemExit(main())
