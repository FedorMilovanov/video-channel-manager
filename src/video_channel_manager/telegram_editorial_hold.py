"""Provider and state quarantine for rejected/retired LordChrist QUIZ releases.

Historical signatures and receipts remain readable; none permits replay. A
future content review is not execution authority. The channel-level native
quiz stop also covers copied content under new IDs; it does not detect text
repurposed as a regular poll or message.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue
    from video_channel_manager.telegram_multichannel_state import GenericDispatchEnvelope
    from video_channel_manager.telegram_multichannel_transport import GenericPollPayload, GenericTargetProof

RETIRED_SERIES_IDS = frozenset({"lordchrist-quiz-series-01", "lordchrist-quiz-series-02"})
RETIRED_ONE_OFF_IDS = frozenset({"lordchrist-quiz-city-of-palms", "lordchrist-quiz-book-without-gods-name"})
# Series 03 editorial HOLD lifted by owner directive 2026-12-26: the two
# published v1 slots stay sealed history; the eight untouched pending slots
# execute only through the digest-pinned v2 successor below (re-dated to the
# 2027-02-04..02-18 regime cadence), never through the sealed v1 calendar.
EDITORIAL_HOLD_SERIES_IDS: frozenset[str] = frozenset()
AUTHORIZED_ROLLOUT_SERIES_IDS = frozenset(
    {
        "lordchrist-quiz-series-03",
        "lordchrist-quiz-series-04",
        "lordchrist-quiz-series-05",
        "lordchrist-quiz-series-06",
        "lordchrist-quiz-series-07",
    }
)
# Content authorization is not execution authority. S06/S07 require an explicit
# active-series and protected-history context at every state/provider boundary.
SEQUENTIAL_ROLLOUT_SERIES_IDS = frozenset({"lordchrist-quiz-series-06", "lordchrist-quiz-series-07"})
SEQUENTIAL_ROLLOUT_RELEASE_IDS = frozenset(f"{series_id}-v1" for series_id in SEQUENTIAL_ROLLOUT_SERIES_IDS)
SERIES04_SUCCESSOR_ID = "lordchrist-quiz-series-04-v2"
SERIES04_SUCCESSOR_CANDIDATE_DIGEST = "sha256:294352fae2d7e263ed36a2c15d533780fad6c2ae421fecb9083e4f7f261714e5"
# A separate exact owner decision is required to pin the authorized release
# digest. The unsigned candidate alone cannot grant execution authority.
SERIES04_SUCCESSOR_AUTHORIZED_DIGEST: str | None = None
# Exact authorized digests of future-series v2 successors. The owner's
# 2026-12-22 scheduling-regime directive re-dated only untouched pending
# Series 05 slots (published slot 1 stays byte-identical) and applied the
# reviewed card-5 V2 wording; the pinned runtime below is that release.
# Nothing else may reuse owner publish-first through a v2 envelope.
AUTHORIZED_FUTURE_V2_DIGESTS: dict[str, str] = {
    "lordchrist-quiz-series-03": "sha256:58c0eefeb5c6f6c5904c05a8a3bb1e5572049c2a6fa9f1ea19545ed3e6501735",
    "lordchrist-quiz-series-05": "sha256:c0b22bfb2bd1fd12fb980874a30acc2fa20ddd0b4f64a01ce585b20a3a640638",
}
_ALL_SERIES = RETIRED_SERIES_IDS | EDITORIAL_HOLD_SERIES_IDS
_HISTORICAL_ITEM_PREFIXES = ("lordchrist-quiz-s01-", "lordchrist-quiz-s02-")


class EditorialExecutionHold(ValueError):
    """Execution is prohibited, independent of a historical release signature."""


@dataclass(frozen=True)
class QuizRolloutExecution:
    """Explicit, revalidated context for one sequential S06/S07 release.

    Constructing this object grants no authority. Every use re-reads the exact
    activation, committed runtime, and protected predecessor history.
    """

    series_id: str
    release_digest: str
    activation_path: Path
    state_checkout: Path

    def require(self, release: GenericReleaseQueue) -> None:
        import video_channel_manager.lordchrist_quiz as quiz
        from video_channel_manager.telegram_evidence import parse_evidence

        if (
            self.series_id not in SEQUENTIAL_ROLLOUT_SERIES_IDS
            or release.release_id != f"{self.series_id}-v1"
            or not release.release_authorized
            or release.digest != self.release_digest
        ):
            raise EditorialExecutionHold("quiz rollout context does not match the exact authorized release")
        canonical_activation = quiz.QUIZ_DIR / "active-series.json"
        state_activation = self.state_checkout / quiz.STATE_LEDGER_PREFIX / "active-series.json"
        if (
            self.activation_path.absolute() not in {canonical_activation.absolute(), state_activation.absolute()}
            or self.activation_path.is_symlink()
            or self.state_checkout.is_symlink()
            or self.state_checkout.absolute() != self.state_checkout.resolve()
            or not self.state_checkout.is_dir()
        ):
            raise EditorialExecutionHold("quiz rollout requires canonical activation and protected state paths")
        try:
            from video_channel_manager.lordchrist_quiz_preflight import verify_quiz_state_checkout

            verify_quiz_state_checkout(self.state_checkout, self.series_id)
        except (OSError, ValueError) as exc:
            raise EditorialExecutionHold(f"quiz rollout protected state is not verified: {exc}") from exc
        try:
            activation = parse_evidence(self.activation_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise EditorialExecutionHold("quiz rollout activation is unavailable or invalid") from exc
        if (
            not isinstance(activation, dict)
            or set(activation)
            != {"schema_name", "schema_version", "series_id", "release_digest", "automatic_execution"}
            or activation.get("schema_name") != "video-channel-manager.lordchrist-quiz-activation"
            or type(activation.get("schema_version")) is not int
            or activation["schema_version"] != 1
            or activation.get("automatic_execution") is not True
            or activation.get("series_id") != self.series_id
            or activation.get("release_digest") != self.release_digest
        ):
            raise EditorialExecutionHold("quiz rollout is not the exact active series")
        try:
            quiz.validate_series(self.series_id, require_release_authorized=True)
            _, committed = quiz._load_series_bundle(self.series_id)
            if committed.model_dump(mode="json") != release.model_dump(mode="json"):
                raise ValueError("release differs from the committed runtime")
            quiz.check_future_quiz_history(self.series_id, release, self.state_checkout)
        except ValueError as exc:
            raise EditorialExecutionHold(f"quiz rollout is not sequentially activated: {exc}") from exc

    def require_dispatch(
        self,
        *,
        envelope: GenericDispatchEnvelope | None,
        payload: GenericPollPayload,
        target: GenericTargetProof,
    ) -> str:
        """Require the exact durable attempt before a sequential provider call.

        A release/activation context alone is content admission, not permission
        to replay a poll.  The transport therefore also binds the payload and
        target to one persisted envelope and verifies the existing claim and
        lease witness.  This reuses the current recovery machinery; it does not
        create another journal or authorize a new attempt.  The returned claim
        commit is only a binding witness; transport still requires a separate
        process-local, single-use admission.
        """
        from video_channel_manager import lordchrist_quiz as quiz
        from video_channel_manager.lordchrist_quiz_future_recovery import verify_protected_future_claim
        from video_channel_manager.telegram_multichannel_cli import _local_dispatch_paths

        committed = _load_authorized_rollout_release(self.series_id)
        if committed is None:
            raise EditorialExecutionHold("quiz rollout committed release is unavailable")
        require_not_historical_quiz(committed)
        self.require(committed)
        if envelope is None:
            raise EditorialExecutionHold("sequential QUIZ transport requires the exact persisted dispatch envelope")
        item = next(
            (candidate for candidate in committed.items if candidate.publication_id == envelope.publication_id), None
        )
        if (
            item is None
            or envelope.release_id != committed.release_id
            or envelope.release_digest != committed.digest
            or envelope.project_key != committed.project_key
            or envelope.channel_username.casefold() != committed.channel_username.casefold()
            or envelope.profile_sha256 != committed.profile_sha256
            or envelope.sequence != item.sequence
            or envelope.provider_payload_sha256 != item.payload.provider_payload_sha256
            or envelope.target != target
            or payload.poll_type != "quiz"
            or item.payload.model_dump(mode="json") != payload.model_dump(mode="json")
        ):
            raise EditorialExecutionHold("quiz rollout transport differs from the exact persisted dispatch")
        ledger_path = self.state_checkout / quiz.series_ledger_relative_path(self.series_id)
        claim, result_path = _local_dispatch_paths(ledger_path, envelope)
        try:
            if result_path.exists() or result_path.is_symlink():
                raise EditorialExecutionHold("quiz rollout outcome already exists; reconcile without replay")
            if (
                claim.is_symlink()
                or not claim.is_file()
                or claim.read_text(encoding="utf-8").strip() != envelope.model_dump_json()
            ):
                raise EditorialExecutionHold("quiz rollout local claim is missing or differs from the exact intent")
            _head, claim_commit = verify_protected_future_claim(
                state_checkout=self.state_checkout,
                release=committed,
                dispatch=envelope,
            )
            return claim_commit
        except EditorialExecutionHold:
            raise
        except (OSError, ValueError) as exc:
            raise EditorialExecutionHold(f"quiz rollout dispatch claim is not verified: {exc}") from exc


def _load_authorized_rollout_release(series_id: str) -> GenericReleaseQueue | None:
    from video_channel_manager.lordchrist_quiz import load_quiz_release, series_runtime_path, validate_series

    try:
        validate_series(series_id, require_release_authorized=True)
        return load_quiz_release(series_runtime_path(series_id))
    except ValueError:
        return None


def _load_authorized_series04_successor() -> GenericReleaseQueue | None:
    from video_channel_manager.lordchrist_quiz import load_quiz_release, series04_trainer_successor_path

    if SERIES04_SUCCESSOR_AUTHORIZED_DIGEST is None:
        return None
    original = _load_authorized_rollout_release("lordchrist-quiz-series-04")
    if original is None:
        return None
    try:
        release = load_quiz_release(series04_trainer_successor_path())
    except ValueError:
        return None
    if (
        release.release_id != SERIES04_SUCCESSOR_ID
        or not release.release_authorized
        or release.candidate_digest() != SERIES04_SUCCESSOR_CANDIDATE_DIGEST
        or release.digest != SERIES04_SUCCESSOR_AUTHORIZED_DIGEST
    ):
        return None
    return release


_ORIGINAL_LOAD_AUTHORIZED_ROLLOUT_RELEASE = _load_authorized_rollout_release


def _load_authorized_future_v2_release(release_id: str) -> GenericReleaseQueue | None:
    """Load the exact digest-pinned future-series v2 successor, if any."""
    import re

    from video_channel_manager.lordchrist_quiz import load_quiz_release, series_v2_runtime_path

    match = re.fullmatch(r"(lordchrist-quiz-series-(?:0[3-9]|[1-9][0-9]))-v2", release_id)
    if match is None:
        return None
    pinned = AUTHORIZED_FUTURE_V2_DIGESTS.get(match.group(1))
    if pinned is None:
        return None
    try:
        release = load_quiz_release(series_v2_runtime_path(match.group(1)))
    except ValueError:
        return None
    if not release.release_authorized or release.release_id != release_id or release.digest != pinned:
        return None
    return release


def _is_authorized_quiz_series_release(release: GenericReleaseQueue) -> bool:
    from video_channel_manager.lordchrist_quiz import load_quiz_release, series_runtime_path

    if release.release_id == SERIES04_SUCCESSOR_ID:
        successor = _load_authorized_series04_successor()
        return successor is not None and release.model_dump(mode="json") == successor.model_dump(mode="json")
    pinned_v2 = _load_authorized_future_v2_release(release.release_id)
    if pinned_v2 is not None:
        return release.model_dump(mode="json") == pinned_v2.model_dump(mode="json")
    for series_id in AUTHORIZED_ROLLOUT_SERIES_IDS:
        if release.release_id != f"{series_id}-v1" or not release.release_authorized:
            continue
        if _load_authorized_rollout_release is _ORIGINAL_LOAD_AUTHORIZED_ROLLOUT_RELEASE:
            runtime_path = series_runtime_path(series_id)
            if not runtime_path.is_file():
                return False
            try:
                raw_committed = load_quiz_release(runtime_path)
            except ValueError:
                return False
            if release.digest != raw_committed.digest or release.model_dump(mode="json") != raw_committed.model_dump(
                mode="json"
            ):
                return False
        committed = _load_authorized_rollout_release(series_id)
        if committed is None:
            return False
        return release.digest == committed.digest and release.model_dump(mode="json") == committed.model_dump(
            mode="json"
        )
    return False


def _is_authorized_quiz_payload(
    *,
    channel_username: str,
    chat_id: int | None,
    payload: object,
    quiz_execution: QuizRolloutExecution | None = None,
) -> bool:
    dump_fn = getattr(payload, "model_dump", None)
    if not callable(dump_fn):
        return False
    payload_json = dump_fn(mode="json")
    if quiz_execution is not None:
        # A context authorizes only its own exact release; never fall through to
        # an independently authorized S04/S05 payload.
        if quiz_execution.series_id not in SEQUENTIAL_ROLLOUT_SERIES_IDS:
            return False
        committed = _load_authorized_rollout_release(quiz_execution.series_id)
        if committed is None:
            return False
        quiz_execution.require(committed)
        if committed.channel_username.casefold() != channel_username.casefold():
            return False
        if chat_id is not None and committed.chat_id != chat_id:
            return False
        return any(item.payload.model_dump(mode="json") == payload_json for item in committed.items)
    successor = _load_authorized_series04_successor()
    if (
        successor is not None
        and successor.channel_username.casefold() == channel_username.casefold()
        and (chat_id is None or successor.chat_id == chat_id)
        and any(
            item.payload.schema_version == 6 and item.payload.model_dump(mode="json") == payload_json
            for item in successor.items
        )
    ):
        return True
    for series_id in AUTHORIZED_FUTURE_V2_DIGESTS:
        if series_id in SEQUENTIAL_ROLLOUT_SERIES_IDS:
            continue
        committed_v2 = _load_authorized_future_v2_release(f"{series_id}-v2")
        if committed_v2 is None:
            continue
        if committed_v2.channel_username.casefold() != channel_username.casefold():
            continue
        if chat_id is not None and committed_v2.chat_id != chat_id:
            continue
        if any(item.payload.model_dump(mode="json") == payload_json for item in committed_v2.items):
            return True
    for series_id in AUTHORIZED_ROLLOUT_SERIES_IDS:
        if series_id in SEQUENTIAL_ROLLOUT_SERIES_IDS:
            # Bare payload bytes do not grant sequential execution authority.
            continue
        committed = _load_authorized_rollout_release(series_id)
        if committed is None:
            continue
        if committed.channel_username.casefold() != channel_username.casefold():
            continue
        if chat_id is not None and committed.chat_id != chat_id:
            continue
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
    quiz_execution: QuizRolloutExecution | None = None,
) -> None:
    """Quarantine native quizzes unless bound to an authorized rollout context."""
    if poll_type == "quiz" and (channel_username.casefold() == "@lordchrist" or chat_id == -1001295216957):
        if _is_authorized_quiz_payload(
            channel_username=channel_username,
            chat_id=chat_id,
            payload=payload,
            quiz_execution=quiz_execution,
        ):
            return
        raise EditorialExecutionHold("@lordchrist QUIZ requires a separately reviewed, owner-authorized rollout")


def require_execution_not_held(
    release: GenericReleaseQueue, *, quiz_execution: QuizRolloutExecution | None = None
) -> None:
    """Keep state initialization, advancement and send closed without exact context."""
    require_not_historical_quiz(release)
    if _is_authorized_quiz_series_release(release):
        if release.release_id in SEQUENTIAL_ROLLOUT_RELEASE_IDS:
            if quiz_execution is None:
                raise EditorialExecutionHold(
                    "@lordchrist QUIZ S06/S07 require exact active-series and terminal-predecessor authorization"
                )
            quiz_execution.require(release)
        elif quiz_execution is not None:
            raise EditorialExecutionHold("quiz rollout context is only valid for exact S06/S07 releases")
        return
    if (release.channel_username.casefold() == "@lordchrist" or release.chat_id == -1001295216957) and any(
        getattr(item.payload, "poll_type", "") == "quiz" for item in release.items
    ):
        raise EditorialExecutionHold("@lordchrist QUIZ requires a separately reviewed, owner-authorized rollout")
