from __future__ import annotations

from datetime import UTC, timedelta

from video_channel_manager import lordchrist_quiz as quiz
from video_channel_manager.telegram_multichannel_release import load_release
from video_channel_manager.telegram_multichannel_state import initialize_ledger
from video_channel_manager.telegram_publication_freshness import (
    next_publication_freshness,
    scheduled_writer_admission,
)

SERIES_ID = "lordchrist-quiz-series-05"


def test_series05_early_pre_fire_admission_does_not_acquire_writer() -> None:
    release = load_release(quiz.series_runtime_path(SERIES_ID))
    ledger = initialize_ledger(release)
    first = release.items[0]
    # The early cron can be delivered many hours before the immutable slot.
    early = first.scheduled_at.astimezone(UTC) - timedelta(hours=15)
    original = ledger.model_dump_json()

    requires_writer, decision = scheduled_writer_admission(release, ledger, now=early, max_lag_minutes=360)

    assert requires_writer is False
    assert decision.eligible is False
    assert decision.reason == "publication_not_due"
    assert decision.publication_id == first.publication_id
    assert ledger.model_dump_json() == original


def test_series05_due_admission_selects_only_the_strict_next_item() -> None:
    release = load_release(quiz.series_runtime_path(SERIES_ID))
    ledger = initialize_ledger(release)
    first, second = release.items[:2]
    due = first.scheduled_at.astimezone(UTC) + timedelta(minutes=5)
    original = ledger.model_dump_json()

    requires_writer, decision = scheduled_writer_admission(release, ledger, now=due, max_lag_minutes=360)

    assert requires_writer is True
    assert decision.eligible is True
    assert decision.reason == "publication_fresh"
    assert decision.publication_id == first.publication_id
    assert (
        next_publication_freshness(
            release,
            ledger,
            now=due,
            expected_publication_id=second.publication_id,
            max_lag_minutes=360,
        ).reason
        == "requested_publication_is_not_strict_next"
    )
    assert ledger.model_dump_json() == original
