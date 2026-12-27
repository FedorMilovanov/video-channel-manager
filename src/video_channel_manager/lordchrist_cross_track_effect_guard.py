from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Iterable, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Protocol

from pydantic import ValidationError

from video_channel_manager.lordchrist_quote_batch import QuoteBatchLedger
from video_channel_manager.lordchrist_research_retirement import load_lordchrist_research_retirement
from video_channel_manager.telegram_channel_profile import TelegramChannelProfile, load_channel_profile
from video_channel_manager.telegram_evidence import unique_json_object
from video_channel_manager.telegram_models import DispatchEnvelope, TelegramLedger
from video_channel_manager.telegram_multichannel_state import GenericPublicationLedger
from video_channel_manager.telegram_state import load_ledger as load_legacy_ledger
from video_channel_manager.telegram_state import load_queue as load_legacy_queue

SUCCESSOR_QUEUE_DIGEST = "sha256:6c9835793785570311108eec21fd1468aa83e0c45cf63eb554d0f6b9cb7d0873"
SUCCESSOR_LEDGER_FILENAME = "successor-publication-ledger.json"
SUCCESSOR_ENTRY_COUNT = 60
DEPTH_QUEUE_DIGEST = "sha256:c2ad28bb96e88a9e0633c4b7a55d6033bbf29c5a557e1aa4478cc2e0359e3441"
DEPTH_LEDGER_FILENAME = "successor-depth-v2-publication-ledger.json"
DEPTH_V3_QUEUE_DIGEST = "sha256:8d7dfd231908855894412b780a6c7a73840420ae03d931a0bfb49bac4e292913"
DEPTH_V3_LEDGER_FILENAME = "successor-depth-v3-publication-ledger.json"
QUOTE_BATCH_LEDGER_FILENAME = "quote-batch-publication-ledger.json"
QUOTE_BATCH_DISPATCH_SUBDIR = "quote-batch"
QUOTE_BATCH_V8_LEDGER_FILENAME = "quote-batch-v8-publication-ledger.json"
QUOTE_BATCH_V8_DISPATCH_SUBDIR = "quote-batch-v8"
QUOTE_BATCH_V9_LEDGER_FILENAME = "quote-batch-v9-publication-ledger.json"
QUOTE_BATCH_V9_DISPATCH_SUBDIR = "quote-batch-v9"
QUOTE_BATCH_V10_LEDGER_FILENAME = "quote-batch-v10-publication-ledger.json"
QUOTE_BATCH_V10_DISPATCH_SUBDIR = "quote-batch-v10"
QUOTE_BATCH_V11_LEDGER_FILENAME = "quote-batch-v11-publication-ledger.json"
QUOTE_BATCH_V11_DISPATCH_SUBDIR = "quote-batch-v11"
QUOTE_BATCH_V12_LEDGER_FILENAME = "quote-batch-v12-publication-ledger.json"
QUOTE_BATCH_V12_DISPATCH_SUBDIR = "quote-batch-v12"
QUOTE_BATCH_V13_LEDGER_FILENAME = "quote-batch-v13-publication-ledger.json"
QUOTE_BATCH_V13_DISPATCH_SUBDIR = "quote-batch-v13"
_ALLOWED_QUOTE_BATCH_TRACKS: dict[str, str] = {
    QUOTE_BATCH_LEDGER_FILENAME: QUOTE_BATCH_DISPATCH_SUBDIR,
    QUOTE_BATCH_V8_LEDGER_FILENAME: QUOTE_BATCH_V8_DISPATCH_SUBDIR,
    QUOTE_BATCH_V9_LEDGER_FILENAME: QUOTE_BATCH_V9_DISPATCH_SUBDIR,
    QUOTE_BATCH_V10_LEDGER_FILENAME: QUOTE_BATCH_V10_DISPATCH_SUBDIR,
    QUOTE_BATCH_V11_LEDGER_FILENAME: QUOTE_BATCH_V11_DISPATCH_SUBDIR,
    QUOTE_BATCH_V12_LEDGER_FILENAME: QUOTE_BATCH_V12_DISPATCH_SUBDIR,
    QUOTE_BATCH_V13_LEDGER_FILENAME: QUOTE_BATCH_V13_DISPATCH_SUBDIR,
}
DEPTH_PUBLICATION_PREFIX = "lordchrist-successor-depth-v2-"
DEPTH_HISTORY_COUNT = 14
DEPTH_FUTURE_COUNT = 46


class EffectEntry(Protocol):
    @property
    def publication_id(self) -> str: ...

    @property
    def state(self) -> str: ...

    @property
    def provider_effect(self) -> str: ...


def unresolved_provider_effect_ids(
    entries: Iterable[EffectEntry],
    *,
    retired_publication_ids: frozenset[str] | None = None,
) -> tuple[str, ...]:
    retired = retired_publication_ids or frozenset()
    return tuple(
        sorted(
            entry.publication_id
            for entry in entries
            if (entry.state == "dispatching" or entry.provider_effect == "may_exist")
            and entry.publication_id not in retired
        )
    )


def require_no_unresolved_provider_effects_across_tracks(
    *,
    tracks: Mapping[str, Iterable[EffectEntry]],
    retired_publication_ids_by_track: Mapping[str, frozenset[str]] | None = None,
) -> dict[str, tuple[str, ...]]:
    """Fail closed when any LordChrist writer track has an unresolved provider effect.

    Track names are diagnostic labels only; they do not select provider identity.
    Every future LordChrist writer can use this helper to participate in one
    channel-wide no-blind-replay barrier without teaching this module about each
    new queue implementation.
    """

    retired_by_track = retired_publication_ids_by_track or {}
    unresolved: dict[str, tuple[str, ...]] = {}
    for track, entries in tracks.items():
        if not track or any(character.isspace() for character in track):
            raise ValueError("LordChrist effect-guard track names must be non-empty and whitespace-free")
        unresolved[track] = unresolved_provider_effect_ids(
            entries,
            retired_publication_ids=retired_by_track.get(track),
        )
    blocked = [(track, ids) for track, ids in unresolved.items() if ids]
    if blocked:
        parts = [f"{track}=" + ",".join(ids) for track, ids in blocked]
        raise ValueError("unresolved Lordchrist provider effect blocks all writers: " + " ".join(parts))
    return unresolved


def require_no_unresolved_provider_effects(
    *,
    legacy_entries: Iterable[EffectEntry],
    research_entries: Iterable[EffectEntry],
    retired_research_publication_ids: frozenset[str] | None = None,
) -> dict[str, tuple[str, ...]]:
    result = require_no_unresolved_provider_effects_across_tracks(
        tracks={
            "legacy": legacy_entries,
            "research": research_entries,
        },
        retired_publication_ids_by_track={
            "research": retired_research_publication_ids or frozenset(),
        },
    )
    return {"legacy": result["legacy"], "research": result["research"]}


def load_optional_quote_batch_ledger(path: Path, *, profile: TelegramChannelProfile) -> QuoteBatchLedger | None:
    """Include a future quote batch in the channel barrier without enabling it.

    Absence is permitted before activation; a present, redirected, unreadable,
    malformed or ambiguous file is never treated as absence. This check alone
    does not validate a release, authorize a send or initialize state.
    """
    try:
        file_stat = path.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ValueError(f"cannot inspect quote batch ledger {path}") from exc
    if not stat.S_ISREG(file_stat.st_mode):
        raise ValueError(f"quote batch ledger is not a regular file: {path}")
    try:
        data = json.loads(path.read_bytes(), object_pairs_hook=unique_json_object)
        ledger = QuoteBatchLedger.model_validate(data)
    except (OSError, ValueError, ValidationError) as exc:
        raise ValueError(f"invalid quote batch ledger {path}: {exc}") from exc
    if (
        ledger.project_key != profile.project_key
        or ledger.channel_username.casefold() != profile.channel_username.casefold()
    ):
        raise ValueError("quote batch ledger differs from canonical Lordchrist profile")
    return ledger


def load_optional_research_ledger(
    path: Path,
    *,
    profile: TelegramChannelProfile,
) -> GenericPublicationLedger | None:
    if not path.exists():
        return None
    try:
        ledger = GenericPublicationLedger.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError) as exc:
        raise ValueError(f"invalid Lordchrist research ledger {path}: {exc}") from exc
    if ledger.project_key != profile.project_key:
        raise ValueError("research ledger project differs from canonical Lordchrist profile")
    if ledger.channel_username.casefold() != profile.channel_username.casefold():
        raise ValueError("research ledger channel differs from canonical Lordchrist profile")
    if ledger.profile_sha256 != profile.digest:
        raise ValueError("research ledger profile digest differs from canonical Lordchrist profile")
    return ledger


def load_optional_successor_ledger(
    path: Path,
    *,
    profile: TelegramChannelProfile,
) -> TelegramLedger | None:
    """Load the exact sealed-successor state as a channel-wide effect track.

    The ledger may legitimately be absent before predecessor completion. Once it
    exists, an unknown or partial queue identity is a hard failure rather than a
    reason to ignore state that may carry a provider effect.
    """

    if not path.exists():
        return None
    try:
        ledger = TelegramLedger.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError) as exc:
        raise ValueError(f"invalid Lordchrist successor ledger {path}: {exc}") from exc
    if ledger.project_key != profile.project_key:
        raise ValueError("successor ledger project differs from canonical Lordchrist profile")
    if ledger.channel_username.casefold() != profile.channel_username.casefold():
        raise ValueError("successor ledger channel differs from canonical Lordchrist profile")
    if ledger.queue_digest != SUCCESSOR_QUEUE_DIGEST:
        raise ValueError("successor ledger queue digest differs from the sealed reviewed successor release")
    if len(ledger.entries) != SUCCESSOR_ENTRY_COUNT or any(
        not publication_id.startswith("lordchrist-successor-") for publication_id in ledger.entries
    ):
        raise ValueError("successor ledger coverage differs from the sealed reviewed successor release")
    return ledger


def _load_optional_depth_ledger(
    path: Path,
    *,
    profile: TelegramChannelProfile,
    queue_digest: str,
    label: str,
) -> TelegramLedger | None:
    if not path.exists():
        return None
    try:
        ledger = TelegramLedger.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError) as exc:
        raise ValueError(f"invalid LordChrist {label} ledger {path}: {exc}") from exc
    if ledger.project_key != profile.project_key:
        raise ValueError(f"{label} ledger project differs from canonical LordChrist profile")
    if ledger.channel_username.casefold() != profile.channel_username.casefold():
        raise ValueError(f"{label} ledger channel differs from canonical LordChrist profile")
    if ledger.queue_digest != queue_digest:
        raise ValueError(f"{label} ledger queue digest differs from the reviewed {label} release")
    depth_ids = [
        publication_id for publication_id in ledger.entries if publication_id.startswith(DEPTH_PUBLICATION_PREFIX)
    ]
    history_ids = [
        publication_id for publication_id in ledger.entries if not publication_id.startswith(DEPTH_PUBLICATION_PREFIX)
    ]
    if (
        len(ledger.entries) != SUCCESSOR_ENTRY_COUNT
        or len(depth_ids) != DEPTH_FUTURE_COUNT
        or len(history_ids) != DEPTH_HISTORY_COUNT
        or any(not publication_id.startswith("lordchrist-successor-") for publication_id in history_ids)
    ):
        raise ValueError(f"{label} ledger coverage differs from the reviewed 14-history/46-future release")
    return ledger


def load_optional_depth_ledger(
    path: Path,
    *,
    profile: TelegramChannelProfile,
) -> TelegramLedger | None:
    # Load the exact depth-v2 state as a channel-wide provider-effect track.

    return _load_optional_depth_ledger(
        path,
        profile=profile,
        queue_digest=DEPTH_QUEUE_DIGEST,
        label="depth-v2",
    )


def load_optional_depth_v3_ledger(
    path: Path,
    *,
    profile: TelegramChannelProfile,
) -> TelegramLedger | None:
    # Load the exact depth-v3 restore state as a channel-wide provider-effect track.

    return _load_optional_depth_ledger(
        path,
        profile=profile,
        queue_digest=DEPTH_V3_QUEUE_DIGEST,
        label="depth-v3",
    )


def _load_active_queue_or_fail_closed(path: Path, *, label: str) -> Any:
    """Load the caller-supplied queue with the same union loader the runtime uses.

    The legacy track must never be inferred from an artifact whose schema is a
    generated successor runtime queue: that would bind the channel-wide effect
    barrier to the wrong ledger and report a schema error instead of an identity
    error. Unknown queue identities fail closed here.
    """

    from video_channel_manager.telegram_quote_runtime import load_active_queue

    try:
        return load_active_queue(path)
    except ValueError as exc:
        raise ValueError(f"invalid {label} {path}: {exc}") from exc


def _resolve_predecessor_archive_after_v4_cutover(
    *,
    predecessor_queue: Any,
    state_ledger_path: Path,
    active_queue_path: Path,
) -> tuple[Path, TelegramLedger | None]:
    """Keep the archived predecessor in the effect barrier after v4 replaces its state path.

    The archive name is derived from the *verified predecessor queue digest*,
    never from a newest-file search. The replacement ledger must validate
    against the exact reviewed v4 queue or the entire barrier fails closed.
    """
    if not state_ledger_path.is_file():
        return state_ledger_path, None  # The regular strict loader rejects missing state.

    try:
        current = TelegramLedger.model_validate_json(state_ledger_path.read_text(encoding="utf-8"))
    except (OSError, ValidationError) as exc:
        raise ValueError(f"invalid predecessor state ledger {state_ledger_path}: {exc}") from exc
    if current.queue_digest == predecessor_queue.digest:
        return state_ledger_path, None

    archive = state_ledger_path.with_name(
        f"publication-ledger-archive-{predecessor_queue.digest.removeprefix('sha256:')[:12]}.json"
    )
    if not archive.is_file():
        raise ValueError("v4 state ledger replaced predecessor without the exact archived predecessor ledger")

    # Do not accept an unknown future queue as the v4 state merely because a
    # digest-named predecessor archive is present.
    active_queue = load_legacy_queue(active_queue_path)
    if active_queue.digest != "sha256:a3e5bd757b49996f5db27d46427ce3e6909ce1cf8146d41f6bd316081a2065dd":
        raise ValueError("active state ledger is not bound to the reviewed LordChrist quote-v4 queue")
    active_ledger = load_legacy_ledger(state_ledger_path, active_queue)
    return archive, active_ledger


def _verify_quote_batch_effect_witness(
    path: Path,
    ledger: QuoteBatchLedger,
    envelope: DispatchEnvelope,
    *,
    require_claim: bool,
    ledger_filename: str = QUOTE_BATCH_LEDGER_FILENAME,
) -> str:
    """Prove the one own dispatch allowed through the channel effect barrier.

    This verifies protected state, not queue/editorial admission or permission to
    send. The batch writer must separately bind the actual queue and gates.
    """
    from video_channel_manager.telegram_dispatch_claim import (
        REMOTE_CLAIM_INTENT_PREFIX,
        claim_lease_path,
        verify_committed_dispatch_claim,
    )
    from video_channel_manager.telegram_multichannel_cli import _require_state_origin, _state_git
    from video_channel_manager.telegram_state import verify_persisted_intent

    dispatch_subdir = _ALLOWED_QUOTE_BATCH_TRACKS.get(ledger_filename)
    if dispatch_subdir is None:
        raise ValueError(f"unsupported quote batch effect witness ledger: {ledger_filename}")

    envelope = DispatchEnvelope.model_validate(envelope.model_dump(mode="json"))
    run, attempt = envelope.workflow_run_id, envelope.workflow_run_attempt
    if (
        not re.fullmatch(re.escape(REMOTE_CLAIM_INTENT_PREFIX) + r"[0-9a-f]{32}", envelope.intent_id)
        or any(not value.isascii() or not value.isdecimal() or value.startswith("0") for value in (run, attempt))
        or (envelope.dispatch_mode == "scheduled" and attempt != "1")
    ):
        raise ValueError("invalid batch effect witness provenance")
    path = path.absolute()
    if path.resolve() != path or len(path.parents) < 4:
        raise ValueError("batch effect witness path is redirected")
    state_root = path.parents[3]
    if path != state_root / "content/telegram/lordchrist" / ledger_filename:
        raise ValueError("batch effect witness requires canonical state location")
    if Path(_state_git(state_root, "rev-parse", "--show-toplevel")).resolve() != state_root:
        raise ValueError("batch effect witness requires canonical state checkout")
    _require_state_origin(state_root)
    if _state_git(state_root, "status", "--porcelain=v1", "--untracked-files=all"):
        raise ValueError("batch effect witness requires clean state checkout")
    head = _state_git(state_root, "rev-parse", "HEAD")
    ref = "refs/heads/state/lordchrist-telegram"
    if _state_git(state_root, "ls-remote", "--exit-code", "origin", ref).split() != [head, ref]:
        raise ValueError("batch effect witness requires exact current remote state")
    evidence = Path("content/telegram/lordchrist/dispatches") / dispatch_subdir / f"{run}-{attempt}"
    ledger_rel = path.relative_to(state_root)
    dispatch_rel, claim_rel, outcome_rel = (evidence / name for name in ("dispatch.json", "claim.json", "outcome.json"))
    lease_rel = claim_lease_path(state_root / claim_rel).relative_to(state_root)
    required = (ledger_rel, dispatch_rel, claim_rel, lease_rel) if require_claim else (ledger_rel, dispatch_rel)
    for item in required:
        relative = item.as_posix()
        if (state_root / item).resolve() != state_root / item:
            raise ValueError("batch effect witness evidence is redirected")
        if _state_git(state_root, "ls-files", "-v", "--", relative) != f"H {relative}":
            raise ValueError("batch effect witness requires tracked state and dispatch")
    if (state_root / outcome_rel).exists() or (state_root / outcome_rel).is_symlink():
        raise ValueError("batch effect witness already has an outcome; reconcile without replay")
    if not require_claim and any(
        (state_root / item).exists() or (state_root / item).is_symlink() for item in (claim_rel, lease_rel)
    ):
        raise ValueError("batch effect witness already has a claim or lease; reconcile without replay")
    if require_claim:
        verify_committed_dispatch_claim(
            state_root,
            state_root / claim_rel,
            envelope.model_dump_json(),
            head,
            _state_git,
        )
    committed = QuoteBatchLedger.model_validate(
        json.loads(
            _state_git(state_root, "show", f"{head}:{ledger_rel.as_posix()}"), object_pairs_hook=unique_json_object
        )
    )
    if committed != ledger:
        raise ValueError("batch effect witness ledger differs from committed state")
    for item in (dispatch_rel, claim_rel) if require_claim else (dispatch_rel,):
        document = DispatchEnvelope.model_validate(
            json.loads(
                _state_git(state_root, "show", f"{head}:{item.as_posix()}"), object_pairs_hook=unique_json_object
            )
        )
        if document != envelope:
            raise ValueError("batch effect witness differs from exact committed dispatch")
    shadow = TelegramLedger(
        schema_name="video-channel-manager.telegram-publication-ledger",
        schema_version=3,
        project_key=ledger.project_key,
        channel_username=ledger.channel_username,
        queue_digest=ledger.queue_digest,
        entries=ledger.entries,
    )
    post = SimpleNamespace(
        publication_id=envelope.publication_id,
        sequence=envelope.sequence,
        payload_sha256=envelope.payload_sha256,
        text=envelope.text,
    )
    runtime_queue: Any = SimpleNamespace(digest=ledger.queue_digest, posts=(post,))
    verify_persisted_intent(runtime_queue, shadow, envelope)
    return envelope.publication_id


def require_no_cross_track_unresolved_effects(
    *,
    profile_path: Path,
    legacy_queue_path: Path,
    legacy_ledger_path: Path,
    research_ledger_path: Path,
    own_quote_batch_intent: DispatchEnvelope | None = None,
    own_quote_batch_ledger_filename: str = QUOTE_BATCH_LEDGER_FILENAME,
    require_quote_batch_claim: bool = False,
) -> dict[str, object]:
    if require_quote_batch_claim and own_quote_batch_intent is None:
        raise ValueError("a batch claim witness requires its exact intent")
    if own_quote_batch_ledger_filename == QUOTE_BATCH_V9_LEDGER_FILENAME and own_quote_batch_intent is None:
        raise ValueError("v9 batch effect witness requires its exact intent")
    if own_quote_batch_ledger_filename == QUOTE_BATCH_V10_LEDGER_FILENAME and own_quote_batch_intent is None:
        raise ValueError("v10 batch effect witness requires its exact intent")
    if own_quote_batch_ledger_filename == QUOTE_BATCH_V11_LEDGER_FILENAME and own_quote_batch_intent is None:
        raise ValueError("v11 batch effect witness requires its exact intent")
    if own_quote_batch_ledger_filename == QUOTE_BATCH_V12_LEDGER_FILENAME and own_quote_batch_intent is None:
        raise ValueError("v12 batch effect witness requires its exact intent")
    if own_quote_batch_ledger_filename == QUOTE_BATCH_V13_LEDGER_FILENAME and own_quote_batch_intent is None:
        raise ValueError("v13 batch effect witness requires its exact intent")
    if own_quote_batch_ledger_filename not in _ALLOWED_QUOTE_BATCH_TRACKS:
        raise ValueError(f"unsupported quote batch effect witness ledger: {own_quote_batch_ledger_filename}")
    # After the quote handoff the active --queue path is a generated successor
    # runtime artifact. The channel-wide effect barrier must still inspect the
    # immutable predecessor ledger as its legacy track; explicit workflow-bound
    # paths keep that identity stable and fail closed if only one is supplied.
    predecessor_queue_raw = os.environ.get("LORDCHRIST_PREDECESSOR_QUEUE_PATH", "").strip()
    predecessor_ledger_raw = os.environ.get("LORDCHRIST_PREDECESSOR_LEDGER_PATH", "").strip()
    if bool(predecessor_queue_raw) != bool(predecessor_ledger_raw):
        raise ValueError("LordChrist predecessor guard paths must be configured together")

    from video_channel_manager.telegram_quote_runtime import SuccessorRuntimeQueue

    active_queue_path = legacy_queue_path
    v4_ledger: TelegramLedger | None = None
    if predecessor_queue_raw:
        legacy_queue_path = Path(predecessor_queue_raw)
        legacy_ledger_path = Path(predecessor_ledger_raw)
        research_ledger_path = legacy_ledger_path.parent / "research-v2/publication-ledger.json"
        legacy_queue = load_legacy_queue(legacy_queue_path)
        legacy_ledger_path, v4_ledger = _resolve_predecessor_archive_after_v4_cutover(
            predecessor_queue=legacy_queue,
            state_ledger_path=legacy_ledger_path,
            active_queue_path=active_queue_path,
        )
    else:
        active_queue = _load_active_queue_or_fail_closed(legacy_queue_path, label="active Telegram queue")
        if isinstance(active_queue, SuccessorRuntimeQueue):
            raise ValueError(
                "the active queue is a generated successor runtime artifact, so the predecessor effect track "
                "cannot be read from it; bind LORDCHRIST_PREDECESSOR_QUEUE_PATH and "
                "LORDCHRIST_PREDECESSOR_LEDGER_PATH to the exact predecessor artifacts"
            )
        legacy_queue = active_queue

    profile = load_channel_profile(profile_path)
    legacy_ledger = load_legacy_ledger(legacy_ledger_path, legacy_queue)
    if legacy_ledger.project_key != profile.project_key:
        raise ValueError("legacy ledger project differs from canonical Lordchrist profile")
    if legacy_ledger.channel_username.casefold() != profile.channel_username.casefold():
        raise ValueError("legacy ledger channel differs from canonical Lordchrist profile")

    research_ledger = load_optional_research_ledger(research_ledger_path, profile=profile)
    successor_ledger_path = legacy_ledger_path.parent / SUCCESSOR_LEDGER_FILENAME
    successor_ledger = load_optional_successor_ledger(successor_ledger_path, profile=profile)
    depth_ledger_path = legacy_ledger_path.parent / DEPTH_LEDGER_FILENAME
    depth_ledger = load_optional_depth_ledger(depth_ledger_path, profile=profile)
    depth_v3_ledger_path = legacy_ledger_path.parent / DEPTH_V3_LEDGER_FILENAME
    depth_v3_ledger = load_optional_depth_v3_ledger(depth_v3_ledger_path, profile=profile)
    quote_batch_path = legacy_ledger_path.parent / QUOTE_BATCH_LEDGER_FILENAME
    quote_batch_ledger = load_optional_quote_batch_ledger(quote_batch_path, profile=profile)
    quote_batch_v8_path = legacy_ledger_path.parent / QUOTE_BATCH_V8_LEDGER_FILENAME
    quote_batch_v8_ledger = load_optional_quote_batch_ledger(quote_batch_v8_path, profile=profile)
    quote_batch_v9_path = legacy_ledger_path.parent / QUOTE_BATCH_V9_LEDGER_FILENAME
    quote_batch_v9_ledger = load_optional_quote_batch_ledger(quote_batch_v9_path, profile=profile)
    if quote_batch_v9_ledger is not None and quote_batch_v9_ledger.release_id != "lordchrist-quote-v9-christmas-2026":
        raise ValueError("quote batch v9 ledger has unexpected release identity")
    quote_batch_v10_path = legacy_ledger_path.parent / QUOTE_BATCH_V10_LEDGER_FILENAME
    quote_batch_v10_ledger = load_optional_quote_batch_ledger(quote_batch_v10_path, profile=profile)
    if (
        quote_batch_v10_ledger is not None
        and quote_batch_v10_ledger.release_id != "lordchrist-quote-v10-christmas-2026"
    ):
        raise ValueError("quote batch v10 ledger has unexpected release identity")
    own_quote_batch_id: str | None = None
    own_quote_batch_v8_id: str | None = None
    own_quote_batch_v9_id: str | None = None
    own_quote_batch_v10_id: str | None = None
    if own_quote_batch_intent is not None:
        if own_quote_batch_ledger_filename == QUOTE_BATCH_V10_LEDGER_FILENAME:
            if quote_batch_v10_ledger is None:
                raise ValueError("batch effect witness requires its protected v10 ledger")
            own_quote_batch_v10_id = _verify_quote_batch_effect_witness(
                quote_batch_v10_path,
                quote_batch_v10_ledger,
                own_quote_batch_intent,
                require_claim=require_quote_batch_claim,
                ledger_filename=QUOTE_BATCH_V10_LEDGER_FILENAME,
            )
        elif own_quote_batch_ledger_filename == QUOTE_BATCH_V9_LEDGER_FILENAME:
            if quote_batch_v9_ledger is None:
                raise ValueError("batch effect witness requires its protected v9 ledger")
            own_quote_batch_v9_id = _verify_quote_batch_effect_witness(
                quote_batch_v9_path,
                quote_batch_v9_ledger,
                own_quote_batch_intent,
                require_claim=require_quote_batch_claim,
                ledger_filename=QUOTE_BATCH_V9_LEDGER_FILENAME,
            )
        elif own_quote_batch_ledger_filename == QUOTE_BATCH_V8_LEDGER_FILENAME:
            if quote_batch_v8_ledger is None:
                raise ValueError("batch effect witness requires its protected v8 ledger")
            own_quote_batch_v8_id = _verify_quote_batch_effect_witness(
                quote_batch_v8_path,
                quote_batch_v8_ledger,
                own_quote_batch_intent,
                require_claim=require_quote_batch_claim,
                ledger_filename=QUOTE_BATCH_V8_LEDGER_FILENAME,
            )
        else:
            if quote_batch_ledger is None:
                raise ValueError("batch effect witness requires its protected ledger")
            own_quote_batch_id = _verify_quote_batch_effect_witness(
                quote_batch_path,
                quote_batch_ledger,
                own_quote_batch_intent,
                require_claim=require_quote_batch_claim,
                ledger_filename=QUOTE_BATCH_LEDGER_FILENAME,
            )

    retirement = None
    retired_research_publication_ids: frozenset[str] = frozenset()
    if research_ledger is not None:
        retirement_path = research_ledger_path.parent / "retirement.json"
        if retirement_path.exists():
            retirement = load_lordchrist_research_retirement(retirement_path, ledger=research_ledger)
            retired_research_publication_ids = frozenset({retirement.publication_id})

    blockers = require_no_unresolved_provider_effects_across_tracks(
        tracks={
            "legacy": legacy_ledger.entries.values(),
            "research": research_ledger.entries.values() if research_ledger is not None else (),
            "successor": successor_ledger.entries.values() if successor_ledger is not None else (),
            "depth_v2": depth_ledger.entries.values() if depth_ledger is not None else (),
            "depth_v3": depth_v3_ledger.entries.values() if depth_v3_ledger is not None else (),
            "quote_batch": (
                (entry for key, entry in quote_batch_ledger.entries.items() if key != own_quote_batch_id)
                if quote_batch_ledger is not None
                else ()
            ),
            "quote_batch_v8": (
                (entry for key, entry in quote_batch_v8_ledger.entries.items() if key != own_quote_batch_v8_id)
                if quote_batch_v8_ledger is not None
                else ()
            ),
            "quote_batch_v9": (
                (entry for key, entry in quote_batch_v9_ledger.entries.items() if key != own_quote_batch_v9_id)
                if quote_batch_v9_ledger is not None
                else ()
            ),
            "quote_batch_v10": (
                (entry for key, entry in quote_batch_v10_ledger.entries.items() if key != own_quote_batch_v10_id)
                if quote_batch_v10_ledger is not None
                else ()
            ),
            "v4": v4_ledger.entries.values() if v4_ledger is not None else (),
        },
        retired_publication_ids_by_track={
            "research": retired_research_publication_ids,
        },
    )
    return {
        "clear": True,
        "research_ledger_present": research_ledger is not None,
        "successor_ledger_present": successor_ledger is not None,
        "depth_v2_ledger_present": depth_ledger is not None,
        "depth_v3_ledger_present": depth_v3_ledger is not None,
        "quote_batch_ledger_present": quote_batch_ledger is not None,
        "quote_batch_v8_ledger_present": quote_batch_v8_ledger is not None,
        "quote_batch_v9_ledger_present": quote_batch_v9_ledger is not None,
        "quote_batch_v10_ledger_present": quote_batch_v10_ledger is not None,
        "v4_ledger_present": v4_ledger is not None,
        "legacy_unresolved": list(blockers["legacy"]),
        "research_unresolved": list(blockers["research"]),
        "successor_unresolved": list(blockers["successor"]),
        "depth_v2_unresolved": list(blockers["depth_v2"]),
        "depth_v3_unresolved": list(blockers["depth_v3"]),
        "quote_batch_unresolved": list(blockers["quote_batch"]),
        "quote_batch_v8_unresolved": list(blockers["quote_batch_v8"]),
        "quote_batch_v9_unresolved": list(blockers["quote_batch_v9"]),
        "quote_batch_v10_unresolved": list(blockers["quote_batch_v10"]),
        "v4_unresolved": list(blockers["v4"]),
        "retired_research_publications": sorted(retired_research_publication_ids),
        "research_retirement_issue": retirement.owning_issue if retirement is not None else None,
    }
