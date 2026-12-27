"""Owner scheduling-regime calendar (2026-12-22) for the @lordchrist QUIZ lane.

The regime: one QUIZ daily at 15:00 MSK through 2027-01-07 (Christmas
intensive), then one every 2-3 days, without stretching a ready queue. The
sealed Series 05 v1 release stays byte-frozen; the re-dated pending slots and
the reviewed card-5 V2 wording live in the digest-pinned v2 successor that
`active-series.json` selects after the provider-free ledger cutover.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from video_channel_manager import lordchrist_quiz as quiz
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_editorial_hold import (
    AUTHORIZED_FUTURE_V2_DIGESTS,
    EditorialExecutionHold,
    require_execution_not_held,
    require_quiz_target_not_held,
)
from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue
from video_channel_manager.telegram_multichannel_state import (
    GenericLedgerEntry,
    initialize_ledger,
)
from video_channel_manager.telegram_publication_freshness import next_publication_freshness
from video_channel_manager.telegram_target_binding import load_target_binding

QUIZ_DIR = quiz.QUIZ_DIR
MSK = ZoneInfo("Europe/Moscow")
ACTIVATION_AS_OF = datetime(2026, 12, 22, 16, 0, tzinfo=UTC)

V1_SPEC_FILE_SHA256 = "sha256:5e9b517c6f1ae934ebeeed5c3061aa664c33afa8bd7410c963f5cf73837c229a"
V1_RUNTIME_FILE_SHA256 = "sha256:4cd98562cdafc863a0df4dadf2ecac0d59f7d8a4374ca3f661390cabdb75dcf0"
V1_SIGNOFF_FILE_SHA256 = "sha256:62e0ad32ba26a862410c1611b15c32b12363425d4783c6211db8e3d473a37bdd"
V1_RELEASE_DIGEST = "sha256:106a5e3d50e31edb811e51528ceef126c7cde46daa09c94280f06dc4886b3bcb"
V2_RELEASE_DIGEST = "sha256:c0b22bfb2bd1fd12fb980874a30acc2fa20ddd0b4f64a01ce585b20a3a640638"
S03_V2_RELEASE_DIGEST = "sha256:58c0eefeb5c6f6c5904c05a8a3bb1e5572049c2a6fa9f1ea19545ed3e6501735"


def _sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _v1() -> quiz.LordchristQuizSeriesSpec:
    return quiz.load_quiz_series(quiz.series_spec_path("lordchrist-quiz-series-05"))


def _v2() -> quiz.LordchristQuizSeriesSpec:
    return quiz.load_quiz_series(quiz.series_v2_spec_path("lordchrist-quiz-series-05"))


def _v1_runtime() -> GenericReleaseQueue:
    return quiz.load_quiz_release(quiz.series_runtime_path("lordchrist-quiz-series-05"))


def _v2_runtime() -> GenericReleaseQueue:
    return quiz.load_quiz_release(quiz.series_v2_runtime_path("lordchrist-quiz-series-05"))


def test_sealed_v1_release_files_are_byte_frozen() -> None:
    assert _sha256_file(QUIZ_DIR / "lordchrist-quiz-series-05.json") == V1_SPEC_FILE_SHA256
    assert _sha256_file(QUIZ_DIR / "lordchrist-quiz-series-05-runtime.json") == V1_RUNTIME_FILE_SHA256
    assert _sha256_file(QUIZ_DIR / "lordchrist-quiz-series-05-editorial-signoff.json") == V1_SIGNOFF_FILE_SHA256
    v1 = _v1_runtime()
    assert v1.digest == V1_RELEASE_DIGEST
    assert v1.release_authorized is True
    # The v1 signoff still validates against the frozen v1 pins.
    quiz.require_future_series_editorial_signoff(_v1(), release_version=1)


def test_v2_spec_re_dates_only_untouched_pending_slots_and_fixes_card5() -> None:
    v1, v2 = _v1(), _v2()
    expected_dates = [
        "2026-12-22",
        "2026-12-23",
        "2026-12-24",
        "2026-12-25",
        "2026-12-26",
        "2026-12-27",
        "2026-12-28",
        "2026-12-29",
        "2026-12-30",
        "2026-12-31",
    ]
    assert [item.scheduled_at.astimezone(MSK).date().isoformat() for item in v2.items] == expected_dates
    assert all(item.scheduled_at.astimezone(MSK).hour == 15 for item in v2.items)
    steps = [v2.items[i].scheduled_at - v2.items[i - 1].scheduled_at for i in range(1, len(v2.items))]
    assert steps == [timedelta(days=1)] * 9

    for index, (old, new) in enumerate(zip(v1.items, v2.items, strict=True)):
        assert old.publication_id == new.publication_id
        if index == 0:
            # Published slot 1 is immutable: identical content and date.
            assert new.model_dump() == old.model_dump()
            continue
        if index == 4:
            # Card 5 carries the separately reviewed V2 wording.
            proposal = json.loads((QUIZ_DIR / "SERIES_05_CARD5_V2_PROPOSAL_20261221.json").read_text(encoding="utf-8"))
            expected = quiz.LordchristQuizSpec.model_validate(proposal["proposed_spec"])
            for field in (
                "question",
                "options",
                "correct_option_index",
                "explanation",
                "scripture_references",
                "historical_references",
                "title",
                "layout",
                "trainer_cta",
            ):
                assert getattr(new, field) == getattr(expected, field)
            assert new.options[new.correct_option_index] == "8 января 2101 года"
            continue
        # Every other pending slot keeps its exact content: only the date moves.
        for field in (
            "question",
            "options",
            "correct_option_index",
            "explanation",
            "scripture_references",
            "historical_references",
            "title",
        ):
            assert getattr(new, field) == getattr(old, field), (index, field)

    # One quiz per Moscow day (the lane's daily_verified_limit stays 1).
    local_days = [item.scheduled_at.astimezone(MSK).date() for item in v2.items]
    assert len(set(local_days)) == len(local_days)


def test_v2_signoff_pins_runtime_activation_and_hold_are_coherent() -> None:
    quiz.require_future_series_editorial_signoff(_v2(), release_version=2)
    result = quiz.validate_series(
        "lordchrist-quiz-series-05",
        require_release_authorized=True,
        require_execution_authorized=True,
        release_version=2,
    )
    assert result["release_authorized"] is True
    v2_runtime = _v2_runtime()
    assert v2_runtime.digest == V2_RELEASE_DIGEST
    assert v2_runtime.reviewed_candidate_sha256 == v2_runtime.candidate_digest()

    activation = json.loads((QUIZ_DIR / "active-series.json").read_text(encoding="utf-8"))
    assert activation["series_id"] == "lordchrist-quiz-series-05"
    assert activation["release_digest"] == V2_RELEASE_DIGEST
    assert activation["automatic_execution"] is True

    assert AUTHORIZED_FUTURE_V2_DIGESTS == {
        "lordchrist-quiz-series-03": S03_V2_RELEASE_DIGEST,
        "lordchrist-quiz-series-05": V2_RELEASE_DIGEST,
    }
    require_execution_not_held(v2_runtime)
    # v1 keeps its own authorization path.
    require_execution_not_held(_v1_runtime())
    # Payload boundary: the re-worded card 5 is accepted, lookalikes are not.
    card5 = next(item.payload for item in v2_runtime.items if item.publication_id.endswith("julian-2100-to-2101"))
    require_quiz_target_not_held(
        channel_username="@lordchrist", chat_id=v2_runtime.chat_id, poll_type="quiz", payload=card5
    )
    try:
        require_quiz_target_not_held(
            channel_username="@lordchrist",
            chat_id=v2_runtime.chat_id,
            poll_type="quiz",
            payload=card5.model_copy(update={"publication_id": "lordchrist-quiz-s05-forged"}),
        )
    except EditorialExecutionHold:
        pass
    else:
        raise AssertionError("unpinned quiz payload must stay held")


def test_v2_cutover_preview_preserves_receipt_and_activates_daily_calendar() -> None:
    v1_release = _v1_runtime()
    v2_release = _v2_runtime()
    ledger = initialize_ledger(v1_release)
    binding = load_target_binding(quiz.BINDING_PATH, load_channel_profile(quiz.PROFILE_PATH))
    first = v1_release.items[0]
    ledger.entries[first.publication_id] = GenericLedgerEntry(
        publication_id=first.publication_id,
        provider_payload_sha256=first.payload.provider_payload_sha256,
        state="published",
        provider_effect="verified",
        intent_id="protected-git-v1-" + "0" * 32,
        dispatch_mode="manual",
        workflow_run_id="51060036172",
        workflow_run_attempt="1",
        github_sha="c" * 40,
        github_workflow_sha="c" * 40,
        attempted_at_utc=datetime(2026, 12, 22, 12, 42, 4, tzinfo=UTC),
        published_at_utc=datetime(2026, 12, 22, 12, 42, 9, tzinfo=UTC),
        message_id=1666,
        message_url="https://t.me/lordchrist/1666",
        actual_chat_id=binding.chat_id,
        actual_chat_username=binding.chat_username,
        bot_id=binding.bot_id,
        bot_username=binding.bot_username,
    )
    raw = (ledger.model_dump_json(indent=2) + "\n").encode("utf-8")
    snapshot_sha = "sha256:" + hashlib.sha256(raw).hexdigest()

    candidate, projected = quiz.preview_future_series_v2_cutover(
        "lordchrist-quiz-series-05",
        raw,
        expected_ledger_sha256=snapshot_sha,
        v2_series=_v2(),
        as_of=ACTIVATION_AS_OF,
    )
    assert candidate.release_id == "lordchrist-quiz-series-05-v2"
    assert candidate.candidate_digest() == v2_release.reviewed_candidate_sha256
    assert candidate.release_authorized is False

    # The published prefix keeps its exact receipt and payload binding.
    receipt = projected.entries[first.publication_id]
    assert receipt.state == "published"
    assert receipt.message_id == 1666
    assert receipt.message_url == "https://t.me/lordchrist/1666"
    assert receipt.provider_payload_sha256 == first.payload.provider_payload_sha256
    # Pending slots adopt the v2 payload digests (card 5 changes content).
    for item in candidate.items[1:]:
        entry = projected.entries[item.publication_id]
        assert entry.state == "pending"
        assert entry.provider_payload_sha256 == item.payload.provider_payload_sha256

    # Strict-next freshness under the migrated ledger: slot 2 opens 2026-12-23 15:00 MSK.
    not_yet = next_publication_freshness(
        candidate, projected, now=datetime(2026, 12, 23, 11, 59, tzinfo=UTC), max_lag_minutes=360
    )
    assert not_yet.eligible is False and not_yet.reason == "publication_not_due"
    due = next_publication_freshness(
        candidate, projected, now=datetime(2026, 12, 23, 12, 5, tzinfo=UTC), max_lag_minutes=360
    )
    assert due.eligible is True
    assert due.publication_id == "lordchrist-quiz-s05-origen-chrysostom-star"
    stale_day_one = next_publication_freshness(
        candidate, projected, now=datetime(2026, 12, 22, 15, 0, tzinfo=UTC), max_lag_minutes=360
    )
    assert stale_day_one.eligible is False
    assert stale_day_one.publication_id == "lordchrist-quiz-s05-origen-chrysostom-star"


def test_v2_runtime_and_signoff_match_the_pinned_item_hashes() -> None:
    expected = dict(quiz.OWNER_SERIES05_V2_APPROVED_ITEMS)
    actual = {item.publication_id: quiz.spec_source_sha256(item) for item in _v2().items}
    assert expected == actual
    # Slot 1 keeps the original v1 hash because its content and date never moved.
    assert (
        expected["lordchrist-quiz-s05-matthew1-missing-kings"]
        == dict(quiz.OWNER_SERIES05_APPROVED_ITEMS)["lordchrist-quiz-s05-matthew1-missing-kings"]
    )
    v2_runtime = _v2_runtime()
    assert [item.source_sha256 for item in v2_runtime.items] == [actual[item.publication_id] for item in _v2().items]


def test_hold_v2_pin_fails_closed_for_unpinned_or_broken_successors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from video_channel_manager.telegram_editorial_hold import _load_authorized_future_v2_release

    v2_release = _v2_runtime()
    # A v2 envelope of a series without a pinned digest is never authorized.
    assert _load_authorized_future_v2_release("lordchrist-quiz-series-06-v2") is None
    assert _load_authorized_future_v2_release("lordchrist-quiz-series-05") is None

    # A pinned series whose committed runtime does not match the pin fails closed.
    broken_dir = tmp_path / "quiz"
    broken_dir.mkdir()
    tampered = json.loads((QUIZ_DIR / "lordchrist-quiz-series-05-v2-runtime.json").read_text(encoding="utf-8"))
    tampered["reviewed_by"] = "someone-else"
    (broken_dir / "lordchrist-quiz-series-05-v2-runtime.json").write_text(
        json.dumps(tampered, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    monkeypatch.setattr(quiz, "QUIZ_DIR", broken_dir)
    assert _load_authorized_future_v2_release("lordchrist-quiz-series-05-v2") is None
    with pytest.raises(EditorialExecutionHold):
        require_execution_not_held(v2_release)

    # A missing committed successor file also fails closed.
    empty_dir = tmp_path / "empty_quiz"
    empty_dir.mkdir()
    monkeypatch.setattr(quiz, "QUIZ_DIR", empty_dir)
    assert _load_authorized_future_v2_release("lordchrist-quiz-series-05-v2") is None
    with pytest.raises(EditorialExecutionHold):
        require_execution_not_held(v2_release)


def test_series03_v2_pending_slots_follow_series07_with_two_day_cadence() -> None:
    """Owner directive 2026-12-26 lifted the Series 03 editorial HOLD.

    The eight untouched pending slots execute through the digest-pinned v2
    successor from 2027-02-04. The standalone S04 recovery singles cover the
    same three passages (Heb 7, Heb 10, Rom 5) with distinct cards already
    present in Series 03, so they are superseded for that window and remain
    sealed intake records rather than a second publication of the same texts.
    """
    v1 = quiz.load_quiz_series(quiz.series_spec_path("lordchrist-quiz-series-03"))
    v2 = quiz.load_quiz_series(quiz.series_v2_spec_path("lordchrist-quiz-series-03"))
    assert v2.items[:2] == v1.items[:2]  # sealed published prefix is byte-identical
    assert [item.question for item in v2.items[2:]] == [item.question for item in v1.items[2:]]
    pending_dates = []
    for item in v2.items[2:]:
        assert item.scheduled_at.astimezone(MSK).hour == 15
        pending_dates.append(item.scheduled_at.astimezone(MSK).date())
    assert pending_dates == [date(2027, 2, 4) + timedelta(days=2 * i) for i in range(8)]
    assert all(b - a == timedelta(days=2) for a, b in zip(pending_dates, pending_dates[1:], strict=False))

    handoff = json.loads((QUIZ_DIR / "SERIES_04_SKIPPED_RECOVERY_HANDOFF_20261220.json").read_text(encoding="utf-8"))
    assert handoff["execution_status"] == "SUPERSEDED_BY_SERIES03_V2_20261226"
    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)
    for entry in handoff["skipped_items_recovery_candidates"]:
        spec = quiz.load_quiz_spec(quiz.QUIZ_DIR / f"{entry['recovery_publication_id']}.json")
        assert entry["proposed_scheduled_at"] == spec.scheduled_at.isoformat()
        candidate = quiz.build_quiz_candidate(profile, spec, binding)
        assert entry["candidate_digest"] == candidate.candidate_digest()


def test_full_regime_chain_is_daily_through_jan7_then_two_to_three_days() -> None:
    """S05 v2 → S06 → S07 → Series 03 v2 spell the owner's regime end to end."""
    s05 = _v2()
    s06 = quiz.load_quiz_series(quiz.series_spec_path("lordchrist-quiz-series-06"))
    s07 = quiz.load_quiz_series(quiz.series_spec_path("lordchrist-quiz-series-07"))
    s03_v2 = quiz.load_quiz_series(quiz.series_v2_spec_path("lordchrist-quiz-series-03"))

    items = [*s05.items, *s06.items, *s07.items, *s03_v2.items[2:]]
    days = [item.scheduled_at.astimezone(MSK).date() for item in items]
    assert len(set(days)) == len(days), "never two quizzes on one Moscow day"

    # Christmas intensive: exactly one quiz on every calendar day 22.12..07.01.
    intensive_end = date(2027, 1, 7)
    expected_intensive = [
        date(2026, 12, 22) + timedelta(days=n) for n in range((intensive_end - date(2026, 12, 22)).days + 1)
    ]
    assert [d for d in days if d <= intensive_end] == expected_intensive

    # After 07.01 every gap is 2-3 days, through the last Series 03 v2 slot.
    after = [d for d in days if d > intensive_end]
    gaps = [b - a for a, b in zip([intensive_end, *after[:-1]], after, strict=True)]
    assert gaps, "regime must continue after the intensive"
    assert all(timedelta(days=2) <= gap <= timedelta(days=3) for gap in gaps)
    assert after[-1] == date(2027, 2, 18)

    # The read-only sequential continuation contract agrees with the chain.
    report = quiz.check_sequential_continuation()
    assert report["sequential_non_burst_ok"] is True
    assert report["series"]["lordchrist-quiz-series-05"]["last_local_date"] == "2026-12-31"
    assert report["series"]["lordchrist-quiz-series-06"]["first_local_date"] == "2027-01-01"
    assert report["series"]["lordchrist-quiz-series-07"]["last_local_date"] == "2027-02-02"

    # Every quiz window (15:00 MSK, +360 min) stays clear of Charnock V4 (12:05-13:59).
    charnock = json.loads(
        (QUIZ_DIR.parent / "telegraph-v1/charnock/charnock-recovery-calendar-v4-20261219.json").read_text(
            encoding="utf-8"
        )
    )
    windows = [
        (
            datetime.fromisoformat(f"{slot['scheduled_on_moscow']}T12:05:00+03:00"),
            datetime.fromisoformat(f"{slot['scheduled_on_moscow']}T14:00:00+03:00"),
        )
        for slot in charnock["slots"]
    ]
    for item in items:
        start = item.scheduled_at
        end = start + timedelta(minutes=360)
        for c_start, c_end in windows:
            assert end <= c_start or start >= c_end, item.publication_id


def test_poster_workflow_manual_stale_recovery_is_an_exact_opt_in() -> None:
    """Missed future slots recover only through an explicit manual dispatch.

    The scheduled control plane can never skip a missed slot on its own: the
    recovery flag exists once, is set only by the manual publish-exact-slot
    future branch, and is refused for schedule events or other operations.
    """
    workflow = Path(".github/workflows/lordchrist-quiz-series-04-poster.yml").read_text(encoding="utf-8")
    assert "recover_stale_predecessors:" in workflow
    assert "type: boolean" in workflow
    assert "default: false" in workflow
    assert "stale predecessor recovery is an exact manual publish-exact-slot opt-in" in workflow, (
        "the gate must refuse the flag outside an exact manual publish-exact-slot"
    )
    assert 'INPUT_RECOVER_STALE" == "true" && ( "$EVENT_NAME" != "workflow_dispatch"' in workflow
    assert workflow.count('RECOVER_STALE="$INPUT_RECOVER_STALE"') == 1, (
        "only the manual future exact-slot branch may opt in"
    )
    assert 'echo "recover_stale_predecessors=$RECOVER_STALE" >> "$GITHUB_OUTPUT"' in workflow
    assert "RECOVER_STALE_PREDECESSORS: ${{ steps.gate.outputs.recover_stale_predecessors }}" in workflow
    assert "RECOVER_ARGS+=(--recover-stale-predecessors)" in workflow
    assert '"${RECOVER_ARGS[@]}"' in workflow
