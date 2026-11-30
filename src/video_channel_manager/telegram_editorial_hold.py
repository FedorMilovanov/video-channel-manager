"""Provider and state quarantine for rejected/retired LordChrist QUIZ releases.

Historical signatures and receipts remain readable; none permits replay. A
future content review is not execution authority. The channel-level native
quiz stop also covers copied content under new IDs; it does not detect text
repurposed as a regular poll or message.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue

RETIRED_SERIES_IDS = frozenset({"lordchrist-quiz-series-01", "lordchrist-quiz-series-02"})
RETIRED_ONE_OFF_IDS = frozenset({"lordchrist-quiz-city-of-palms", "lordchrist-quiz-book-without-gods-name"})
EDITORIAL_HOLD_SERIES_IDS = frozenset({"lordchrist-quiz-series-03"})
AUTHORIZED_ROLLOUT_SERIES_IDS = frozenset({"lordchrist-quiz-series-04"})
_ALL_SERIES = RETIRED_SERIES_IDS | EDITORIAL_HOLD_SERIES_IDS
_HISTORICAL_ITEM_PREFIXES = ("lordchrist-quiz-s01-", "lordchrist-quiz-s02-", "lordchrist-quiz-s03-")


class EditorialExecutionHold(ValueError):
    """Execution is prohibited, independent of a historical release signature."""


def _is_authorized_quiz_series_release(release: GenericReleaseQueue) -> bool:
    for series_id in AUTHORIZED_ROLLOUT_SERIES_IDS:
        if release.release_id != f"{series_id}-v1" or not release.release_authorized:
            continue
        from video_channel_manager.lordchrist_quiz import (
            BINDING_PATH,
            PROFILE_PATH,
            build_series_candidate,
            load_quiz_release,
            load_quiz_series,
            require_future_series_editorial_signoff,
            series_runtime_path,
            series_spec_path,
        )
        from video_channel_manager.telegram_channel_profile import load_channel_profile
        from video_channel_manager.telegram_target_binding import load_target_binding

        try:
            profile = load_channel_profile(PROFILE_PATH)
            binding = load_target_binding(BINDING_PATH, profile)
            series = load_quiz_series(series_spec_path(series_id))
            committed = load_quiz_release(series_runtime_path(series_id))
            candidate = build_series_candidate(profile, series, binding)
            require_future_series_editorial_signoff(series)
        except ValueError:
            return False
        return (
            committed.release_authorized
            and committed.reviewed_candidate_sha256 == candidate.candidate_digest()
            and release.digest == committed.digest
            and release.model_dump(mode="json") == committed.model_dump(mode="json")
        )
    return False


def _is_authorized_quiz_payload(*, channel_username: str, chat_id: int | None, payload: object) -> bool:
    if payload is None:
        return False
    from video_channel_manager.lordchrist_quiz import load_quiz_release, series_runtime_path, validate_series

    for series_id in AUTHORIZED_ROLLOUT_SERIES_IDS:
        try:
            validate_series(series_id, require_release_authorized=True)
            committed = load_quiz_release(series_runtime_path(series_id))
        except ValueError:
            continue
        if committed.channel_username.casefold() != channel_username.casefold():
            continue
        if chat_id is not None and committed.chat_id != chat_id:
            continue
        dump_fn = getattr(payload, "model_dump", None)
        if not callable(dump_fn):
            continue
        payload_json = dump_fn(mode="json")
        if any(item.payload.model_dump(mode="json") == payload_json for item in committed.items):
            return True
    return False


def require_not_historical_quiz(release: GenericReleaseQueue) -> None:
    """Block historical identities even if repackaged in a renamed release."""
    old_release = any(release.release_id == old or release.release_id.startswith(old + "-") for old in _ALL_SERIES)
    old_release |= any(
        release.release_id == old or release.release_id.startswith(old + "-") for old in RETIRED_ONE_OFF_IDS
    )
    old_item = any(
        item.publication_id in RETIRED_ONE_OFF_IDS or item.publication_id.startswith(_HISTORICAL_ITEM_PREFIXES)
        for item in release.items
    )
    if old_release or old_item:
        raise EditorialExecutionHold("Historical QUIZ identity is retired or on editorial HOLD; execution forbidden")


def require_quiz_target_not_held(
    *,
    channel_username: str,
    chat_id: int | None,
    poll_type: str,
    payload: object | None = None,
) -> None:
    """Quarantine native quizzes for the exact channel unless bound to an authorized rollout."""
    if poll_type == "quiz" and (channel_username.casefold() == "@lordchrist" or chat_id == -1001295216957):
        if _is_authorized_quiz_payload(channel_username=channel_username, chat_id=chat_id, payload=payload):
            return
        raise EditorialExecutionHold("@lordchrist QUIZ requires a separately reviewed, owner-authorized rollout")


def require_execution_not_held(release: GenericReleaseQueue) -> None:
    """Keep state initialization, advancement and send closed during the HOLD."""
    require_not_historical_quiz(release)
    if _is_authorized_quiz_series_release(release):
        return
    for item in release.items:
        require_quiz_target_not_held(
            channel_username=release.channel_username,
            chat_id=release.chat_id,
            poll_type=getattr(item.payload, "poll_type", ""),
        )
