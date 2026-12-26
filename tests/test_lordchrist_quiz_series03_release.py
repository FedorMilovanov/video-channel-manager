"""Series 03 owner-directed editorial relaunch, with legacy writers retired.

Provider-free tests only: immutable release/current-main CI and durable state
must succeed independently before a scheduled send can occur.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from video_channel_manager.lordchrist_quiz import (
    build_poll_description,
    build_series_candidate,
    load_quiz_series,
    series_runtime_path,
    series_spec_path,
    validate_series,
)
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue
from video_channel_manager.telegram_target_binding import load_target_binding

ROOT = Path(__file__).resolve().parents[1]
SERIES = "lordchrist-quiz-series-03"
WORKFLOW_DIR = ROOT / ".github" / "workflows"
ARCHIVE = ROOT / ".github" / "retired-workflows"
ACTIVE = ARCHIVE / "lordchrist-quiz-series-03-poster.yml"
ACTIVE_S04 = WORKFLOW_DIR / "lordchrist-quiz-series-04-poster.yml"
EXPECTED_SLUGS = (
    "atonement-goat",
    "sardis-vigil",
    "melchizedek-greater",
    "ark-right-order",
    "bronze-serpent",
    "isaac-return",
    "david-bread",
    "one-sacrifice",
    "faith-and-works",
    "adam-christ",
)


def test_series03_is_independent_ten_item_semantic_release() -> None:
    source = load_quiz_series(series_spec_path(SERIES))
    assert source.series_id == SERIES
    assert len(source.items) == 10
    assert [x.publication_id for x in source.items] == [f"lordchrist-quiz-s03-{slug}" for slug in EXPECTED_SLUGS]
    assert source.items[0].scheduled_at.isoformat() == "2026-11-15T13:00:00+03:00"
    assert source.items[-1].scheduled_at.isoformat() == "2026-12-03T13:00:00+03:00"
    assert all(
        next_item.scheduled_at - current.scheduled_at == timedelta(days=2)
        for current, next_item in zip(source.items, source.items[1:], strict=False)
    )
    answers = []
    for item in source.items:
        assert item.layout == "v2"
        assert build_poll_description(item) is None
        assert len(item.options) == 4
        assert len({x.casefold() for x in item.options}) == 4
        assert 45 <= len(item.question) <= 300
        assert 100 <= len(item.explanation) <= 200
        assert any(ref in item.explanation for ref in item.scripture_references)
        assert all(0 < len(x) <= 100 for x in item.options)
        assert "s01-" not in item.publication_id and "s02-" not in item.publication_id
        answers.append(item.correct_option_index)
    assert all(answers.count(position) <= 3 for position in range(4))
    assert "Иеффай" not in " ".join(item.question for item in source.items)
    assert "всесожж" not in source.items[0].question  # no answer in question


def test_series03_runtime_exact_sha_profile_and_bot_target_binding() -> None:
    profile = load_channel_profile(ROOT / "content/telegram/channels/lordchrist-rich.json")
    binding = load_target_binding(ROOT / "content/telegram/channels/lordchrist-target-binding.json", profile)
    source = load_quiz_series(series_spec_path(SERIES))
    actual = GenericReleaseQueue.model_validate_json(series_runtime_path(SERIES).read_text(encoding="utf-8"))
    expected = build_series_candidate(profile, source, binding)

    assert actual.release_id == "lordchrist-quiz-series-03-v1"
    assert actual.release_authorized is True
    assert "Owner-directed" in str(actual.reviewed_by)  # delegated, not fabricated personal review
    assert actual.reviewed_candidate_sha256 == expected.candidate_digest()
    assert actual.profile_sha256 == profile.digest
    assert actual.target_binding_sha256 == binding.digest
    assert actual.project_key == "lord-god-strength"
    assert (actual.channel_username, actual.chat_id, actual.bot_id, actual.bot_username) == (
        "@lordchrist",
        binding.chat_id,
        binding.bot_id,
        binding.bot_username,
    )
    assert len(actual.items) == len(expected.items) == 10
    assert all(
        x.model_dump(mode="json") == y.model_dump(mode="json")
        for x, y in zip(actual.items, expected.items, strict=True)
    )
    # The immutable v1 approval remains true as history. The editorial HOLD was
    # lifted by owner directive 2026-12-26, so the sealed v1 release validates
    # for execution again at the code level; its November calendar is history
    # and pending execution goes through the digest-pinned v2 successor only.
    assert validate_series(SERIES, require_release_authorized=True)["release_authorized"] is True
    assert validate_series(SERIES, require_execution_authorized=True)["release_id"] == "lordchrist-quiz-series-03-v1"


def test_old_quiz_workflows_are_absent_from_all_executable_paths() -> None:
    assert not (WORKFLOW_DIR / "lordchrist-quiz-poster.yml").exists()
    assert not (WORKFLOW_DIR / "lordchrist-quiz-series-poster.yml").exists()
    assert not (WORKFLOW_DIR / "lordchrist-quiz-series-03-poster.yml").exists()
    assert (ARCHIVE / "lordchrist-quiz-poster.yml").exists()
    assert (ARCHIVE / "lordchrist-quiz-series-02-poster.yml").exists()
    assert ACTIVE.exists()
    executable = sorted(p.name for p in WORKFLOW_DIR.glob("*.yml") if "quiz" in p.name.lower())
    assert executable == sorted([ACTIVE_S04.name, "legendary-poet-illustrated-quiz.yml"])
    other = (WORKFLOW_DIR / "legendary-poet-illustrated-quiz.yml").read_text(encoding="utf-8")
    assert "STATE_BRANCH: state/legendary-poet-telegram" in other
    assert "group: legendary-poet-telegram-publisher" in other
    assert "lordchrist-quiz-series-" not in other
    assert "workflow_dispatch:" in other and "schedule:" not in other
    assert "persist-credentials: false" in other and "persist-credentials: true" not in other

    workflow = ACTIVE.read_text(encoding="utf-8")
    assert "SERIES_ID: lordchrist-quiz-series-03" in workflow
    assert "lordchrist-quiz-series-02" not in workflow
    assert "lordchrist-quiz-series-01" not in workflow
    assert 'cron: "0 10 * * *"' in workflow
    assert 'cron: "17 4,6,8,10,12,14 * * *"' in workflow
    active_s04 = ACTIVE_S04.read_text(encoding="utf-8")
    assert "  schedule:" in active_s04
    assert 'cron: "5 12 * * *"' in active_s04
    assert "active-series.json" in active_s04
    assert "workflow_dispatch:" in active_s04
    assert "group: lordchrist-telegram-publisher" in workflow
    assert "cancel-in-progress: false" in workflow
    assert "Send exactly once through the canonical generic Telegram runtime" in workflow
    assert "--verified-manual-canary-release" in workflow
    assert "telegram_multichannel_cli skip-expired" in workflow
    assert "series-state-check" in workflow
    assert "prepare" in workflow and "send-once" in workflow and "apply-outcome" in workflow
    # Scheduling remains declared for historical evidence, but current Series03 is on content HOLD.
    assert "Series 03 publication on editorial hold after owner rejection" in workflow
    assert "github.event_name != 'schedule'" in workflow


def test_series03_editorial_hold_blocks_all_provider_writes_before_dispatch() -> None:
    """A content regression must fail closed without changing immutable v1 or its ledger."""
    workflow = ACTIVE.read_text(encoding="utf-8")
    assert "if: github.ref == 'refs/heads/main' && github.event_name != 'schedule'" in workflow
    operation_gate = workflow.split("      - name: Resolve operation and authority gate", 1)[1].split(
        "      - name: Provider-free validation complete", 1
    )[0]
    assert 'if [[ "$EVENT_NAME" == "schedule" ]]; then' in operation_gate
    assert 'OPERATION="publish"' in operation_gate
    assert 'if [[ "$OPERATION" != "validate" ]]; then' in operation_gate
    assert "Series 03 publication on editorial hold after owner rejection" in operation_gate
    assert operation_gate.index('if [[ "$OPERATION" != "validate" ]]; then') < operation_gate.index(
        'case "$OPERATION" in'
    )
    assert operation_gate.index("exit 3") < operation_gate.index('case "$OPERATION" in')
    assert 'validate-series \\\n                --series-id "$SERIES_ID"' in operation_gate
    assert "      - name: Fresh exact target preflight" in workflow
    assert "      - name: Send exactly once through the canonical generic Telegram runtime" in workflow
    # The provider steps remain intact for a future separately approved unhold; no side-effect is triggered here.


def test_series03_is_not_historical_release_or_deleted_poll() -> None:
    new = load_quiz_series(series_spec_path(SERIES))
    old_one = load_quiz_series(series_spec_path("lordchrist-quiz-series-01"))
    old_two = load_quiz_series(series_spec_path("lordchrist-quiz-series-02"))
    new_ids = {x.publication_id for x in new.items}
    old_ids = {x.publication_id for x in (*old_one.items, *old_two.items)}
    assert not new_ids & old_ids
    assert "lordchrist-quiz-s02-jephthah" in old_ids
    assert "lordchrist-quiz-s02-jephthah" not in new_ids
    assert all(x.scheduled_at > datetime.fromisoformat("2026-11-14T16:05:00+03:00") for x in new.items)


def test_synthetic_quiz_first_slot_is_gated_by_manual_canary_and_time() -> None:
    """Exercise timing with synthetic identities and no provider access."""
    from datetime import UTC

    from quiz_fixture_helpers import FIXTURE_ONE, fake_one, fake_profile_binding, fake_series
    from video_channel_manager.telegram_multichannel_state import (
        initialize_ledger,
        mark_published,
        prepare_next,
    )
    from video_channel_manager.telegram_multichannel_transport import (
        GenericSendReceipt,
        GenericTargetProof,
    )

    profile, binding = fake_profile_binding()
    _, canary = fake_one(profile, binding)
    _, release = fake_series(profile, binding, source_id=SERIES)
    canary_ledger = initialize_ledger(canary)
    series_ledger = initialize_ledger(release)

    def exact_target(when: datetime) -> GenericTargetProof:
        return GenericTargetProof(
            schema_name="video-channel-manager.telegram-generic-target-proof",
            schema_version=1,
            project_key=profile.project_key,
            channel_username=profile.channel_username,
            profile_sha256=profile.digest,
            bot_id=binding.bot_id,
            bot_username=binding.bot_username,
            chat_id=binding.chat_id,
            chat_username=binding.chat_username,
            chat_title="LordChrist",
            chat_type="channel",
            member_status="administrator",
            can_post_messages=True,
            checked_at_utc=when,
        )

    old_time = datetime(2026, 10, 29, 17, 10, tzinfo=UTC)
    manual = prepare_next(
        profile,
        canary,
        canary_ledger,
        run_id="historical-canary",
        run_attempt="1",
        github_sha="1" * 40,
        github_workflow_sha="2" * 40,
        mode="manual",
        target=exact_target(old_time),
        expected_publication_id=FIXTURE_ONE,
        now=old_time,
    )
    assert manual.envelope is not None
    mark_published(
        canary_ledger,
        manual.envelope,
        GenericSendReceipt(
            schema_name="video-channel-manager.telegram-generic-send-receipt",
            schema_version=1,
            project_key=profile.project_key,
            publication_id=manual.envelope.publication_id,
            provider_payload_sha256=manual.envelope.provider_payload_sha256,
            chat_id=binding.chat_id,
            chat_username=binding.chat_username,
            message_id=1591,
            message_url="https://t.me/quizfixture/1591",
            verified_at_utc=datetime(2026, 10, 29, 17, 23, tzinfo=UTC),
        ),
    )

    def scheduled(when: datetime, *, with_canary: bool):
        return prepare_next(
            profile,
            release,
            series_ledger,
            run_id="series03-scheduled-test",
            run_attempt="1",
            github_sha="1" * 40,
            github_workflow_sha="2" * 40,
            mode="scheduled",
            target=exact_target(when),
            now=when,
            verified_canary=(canary, canary_ledger) if with_canary else None,
        )

    early = scheduled(datetime(2026, 11, 15, 9, 59, tzinfo=UTC), with_canary=True)
    assert early.envelope is None
    assert "does not open until" in early.reason
    assert all(item.state == "pending" for item in series_ledger.entries.values())

    due_at = datetime(2026, 11, 15, 10, 17, tzinfo=UTC)
    unverified = scheduled(due_at, with_canary=False)
    assert unverified.envelope is None
    assert unverified.reason == "scheduled execution requires a verified manual canary"
    assert all(item.state == "pending" for item in series_ledger.entries.values())

    eligible = scheduled(due_at, with_canary=True)
    assert eligible.envelope is not None
    assert eligible.envelope.publication_id == "lordchrist-quiz-fixture-atonement-goat"
    assert eligible.envelope.dispatch_mode == "scheduled"
    assert series_ledger.entries["lordchrist-quiz-fixture-atonement-goat"].state == "dispatching"
    assert all(
        item.state == "pending"
        for publication_id, item in series_ledger.entries.items()
        if publication_id != "lordchrist-quiz-fixture-atonement-goat"
    )


def test_series03_v2_successor_runtime_is_pinned_and_revalidates() -> None:
    """Owner directive 2026-12-26: pending slots execute only via pinned v2."""
    from video_channel_manager.lordchrist_quiz import load_quiz_release, series_v2_runtime_path
    from video_channel_manager.telegram_editorial_hold import AUTHORIZED_FUTURE_V2_DIGESTS

    runtime = load_quiz_release(series_v2_runtime_path(SERIES))
    assert runtime.release_id == "lordchrist-quiz-series-03-v2"
    assert runtime.release_authorized is True
    assert AUTHORIZED_FUTURE_V2_DIGESTS[SERIES] == runtime.digest
    assert runtime.reviewed_candidate_sha256 == runtime.candidate_digest()
    assert validate_series(SERIES, require_execution_authorized=True, release_version=2)["release_authorized"] is True
    v2 = load_quiz_series(series_v2_runtime_path(SERIES).with_name("lordchrist-quiz-series-03-v2.json"))
    assert v2.items[:2] == load_quiz_series(series_spec_path(SERIES)).items[:2]


def test_series03_successor_gap_rule_allows_one_rebased_step_only() -> None:
    """Series 01-04 specs: exactly-2-day steps, plus one successor gap > 2 days."""
    import json as _json

    from pydantic import ValidationError

    from video_channel_manager.lordchrist_quiz import LordchristQuizSeriesSpec

    base = _json.loads(series_spec_path(SERIES).read_text(encoding="utf-8"))
    # One short step (last item one day early) is not a successor gap.
    short = _json.loads(_json.dumps(base))
    short["items"][-1]["scheduled_at"] = "2026-12-02T13:00:00+03:00"
    with pytest.raises(ValidationError, match="exactly two days apart"):
        LordchristQuizSeriesSpec.model_validate(short)
    # Two exceptional steps are rejected even if the first is a long gap.
    two_gaps = _json.loads(_json.dumps(base))
    two_gaps["items"][3]["scheduled_at"] = "2027-02-04T15:00:00+03:00"
    for item, day in zip(two_gaps["items"][4:], (6, 10, 12, 14, 16, 18), strict=True):
        item["scheduled_at"] = f"2027-02-{day:02d}T15:00:00+03:00"
    with pytest.raises(ValidationError, match="exactly two days apart"):
        LordchristQuizSeriesSpec.model_validate(two_gaps)


def test_build_series_candidate_rejects_unknown_release_version() -> None:
    from video_channel_manager import lordchrist_quiz as quiz

    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)
    spec = load_quiz_series(series_spec_path(SERIES))
    with pytest.raises(ValueError, match="release_version must be 1 or 2"):
        build_series_candidate(profile, spec, binding, release_version=3)


def test_future_selection_rejects_ledger_with_unexpected_release_identity(tmp_path: Path) -> None:
    from video_channel_manager import lordchrist_quiz as quiz
    from video_channel_manager.telegram_multichannel_state import initialize_ledger, save_ledger

    release = quiz.load_quiz_release(quiz.series_v2_runtime_path(SERIES))
    ledger = initialize_ledger(release).model_copy(update={"release_id": f"{SERIES}-v9"})
    ledger_path = tmp_path / quiz.series_ledger_relative_path(SERIES)
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    save_ledger(ledger_path, ledger)
    with pytest.raises(ValueError, match="unexpected future quiz ledger release identity"):
        quiz.select_future_series_runtime(SERIES, tmp_path)
